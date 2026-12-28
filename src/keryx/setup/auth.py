"""`keryx auth`: every sign-in Keryx needs, one command family.

`login` takes a name — `claude`, `codex`, `google` — and does that one sign-in on this
terminal; `status` reports all of them, read from the same `doctor` checks the wizard
reads, so the three can never disagree about whether something is signed in.

Google is one sign-in for everything (`keryx.setup.google`), finished one of two ways. With
a browser on this machine it is one command: a listener on `127.0.0.1` takes Google's
answer. With the browser somewhere else (`--headless`, or no display) the owner pastes back
the address they land on: at a terminal that is still one command, and without one — a
coding agent relaying the link — it is two, the second with `--callback-url`. It needs an
OAuth client of the owner's own, since Google's terms forbid shipping one: at a terminal
with none on file, the same command first asks which kind of Google account Keryx will
use, shows that way's steps (for Personal mode, the recommended one, it opens Google's
page) and asks for the path of the file it downloads (`_make_client`); without one, the
refusal names that page, the guide's two ways and `--client-file`. `gmail` and
`google-workspace` are the names the two older sign-ins had, and run this one.

Slack is the same shape (`setup/slack.py`). At a terminal it is one command with no
flags: a box to tick for each thing Keryx may do there beyond sending reports, then the
link that creates the owner's Slack app for exactly that (or, for an app there is, the
manifest that changes it), then each token it takes, asked for hidden, checked, and
`slack_report` turned on. Without a terminal it is two, with `--allow` saying what is
ticked and the second with `--stdin` and the tokens on standard input, which is how a
coding agent or a pipe hands them over; with nothing connected and no `--allow`, the
choices are printed and nothing is guessed. Unticking needs no token and is done at
once. `--workspace NAME` is a further workspace, with its own app.

`--json` is the same sign-ins for the Mac app, as streams (`keryx.setup.auth_stream`), built
on `agent_cli`, `complete_google` and `slack.hand_over`; `sign_out` is `logout` for it.
"""

import asyncio
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keryx import issues
from keryx.agents import registry
from keryx.agents.registry import BACKENDS, install_command
from keryx.config import Settings
from keryx.config.permissions import OWNER
from keryx.config.store import ConfigStore
from keryx.doctor import GOOGLE_CHECK, Check, run_doctor_checks
from keryx.integrations.gmail import signed_in as gmail_signed_in
from keryx.integrations.google import mcp_server, read_token, resolve_client
from keryx.setup import agents, google, slack
from keryx.setup.terminal import drop_typed_ahead

Echo = Callable[[str], None]

#: Every sign-in, and the doctor checks that say whether it is done.
SIGN_INS = {
    "openai": ("OPENAI_API_KEY",),
    "claude": ("Claude Code agent",),
    "codex": ("Codex agent",),
    "local": ("Local model agent",),
    "google": (GOOGLE_CHECK,),
    "twilio": ("Twilio credentials",),
    #: The plugin's own check: on, off, or a token with the plugin off.
    "slack": ("slack_report",),
}
#: The names the two older Google sign-ins had: still accepted by `login`, and still
#: reported by `status`, for one release.
GOOGLE_ALIASES = ("gmail", "google-workspace")
#: Every name a Google sign-in answers to.
GOOGLE_NAMES = ("google", *GOOGLE_ALIASES)
LOGINS = ("claude", "codex", *GOOGLE_NAMES, "slack", "github")
#: What `logout` can end: a grant Keryx holds, and the files a sign-in left.
LOGOUTS = ("google", "slack")
#: Sign-ins Keryx runs without: `doctor` calls each optional, with a soft check that is
#: `missing` until somebody signs in. One that has failed (a Google sign-in that connected
#: nothing, a Slack token with its plugin off) is reported as failed, and marked, so
#: `keryx auth status` says so without exiting 1. Google's two older names copy its entry,
#: mark and all.
OPTIONAL = ("google", "slack")


