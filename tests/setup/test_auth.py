"""`keryx auth`'s two halves, called directly: every sign-in's state, and one sign-in."""

import asyncio
import base64
import dataclasses
import json
from urllib.parse import parse_qs, urlparse

import pytest
from google_token import signed_in as signed_in_to_google

from keryx.agents import registry
from keryx.agents.base import RunResult
from keryx.agents.registry import BACKENDS
from keryx.config.store import ConfigStore
from keryx.setup import auth, google
from keryx.setup.auth import AuthError, LoginOptions


@pytest.fixture
def signed_in(monkeypatch, every_agent_installed):
    spec = BACKENDS["claude"]
    monkeypatch.setitem(
        BACKENDS,
        "claude",
        dataclasses.replace(spec, auth=dataclasses.replace(spec.auth, stored_login=lambda: True)),
    )


def test_smoke_runs_one_task_on_each_ready_enabled_agent(settings, signed_in):
    ran = []

    async def smoke(settings, agent):
        ran.append(agent)
        return RunResult(ok=False, error="quota")

    report = auth.status(settings, ConfigStore(), smoke=True, smoke_test=smoke)

    assert ran == ["claude"]
    assert report["claude"]["smoke"] == {"ok": False, "error": "quota"}
    assert report["claude"]["state"] == "failed"
    assert report["codex"] == {"state": "missing", "detail": "not enabled", "enabled": False,
                               "installed": True}


def test_an_agent_that_is_not_installed_says_how(settings, monkeypatch):
    monkeypatch.setattr(registry, "installed", lambda agent, settings=None: False)

    report = auth.status(settings, ConfigStore())

    assert report["codex"]["install_command"] == "uv sync --extra codex"


def login(name, settings, **options):
    lines = []
    auth.login(
        name,
        settings,
        ConfigStore(),
        options=LoginOptions(**options),
        echo=lines.append,
        run_login=lambda argv: lines.append(("ran", list(argv))) or 0,
    )
    return lines


def test_a_headless_claude_login_says_where_the_token_goes(settings, every_agent_installed):
    lines = login("claude", settings, headless=True)

    assert ("ran", ["/venv/bin/claude", "setup-token"]) in lines
    assert any("CLAUDE_CODE_OAUTH_TOKEN --stdin" in str(line) for line in lines)


def test_a_login_that_fails_is_an_auth_error(settings, every_agent_installed):
    with pytest.raises(AuthError, match="exited with 3"):
        auth.login("codex", settings, ConfigStore(), options=LoginOptions(), echo=print,
                   run_login=lambda argv: 3)


def test_an_agent_with_no_cli_says_how_to_install_it(settings, every_agent_installed, monkeypatch):
    spec = BACKENDS["codex"]
    monkeypatch.setitem(BACKENDS, "codex", dataclasses.replace(spec, find_cli=lambda: None))

    with pytest.raises(AuthError, match="CLI is missing"):
        login("codex", settings)


def granting(address="ada@example.com"):
    """Google's token endpoint, answering the code with a refresh token for `address`."""
    claims = base64.urlsafe_b64encode(json.dumps({"email": address}).encode()).decode()
    body = {"refresh_token": "rt", "id_token": f"h.{claims.rstrip('=')}.s"}
    return lambda url, data, timeout: type("R", (), {"status_code": 200,
                                                      "json": lambda self: body})()


@pytest.mark.parametrize("name", ["google", "gmail", "google-workspace"])
def test_the_google_sign_in_is_a_link_then_the_address_by_any_of_its_names(
    settings, tmp_path, name
):
    """`gmail` and `google-workspace` are read as `google` for one release. Signing in
    saves the account, and never turns the agents' server on."""
    client = tmp_path / "c.json"
    client.write_text('{"web": {"client_id": "i", "client_secret": "s"}}')

    lines = login(name, settings, client_file=client)

    assert any("Google client saved" in line for line in lines)
    [link] = [line for line in lines if line.startswith("https://accounts.google.com/")]
    state = parse_qs(urlparse(link).query)["state"][0]
    settings = settings.model_copy(update={"google_client_secrets_file": tmp_path / "c.json"})
    finished = []
    auth.login(name, settings, ConfigStore(), echo=finished.append, run_login=print,
               options=LoginOptions(callback_url=f"http://localhost:1/?state={state}&code=c"),
               post=granting())

    assert "signed in as ada@example.com" in finished[0]
    stored = ConfigStore().stored()
    assert stored["USER_GOOGLE_EMAIL"] == "ada@example.com"
    assert "GOOGLE_WORKSPACE_MCP" not in stored and "GMAIL" not in str(stored)
    assert (settings.data_dir / "google" / "ada@example.com.json").is_file()


