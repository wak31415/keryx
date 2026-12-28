"""`keryx auth login NAME --json`'s four sign-ins, driven with fakes.

No agent's CLI runs here: a scripted child prints what `claude setup-token` and `codex login
--device-auth` print (the shapes are the ones the bundled CLIs were seen to print, see
`keryx.setup.auth_stream`), and the line the app passes back is a fake stdin. The rule
under test is the one with teeth: the token reaches the store and never the output.
"""

import dataclasses
import io
import json
import os
import threading

import pytest
from slack_sets import REQUESTS

from keryx.agents.registry import BACKENDS
from keryx.config.store import ConfigStore
from keryx.integrations import google as account
from keryx.integrations.slack import Workspace, manifest_json
from keryx.setup import auth_stream, google, pty_child, slack
from keryx.setup.auth import LoginOptions
from keryx.setup.auth_stream import (
    CLAUDE_CHANGED,
    CODE_REFUSED,
    CODEX_CHANGED,
    CODEX_UNFINISHED,
    CODEX_UNREACHABLE,
    NO_CLIENT,
    NO_CODE,
    NOT_A_CLIENT_ID,
    TIMED_OUT,
    TOKEN_KEY,
    LoginEvents,
    StdinLines,
)
from setup.auth_fakes import (
    CANARY,
    DEVICE_AUTH,
    DEVICE_CODE,
    DEVICE_URL,
    SIGN_IN,
    TOKEN,
    TOKEN_SHOWN,
    TYPED,
    URL,
    Clock,
    FakeChild,
    FakeLines,
    assert_holds_no_secret,
    ink,
    link,
)
from setup.test_auth import PipedSlack, connected_slack
from setup.test_google import FakePost, ScriptedListener, granted, id_token


class Run:
    """One stream, with what it printed and what it spawned."""

    def __init__(self, child: FakeChild | None = None) -> None:
        self.out: list[str] = []
        self.events = LoginEvents(self.out.append)
        self.child = child
        self.spawned: list[tuple[list[str], dict | None]] = []

    def spawn(self, argv, env):
        self.spawned.append((list(argv), env))
        return self.child

    def __call__(self, name, settings, *, lines=None, clock=None, **kwargs) -> int:
        return auth_stream.stream(
            name, settings, ConfigStore(), self.events,
            lines=lines or FakeLines(), spawn=self.spawn, clock=clock or Clock(), **kwargs,
        )

    @property
    def lines(self) -> list[dict]:
        return [json.loads(line) for line in self.out]

    @property
    def text(self) -> str:
        return "\n".join(self.out)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def agents(every_agent_installed):
    """Both agents' CLIs at a made-up path; nothing ever runs them."""


def ending(run: Run) -> dict:
    endings = [line for line in run.lines if line["event"] in ("done", "error", "cancelled")]
    assert len(endings) == 1 and endings[0] == run.lines[-1], run.lines
    return endings[0]


# --- claude -------------------------------------------------------------------------------


def test_claude_opens_the_link_asks_for_the_code_and_stores_the_token(
    settings, agents, clock, ambient
):
    child = FakeChild([*SIGN_IN, TYPED, *TOKEN_SHOWN], clock)
    run = Run(child)

    code = run("claude", settings, lines=FakeLines("  code123#state456 \n"), clock=clock)

    assert code == 0
    assert run.lines == [
        {"event": "open", "url": URL},
        {"event": "code"},
        {"event": "done", "name": "claude", "stored": TOKEN_KEY,
         "message": run.lines[-1]["message"]},
    ]
    assert child.typed == ["code123#state456"]
    assert ConfigStore().stored()[TOKEN_KEY] == TOKEN
    assert TOKEN not in run.text and CANARY not in run.text
    argv, env = run.spawned[0]
    assert argv == ["/venv/bin/claude", "setup-token"]
    # The app opens the link; the CLI must not open a second tab, nor see a credential.
    assert env["BROWSER"]
    assert_holds_no_secret(env)
    assert child.stopped
    assert run.lines[-1]["message"] == auth_stream.CLAUDE_SIGNED_IN