class AuthError(RuntimeError):
    """A sign-in that could not go on, in one sentence."""


class AuthStopped(AuthError):
    """A sign-in the owner left at one of its questions: nothing was saved, and the
    sentence says how to pick it up. Not a failure of anything, so it is not called one."""


def status(
    settings: Settings, store: ConfigStore, *, smoke: bool = False, smoke_test=None
) -> dict[str, dict[str, Any]]:
    """`{name: {"state", "detail", …}}` for every sign-in; `smoke` also runs one task each."""
    checks = run_doctor_checks(settings, store=store)
    report: dict[str, dict[str, Any]] = {}
    for name, prefixes in SIGN_INS.items():
        found = [check for check in checks if check.name.startswith(prefixes)]
        report[name] = _entry(name, found)
        if name in OPTIONAL:
            report[name]["optional"] = True
    report["slack"]["workspaces"] = _slack_workspaces(settings)
    token = read_token(settings)
    report["google"]["services"] = list(token.connected) if token is not None else []
    for alias in GOOGLE_ALIASES:
        report[alias] = {**report["google"], "alias_of": "google"}
    # Each old name still answers what it used to: can email be read, and do the agents
    # have Google. One sign-in can be fine and still not do one of those.
    if report["gmail"]["state"] == "ok" and not gmail_signed_in(settings):
        report["gmail"]["state"] = "missing"
    if report["google-workspace"]["state"] == "ok" and (
        mcp_server(settings, export=False) is None
    ):
        report["google-workspace"].update(
            state="missing",
            detail="agents have no Google tools: "
            + ("GOOGLE_WORKSPACE_MCP is off" if token is not None
               and not settings.google_workspace_mcp else "`keryx auth login google`"),
        )
    run = smoke_test or agents.run_smoke
    for name in BACKENDS:
        entry = report[name]
        entry["enabled"] = name in settings.enabled_agents
        entry["installed"] = registry.installed(name, settings)
        if not entry["installed"]:
            entry["install_command"] = install_command(name, settings)
        if smoke and entry["enabled"] and entry["state"] == "ok":
            result = asyncio.run(run(settings, name))
            entry["smoke"] = {"ok": agents.passed_smoke(result), "error": result.error}
            if not entry["smoke"]["ok"]:
                entry["state"] = "failed"
    return report


def _slack_workspaces(settings: Settings) -> list[dict[str, Any]]:
    """Each connected Slack workspace: what is ticked for it, and what that still lacks."""
    from keryx.integrations.slack import ordered
    from keryx.plugins.slack import connected, in_words

    try:
        found = connected(settings)
    except Exception:  # settings that do not parse are `doctor`'s to report
        return []
    return [
        {"name": each.name, "team": each.team, "label": each.label,
         "allow": [str(one) for one in ordered(each.allowed)], "said": in_words(each.allowed),
         "listens": each.listens, "missing": list(each.missing), "owner": each.owner_id}
        for each in found
    ]


def slack_lines(entry: dict[str, Any]) -> list[str]:
    """What `auth status` prints under Slack: one line per workspace, what is on and
    off there first, in plain words."""
    lines = []
    for each in entry.get("workspaces", []):
        name = each["label"]
        state = f", without {' or '.join(each['missing'])}" if each["missing"] else ""
        owner = (f", you are {each['owner']}" if each.get("owner")
                 else ", no owner on file yet (the next `keryx auth login slack` adds one)")
        lines.append(f"{name}: {each['said']}{state}{owner}")
    return lines


def _entry(name: str, found: list[Check]) -> dict[str, Any]:
    if not found:
        # An agent that is not enabled has no doctor check: say so rather than guess.
        return {"state": "missing", "detail": "not enabled"}
    worst = next((check for check in found if not check.ok), found[0])
    # The terminal's sentence, hint and all: `keryx auth status` is read at one.
    return {"state": worst.state, "detail": worst.text}