def test_a_bad_client_file_is_an_auth_error(settings, tmp_path):
    bad = tmp_path / "c.json"
    bad.write_text("{}")

    with pytest.raises(AuthError, match="not a Google OAuth client file"):
        login("google", settings, client_file=bad)


def test_a_google_sign_in_that_fails_is_an_auth_error(settings):
    with pytest.raises(AuthError, match="no Google OAuth client"):
        login("google", settings)


def test_nothing_else_can_be_signed_in_to(settings):
    with pytest.raises(AuthError, match="one of"):
        login("myspace", settings)


def test_the_gmail_address_is_read_from_the_profile(settings, monkeypatch):
    class Gmail:
        def __init__(self, path):
            self.path = path

        async def get(self, path):
            assert path == "profile"
            return {"emailAddress": "ada@example.com"}

    monkeypatch.setattr(google, "HttpGmail", Gmail)
    signed_in_to_google(settings)

    assert asyncio.run(google.gmail_address(settings)) == "ada@example.com"


def test_no_google_sign_in_has_no_address_to_read(settings):
    with pytest.raises(google.GoogleSetupError, match="not signed in"):
        asyncio.run(google.gmail_address(settings))


def test_a_gmail_that_will_not_answer_is_a_setup_error(settings, monkeypatch):
    class Gmail:
        def __init__(self, path):
            pass

        async def get(self, path):
            raise RuntimeError("signed_out")

    monkeypatch.setattr(google, "HttpGmail", Gmail)
    signed_in_to_google(settings)

    with pytest.raises(google.GoogleSetupError, match="would not answer"):
        asyncio.run(google.gmail_address(settings))


# --- the Google sign-in: its state, and signing out ---------------------------------------


def google_files(settings):
    """Every Google file a signed-in machine might hold, and one that is not."""
    client = settings.config_dir / google.GOOGLE_CLIENT_FILE
    legacy = settings.data_dir / "gmail_token.json"
    pending = settings.data_dir / google.PENDING_FILE
    unrelated = settings.data_dir / "memory.md"
    for path in (client, legacy, pending, unrelated):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    stored = signed_in_to_google(settings)
    return {"client": client, "legacy": legacy, "pending": pending, "stored": stored,
            "unrelated": unrelated, "credentials": stored.parent}


def test_google_is_signed_in_when_its_token_is_there(settings):
    assert auth.status(settings, ConfigStore())["google"]["state"] == "missing"
    assert "gmail" not in auth.status(settings, ConfigStore())

    signed_in_to_google(settings)

    assert auth.sign_in("google", settings)["state"] == "ok"
    assert auth.sign_in("gmail", settings)["state"] == "ok"  # the old name, for one release
    assert auth.status(settings, ConfigStore())["google"]["state"] == "ok"


def test_the_old_gmail_token_alone_is_not_signed_in(settings):
    google_files(settings)["stored"].unlink()

    entry = auth.sign_in("google", settings)

    assert entry["state"] == "missing" and "old Gmail sign-in" in entry["detail"]


def test_signing_out_removes_every_google_token_and_nothing_else(settings):
    files = google_files(settings)
    (files["credentials"] / "nested").mkdir()
    (files["credentials"] / "nested" / "cache.json").write_text("{}")

    removed = auth.logout("google", settings)

    assert {files["stored"], files["legacy"], files["pending"]} <= set(removed)
    for gone in ("credentials", "legacy", "pending"):
        assert not files[gone].exists(), gone
    for kept in ("client", "unrelated"):
        assert files[kept].exists(), kept


def test_a_credentials_directory_that_is_a_link_is_unlinked_never_followed(settings, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.json").write_text("{}")
    link = settings.data_dir / "google"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(elsewhere)

    assert auth.logout("google-workspace", settings) == [link]
    assert not link.exists() and (elsewhere / "keep.json").exists()


def test_signing_out_of_what_was_never_signed_in_removes_nothing(settings):
    assert auth.logout("google", settings) == []


def test_only_the_google_sign_in_can_be_signed_out_of(settings):
    with pytest.raises(AuthError, match="one of: google"):
        auth.logout("claude", settings)


def test_only_the_google_sign_in_has_a_quick_state(settings):
    with pytest.raises(AuthError, match="not a Google sign-in"):
        auth.sign_in("claude", settings)