def test_a_stored_api_key_is_said_to_come_first(settings, agents, clock):
    keyed = settings.model_copy(update={"anthropic_api_key": "sk-ant-api03-stored"})
    run = Run(FakeChild([*SIGN_IN, TYPED, *TOKEN_SHOWN], clock))

    assert run("claude", keyed, lines=FakeLines("c#s"), clock=clock) == 0
    assert ending(run)["message"] == auth_stream.CLAUDE_SIGNED_IN_KEY_FIRST
    assert "sk-ant-api03-stored" not in run.text


@pytest.mark.parametrize("line", ["c#s; rm -rf ~", "c#s\x1b[2J", "c\x03s", "c#s with space"])
def test_a_line_that_is_not_a_code_is_never_typed(settings, agents, clock, line):
    child = FakeChild([*SIGN_IN, TYPED], clock)
    run = Run(child)

    assert run("claude", settings, lines=FakeLines(line), clock=clock) == 2
    assert ending(run) == {"event": "error", "message": auth_stream.NOT_A_CODE, "detail": None,
                           "reason": None}
    assert child.typed == [] and child.stopped
    assert "rm -rf" not in run.text


def test_a_terminal_that_closes_as_the_code_is_typed_has_changed(settings, agents, clock):
    child = FakeChild([*SIGN_IN, TYPED], clock)

    def closed(line):
        raise OSError(5, "Input/output error")

    child.submit = closed
    run = Run(child)

    assert run("claude", settings, lines=FakeLines("c#s"), clock=clock) == 1
    assert ending(run) == {"event": "error", "message": CLAUDE_CHANGED, "detail": None,
                           "reason": None}


def test_a_token_wrapped_over_two_lines_is_not_stored_cut_short(settings, agents, clock):
    wrapped = [ink("Your OAuth token (valid for 1 year):"),
               f"\x1b[2G{TOKEN[:60]}\r\r\n", f"\x1b[2G{TOKEN[60:]}\r\r\n"]
    run = Run(FakeChild([*SIGN_IN, TYPED, *wrapped], clock))

    assert run("claude", settings, lines=FakeLines("c#s"), clock=clock) == 1
    assert ending(run)["message"] == CLAUDE_CHANGED
    assert TOKEN_KEY not in ConfigStore().stored()
    assert TOKEN[:30] not in run.text


def test_a_token_not_yet_drawn_to_the_end_of_its_line_is_waited_for(settings, agents, clock):
    heading = ink("Your OAuth token (valid for 1 year):")
    pieces = [heading, f"\x1b[2G{TOKEN[:95]}", TOKEN[95:], "\x1b[39m", "\r\r\n"]
    run = Run(FakeChild([*SIGN_IN, TYPED, *pieces], clock))

    assert run("claude", settings, lines=FakeLines("c#s"), clock=clock) == 0
    assert ConfigStore().stored()[TOKEN_KEY] == TOKEN


#: Links that are not Claude's sign-in, however they are dressed: a parser differential
#: (`\` is `/` to a browser, so the host is evil.example), user info, ports, another scheme
#: or host, a control character, and one that will not parse at all.
CLAUDE_QUERY = "/cai/oauth/authorize?client_id=a&code_challenge=b&state=c"
FOREIGN_CLAUDE_LINKS = [
    f"https://evil.example\\@claude.com{CLAUDE_QUERY}",
    f"https://user:pw@claude.com{CLAUDE_QUERY}",
    f"https://claude.com@evil.example{CLAUDE_QUERY}",
    f"https://claude.com:99999{CLAUDE_QUERY}",
    f"https://claude.com:443{CLAUDE_QUERY}",
    f"http://claude.com{CLAUDE_QUERY}",
    f"https://claude.com.evil.example{CLAUDE_QUERY}",
    f"https://evil.claude.com{CLAUDE_QUERY}",
    f"https://claude.com{CLAUDE_QUERY}\x01x",
    f"https://claude.com{CLAUDE_QUERY}<script>",
    "https://[",
    "https://claude.com/cai/oauth/authorize?client_id=a&state=c",
]