@dataclass
class LoginOptions:
    headless: bool = False
    client_file: Path | None = None
    callback_url: str | None = None
    #: Google: the services to ask for; None is every one the client offers.
    services: tuple[str, ...] | None = None
    #: Google: the account the owner means to sign in as, when it is not the one saved.
    account: str | None = None
    #: Slack: what standard input held, one token to a line (None: nothing was piped, so
    #: print the link and the steps, and at a terminal ask what to tick first and for
    #: the tokens after), whether `--stdin` was given (at a terminal: ask without the
    #: steps), whether to send one test message, which workspace (None: the first) and
    #: what is ticked, each `--allow` as it was typed (None: ask at a terminal; without
    #: one, what the workspace has, and nothing guessed for one that is not connected).
    tokens: str | None = field(default=None, repr=False)
    stdin: bool = False
    test: bool = True
    workspace: str | None = None
    allow: tuple[str, ...] | None = None


def login(
    name: str,
    settings: Settings,
    store: ConfigStore,
    *,
    options: LoginOptions,
    echo: Echo,
    run_login: Callable[[Sequence[str]], int],
    post: Callable[..., Any] | None = None,
    ask: Callable[..., str] | None = None,
    ask_secret: Callable[[str], str] | None = None,
    choose: Callable[[str, Sequence[Any]], Sequence[str]] | None = None,
    ask_paste: Callable[[str], str] | None = None,
    confirm: Callable[[str, bool], bool] | None = None,
    select: Callable[[str, Sequence[Any], str], str] | None = None,
    status: Callable[[str, str], None] | None = None,
) -> None:
    """Do the one sign-in `name` names; raises `AuthError` with what went wrong.

    `ask` puts one question to the person at the terminal (a `default=` is what Enter
    takes) and is None when there is no terminal, which is what makes a pasted-back Google
    sign-in two commands instead of one, and what makes a Google sign-in with no client of
    the owner's a refusal that names the page and `--client-file` rather than the questions
    that make one. `ask_secret` is the same with the typing hidden, for Slack's tokens and
    a pasted Google client file: it raises
    `EOFError` or `KeyboardInterrupt` when the person leaves the question. `choose` shows
    a list of boxes to tick and answers with the ones ticked, for what Slack may do, and
    `select` a list to pick one from, with what Enter takes, for which kind of Google
    account a client is made for. `status(kind, line)` says the lines a kept Google
    sign-in ends on (`google.status_lines`), so the command can colour them; without it
    they are echoed plain.
    """
    if name in BACKENDS:
        _agent_login(name, settings, options=options, echo=echo, run_login=run_login)
        return
    if name == "slack":
        _slack(settings, store, options=options, echo=echo, ask=ask_secret, choose=choose)
        return
    if name in GOOGLE_NAMES:
        try:
            _google(settings, store, options=options, echo=echo, post=post, ask=ask,
                    ask_secret=ask_secret, ask_paste=ask_paste, confirm=confirm,
                    select=select, status=status or (lambda kind, line: echo(line)))
        except google.GoogleStopped as exc:
            raise AuthStopped(str(exc)) from None
        except google.GoogleSetupError as exc:
            raise AuthError(str(exc)) from None
        return
    if name == "github":  # gh's own login, for issue reports
        if shutil.which("gh") is None:
            raise AuthError(f"gh is not installed; it is at {issues.GH_INSTALL_URL}")
        if run_login(list(issues.GH_LOGIN)) != 0:
            raise AuthError("gh did not sign in")
        return
    raise AuthError(f"nothing called {name!r} to sign in to; one of: {', '.join(LOGINS)}")


