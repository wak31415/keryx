"""The Google section: one sign-in for Email answers and agents alike, then whether agents
get the Google server — asked on its own, since signing in is not asking for it."""

import base64
import dataclasses
import json
import stat
from urllib.parse import parse_qs, urlparse

from google_token import signed_in

from keryx import plugins
from keryx.config.store import ConfigStore
from keryx.integrations.gmail import token_path
from keryx.setup import google
from keryx.setup.google import GoogleSetupError, install_client_file

from .fakes import DEFAULT

CLIENT = {"installed": {"client_id": "cid", "client_secret": "csecret"}}


def client_file(tmp_path, body=CLIENT):
    path = tmp_path / "Downloads" / "client_secret_123.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(body))
    return path


class Post:
    """Google's token endpoint, granting a refresh token for sam@example.com."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, data, timeout):
        self.calls.append(data)
        claims = base64.urlsafe_b64encode(b'{"email": "sam@example.com"}').decode()
        body = {"refresh_token": "rt", "id_token": f"h.{claims.rstrip('=')}.s"}
        return type("R", (), {"status_code": 200, "json": lambda self: body})()


def landing(ctx):
    """Answers "the address you landed on" with the one Google's consent page would give."""
    original = ctx.ui.text

    def text(message, **kwargs):
        if "address you landed on" in message:
            [panel] = [line for line in ctx.ui.lines("panel") if "open this on any" in line]
            url = panel.splitlines()[1]
            state = parse_qs(urlparse(url).query)["state"][0]
            ctx.ui.asked.append(("text", message))
            return f"http://localhost:1/?state={state}&code=abc"
        return original(message, **kwargs)

    ctx.ui.text = text


def test_skip_is_the_default_and_touches_nothing(make_ctx):
    ctx = make_ctx([("Sign in to Google", DEFAULT)])

    google.run_section(ctx)

    assert ctx.ui.done() and ConfigStore().stored() == {}


def test_email_answers_end_to_end(make_ctx, world, tmp_path):
    from keryx.setup import plugins as plugins_section

    source = client_file(tmp_path)
    post = Post()
    ctx = make_ctx([])
    ctx.probes = dataclasses.replace(ctx.probes, http_post=post)
    ctx.ui.answers = [("Path to the downloaded client JSON", f"'{source}'")]
    landing(ctx)

    plugins_section.run_email(ctx)

    installed = ctx.settings.config_dir / "google_client_secret.json"
    assert json.loads(installed.read_text()) == CLIENT
    assert stat.S_IMODE(installed.stat().st_mode) == 0o600
    assert ConfigStore().stored()["GOOGLE_CLIENT_SECRETS_FILE"] == str(installed)
    assert post.calls[0]["code"] == "abc"
    assert token_path(ctx.settings) == ctx.settings.data_dir / "google" / "sam@example.com.json"
    assert ctx.settings.user_google_email == "sam@example.com"
    assert "Google: signed in as sam@example.com" in ctx.ui.lines("success")
    assert plugins.tool_path(ctx.settings, "check_email").is_file()
    assert "GOOGLE_WORKSPACE_MCP" not in ConfigStore().stored()


def test_the_guide_asks_for_the_calendar_api_even_for_email_alone(make_ctx, tmp_path):
    from keryx.setup import plugins as plugins_section

    ctx = make_ctx([("Path to the downloaded", "")])
    plugins_section.run_email(ctx)

    [guide] = ctx.ui.lines("markdown")
    assert "console.cloud.google.com/projectcreate" in guide
    assert "Publish app" in guide
    assert "Calendar API" in guide  # one token, so one consent for both
    assert not plugins.tool_path(ctx.settings, "check_email").exists()


def test_a_wrong_client_file_is_refused_and_asked_again(make_ctx, tmp_path):
    bad = client_file(tmp_path, {"nope": 1})
    ctx = make_ctx(
        [("Sign in to Google", "setup"), ("Path to the downloaded", str(bad)),
         ("Path to the downloaded", "")]
    )

    google.run_section(ctx)

    assert any("not a Google OAuth client file" in line for line in ctx.ui.lines("error"))
    assert not (ctx.settings.config_dir / "google_client_secret.json").exists()