@pytest.mark.parametrize("url", FOREIGN_CLAUDE_LINKS)
def test_a_link_that_is_not_claudes_own_is_never_opened(settings, agents, clock, url):
    child = FakeChild([SIGN_IN[0], link(url), ink("Paste code here if prompted >")], clock,
                      hang=True)
    run = Run(child)

    assert run("claude", settings, clock=clock) == 1
    assert ending(run) == {"event": "error", "message": CLAUDE_CHANGED, "detail": None,
                           "reason": None}
    assert [line["event"] for line in run.lines] == ["error"]


def test_claude_reads_a_link_and_a_token_that_arrive_in_pieces(settings, agents, clock):
    whole = "".join([*SIGN_IN, "\x00", *TOKEN_SHOWN])
    before, after = whole.split("\x00")
    pieces = [before[i:i + 7] for i in range(0, len(before), 7)]
    tail = [after[i:i + 5] for i in range(0, len(after), 5)]
    child = FakeChild([*pieces, TYPED, *tail], clock)
    run = Run(child)

    assert run("claude", settings, lines=FakeLines("c#s"), clock=clock) == 0
    assert run.lines[0] == {"event": "open", "url": URL}
    assert ConfigStore().stored()[TOKEN_KEY] == TOKEN


def test_a_token_shown_before_any_code_is_asked_for_is_still_stored(settings, agents, clock):
    child = FakeChild([*SIGN_IN[:5], *TOKEN_SHOWN], clock)
    run = Run(child)

    assert run("claude", settings, lines=FakeLines(waiting=True), clock=clock) == 0
    assert [line["event"] for line in run.lines] == ["open", "done"]
    assert child.typed == []


@pytest.mark.parametrize(
    "screen",
    [
        # A prompt that is not the one expected, and no link at all.
        [SIGN_IN[0], ink("Select login method:"), ink("1. Claude account")],
        # A link to somewhere that is not Claude's sign-in.
        [SIGN_IN[0], link(URL.replace("claude.com", "claude.example.net")),
         ink("Paste code here if prompted >")],
        # The link, but never the question it is waiting on.
        [*SIGN_IN[:5], ink("Waiting for you to sign in…")],
    ],
    ids=["other-prompt", "foreign-link", "no-question"],
)
def test_a_changed_sign_in_says_so_and_shows_nothing_of_the_screen(
    settings, agents, clock, screen
):
    child = FakeChild(screen, clock, hang=True)
    run = Run(child)

    code = run("claude", settings, clock=clock)

    assert code == 1
    assert ending(run) == {"event": "error", "message": CLAUDE_CHANGED, "detail": None,
                           "reason": None}
    assert CANARY not in run.text and "claude.example.net" not in run.text
    assert child.stopped
    assert clock.now >= auth_stream.START_TIMEOUT_S


def test_a_cli_that_ends_before_it_asks_anything_has_changed(settings, agents, clock):
    child = FakeChild([ink("error: unknown command 'setup-token'")], clock, code=1)
    run = Run(child)

    assert run("claude", settings, clock=clock) == 1
    assert ending(run)["message"] == CLAUDE_CHANGED
    assert "unknown command" not in run.text


def test_a_token_in_a_new_shape_is_neither_stored_nor_shown(settings, agents, clock):
    changed = [ink("Your OAuth token (valid for 1 year):"), ink("ctk_live_d81f00dfeedbeef")]
    child = FakeChild([*SIGN_IN, TYPED, *changed], clock)
    run = Run(child)

    assert run("claude", settings, lines=FakeLines("c#s"), clock=clock) == 1
    assert ending(run)["message"] == CLAUDE_CHANGED
    assert "ctk_live" not in run.text
    assert TOKEN_KEY not in ConfigStore().stored()


def test_a_code_claude_refuses_says_so(settings, agents, clock):
    refused = [ink("OAuth error: Invalid authorization code"), ink("Press Enter to retry.")]
    child = FakeChild([*SIGN_IN, TYPED, *refused], clock, hang=True)
    run = Run(child)

    assert run("claude", settings, lines=FakeLines("wrong#code"), clock=clock) == 1
    assert ending(run) == {"event": "error", "message": CODE_REFUSED, "detail": None,
                           "reason": None}
    assert "Invalid authorization" not in run.text


