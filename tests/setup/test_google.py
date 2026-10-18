"""The workspace-mcp server the one Google sign-in serves, and what the sign-in says when it
fails: nothing secret."""

import json
from urllib.parse import parse_qs, urlparse

from typer.testing import CliRunner

from keryx.agents.base import GOOGLE_MCP_ARGS, google_mcp_server_config
from keryx.cli import app
from keryx.config import Settings
from keryx.setup import google
from keryx.setup.google import SCOPES, SERVICE_SCOPES

FILE_SECRET = "cs-file-secret-0007"


def test_the_server_is_pinned_and_reads_the_sign_ins_directory(tmp_path):
    settings = Settings(_env_file=None, openai_api_key="test", data_dir=tmp_path / "keryx",
                        google_oauth_client_id="client-id",
                        google_oauth_client_secret="client-secret",
                        user_google_email="me@example.com")

    config = google_mcp_server_config(settings)

    assert config["command"] == "uvx"
    assert config["args"] == ["workspace-mcp==1.25.0", "--tools", "gmail", "calendar",
                              "--transport", "stdio", "--single-user"]
    assert GOOGLE_MCP_ARGS[0].count("==") == 1  # an exact version, never a range
    env = config["env"]
    assert env["GOOGLE_MCP_CREDENTIALS_DIR"] == str(settings.data_dir / "google")
    assert env["USER_GOOGLE_EMAIL"] == "me@example.com"
    assert (env["GOOGLE_OAUTH_CLIENT_ID"], env["GOOGLE_OAUTH_CLIENT_SECRET"]) == (
        "client-id", "client-secret")


def test_the_scopes_are_workspace_mcps_for_gmail_and_calendar():
    """workspace-mcp 1.25.0's `BASE_SCOPES`, `GMAIL_SCOPES` and `CALENDAR_SCOPES`."""
    assert len(set(SCOPES)) == len(SCOPES) == 12
    assert "openid" in SCOPES
    assert {scope.rsplit("/", 1)[1] for scope in SERVICE_SCOPES} == {
        "gmail.readonly", "gmail.send", "gmail.compose", "gmail.modify", "gmail.labels",
        "gmail.settings.basic", "calendar", "calendar.readonly", "calendar.events"}


def test_a_failed_terminal_sign_in_never_prints_the_client_secret(tmp_path):
    """`keryx auth login google --callback-url` on the owner's own screen: Google's words in
    the error are redacted, the client's secret from the file Keryx saved included."""
    client = tmp_path / "client.json"
    client.write_text(json.dumps({"installed": {"client_id": "cid",
                                                "client_secret": FILE_SECRET}}))
    runner = CliRunner()
    started = runner.invoke(app, ["auth", "login", "google", "--client-file", str(client)])
    [link] = [line for line in started.stdout.splitlines() if line.startswith("https://")]
    state = parse_qs(urlparse(link).query)["state"][0]

    result = runner.invoke(app, ["auth", "login", "google", "--callback-url",
                                 f"http://localhost:1/?state={state}&error={FILE_SECRET}"])

    assert result.exit_code == 1
    said = result.stdout + result.stderr
    assert FILE_SECRET not in said
    assert "google sign-in failed: Google said: [redacted]" in result.stderr


def test_the_guide_asks_for_the_calendar_api_too():
    assert "Calendar API" in google.guide()