def logout(
    name: str,
    settings: Settings,
    *,
    echo: Echo,
    sign_out: Callable[[Settings], Any] | None = None,
    store: ConfigStore | None = None,
    workspace: str | None = None,
) -> None:
    """End the sign-in `name` names: revoke it where it was granted, and remove what it
    left on this machine. `sign_out` is `google.sign_out`, looked up when called.

    Slack is one workspace at a time (`workspace`; none is the first): its tokens and its
    settings are forgotten, and nothing is revoked, because the app is the owner's own.
    """
    if name not in LOGOUTS:
        raise AuthError(f"nothing called {name!r} to sign out of; one of: {', '.join(LOGOUTS)}")
    if name == "slack":
        try:
            slack.logout(settings, store or ConfigStore(),
                         workspace=slack.workspace_name(workspace), echo=echo)
        except slack.SlackSetupError as exc:
            raise AuthError(str(exc)) from None
        return
    out = (sign_out or google.sign_out)(settings)
    if not out.removed:
        echo("Not signed in to Google: there is nothing to remove.")
        return
    count = f"{len(out.removed)} file{'s are' if len(out.removed) != 1 else ' is'} removed"
    if out.revoked is False:
        echo(
            f"The sign-in is removed from this machine ({count}), but Google did not "
            f"confirm that the grant has ended: remove Keryx at {google.PERMISSIONS_URL}."
        )
    else:
        echo(f"Signed out of Google: the grant is revoked and {count}.")
    echo(
        "USER_GOOGLE_EMAIL is left as it is, so the next sign-in is still held to that "
        "account; `keryx config unset USER_GOOGLE_EMAIL` forgets it."
    )


def sign_out(
    name: str, settings: Settings, store: ConfigStore, *, workspace: str | None = None
) -> tuple[str, str | None]:
    """`logout`, said for the Mac app: one sentence, and the page where the owner ends what
    Keryx could not (None when there is nothing left to end)."""
    if name == "slack":
        was = slack.is_connected(settings, (workspace or slack.DEFAULT).strip().lower())
        logout(name, settings, store=store, workspace=workspace, echo=lambda line: None)
        if not was:
            return "Slack was not connected.", None
        return "Slack is disconnected. The app stays in Slack until you remove it there.", (
            slack.APPS_URL)
    out = google.sign_out(settings)
    if not out.removed:
        return "Google was not signed in.", None
    if out.revoked is False:
        return ("Signed out of Google on this machine, but Google did not confirm that "
                "Keryx's access has ended. Remove it in your Google account."), (
                    google.PERMISSIONS_URL)
    return "Signed out of Google.", None


def agent_cli(name: str) -> str:
    """The agent `name`'s own CLI, the one its runner uses; an `AuthError` saying how to
    install it when it or its SDK is missing."""
    spec = BACKENDS[name]
    if not registry.installed(name):
        raise AuthError(f"{spec.label} is not installed: {install_command(name)}")
    cli = spec.find_cli()
    if cli is None:
        raise AuthError(f"the {name} CLI is missing: {registry.install_hint(name)}")
    return cli


def _agent_login(
    name: str,
    settings: Settings,
    *,
    options: LoginOptions,
    echo: Echo,
    run_login: Callable[[Sequence[str]], int],
) -> None:
    argv = agents.login_argv(name, agent_cli(name), headless=options.headless)
    echo(f"running `{' '.join([name, *argv[1:]])}` — finish the sign-in it asks for.")
    code = run_login(argv)
    if code != 0:
        raise AuthError(f"the login exited with {code}")
    if options.headless and name == "claude":
        echo(
            "store the token it printed with: "
            "keryx config set CLAUDE_CODE_OAUTH_TOKEN --stdin"
        )