def test_no_code_at_all_stops_the_sign_in(settings, agents, clock):
    child = FakeChild([*SIGN_IN, TYPED], clock)
    run = Run(child)

    assert run("claude", settings, lines=FakeLines("   "), clock=clock) == 1
    assert ending(run)["message"] == NO_CODE
    assert child.stopped and child.typed == []


def test_an_owner_who_never_answers_times_out(settings, agents, clock):
    child = FakeChild([*SIGN_IN, TYPED], clock)
    run = Run(child)

    assert run("claude", settings, lines=FakeLines(waiting=True), clock=clock) == 1
    assert ending(run) == {"event": "error", "message": TIMED_OUT, "detail": None,
                           "reason": None}
    assert clock.now >= auth_stream.LOGIN_TIMEOUT_S
    assert child.stopped


def test_cancel_stops_the_child_and_goes_on_as_an_interrupt(settings, agents, clock):
    child = FakeChild([*SIGN_IN, KeyboardInterrupt()], clock)
    run = Run(child)

    with pytest.raises(KeyboardInterrupt):
        run("claude", settings, lines=FakeLines(waiting=True), clock=clock)
    assert child.stopped
    assert [line["event"] for line in run.lines] == ["open", "code"]


def test_a_token_the_store_refuses_is_not_quoted_back(settings, agents, clock, monkeypatch):
    def refuse(self, values, **kwargs):
        raise auth_stream.ConfigError(f"no: {values[TOKEN_KEY]}")

    monkeypatch.setattr(ConfigStore, "set", refuse)
    run = Run(FakeChild([*SIGN_IN, TYPED, *TOKEN_SHOWN], clock))

    assert run("claude", settings, lines=FakeLines("c#s"), clock=clock) == 1
    assert TOKEN not in run.text and "[redacted]" in ending(run)["message"]


def test_a_child_that_cannot_start_is_an_error(settings, agents, clock):
    run = Run()

    def broken(argv, env):
        raise FileNotFoundError(2, "No such file or directory")

    run.spawn = broken
    assert run("claude", settings, clock=clock) == 1
    assert "could not start" in ending(run)["message"]


def test_an_agent_that_is_not_installed_says_how(settings, clock, monkeypatch):
    monkeypatch.setattr("keryx.agents.registry.installed", lambda agent, settings=None: False)
    run = Run()

    assert run("codex", settings, clock=clock) == 1
    assert "uv sync --extra codex" in ending(run)["message"]
    assert run.spawned == []


def test_an_agent_with_no_cli_says_how(settings, agents, clock, monkeypatch):
    spec = BACKENDS["claude"]
    monkeypatch.setitem(BACKENDS, "claude", dataclasses.replace(spec, find_cli=lambda: None))
    run = Run()

    assert run("claude", settings, clock=clock) == 1
    assert "CLI is missing" in ending(run)["message"]


# --- codex --------------------------------------------------------------------------------


def test_codex_hands_over_its_link_and_code_and_finishes(settings, agents, clock):
    pieces = [DEVICE_AUTH[:90], DEVICE_AUTH[90:300], DEVICE_AUTH[300:],
              "Successfully logged in\r\n"]
    child = FakeChild(pieces, clock, code=0)
    run = Run(child)

    assert run("codex", settings, clock=clock) == 0
    assert run.lines[0] == {"event": "open", "url": DEVICE_URL, "code": DEVICE_CODE}
    assert ending(run)["name"] == "codex" and ending(run)["event"] == "done"
    assert run.spawned[0][0] == ["/venv/bin/codex", "login", "--device-auth"]
    assert child.stopped
    # Its pty closed: it gets as long to be reaped as a stop would give it.
    assert child.waits[0] == pty_child.STOP_AFTER_S


def test_codex_is_lent_no_secret_of_keryxs(settings, agents, clock, ambient):
    run = Run(FakeChild([DEVICE_AUTH], clock))

    assert run("codex", settings, clock=clock) == 0
    assert_holds_no_secret(run.spawned[0][1])


GH_LOGIN_SCREEN = ("\r\n! First copy your one-time code: AB12-CD34\r\n"
                   "Open this URL to continue in your web browser: {url}\r\n")


@pytest.fixture
def gh(monkeypatch):
    monkeypatch.setattr(auth_stream.shutil, "which", lambda name: f"/bin/{name}")


