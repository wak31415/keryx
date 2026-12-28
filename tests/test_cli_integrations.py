"""`keryx integrations` and `keryx auth logout`: the Mac app's Integrations section.

The first only reads; the second removes the files the Google sign-in left, and is the
owner's alone. Nothing here reaches the network: `gh` and Google's revoke are faked.
"""

import json

import pytest
from cli_patch import patch_cli
from google_token import signed_in as google_token
from typer.testing import CliRunner

from keryx.cli import app
from keryx.config import Settings
from keryx.issues import GhStatus
from keryx.setup import google

runner = CliRunner()


@pytest.fixture
def settings_stub(monkeypatch, tmp_path, every_agent_installed):
    settings = Settings(_env_file=None, openai_api_key="test", data_dir=tmp_path / "keryx",
                        google_client_secrets_file=tmp_path / "no-client.json")
    patch_cli(monkeypatch, "load_settings", lambda **overrides: settings)
    monkeypatch.setattr(google, "revoke", lambda token, post=None: True)
    monkeypatch.setattr("keryx.issues.gh_status",
                        lambda: GhStatus(installed=True, signed_in=True, account="ada"))
    return settings


def signed_in(settings):
    """The Google token, the old Gmail one, and the client file beside them."""
    client = settings.config_dir / google.GOOGLE_CLIENT_FILE
    legacy = settings.data_dir / "gmail_token.json"
    for path in (client, legacy):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    return client, legacy, google_token(settings, "ada@example.com")


def test_integrations_json_lists_every_account(settings_stub):
    result = runner.invoke(app, ["integrations", "--json"])

    assert result.exit_code == 0, result.output
    found = json.loads(result.stdout)["integrations"]
    assert [row["id"] for row in found] == [
        "google", "slack", "github", "openai-admin", "anthropic-admin",
    ]
    assert all(row["connected"] is False for row in found)


def test_integrations_text_says_each_and_why(settings_stub):
    signed_in(settings_stub)

    result = runner.invoke(app, ["integrations"])

    assert result.exit_code == 0, result.output
    lines = {line.split()[0]: line for line in result.output.splitlines() if line[:1] != " "}
    assert "  connected" in lines["google"] and "not connected" in lines["slack"]
    assert "Issue reports are off." in result.output


def test_logout_json_says_signed_out_of_google(settings_stub):
    signed_in(settings_stub)

    result = runner.invoke(app, ["auth", "logout", "google", "--json"])

    assert result.exit_code == 0, result.output
    document = json.loads(result.stdout)
    assert document["name"] == "google" and document["signed_in"] is False
    assert document["message"] == "Signed out of Google." and document["url"] is None


def test_a_sign_out_google_did_not_confirm_says_where_to_end_it(settings_stub, monkeypatch):
    monkeypatch.setattr(google, "revoke", lambda token, post=None: False)
    signed_in(settings_stub)

    document = json.loads(runner.invoke(app, ["auth", "logout", "google", "--json"]).stdout)

    assert "did not confirm" in document["message"]
    assert document["url"] == google.PERMISSIONS_URL


def test_logout_removes_the_token_and_the_old_one_and_keeps_the_client(settings_stub):
    client, legacy, token = signed_in(settings_stub)

    result = runner.invoke(app, ["auth", "logout", "google"])

    assert result.exit_code == 0, result.output
    assert "Google" in result.output
    assert not token.exists() and not legacy.exists()
    assert client.exists()


def test_logout_when_nothing_was_signed_in_says_so(settings_stub):
    result = runner.invoke(app, ["auth", "logout", "google", "--json"])

    assert result.exit_code == 0, result.output
    assert "not signed in" in json.loads(result.stdout)["message"]


def test_the_service_may_not_sign_out(settings_stub, monkeypatch):
    _, _, token = signed_in(settings_stub)
    monkeypatch.setenv("KERYX_ACTOR", "service")

    result = runner.invoke(app, ["auth", "logout", "google", "--json"])

    assert result.exit_code == 1
    assert "only the owner" in result.stderr and result.stdout == ""
    assert token.exists()


def test_logout_of_anything_else_is_refused(settings_stub):
    result = runner.invoke(app, ["auth", "logout", "claude", "--json"])

    assert result.exit_code == 2
    assert "google" in result.stderr and result.stdout == ""