def _slack(
    settings: Settings,
    store: ConfigStore,
    *,
    options: LoginOptions,
    echo: Echo,
    ask: Callable[[str], str] | None = None,
    choose: Callable[[str, Sequence[Any]], Sequence[str]] | None = None,
) -> None:
    """Slack's sign-in. A terminal (`ask`) is asked what to tick, shown the steps and
    asked for the tokens there. Without one, `--stdin` checks and saves what was piped
    in (`slack.hand_over`), and no `--stdin` prints the steps and the `--stdin` command
    for what `--allow` adds. **On all three, whatever was unticked is taken away first**
    (`slack.untick`), at once and with nothing asked of Slack. **What is ticked is never
    guessed**: with nothing connected and no `--allow`, the choices are printed, and
    tokens piped in are refused."""
    try:
        workspace = slack.workspace_name(options.workspace)
        allowed = slack.parse_allow(options.allow)
        slack.mend(settings, echo)
        if ask is not None and options.tokens is None:
            slack.login(settings, store, ask=ask, echo=echo, choose=choose,
                        test=options.test, steps=not options.stdin, workspace=workspace,
                        allowed=allowed)
            return
        if options.tokens is not None:
            if allowed is None and not slack.is_connected(settings, workspace):
                raise slack.SlackSetupError(
                    "nothing says what Keryx may do there, and it is not guessed: add "
                    f"--allow {slack.NONE} for reports and files alone, or --allow once "
                    f"for each of {', '.join(slack.PERMISSIONS)} (`keryx auth login "
                    "slack` says what each is). Nothing was saved")
            slack.hand_over(settings, store, tokens=options.tokens, test=options.test,
                            echo=echo, workspace=workspace, allowed=allowed)
            return
        if allowed is not None:
            # Taking a permission away needs nothing from Slack: done here and now.
            unticked = slack.untick(settings, store, workspace=workspace, allowed=allowed,
                                    echo=echo, steps_follow=True)
            if unticked.done:
                return
            settings = unticked.settings
        slack.start(settings, echo, workspace=workspace, allowed=allowed,
                    api=slack.SlackApi())
    except slack.Stopped as exc:
        raise AuthStopped(str(exc)) from None
    except slack.SlackSetupError as exc:
        raise AuthError(str(exc)) from None


def _google(
    settings: Settings,
    store: ConfigStore,
    *,
    options: LoginOptions,
    echo: Echo,
    post: Callable[..., Any] | None,
    ask: Callable[..., str] | None,
    ask_secret: Callable[[str], str] | None = None,
    ask_paste: Callable[[str], str] | None = None,
    confirm: Callable[[str, bool], bool] | None = None,
    select: Callable[[str, Sequence[Any], str], str] | None = None,
    status: Callable[[str, str], None] | None = None,
) -> None:
    """Google's sign-in, with the owner's client.

    A client given in this run (`--client-file`, or made at the terminal) replaces the one
    on file only once a sign-in with it works, and is thrown away only when Google refuses
    it: until then it is a file of its own beside the store (`google.stage_client`). Any
    other ending keeps it staged, for the next question to offer first, and leaves the
    client on file as it was. A pasted-back sign-in without a terminal is two commands:
    the first records that it was made with the staged client, and the second signs in
    with it and adopts it.
    """
    given: str | None = None
    on_file = resolve_client(settings) is not None
    pair = bool(settings.google_oauth_client_id and settings.google_oauth_client_secret)
    if options.client_file is not None:
        given = google.read_client_file(options.client_file)
        if pair:
            # The pair comes first whatever the file says: the file is kept as it was.
            settings = _use_client(settings, store, google.install_client_text(settings, given),
                                   echo)
            given = None
    elif options.callback_url is None and not on_file:
        if ask is None:
            # Nothing was tried, so nothing "failed": what to do, short.
            raise google.GoogleStopped(f"no Google client of yours yet. {google.own_client_hint()}")
        given = _make_client(settings, options=options, echo=echo, ask=ask,
                             ask_secret=ask_secret, ask_paste=ask_paste, select=select)
        echo("\n" + google.plain(google.guide(google.CONSENT_GUIDE)) + "\n")
    elif options.callback_url is None and (staged_client := google.staged_client(settings)):
        given = _staged_or_on_file(settings, staged_client, echo=echo, confirm=confirm)
    pending = google.read_pending(settings) if options.callback_url is not None else None
    staged = given is not None or bool(pending and pending.staged_client)
    if given is not None:
        echo(google.KEPT_ONCE_IT_WORKS)

    def sign_in(signing: Settings) -> google.SignInResult | None:
        return _sign_in(signing, options=options, echo=echo, post=post, ask=ask,
                        given=given is not None, on_file=on_file)

    try:
        result = complete_google(settings, store, sign_in, given=given, staged=staged, echo=echo)
    except google.ClientRefused as exc:
        raise AuthError(google.refused_advice(exc, on_file=on_file, pair=pair)) from None
    if result is None:
        return
    if hint := google.api_hint(result):
        echo(hint)
    # Last, so the sign-in ends on one line that says it worked.
    say = status or (lambda kind, line: echo(line))
    for kind, line in google.status_lines(result):
        say(kind, line)