def test_github_hands_over_its_link_and_code_and_finishes(settings, gh, clock, ambient):
    screen = GH_LOGIN_SCREEN.format(url="https://github.com/login/device")
    run = Run(FakeChild([screen[:30], screen[30:]], clock))

    assert run("github", settings, clock=clock) == 0
    assert run.lines == [
        {"event": "open", "url": "https://github.com/login/device", "code": "AB12-CD34"},
        {"event": "done", "name": "github", "message": "Signed in to GitHub."}]
    argv, env = run.spawned[0]
    assert argv == ["/bin/gh", "auth", "login", "--hostname", "github.com", "--web"]
    assert env["GH_PROMPT_DISABLED"] == "1"
    assert_holds_no_secret(env)


@pytest.mark.parametrize("url", ["https://github.com.evil.example/login/device",
                                 "https://github.com/login/device/../../evil"])
def test_a_github_page_that_is_not_githubs_is_never_opened(settings, gh, clock, url):
    run = Run(FakeChild([GH_LOGIN_SCREEN.format(url=url)], clock, code=1))

    assert run("github", settings, clock=clock) == 1
    assert [line["event"] for line in run.lines] == ["error"]


def test_a_github_sign_in_nobody_finishes_says_so(settings, gh, clock):
    screen = GH_LOGIN_SCREEN.format(url="https://github.com/login/device")
    run = Run(FakeChild([screen], clock, code=1))

    assert run("github", settings, clock=clock) == 1
    assert ending(run)["message"] == auth_stream.GITHUB_UNFINISHED


def test_github_without_gh_says_it_is_not_installed(settings, clock, monkeypatch):
    monkeypatch.setattr(auth_stream.shutil, "which", lambda name: None)
    run = Run()

    assert run("github", settings, clock=clock) == 1
    assert ending(run)["reason"] == "not_installed" and run.spawned == []


FOREIGN_DEVICE_LINKS = [
    "https://evil.example\\@auth.openai.com/codex/device",
    "https://user@auth.openai.com/codex/device",
    "https://auth.openai.com:8443/codex/device",
    "http://auth.openai.com/codex/device",
    "https://auth.openai.com.evil.example/codex/device",
    "https://evil.openai.com/codex/device",
    "https://auth.openai.com/elsewhere",
    "https://[",
]


@pytest.mark.parametrize("url", FOREIGN_DEVICE_LINKS)
def test_a_device_link_that_is_not_openais_own_is_never_opened(settings, agents, clock, url):
    run = Run(FakeChild([DEVICE_AUTH.replace(DEVICE_URL, url)], clock, code=0))

    assert run("codex", settings, clock=clock) == 1
    assert ending(run) == {"event": "error", "message": CODEX_CHANGED, "detail": None,
                           "reason": None}
    assert [line["event"] for line in run.lines] == ["error"]


@pytest.mark.parametrize(
    ("script", "code", "message"),
    [
        ([DEVICE_AUTH, "Error logging in with device code: expired\r\n"], 1, CODEX_UNFINISHED),
        (["Error logging in with device code: failed to request device code\r\n"], 1,
         CODEX_UNREACHABLE),
        (["Usage: codex login [OPTIONS]\r\nunexpected argument '--device-auth'\r\n"], 2,
         CODEX_CHANGED),
        ([DEVICE_AUTH.replace(DEVICE_URL, "https://auth.example.net/device")], 0,
         CODEX_CHANGED),
    ],
    ids=["unfinished", "unreachable", "changed", "foreign-link"],
)
def test_a_codex_sign_in_that_does_not_finish_says_which_way(
    settings, agents, clock, script, code, message
):
    run = Run(FakeChild(script, clock, code=code))

    assert run("codex", settings, clock=clock) == 1
    assert ending(run) == {"event": "error", "message": message, "detail": None,
                           "reason": None}
    assert "expired" not in run.text and "Usage" not in run.text


def test_a_codex_that_prints_nothing_has_changed(settings, agents, clock):
    run = Run(FakeChild([ink("starting")], clock, hang=True))

    assert run("codex", settings, clock=clock) == 1
    assert ending(run)["message"] == CODEX_CHANGED