def test_signing_in_then_asks_about_the_agents_server_on_its_own(make_ctx, tmp_path):
    source = client_file(tmp_path)
    ctx = make_ctx([("Sign in to Google", "setup"), ("Path to the downloaded", str(source)),
                    ("workspace-mcp server", True)])
    ctx.probes = dataclasses.replace(ctx.probes, http_post=Post())
    landing(ctx)

    google.run_section(ctx)

    assert ctx.ui.done()
    stored = ConfigStore().stored()
    assert stored["USER_GOOGLE_EMAIL"] == "sam@example.com"
    assert stored["GOOGLE_WORKSPACE_MCP"] is True


def test_a_claude_owner_signed_in_already_keeps_the_server_off(make_ctx):
    """Signed in, for Email answers say: the section asks only about the server, and a
    Claude-only machine's default is no."""
    ctx = make_ctx([("workspace-mcp server", DEFAULT)])
    signed_in(ctx.settings)

    google.run_section(ctx)

    assert ctx.ui.done()
    assert "Google: signed in" in ctx.ui.lines("success")
    assert any("claude.ai Gmail and Calendar connectors" in line for line in ctx.ui.lines("note"))
    assert "GOOGLE_WORKSPACE_MCP" not in ConfigStore().stored()


def test_codex_makes_signing_in_and_the_server_the_default(make_ctx, tmp_path):
    ConfigStore().set({"AGENT_BACKEND": "codex", "AGENTS_ENABLED": "codex"})
    ctx = make_ctx([("Sign in to Google", DEFAULT), ("Path to the downloaded", "")])

    google.run_section(ctx)

    assert ctx.ui.done()
    assert "One Google sign-in" in ctx.ui.lines("note")[0]

    signed_in(ctx.refresh())
    ctx = make_ctx([("workspace-mcp server", DEFAULT)])
    google.run_section(ctx)
    assert ConfigStore().stored()["GOOGLE_WORKSPACE_MCP"] is True


def test_a_wrong_address_is_asked_again_and_a_gmail_that_will_not_answer_is_said(
    make_ctx, tmp_path
):
    async def silent(settings):
        raise GoogleSetupError("Gmail would not answer: signed_out")

    ctx = make_ctx([("Sign in to Google", "setup"),
                    ("Path to the downloaded", str(client_file(tmp_path))),
                    ("workspace-mcp server", DEFAULT)])  # the token is there all the same
    ctx.probes = dataclasses.replace(ctx.probes, http_post=Post(), gmail_address=silent)
    landing(ctx)
    right = ctx.ui.text
    tries = iter(["http://localhost:1/?state=wrong&code=abc"])

    def text(message, **kwargs):
        wrong = next(tries, None) if "address you landed on" in message else None
        return wrong or right(message, **kwargs)

    ctx.ui.text = text

    google.run_section(ctx)

    assert ctx.ui.done()
    assert any("different sign-in" in line for line in ctx.ui.lines("error"))
    assert any("would not answer" in line for line in ctx.ui.lines("error"))


def test_a_sign_in_left_at_the_address_asks_nothing_more(make_ctx, tmp_path):
    ctx = make_ctx([("Sign in to Google", "setup"),
                    ("Path to the downloaded", str(client_file(tmp_path))),
                    ("address you landed on", "")])

    google.run_section(ctx)

    assert ctx.ui.done() and "GOOGLE_WORKSPACE_MCP" not in ConfigStore().stored()


def test_install_client_file_refuses_what_it_cannot_read(settings, tmp_path):
    try:
        install_client_file(settings, tmp_path / "missing.json")
    except GoogleSetupError as error:
        assert "could not read" in str(error)
    else:  # pragma: no cover
        raise AssertionError("no error")