def complete_google(
    settings: Settings,
    store: ConfigStore,
    sign_in: Callable[[Settings], google.SignInResult | None],
    *,
    given: str | None,
    staged: bool,
    echo: Echo,
) -> google.SignInResult | None:
    """What every Google sign-in does around the sign-in itself, at a terminal and for the
    app: a client `given` is staged for it and, like one `staged` by the first of two
    commands, adopted once it has worked; then what the sign-in implies is saved. None when
    `sign_in` waits on a second command."""
    result = sign_in(google.stage_client(settings, given) if given is not None else settings)
    if result is None:
        return None
    if staged:
        _use_client(settings, store, google.adopt_client(settings), echo)
    else:
        google.drop_staged_client(settings)  # a sign-in with another client was kept
    # What the sign-in implies is saved before anything is said about it.
    for line in _keep(settings, store, result):
        echo(line)
    return result


def _staged_or_on_file(
    settings: Settings,
    staged: tuple[str, str],
    *,
    echo: Echo,
    confirm: Callable[[str, bool], bool] | None,
) -> str | None:
    """A client given last time waits beside the one on file, not signed in yet: never
    passed over in silence. At a terminal the owner says which, yes by default, and no
    throws the given one away; without one it is used, since it was given on purpose."""
    text, client_id = staged
    if confirm is None:
        echo(f"Signing in with the client you gave last time (Client ID {client_id}), which "
             "has not signed in yet.")
        return text
    try:
        if confirm(google.staged_question(client_id), True):
            return text
    except (EOFError, KeyboardInterrupt):
        raise google.GoogleStopped(
            "nothing was saved, and the client you gave last time is still kept: run "
            "`keryx auth login google` again") from None
    google.drop_staged_client(settings)
    return None


def _sign_in(
    settings: Settings,
    *,
    options: LoginOptions,
    echo: Echo,
    post: Callable[..., Any] | None,
    ask: Callable[..., str] | None,
    given: bool,
    on_file: bool,
) -> google.SignInResult | None:
    """The sign-in itself, kept; None when it waits on a second command."""
    account = options.account
    if options.callback_url is not None:
        return google.finish_signin(settings, options.callback_url, account=account, post=post)
    chosen = google.offer(settings, options.services)
    for line in chosen.notes:
        echo(line)
    if not options.headless:
        announce = _announcer(echo, given=given, on_file=on_file, asks=ask is not None)
        try:
            return google.browser_signin(
                settings, chosen, announce=announce, account=account, post=post,
            )
        except KeyboardInterrupt:
            # Ctrl-C at the wait, the one way out of a page Google never sends back from:
            # said like any other ending, never click's bare "Aborted".
            raise google.GoogleStopped(
                f"stopped before the browser came back; the sign-in was not saved, and "
                f"{_kept(given=given, on_file=on_file)}: run `keryx auth login google` again"
            ) from None
    echo("Open this link on any device and approve it:\n")
    echo(google.start_signin(settings, chosen))
    echo("\n" + google.BLOCKED_NOTE)
    echo(google.client_not_found_note(given=given, on_file=on_file, waiting=ask is not None))
    if given and not on_file and ask is not None:
        echo(google.mismatch_note())
    landed = "\nYou will land on a page that does not load. "
    if ask is None:
        echo(
            f"{landed}Copy its whole address into a file, then run"
            "\n  keryx auth login google --callback-url - < FILE"
            "\nThe address holds a one-time code: handed over on standard input, "
            "it is never on a command line."
        )
        return None
    try:
        address = ask(f"{landed}Paste its whole address here")
    except (EOFError, KeyboardInterrupt):
        google.discard_pending(settings)
        raise google.GoogleStopped(
            f"the sign-in was not saved, and {_kept(given=given, on_file=on_file)}: run "
            "`keryx auth login google --headless` again") from None
    return google.finish_signin(settings, address, account=account, post=post)