def test_a_codex_sign_in_nobody_finishes_times_out(settings, agents, clock):
    run = Run(FakeChild([DEVICE_AUTH], clock, hang=True))

    assert run("codex", settings, clock=clock) == 1
    assert ending(run)["message"] == TIMED_OUT
    assert clock.now >= auth_stream.CODEX_TIMEOUT_S


# --- google -------------------------------------------------------------------------------

CLIENT_ID = "1234-abc.apps.googleusercontent.com"
SECRET = "GOCSPX-abcdefghijklmnopqrstuvwx"
CLIENT = json.dumps({"installed": {"client_id": CLIENT_ID, "client_secret": SECRET}})


@pytest.fixture
def listener(monkeypatch):
    """The sign-in's own listener, answering for the browser; and no browser opened here."""
    made = ScriptedListener()
    monkeypatch.setattr(google, "listen", lambda: made)
    monkeypatch.setattr(google, "open_browser", lambda url: pytest.fail("the app opens it"))
    return made


@pytest.fixture
def client_file(tmp_path):
    client = tmp_path / "client.json"
    client.write_text(CLIENT)
    return LoginOptions(client_file=client)


@pytest.mark.parametrize("name", ["google", "gmail", "google-workspace"])
def test_google_opens_the_link_and_ends_when_the_browser_comes_back(
    settings, client_file, listener, name
):
    """The stream names `google` whichever name was asked for."""
    run = Run()

    code = run(name, settings, options=client_file, post=FakePost())

    assert code == 0, run.lines
    [opened, _] = run.lines
    assert opened["event"] == "open" and opened["url"].startswith(google.AUTH_URL)
    assert "127.0.0.1" in opened["url"] and listener.closed
    assert ending(run) == {
        "event": "done", "name": "google", "message": "Signed in to Google as ada@example.com.",
        "account": "ada@example.com", "connected": list(account.SERVICES), "missing": [],
    }
    stored = ConfigStore().stored()
    assert stored["USER_GOOGLE_EMAIL"] == "ada@example.com"
    assert stored["GOOGLE_CLIENT_SECRETS_FILE"].endswith(google.GOOGLE_CLIENT_FILE)
    assert account.read_token(settings).email == "ada@example.com"
    assert "GOCSPX" not in run.text


def test_what_google_did_not_grant_is_said(settings, client_file, listener):
    run = Run()

    assert run("google", settings, options=client_file,
               post=FakePost(body=granted(("gmail", "calendar", "drive", "docs")))) == 0

    end = ending(run)
    assert end["missing"] == ["sheets", "slides"]
    assert end["message"].endswith("Sheets and Slides were not allowed.")


def test_the_services_asked_for_are_the_ones_on_the_consent_screen(
    settings, client_file, listener
):
    run = Run()
    options = dataclasses.replace(client_file, services=("gmail",))

    assert run("google", settings, options=options,
               post=FakePost(body=granted(("gmail",)))) == 0
    assert "calendar" not in run.lines[0]["url"]
    assert ending(run)["connected"] == ["gmail"]


def test_google_without_a_client_says_so_in_a_word_the_app_reads(settings, listener):
    run = Run()

    assert run("google", settings) == 1
    assert run.lines == [{"event": "error", "message": NO_CLIENT, "detail": None,
                          "reason": "no_client"}]


def test_a_client_id_takes_its_secret_from_stdin(settings, listener):
    run, post = Run(), FakePost()

    assert run("google", settings, client_id=CLIENT_ID, lines=FakeLines(f"{SECRET}\n"),
               post=post) == 0
    [(_, sent)] = post.calls
    assert (sent["client_id"], sent["client_secret"]) == (CLIENT_ID, SECRET)
    assert "GOCSPX" not in run.text


@pytest.mark.parametrize(("client_id", "lines", "said"), [
    ("cid", (SECRET,), NOT_A_CLIENT_ID),
    (CLIENT_ID, (), "No Client Secret was given."),
    (CLIENT_ID, (CLIENT_ID,), "That is a Client ID, not its secret: copy the Client Secret."),
])
def test_a_client_copied_wrong_is_refused_before_google_is_asked(
    settings, listener, client_id, lines, said
):
    run = Run()

    assert run("google", settings, client_id=client_id, lines=FakeLines(*lines)) == 1
    assert ending(run) == {"event": "error", "message": said, "detail": None,
                           "reason": "bad_client"}


def test_a_client_file_that_is_not_one_is_refused_without_its_path(settings, tmp_path, listener):
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    run = Run()

    assert run("google", settings, options=LoginOptions(client_file=bad)) == 1
    end = ending(run)
    assert end["reason"] == "bad_client" and str(tmp_path) not in run.text
    assert end["message"].startswith("That file is not a Google OAuth client file")


def test_a_client_google_refuses_is_the_apps_to_ask_for_again(settings, client_file, listener):
    run = Run()

    assert run("google", settings, options=client_file,
               post=FakePost(401, {"error": "invalid_client"})) == 1
    assert ending(run)["reason"] == "bad_client"
    assert google.staged_client(settings) is None  # and it is thrown away


def test_a_client_kept_from_a_sign_in_that_did_not_finish_is_used(
    settings, client_file, listener, monkeypatch
):
    first = Run()
    listener.error = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        first("google", settings, options=client_file)
    listener.error = None

    again = Run()
    assert again("google", settings, post=FakePost()) == 0
    assert google.staged_client(settings) is None
    assert "GOCSPX" not in again.text


def test_another_account_is_refused_by_name(settings, client_file, listener):
    settings.user_google_email = "ada@example.com"
    run = Run()

    assert run("google", settings, options=client_file,
               post=FakePost(body=granted(id_token=id_token("bob@example.com")))) == 1
    end = ending(run)
    assert (end["reason"], end["account"]) == ("wrong_account", "bob@example.com")
    assert end["message"] == ("You signed in as bob@example.com, but Keryx uses "
                              "ada@example.com. Nothing was saved.")
    assert account.read_token(settings) is None


def test_a_browser_that_never_comes_back_is_said_without_the_command(
    settings, client_file, listener
):
    listener.error = google.GoogleSetupError(
        f"the browser did not come back within 10 minutes; run {google.SIGN_IN} again")
    run = Run()

    assert run("google", settings, options=client_file) == 1
    end = ending(run)
    assert end["message"] == "The browser did not come back within 10 minutes."
    assert google.SIGN_IN in end["detail"] and end["reason"] is None


def test_what_the_app_shows_before_google(settings):
    document = auth_stream.describe_google(settings)

    assert (document["client_saved"], document["account"]) == (False, None)
    assert [each["id"] for each in document["services"]] == list(account.SERVICES)
    assert not any(each["connected"] for each in document["services"])
    client = document["client"]
    assert client["question"] == google.ACCOUNT_QUESTION
    assert [each["id"] for each in client["answers"]] == [google.PERSONAL, google.PUBLISHED]
    assert [each["recommended"] for each in client["answers"]] == [True, False]
    for answer, steps in zip(client["answers"], (google.CLIENT_STEPS, google.PUBLISHED_STEPS),
                             strict=True):
        assert len(answer["steps"]) == len(steps)
        assert answer["steps"][0]["url"].startswith("https://")


# --- slack --------------------------------------------------------------------------------


@pytest.fixture
def slack_api(monkeypatch):
    fake = PipedSlack()
    monkeypatch.setattr(slack, "SlackApi", fake.api)
    return fake


def saving(tokens, *allow, **more) -> LoginOptions:
    return LoginOptions(tokens=tokens, stdin=True, test=False, allow=allow, **more)


def test_slack_is_connected_with_what_was_ticked(settings, slack_api):
    run = Run()

    code = run("slack", settings, options=saving("xoxb-1\nxoxp-1\nxapp-1\n", "requests", "read"))

    assert code == 0, run.lines
    assert run.lines == [{
        "event": "done", "name": "slack", "message": "Slack is connected to Acme.",
        "account": "Acme", "allow": ["requests", "read"], "manifest": None, "url": None,
    }]
    assert ConfigStore()._secrets()["SLACK_BOT_TOKEN"] == "xoxb-1"
    assert "xox" not in run.text and "xapp-" not in run.text