def _kept(*, given: bool, on_file: bool) -> str:
    """What a sign-in stopped part way leaves of the client."""
    if given:
        return ("the client you gave is kept for next time, and the one on file is unchanged"
                if on_file else "the client you gave is kept for next time")
    return "the Google client on file is unchanged"


def _use_client(settings: Settings, store: ConfigStore, path: Path, echo: Echo) -> Settings:
    """Point the setting at a client file just saved, and say so."""
    store.set({"GOOGLE_CLIENT_SECRETS_FILE": str(path)}, actor=OWNER)
    settings = settings.model_copy(update={"google_client_secrets_file": path})
    echo(f"Google client saved to {path}")
    if settings.google_oauth_client_id and settings.google_oauth_client_secret:
        echo(
            "GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET are set and come "
            "first, so this sign-in uses them, not that file: `keryx config unset "
            "GOOGLE_OAUTH_CLIENT_ID GOOGLE_OAUTH_CLIENT_SECRET` to use the file."
        )
    return settings


def _make_client(
    settings: Settings,
    *,
    options: LoginOptions,
    echo: Echo,
    ask: Callable[..., str],
    ask_secret: Callable[[str], str] | None,
    ask_paste: Callable[[str], str] | None = None,
    select: Callable[[str, Sequence[Any], str], str] | None = None,
) -> str:
    """The owner's own Google client, made now at the terminal: which kind of account Keryx
    will use (`select`; the recommended one when there is nothing to ask with), then that
    way's steps only (for Personal mode, its page opened, or its link printed for another
    device), and then the file it downloads or the Client ID, always asked. Enter takes the
    client given last time when one is kept staged, else the newest file in `~/Downloads`.
    Returns the client's JSON, which nothing has saved. A wrong answer is said and asked
    again, a bounded number of times, and whatever is left of a paste is dropped."""
    echo(google.WHY_OWN_CLIENT + "\n")
    way = google.PERSONAL
    if select is not None:
        echo(google.which_note())
        try:
            way = select(google.ACCOUNT_QUESTION, google.account_choices(), google.PERSONAL)
        except (EOFError, KeyboardInterrupt):
            raise google.GoogleStopped(_CLIENT_STOPPED) from None
    if way == google.PERSONAL:
        url = google.PERSONAL_MODE_URL
        echo("\n" + google.PERSONAL_INTRO)
        opened = not options.headless and google.open_browser(url)
        echo(google.opening(opened))
        echo(url)
        echo("\n" + google.steps_text())
    else:
        echo("\n" + google.PUBLISHED_INTRO + "\n")
        for line, link in google.published_lines():
            echo(line + (f"\n   {link}" if link else ""))
    if options.headless:
        echo("\n" + google.ELSEWHERE_NOTE)

    def hidden(question: str, read: Callable[[str], str] | None = None) -> str:
        read = read or ask_secret
        if read is None:
            raise google.GoogleSetupError("there is nowhere to type that hidden here")
        try:
            return read(question)
        except (EOFError, KeyboardInterrupt):
            raise google.GoogleStopped(_CLIENT_STOPPED) from None
        finally:
            # A paste of several lines leaves the rest waiting in the terminal: dropped, so
            # none of it lands in the visible question that comes next.
            drop_typed_ahead()

    default, enter = google.enter_takes(settings)
    shown = default
    if google.staged_offer(settings):
        # Enter takes the file it waits in, which is never shown: it is not one to type.
        echo("\n" + enter)
        shown = google.STAGED_DEFAULT
    wrong = 0
    while wrong < google.MAX_WRONG:
        try:
            answer = ask("\n" + google.PATH_QUESTION, default=shown).strip()
        except (EOFError, KeyboardInterrupt):
            raise google.GoogleStopped(_CLIENT_STOPPED) from None
        if answer == google.STAGED_DEFAULT:
            answer = default
        if answer.lower() == google.SKIP_WORD:
            raise google.GoogleStopped(_CLIENT_STOPPED)
        wrong += 1
        try:
            text, picked = google.client_from(
                answer or default,
                paste=lambda: hidden(google.PASTE_WHOLE_QUESTION if ask_paste
                                     else google.PASTE_QUESTION, ask_paste),
                secret=lambda client_id: hidden(google.SECRET_QUESTION),
            )
        except google.GoogleStopped:
            raise
        except google.GoogleSetupError as exc:
            drop_typed_ahead()
            echo(google.sentence(exc))
            continue
        if picked is not None:
            echo(f"Took {picked}, the newest one there.")
        return text
    raise google.GoogleStopped(_CLIENT_STOPPED)