def test_a_token_slack_refuses_is_named(settings, monkeypatch):
    monkeypatch.setattr(slack, "SlackApi", PipedSlack(
        team=Workspace(error="invalid_auth")).api)
    run = Run()

    assert run("slack", settings, options=saving("xoxb-1\nxoxp-1\n", "none")) == 1
    end = ending(run)
    assert (end["reason"], end["token"]) == ("bad_token", "bot")
    assert "xox" not in run.text and ConfigStore().stored() == {}


def test_unticking_hands_back_what_the_app_in_slack_still_has(settings, slack_api):
    settings = connected_slack(settings, "requests", "read")
    run = Run()

    assert run("slack", settings, options=saving("", "requests")) == 0
    end = ending(run)
    assert end["allow"] == ["requests"] and end["url"] == slack.APPS_URL
    assert end["manifest"] == manifest_json(REQUESTS, assistant=settings.assistant_name)
    assert slack_api.calls == []


def test_saving_slack_without_saying_what_is_ticked_is_refused(settings, slack_api):
    run = Run()

    assert run("slack", settings, options=LoginOptions(tokens="xoxb-1")) == 2
    assert ending(run)["event"] == "error" and slack_api.calls == []


def test_what_the_app_shows_before_slack(settings):
    fresh = auth_stream.describe_slack(settings, LoginOptions(allow=("read",)))

    assert not fresh["connected"] and fresh["account"] is None
    assert [(each["id"], each["ticked"]) for each in fresh["permissions"]] == [
        ("requests", False), ("read", False), ("send", False)]
    assert all(each["title"] and each["description"] for each in fresh["permissions"])
    assert fresh["allow"] == ["read"]
    assert [each["id"] for each in fresh["tokens"]] == ["user", "bot"]
    assert fresh["url"].startswith("https://api.slack.com/apps?") and fresh["manifest"] is None
    assert not any("/" == step[:1] or "keryx " in step for step in fresh["steps"])


def test_what_the_app_shows_of_a_connected_slack(settings):
    settings = connected_slack(settings, "requests")

    now = auth_stream.describe_slack(settings, LoginOptions())
    assert now["connected"] and now["account"] == "Acme"
    assert [each["id"] for each in now["permissions"] if each["ticked"]] == ["requests"]
    more = auth_stream.describe_slack(settings, LoginOptions(allow=("requests", "send")))
    assert more["url"] == slack.APPS_URL and json.loads(more["manifest"])
    assert {each["id"]: each["saved"] for each in more["tokens"]}["bot"]
    assert "xox" not in json.dumps([now, more]).replace('"prefix": "xox', "")


def test_a_name_that_is_not_a_sign_in_is_refused(settings):
    run = Run()

    assert run("twitter", settings) == 2
    assert ending(run)["event"] == "error"


# --- stdin --------------------------------------------------------------------------------


def test_stdin_lines_come_one_at_a_time_then_the_end():
    lines = StdinLines(io.StringIO("first\nsecond\n"))

    assert lines.get(5) == "first\n"
    assert lines.get(5) == "second\n"
    assert lines.get(5) is None
    assert lines.get(5) is None


def test_stdin_with_nothing_yet_times_out_rather_than_blocking():
    read, write = os.pipe()
    with os.fdopen(read) as stream, os.fdopen(write, "w") as writer:
        lines = StdinLines(stream)

        with pytest.raises(TimeoutError):
            lines.get(0.05)
        writer.write("late\n")
        writer.flush()
        assert lines.get(5) == "late\n"
    assert not any(t.name == "keryx-stdin" and t.is_alive() and not t.daemon
                   for t in threading.enumerate())


def test_a_codex_that_cannot_start_is_an_error(settings, agents, clock):
    run = Run()

    def broken(argv, env):
        raise PermissionError(13, "Permission denied")

    run.spawn = broken
    assert run("codex", settings, clock=clock) == 1
    assert ending(run)["message"] == "Codex's sign-in could not start (Permission denied)."


def test_a_codex_terminal_that_fails_under_it_has_changed(settings, agents, clock):
    run = Run(FakeChild([DEVICE_AUTH[:90], OSError(5, "Input/output error")], clock))

    assert run("codex", settings, clock=clock) == 1
    assert ending(run) == {"event": "error", "message": CODEX_CHANGED, "detail": None,
                           "reason": None}