_CLIENT_STOPPED = (
    "no Google client was saved: run `keryx auth login google` again to pick this up, or "
    "give the file with --client-file FILE"
)


def _announcer(
    echo: Echo, *, given: bool, on_file: bool, asks: bool = True
) -> Callable[[str, bool], None]:
    """What is said while the browser is out. A client made by the wrong account is
    worth a line only where running this again asks which account it is for: a client
    given in this run with none on file, at a terminal (`asks`)."""

    def announce(url: str, opened: bool) -> None:
        echo(
            "Your browser is opening Google's sign-in. If it does not, open this link on "
            "this machine:\n"
            if opened
            else "Open this link in a browser on this machine:\n"
        )
        echo(url)
        echo("\nWaiting for you to finish there (Ctrl-C stops; --headless is for a browser "
             "on another machine).")
        echo(google.BLOCKED_NOTE)
        echo(google.client_not_found_note(given=given, on_file=on_file))
        if given and not on_file and asks:
            echo(google.mismatch_note())

    return announce


def _keep(settings: Settings, store: ConfigStore, result: google.SignInResult) -> list[str]:
    """Save the address the agents act as and turn their Google tools on the first time;
    what was done comes back as lines to say."""
    values: dict[str, Any] = {}
    notes = []
    if settings.user_google_email != result.email:
        values["USER_GOOGLE_EMAIL"] = result.email
        was = f" (it was {settings.user_google_email})" if settings.user_google_email else ""
        notes.append(f"USER_GOOGLE_EMAIL is now {result.email}{was}.")
    if google.agents_switched_off(settings, store.stored()):
        notes.append(
            "Agents' Google tools stay off, as you set them: `keryx config set "
            "GOOGLE_WORKSPACE_MCP true` turns them on."
        )
    elif not settings.google_workspace_mcp:
        values["GOOGLE_WORKSPACE_MCP"] = True
        notes.append(
            "Agents get the Google tools from the next task (`keryx restart` if Keryx is "
            "running); `keryx config set GOOGLE_WORKSPACE_MCP false` turns them off."
        )
    if values:
        store.set(values, actor=OWNER)
    return notes
