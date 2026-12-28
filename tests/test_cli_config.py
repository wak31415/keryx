"""`keryx config`, `keryx auth`, `keryx setup` and `keryx doctor --json`: the command line
a coding agent sets Keryx up with. The store is the test's own `KERYX_HOME`."""

import json
import os
import shlex
import stat
import sys
from pathlib import Path

import pytest
import typer
from cli_patch import patch_cli
from typer.testing import CliRunner

from keryx.cli import app, common
from keryx.cli import config as cli_config
from keryx.config.files import read_toml
from keryx.config.store import ConfigStore
from keryx.integrations.slack import Connection, SlackResult, Workspace
from keryx.setup.slack import SlackApi

runner = CliRunner()


@pytest.fixture
def home(tmp_path, monkeypatch, every_agent_installed):
    """Settings from the store alone, with the data directory kept in the scratch space."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "keryx"))
    monkeypatch.setenv("PROJECTS_ROOT", str(tmp_path / "projects"))
    return ConfigStore()


def run(*args, input=None, env=None):
    return runner.invoke(app, list(args), input=input, env=env)


# --- config set / get / unset --------------------------------------------------------------


def test_set_takes_several_pairs_and_get_reads_them_back(home):
    result = run("config", "set", "OPENAI_VOICE", "marin", "port", "9000")

    assert result.exit_code == 0, result.output
    assert "OPENAI_VOICE saved to config.toml" in result.output
    assert run("config", "get", "OPENAI_VOICE", "PORT").output == "marin\n9000\n"


def test_get_shell_prints_lines_a_shell_can_eval(home):
    run("config", "set", "PROJECTS", '{"a b": "/x y"}')

    output = run("config", "get", "--shell", "PROJECTS", "PUBLIC_HOST").output

    assert output == "PROJECTS='{\"a b\": \"/x y\"}'\nPUBLIC_HOST=''\n"


def test_a_renamed_setting_answers_to_its_old_name_and_is_saved_under_the_new(home):
    result = run("config", "set", "SUBAGENT_MODEL", "claude-sonnet-5")

    assert result.exit_code == 0, result.output
    assert "CLAUDE_MODEL saved to config.toml" in result.output
    assert read_toml(home.config_path) == {"CLAUDE_MODEL": "claude-sonnet-5"}
    assert run("config", "get", "SUBAGENT_MODEL").output == "claude-sonnet-5\n"
    assert run("config", "get", "LLM_SERVER_PORT").output == "8090\n"
    assert run("config", "get", "--shell", "LLM_SERVER_PORT").output == "AGENT_SERVER_PORT=8090\n"


def test_options_answers_to_a_renamed_settings_old_name(home, option_sources):
    document = json.loads(run("config", "options", "SUBAGENT_MODEL", "--json").stdout)

    assert document["key"] == "CLAUDE_MODEL"


def test_a_secret_on_the_command_line_is_refused_and_not_written(home):
    result = run("config", "set", "OPENAI_API_KEY", "sk-leak")

    assert result.exit_code == 2
    assert "never on the command line" in result.output
    assert "sk-leak" not in result.output
    assert not home.secrets_path.exists()


def test_a_secret_goes_in_on_stdin(home):
    result = run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live\n")

    assert result.exit_code == 0, result.output
    assert read_toml(home.secrets_path) == {"OPENAI_API_KEY": "sk-live"}
    assert stat.S_IMODE(home.secrets_path.stat().st_mode) == 0o600
    assert "sk-live" not in result.output


def test_a_secret_goes_in_from_a_variable(home, monkeypatch):
    monkeypatch.setenv("MY_TWILIO_TOKEN", "tok-1")

    result = run("config", "set", "TWILIO_AUTH_TOKEN", "--from-env", "MY_TWILIO_TOKEN")

    assert result.exit_code == 0
    assert read_toml(home.secrets_path) == {"TWILIO_AUTH_TOKEN": "tok-1"}


def test_from_env_with_nothing_in_the_variable_is_a_wrong_command_line(home):
    assert run("config", "set", "OPENAI_API_KEY", "--from-env", "NOPE_NOT_SET").exit_code == 2


def test_stdin_takes_exactly_one_key(home):
    assert run("config", "set", "A", "B", "--stdin", input="x").exit_code == 2


def test_an_odd_number_of_words_is_a_wrong_command_line(home):
    assert run("config", "set", "OPENAI_VOICE").exit_code == 2


def test_an_invalid_value_is_refused_with_the_reason(home):
    result = run("config", "set", "PORT", "eighty")

    assert result.exit_code == 1
    assert "PORT" in result.output
    assert not home.config_path.exists()


def test_an_unknown_key_is_a_wrong_command_line(home):
    assert run("config", "set", "NOPE", "1").exit_code == 2
    assert run("config", "get", "NOPE").exit_code == 2


def test_get_refuses_a_secret(home):
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live")

    result = run("config", "get", "OPENAI_API_KEY")

    assert result.exit_code == 1
    assert "sk-live" not in result.output and "never printed" in result.output


def test_the_pin_is_never_a_config_setting(home):
    result = run("config", "set", "KERYX_PIN", "--stdin", input="482915")

    assert result.exit_code == 1
    assert "keryx setup" in result.output


def test_unset_returns_a_key_to_its_default(home):
    run("config", "set", "OPENAI_VOICE", "marin")

    result = run("config", "unset", "OPENAI_VOICE")

    assert result.exit_code == 0
    assert "OPENAI_VOICE unset" in result.output
    assert run("config", "get", "OPENAI_VOICE").output == "\n"


def test_the_environment_winning_is_said(home, monkeypatch):
    monkeypatch.setenv("OPENAI_VOICE", "ash")

    result = run("config", "set", "OPENAI_VOICE", "marin")

    assert "also set in the environment, which wins" in result.output


# --- config list -------------------------------------------------------------------------


def test_list_json_carries_everything_and_never_a_secret(home):
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live")
    run("config", "set", "OPENAI_VOICE", "marin")

    result = run("config", "list", "--json")

    assert result.exit_code == 0
    rows = {row["key"]: row for row in json.loads(result.output)}
    assert "sk-live" not in result.output
    key = rows["OPENAI_API_KEY"]
    assert (key["set"], key["secret"], key["value"], key["source"]) == (
        True, True, None, "secrets.toml"
    )
    assert key["required"] is False and key["protected"] is True
    voice = rows["OPENAI_VOICE"]
    assert (voice["value"], voice["source"], voice["service_writable"]) == (
        "marin", "config.toml", True
    )
    assert rows["PORT"]["set"] is False and rows["PORT"]["group"] == "phone"


def test_list_json_says_what_kind_of_value_each_setting_takes(home):
    """What the Mac app builds each row's control from."""
    rows = {row["key"]: row for row in json.loads(run("config", "list", "--json").output)}

    assert (rows["VAD_MODE"]["type"], rows["VAD_MODE"]["choices"]) == (
        "choice", ["server", "semantic"]
    )
    assert (rows["SMS_ENABLED"]["type"], rows["SMS_ENABLED"]["choices"]) == ("bool", None)
    assert rows["PORT"]["type"] == "int"
    assert rows["DATA_DIR"]["type"] == "path"
    # A `list` whose element type is a `Literal` carries those values as `choices` too
    # (the type itself stays `list`: it is still comma-separated at the command line).
    assert (rows["AGENTS_ENABLED"]["type"], rows["AGENTS_ENABLED"]["choices"]) == (
        "list", ["claude", "codex", "local"]
    )
    assert (rows["ALLOWED_CALLERS"]["type"], rows["ALLOWED_CALLERS"]["choices"]) == (
        "list", None
    )
    assert rows["OPENAI_API_KEY"]["type"] == "string"


def test_list_json_carries_a_title_for_each_setting_and_its_group(home):
    """What the owner reads in the Mac app, in place of the environment names."""
    rows = json.loads(run("config", "list", "--json").output)
    by_key = {row["key"]: row for row in rows}

    assert all(row["title"] and row["group_title"] for row in rows)
    assert (by_key["OPENAI_API_KEY"]["title"], by_key["OPENAI_API_KEY"]["group_title"]) == (
        "OpenAI API key", "Voice"
    )
    assert by_key["PORT"]["group_title"] == "Phone"


def test_list_json_carries_each_settings_tab_and_whether_it_is_advanced(home):
    """The Mac app's tabs: a tab per row, its title and place, and key or advanced."""
    rows = json.loads(run("config", "list", "--json").output)
    by_key = {row["key"]: row for row in rows}

    for row in rows:
        if row["screen"] is None:
            assert isinstance(row["tab"], str) and isinstance(row["tab_title"], str)
            assert isinstance(row["tab_order"], int)
        assert isinstance(row["advanced"], bool)
    owner = by_key["OWNER_NAME"]
    assert (owner["tab"], owner["tab_title"], owner["tab_order"]) == ("general", "General", 0)
    assert (by_key["DEMO_MODE"]["tab"], by_key["DEMO_MODE"]["tab_order"]) == ("advanced", 5)
    assert by_key["LOCAL_AGENT_MODEL"]["tab_title"] == "Agents"
    assert by_key["VAD_THRESHOLD"]["tab_title"] == "Voice"
    assert (by_key["OPENAI_API_KEY"]["advanced"], by_key["VAD_THRESHOLD"]["advanced"]) == (
        False, True
    )
    # The rows of one tab all agree on its title and its place.
    tabs = {(row["tab"], row["tab_title"], row["tab_order"]) for row in rows
            if row["screen"] is None}
    assert len(tabs) == 6 == len({tab for tab, _, _ in tabs})


def test_list_json_puts_a_screen_owned_setting_on_its_screen_and_no_tab(home):
    """The Tools screen and the Integrations screen are each the one editor of their
    settings, so Settings shows those rows nowhere but in a search's jump row."""
    rows = json.loads(run("config", "list", "--json").output)
    by_key = {row["key"]: row for row in rows}

    assert {row["screen"] for row in rows} == {None, "tools", "integrations"}
    for key, screen in (("OPENAI_WEB_SEARCH_MODEL", "tools"),
                        ("SLACK_BOT_TOKEN", "integrations"), ("ISSUE_REPORTING", "integrations"),
                        ("GOOGLE_OAUTH_CLIENT_ID", "integrations")):
        row = by_key[key]
        assert row["screen"] == screen, key
        assert (row["tab"], row["tab_title"], row["tab_order"]) == (None, None, None), key
    assert by_key["OPENAI_API_KEY"]["screen"] is None


def test_list_as_a_table_still_shows_the_keys(home):
    """The command line is where keys are typed, so it keeps them."""
    result = run("config", "list", "--group", "voice")

    assert "OPENAI_API_KEY" in result.output
    assert "OpenAI API key" not in result.output


def test_list_by_group_as_a_table(home):
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live")

    result = run("config", "list", "--group", "voice")

    assert result.exit_code == 0
    assert "(secret, set)" in result.output and "sk-live" not in result.output
    assert "TWILIO" not in result.output
    assert run("config", "list", "--group", "nope").exit_code == 2


# --- lock / unlock / path -------------------------------------------------------------------


def test_lock_and_unlock(home):
    assert run("config", "lock", "openai_voice").exit_code == 0
    assert run("config", "unlock", "PROJECTS_ROOT").exit_code == 0

    assert home.overrides() == {"OPENAI_VOICE": False, "PROJECTS_ROOT": True}


def test_unlock_is_refused_on_a_protected_key(home):
    result = run("config", "unlock", "ALLOWED_CALLERS")

    assert result.exit_code == 1 and "protected" in result.output
    assert home.overrides() == {}


def test_inside_a_task_set_is_the_service_and_lock_is_refused(home, monkeypatch):
    monkeypatch.setenv("KERYX_ACTOR", "service")

    allowed = run("config", "set", "OPENAI_VOICE", "marin")
    refused = run("config", "set", "PUBLIC_HOST", "evil.example.com")
    unlocking = run("config", "unlock", "PROJECTS_ROOT")

    assert allowed.exit_code == 0 and "takes effect after a restart" in allowed.output
    assert refused.exit_code == 1 and "protected" in refused.output
    assert unlocking.exit_code == 1 and "only the owner" in unlocking.output
    assert "PUBLIC_HOST" not in home.stored()


@pytest.mark.parametrize(("key", "value"), [("ISSUE_REPORTING", "true"),
                                            ("ISSUE_REPO", "someone/else")])
def test_keryx_cannot_turn_issue_reports_on_or_point_them_elsewhere(home, monkeypatch, key,
                                                                    value):
    """An issue is public: the owner turns it on by hand, and nothing unlocks it for Keryx."""
    unlocking = run("config", "unlock", key)
    monkeypatch.setenv("KERYX_ACTOR", "service")
    refused = run("config", "set", key, value)

    assert unlocking.exit_code == 1 and "protected" in unlocking.output
    assert refused.exit_code == 1 and "protected" in refused.output
    assert key not in home.stored()


def test_the_owner_turns_issue_reports_on_by_hand(home):
    assert run("config", "set", "ISSUE_REPORTING", "true").exit_code == 0
    assert home.stored()["ISSUE_REPORTING"] is True


def test_path_names_every_directory(home):
    output = run("config", "path").output

    assert str(home.home) in output and "config.toml" in output and "secrets.toml" in output
    rows = dict(line.split(None, 1) for line in output.splitlines())
    assert rows["data"] == os.environ["DATA_DIR"]  # the fixture's
    assert rows["state"] == str(Path.home() / ".local/state/keryx")
    assert rows["cache"] == str(Path.home() / ".cache/keryx")


def test_path_for_a_shell_is_every_directory_quoted_for_eval(home, monkeypatch):
    monkeypatch.setenv("STATE_DIR", "/srv/keryx state")

    lines = run("config", "path", "--shell").output.splitlines()

    assert dict(shlex.split(line)[0].split("=", 1) for line in lines) == {
        "KERYX_HOME": str(home.home),
        "DATA_DIR": os.environ["DATA_DIR"],
        "STATE_DIR": "/srv/keryx state",
        "CACHE_DIR": str(Path.home() / ".cache/keryx"),
        "XDG_CONFIG_HOME": str(Path.home() / ".config"),
        "XDG_DATA_HOME": str(Path.home() / ".local/share"),
        "XDG_STATE_HOME": str(Path.home() / ".local/state"),
        "XDG_CACHE_HOME": str(Path.home() / ".cache"),
    }


# --- doctor --json / --fix --------------------------------------------------------------------


def test_doctor_json_is_one_document_with_sections_and_states(home):
    result = run("doctor", "--json")

    document = json.loads(result.output)
    assert result.exit_code == (0 if document["ok"] else 1)
    voice = next(check for check in document["checks"] if check["name"] == "OPENAI_API_KEY")
    assert (voice["state"], voice["section"]) == ("missing", "voice")
    assert voice["title"] == "OpenAI API key"
    assert all(check["title"] for check in document["checks"])
    assert "OpenAI API key" not in run("doctor").output


def test_doctor_fix_tightens_a_loose_secrets_file(home):
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live")
    home.secrets_path.chmod(0o644)

    result = run("doctor", "--fix")

    assert f"fix: {home.secrets_path}: 0644 → 0600" in result.output
    assert stat.S_IMODE(home.secrets_path.stat().st_mode) == 0o600


# --- auth ---------------------------------------------------------------------------------------


def test_auth_status_json_lists_every_sign_in(home):
    result = run("auth", "status", "--json")

    report = json.loads(result.output)
    assert set(report) == {
        "openai", "claude", "codex", "local", "google", "gmail", "google-workspace", "twilio",
        "slack",
    }  # fmt: skip
    assert report["slack"]["state"] == "missing"
    assert report["openai"]["state"] == "missing"
    assert report["google"]["state"] == "missing"
    # The two older names are still there for a script that reads them, as the same sign-in.
    assert report["gmail"] == report["google-workspace"] == {
        **report["google"], "alias_of": "google"
    }  # fmt: skip
    assert report["codex"]["enabled"] is False


def test_auth_login_knows_only_what_it_can_sign_in_to(home):
    assert run("auth", "login", "twitter").exit_code == 2


def test_auth_status_lists_google_once(home):
    result = run("auth", "status")

    assert "google  " in result.output
    assert "gmail" not in result.output and "google-workspace" not in result.output


def google_answer(scope):
    import base64

    claims = base64.urlsafe_b64encode(b'{"email": "ada@example.com"}').decode().rstrip("=")
    body = {"refresh_token": "r", "access_token": "a", "scope": scope,
            "id_token": f"h.{claims}.s"}
    return type("R", (), {"status_code": 200, "json": lambda self: body})()


def test_auth_login_google_without_a_terminal_prints_a_link_then_finishes_with_the_callback(
    home, tmp_path, monkeypatch
):
    from urllib.parse import parse_qs, urlparse

    client = tmp_path / "client.json"
    client.write_text('{"installed": {"client_id": "cid", "client_secret": "cs"}}')

    first = run("auth", "login", "google", "--headless", "--services", "gmail,calendar",
                "--client-file", str(client))

    assert first.exit_code == 0, first.output
    assert "keryx auth login google --callback-url - < FILE" in first.output
    # Not on file yet: staged, for the second command to sign in with and adopt.
    assert "GOOGLE_CLIENT_SECRETS_FILE" not in home.stored()
    assert (home.home / "google_client_secret.new.json").is_file()

    [link] = [line for line in first.output.splitlines() if line.startswith("https://accounts.")]
    query = parse_qs(urlparse(link).query)
    monkeypatch.setattr(
        "keryx.setup.google.httpx.post",
        lambda url, data, timeout: google_answer(query["scope"][0]),
    )
    # The address goes in on standard input: it holds the code, and a command line is
    # readable by every user of the machine.
    second = run("auth", "login", "google", "--callback-url", "-",
                 input=f"http://localhost:1/?state={query['state'][0]}&code=c\n")

    assert second.exit_code == 0, second.output
    assert second.output.endswith(
        "\u2713 Google connected as ada@example.com\n  Connected: Gmail and Calendar.\n")
    assert "\x1b[" not in second.output  # not a terminal: the words and the mark, no colour
    assert (tmp_path / "keryx" / "google_token.json").is_file()
    assert (tmp_path / "keryx" / "google" / "ada@example.com.json").is_file()
    stored = home.stored()
    assert stored["USER_GOOGLE_EMAIL"] == "ada@example.com"
    assert stored["GOOGLE_WORKSPACE_MCP"] is True
    assert "Google client saved to" in second.output
    assert stored["GOOGLE_CLIENT_SECRETS_FILE"].endswith("google_client_secret.json")
    assert not (home.home / "google_client_secret.new.json").exists()


def test_auth_login_google_refuses_an_account_nobody_expected_until_it_is_named(
    home, tmp_path, monkeypatch
):
    from urllib.parse import parse_qs, urlparse

    home.set({"GOOGLE_OAUTH_CLIENT_ID": "cid", "GOOGLE_OAUTH_CLIENT_SECRET": "cs",
              "USER_GOOGLE_EMAIL": "owner@example.com"})
    posted = []

    def start():
        first = run("auth", "login", "google", "--headless")
        [link] = [line for line in first.output.splitlines() if line.startswith("https://")]
        query = parse_qs(urlparse(link).query)

        def post(url, data, timeout):
            posted.append(url)
            return google_answer(query["scope"][0])

        monkeypatch.setattr("keryx.setup.google.httpx.post", post)
        return f"http://localhost:1/?state={query['state'][0]}&code=c"

    refused = run("auth", "login", "google", "--callback-url", start())

    assert refused.exit_code == 1
    assert "signed in as ada@example.com" in refused.output
    assert "saved as owner@example.com" in refused.output
    assert "--account ada@example.com" in refused.output
    assert not (tmp_path / "keryx" / "google_token.json").exists()
    assert posted[-1] == "https://oauth2.googleapis.com/revoke"
    assert home.stored()["USER_GOOGLE_EMAIL"] == "owner@example.com"

    named = run("auth", "login", "google", "--account", "ada@example.com",
                "--callback-url", start())

    assert named.exit_code == 0, named.output
    assert "USER_GOOGLE_EMAIL is now ada@example.com (it was owner@example.com)." in named.output
    assert (tmp_path / "keryx" / "google_token.json").is_file()


def test_auth_login_google_with_a_browser_here_is_one_command(home, monkeypatch):
    from keryx.setup import google

    home.set({"GOOGLE_OAUTH_CLIENT_ID": "cid", "GOOGLE_OAUTH_CLIENT_SECRET": "cs"})
    asked = []

    def signin(settings, chosen, *, announce, account=None, post=None):
        asked.append(chosen.services)
        announce("https://accounts.google.com/x", True)
        return google.SignInResult(
            "ada@example.com", chosen.services, (), None
        )

    monkeypatch.setattr(google, "browser_signin", signin)

    result = run("auth", "login", "google", "--browser")

    assert result.exit_code == 0, result.output
    assert asked == [("gmail", "calendar", "drive", "docs", "sheets", "slides")]
    assert "https://accounts.google.com/x" in result.output
    assert "\u2713 Google connected as ada@example.com" in result.output


def test_auth_login_google_at_a_terminal_asks_which_account_and_ctrl_c_there_saves_nothing(
    home, monkeypatch, capsys
):
    from keryx.cli import auth as cli
    from keryx.setup import google

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(google, "open_browser", lambda url: pytest.fail("nothing opened"))
    asked = []

    def leave(question, choices, default):
        asked.append((question, [choice.value for choice in choices], default))
        raise EOFError

    monkeypatch.setattr(cli, "_ask_select", leave)

    with pytest.raises(typer.Exit) as raised:
        cli.auth_login("google", headless=False, client_file=None, callback_url=None)

    assert asked == [("Which Google account will you sign in to Keryx with?",
                      ["personal", "published"], "personal")]
    said = capsys.readouterr()
    assert raised.value.exit_code == 1
    assert said.err.startswith(
        "\u2717 Google not connected: no Google client was saved: run `keryx auth login google` "
        "again")
    assert "failed" not in said.err
    assert home.stored() == {}


def test_a_google_sign_in_that_fails_ends_on_one_line_that_says_so(home, monkeypatch):
    from keryx.setup import google

    home.set({"GOOGLE_OAUTH_CLIENT_ID": "cid", "GOOGLE_OAUTH_CLIENT_SECRET": "cs"})

    def refuse(settings, chosen, *, announce, account=None, post=None):
        raise google.GoogleSetupError("the browser did not come back within 5 minutes")

    monkeypatch.setattr(google, "browser_signin", refuse)

    result = run("auth", "login", "google", "--browser")

    assert result.exit_code == 1
    assert result.output.splitlines()[-1] == (
        "\u2717 Google not connected: the browser did not come back within 5 minutes.")
    assert "sign-in failed" not in result.output


@pytest.mark.parametrize(
    "kind, err, look",
    [("ok", False, "\x1b[32m\x1b[1m"), ("warn", False, "\x1b[33m"), ("fail", True, "\x1b[31m")],
)
def test_a_status_line_is_coloured_on_a_terminal(monkeypatch, capsys, kind, err, look):
    from keryx.cli import auth as cli

    stream = cli.sys.stderr if err else cli.sys.stdout
    monkeypatch.setattr(stream, "isatty", lambda: True, raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)

    cli._status(kind, "\u2713 Google connected as ada@example.com")

    said = capsys.readouterr()
    shown = said.err if err else said.out
    assert shown.startswith(look) and "Google connected as ada@example.com" in shown


@pytest.mark.parametrize("terminal, no_color", [(True, "1"), (False, None)])
def test_a_status_line_has_no_colour_with_no_color_or_off_a_terminal(
    monkeypatch, capsys, terminal, no_color
):
    from keryx.cli import auth as cli

    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: terminal, raising=False)
    if no_color is None:
        monkeypatch.delenv("NO_COLOR", raising=False)
    else:
        monkeypatch.setenv("NO_COLOR", no_color)

    cli._status("ok", "\u2713 Google connected as ada@example.com")

    assert capsys.readouterr().out == "\u2713 Google connected as ada@example.com\n"


def test_auth_login_google_with_nothing_on_standard_input_says_so(home):
    result = run("auth", "login", "google", "--callback-url", "-", input="")

    assert result.exit_code == 2 and "standard input" in result.output


def test_auth_logout_google_revokes_and_removes(home, tmp_path, monkeypatch):
    token = tmp_path / "keryx" / "google_token.json"
    token.parent.mkdir(parents=True)
    token.write_text('{"refresh_token": "1//rt", "client_id": "cid", "email": "a@b.c"}')
    posted = []

    def post(url, data, timeout):
        posted.append((url, data))
        return type("R", (), {"status_code": 200, "json": lambda self: {}})()

    monkeypatch.setattr("keryx.setup.google.httpx.post", post)

    result = run("auth", "logout", "google")

    assert result.exit_code == 0, result.output
    assert posted == [("https://oauth2.googleapis.com/revoke", {"token": "1//rt"})]
    assert not token.exists()
    assert "Signed out of Google" in result.output and "1//rt" not in result.output


def test_auth_logout_knows_only_google(home):
    assert run("auth", "logout", "claude").exit_code == 2


def test_auth_logout_slack_forgets_the_workspace_and_turns_the_plugin_off(home, monkeypatch):
    """Nothing is revoked at Slack: the app is the owner's own, and the command says so."""
    fake_slack(monkeypatch)
    run("auth", "login", "slack", "--stdin", "--allow", "none",
                 input="xoxb-very-secret\nxoxp-user-secret\n")

    result = run("auth", "logout", "slack")

    assert result.exit_code == 0, result.output
    assert "Acme is disconnected" in result.output and "slack_report is off." in result.output
    assert "api.slack.com/apps" in result.output
    assert home._secrets() == {}
    assert json.loads(run("auth", "status", "--json").output)["slack"]["state"] == "missing"


def test_auth_logout_slack_takes_a_further_workspace_by_name(home, monkeypatch):
    fake_slack(monkeypatch)
    run("auth", "login", "slack", "--stdin", "--allow", "none", "--no-test",
        input="xoxb-first-secret\nxoxp-user-secret\n")
    run("auth", "login", "slack", "--stdin", "--workspace", "work", "--allow", "none",
        "--no-test", input="xoxb-work-secret\nxoxp-user-secret\n")

    refused = run("auth", "logout", "slack")
    result = run("auth", "logout", "slack", "--workspace", "Work")

    assert refused.exit_code == 1 and "work would be left with none" in refused.output
    assert result.exit_code == 0, result.output
    assert "work (Acme) is disconnected" in result.output
    assert home._secrets() == {"SLACK_BOT_TOKEN": "xoxb-first-secret"}
    assert run("auth", "logout", "slack", "--workspace", "work").exit_code == 1


def test_auth_logout_workspace_is_slacks_alone_and_the_service_may_not(home, monkeypatch):
    assert run("auth", "logout", "google", "--workspace", "work").exit_code == 2
    monkeypatch.setenv("KERYX_ACTOR", "service")
    assert run("auth", "logout", "slack").exit_code == 1


def test_auth_login_slack_has_no_option_that_changes_the_owner(home, monkeypatch):
    """One owner, fixed at connect: `--owner` is not an option of the command."""
    fake_slack(monkeypatch)

    result = run("auth", "login", "slack", "--owner", "U0NEWME")

    assert result.exit_code == 2 and "No such option" in result.output


def test_auth_login_google_refuses_a_service_it_does_not_know(home):
    result = run("auth", "login", "google", "--services", "gmail,chat")

    assert result.exit_code == 2
    assert "chat is not a Google service" in result.output


@pytest.mark.parametrize("name", ["google", "gmail", "google-workspace"])
def test_auth_login_google_without_a_client_says_how_to_get_one(home, name):
    result = run("auth", "login", name, "--headless")

    assert result.exit_code == 1
    assert "--client-file" in result.output and "google.md" in result.output


def test_auth_login_of_an_agent_that_is_not_installed_says_how(home, monkeypatch):
    monkeypatch.setattr("keryx.agents.registry.installed", lambda agent, settings=None: False)

    result = run("auth", "login", "codex")

    assert result.exit_code == 1 and "uv sync --extra codex" in result.output


def test_auth_login_runs_the_agents_own_login(home, monkeypatch):
    ran = []
    patch_cli(monkeypatch, "run_command", lambda argv: ran.append(argv) or 0)

    result = run("auth", "login", "codex", "--browser")

    assert result.exit_code == 0, result.output
    assert ran == [["/venv/bin/codex", "login"]]


def fake_slack(monkeypatch, *, workspace=None):
    """Slack as `keryx auth login slack` reaches it, answering without a network."""
    asked = []
    def auth_test(token):
        if token.startswith("xoxp-"):
            asked.append("user")
            return Workspace(team="Acme", team_id="T0ACME", user_id="U0OWNER")
        asked.append("auth")
        return workspace or Workspace(team="Acme", team_id="T0ACME", user_id="U0KERYX")

    api = SlackApi(
        auth_test=auth_test,
        post_text=lambda token, channel, text: asked.append(channel) or SlackResult(),
        open_connection=lambda token: asked.append("open") or Connection(url="wss://x/?t=1"),
    )
    monkeypatch.setattr("keryx.setup.slack.SlackApi", lambda: api)
    return asked


def test_auth_login_slack_alone_with_no_terminal_prints_the_choices_and_guesses_none(home):
    """Nothing connected, nobody to tick a box and no `--allow`: what there is to choose,
    in full, and the command that says one. No link, and nothing saved."""
    result = run("auth", "login", "slack")

    assert result.exit_code == 0, result.output
    assert "api.slack.com/apps" not in result.output
    assert result.output.startswith("Always on: Keryx sends you reports and files on Slack")
    assert "  keryx auth login slack --allow none\n" in result.output
    assert "  keryx auth login slack --allow requests --allow read\n" in result.output
    assert "Nothing was chosen for you, and nothing was saved." in result.output
    assert home.stored() == {}


def test_auth_login_slack_saying_what_is_ticked_prints_the_link_and_the_next_command(home):
    result = run("auth", "login", "slack", "--allow", "none")

    assert result.exit_code == 0, result.output
    assert "https://api.slack.com/apps?new_app=1&manifest_json=" in result.output
    assert "keryx auth login slack --stdin --allow none\n" in result.output
    assert "User OAuth Token" in result.output and "--email" not in result.output
    assert home.stored() == {}


def test_allow_is_given_once_for_each_box_and_the_link_is_for_exactly_those(home):
    from keryx.integrations.slack import Permission, new_app_url

    result = run("auth", "login", "slack", "--allow", "read", "--allow", "requests")

    assert result.exit_code == 0, result.output
    both = frozenset({Permission.REQUESTS, Permission.READ})
    assert new_app_url(both, assistant="Lyra") in result.output
    assert "keryx auth login slack --stdin --allow requests --allow read\n" in result.output
    assert home.stored() == {}


def test_access_is_not_an_option_any_more(home):
    """It was never released: gone outright, with no alias."""
    result = run("auth", "login", "slack", "--access", "read")

    assert result.exit_code == 2 and "No such option" in result.output
    assert "--access" not in run("auth", "login", "--help").output
    assert "--allow" in run("auth", "login", "--help").output


def test_tokens_piped_to_a_new_login_that_does_not_say_what_is_ticked_are_refused(
    home, monkeypatch
):
    asked = fake_slack(monkeypatch)

    result = run("auth", "login", "slack", "--stdin", input="xoxb-very-secret\nxoxp-user-secret\n")

    assert result.exit_code == 1
    assert "nothing says what Keryx may do there, and it is not guessed" in result.output
    assert "--allow none" in result.output and "xoxb-very-secret" not in result.output
    assert asked == [] and home.stored() == {}


def test_logging_in_again_with_an_app_made_before_files_prints_the_manifest_that_adds_them(
    home, monkeypatch
):
    """Slack is asked what the bot token may do, and the answer decides what is printed:
    never the link that makes a second app, and nothing is saved by asking."""
    fake_slack(monkeypatch)
    run("auth", "login", "slack", "--stdin", "--allow", "none", "--no-test",
        input="xoxb-very-secret\nxoxp-user-secret\n")
    stored = home.stored()
    asked = fake_slack(monkeypatch, workspace=Workspace(
        team="Acme", team_id="T0ACME", user_id="U0KERYX", scopes=("chat:write",)))

    result = run("auth", "login", "slack")

    assert result.exit_code == 0, result.output
    assert asked == ["auth"] and home.stored() == stored
    assert "with an app made before Keryx asked for files:write" in result.output
    assert '"files:write"' in result.output and "new_app=1" not in result.output
    assert "keryx auth login slack --stdin < /dev/null" in result.output
    assert "xoxb-very-secret" not in result.output


def test_auth_login_slack_takes_the_token_on_stdin_and_turns_the_plugin_on(
    home, tmp_path, monkeypatch
):
    asked = fake_slack(monkeypatch)

    result = run("auth", "login", "slack", "--stdin", "--allow", "none",
                 input="xoxb-very-secret\nxoxp-user-secret\n")

    assert result.exit_code == 0, result.output
    assert "connected to the Acme workspace" in result.output
    assert "slack_report is on, from the next call" in result.output
    assert "xoxb-very-secret" not in result.output
    assert "you are U0OWNER there: reports go to you" in result.output
    assert "keryx plugins install slack_report --set channel_id=ID" in result.output
    assert "xoxp-user-secret" not in result.output
    assert asked == ["auth", "user", "U0OWNER"]
    # With neither reading nor sending ticked the user token says who they are, once.
    assert home._secrets() == {"SLACK_BOT_TOKEN": "xoxb-very-secret"}
    assert "The user token said which member you are, and is not saved" in result.output
    assert stat.S_IMODE(home.secrets_path.stat().st_mode) == 0o600
    assert 'channel_id = "U0OWNER"' in (
        tmp_path / "keryx" / "tools" / "slack_report.toml"
    ).read_text()
    assert json.loads(run("auth", "status", "--json").output)["slack"]["state"] == "ok"


def test_auth_login_slack_no_test_sends_nothing(home, monkeypatch):
    asked = fake_slack(monkeypatch)

    result = run("auth", "login", "slack", "--stdin", "--allow", "none", "--no-test",
                 input="xoxb-very-secret\nxoxp-user-secret\n")

    assert result.exit_code == 0, result.output
    assert asked == ["auth", "user"]


def test_auth_login_slack_with_a_refused_token_says_slacks_code_and_saves_nothing(
    home, monkeypatch
):
    fake_slack(monkeypatch, workspace=Workspace(error="invalid_auth"))

    result = run("auth", "login", "slack", "--stdin", "--allow", "none",
                 input="xoxb-very-secret\nxoxp-user-secret\n")

    assert result.exit_code == 1
    assert "Slack sign-in failed: Slack does not recognise that token (invalid_auth)" in (
        result.output
    )
    assert "xoxb-very-secret" not in result.output
    assert home.stored() == {}


@pytest.mark.parametrize(
    "flags",
    [("--stdin",), ("--no-test",), ("--allow", "requests"), ("--workspace", "work")],
)
def test_slacks_flags_are_refused_for_any_other_sign_in(home, monkeypatch, flags):
    """Not ignored: `gmail --stdin` silently doing nothing reads as having been taken."""
    ran = []
    monkeypatch.setattr("keryx.cli.auth.run_command", lambda argv: ran.append(argv) or 0)

    for name in ("google", "gmail", "codex"):
        result = run("auth", "login", name, *flags, input="xoxb-very-secret\nxoxp-user-secret\n")

        assert result.exit_code == 2
        assert "--stdin, --no-test, --allow and --workspace are for slack" in result.output
    assert ran == [] and home.stored() == {}


@pytest.mark.parametrize(
    "flags",
    [
        ("--services", "gmail"),
        ("--account", "sam@example.com"),
        ("--client-file", "client.json"),
        ("--client-id", "cid"),
        ("--callback-url", "http://localhost:1/?state=s&code=c"),
        ("--callback-url", "-"),
    ],
)
def test_googles_flags_are_refused_for_any_other_sign_in(home, monkeypatch, flags):
    """The same rule the other way round, said the same way."""
    ran = []
    monkeypatch.setattr("keryx.cli.auth.run_command", lambda argv: ran.append(argv) or 0)
    asked = fake_slack(monkeypatch)

    for name in ("slack", "codex"):
        result = run("auth", "login", name, *flags, input="http://localhost:1/?code=c\n")

        assert result.exit_code == 2
        assert ("--services, --account, --client-file, --client-id and --callback-url are for "
                "google") in result.output
    assert ran == [] and asked == [] and home.stored() == {}


@pytest.mark.parametrize("flag", ["--headless", "--browser"])
def test_slack_has_no_browser_step_to_choose(home, monkeypatch, flag):
    asked = fake_slack(monkeypatch)

    result = run("auth", "login", "slack", flag, "--stdin",
        input="xoxb-very-secret\nxoxp-user-secret\n")

    assert result.exit_code == 2
    assert "--headless and --browser are for claude, codex and google" in result.output
    assert asked == [] and home.stored() == {}


@pytest.mark.parametrize("name", ["slack", "google"])
def test_standard_input_is_never_claimed_twice(home, monkeypatch, name):
    """`--stdin` is Slack's token and `--callback-url -` is Google's address: one command
    cannot ask for both, so neither can read what was meant for the other."""
    asked = fake_slack(monkeypatch)

    result = run("auth", "login", name, "--stdin", "--callback-url", "-",
                 input="xoxb-very-secret\nxoxp-user-secret\n")

    assert result.exit_code == 2
    assert " are for " in result.output and "xoxb-very-secret" not in result.output
    assert asked == [] and home.stored() == {}


def test_auth_login_slack_at_a_terminal_asks_for_the_token_hidden(home, monkeypatch, capsys):
    """`--stdin` with nothing piped: the prompt hides what is typed, and nothing echoes it."""
    from keryx.cli import auth as cli

    fake_slack(monkeypatch)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    prompts = []
    monkeypatch.setattr(
        cli.typer, "prompt",
        lambda key, hide_input, **more: prompts.append((key, hide_input)) or (
            " xoxb-typed-secret " if key.startswith("Bot") else " xoxp-typed-secret "),
    )

    cli.auth_login("slack", headless=None, client_file=None, callback_url=None, stdin=True,
                   test=True, allow=["none"])

    assert prompts == [
        ("User token (xoxp-…, OAuth & Permissions > OAuth Tokens > User OAuth Token)", True),
        ("Bot token (xoxb-…, OAuth & Permissions > OAuth Tokens > Bot User OAuth Token)", True),
    ]
    assert home._secrets() == {"SLACK_BOT_TOKEN": "xoxb-typed-secret"}
    said = capsys.readouterr()
    # `--stdin` at a terminal is the asking alone: the steps are not printed again.
    assert said.out.startswith("connected to the Acme workspace")
    assert "xoxb-typed-secret" not in said.out + said.err


def at_a_terminal(monkeypatch, answers, *, ticked=None):
    """Standard input as a terminal, and the hidden prompt answering from `answers` in
    turn (an exception class is raised, as the prompt does when it is left). `ticked` is
    what is ticked when the boxes are shown; with none given, showing them fails."""
    from keryx.cli import auth as cli

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    prompts = []

    def boxes(question, choices):
        assert ticked is not None, "the boxes were shown, and the test did not expect them"
        prompts.append((question, [(box.value, box.checked) for box in choices]))
        return list(ticked)

    monkeypatch.setattr(cli, "_ask_boxes", boxes)

    def prompt(key, **more):
        prompts.append((key, more))
        answer = answers.pop(0)
        if isinstance(answer, type):
            raise answer
        return answer

    monkeypatch.setattr(cli.typer, "prompt", prompt)
    return prompts


def test_at_a_terminal_auth_login_slack_is_one_command_that_waits_for_the_tokens(
    home, monkeypatch, capsys
):
    """The owner's rulings: no second command, and no option. The boxes, the link for
    what was ticked and the steps, then each token that needs asked for there, hidden;
    then what a login always said."""
    from keryx.cli import auth as cli

    asked = fake_slack(monkeypatch)
    prompts = at_a_terminal(
        monkeypatch, ["xapp-typed-secret", "xoxp-typed-secret", "xoxb-typed-secret"],
        ticked=["requests"])

    cli.auth_login("slack", headless=None, client_file=None, callback_url=None, stdin=False,
                   test=True)

    hidden = {"hide_input": True, "default": "", "show_default": False}
    assert prompts == [
        ("What else may Keryx do in your Slack?",
         [("requests", False), ("read", False), ("send", False)]),
        ("App-level token (xapp-…, Basic Information > App-Level Tokens)", hidden),
        ("User token (xoxp-…, OAuth & Permissions > OAuth Tokens > User OAuth Token)", hidden),
        ("Bot token (xoxb-…, OAuth & Permissions > OAuth Tokens > Bot User OAuth Token)", hidden),
    ]
    said = capsys.readouterr()
    assert "https://api.slack.com/apps?new_app=1&manifest_json=" in said.out
    assert said.out.startswith("Always on: Keryx sends you reports and files on Slack")
    assert said.out.index("Then come back to this terminal, which is waiting") < said.out.index(
        "connected to the Acme workspace; SLACK_BOT_TOKEN")
    assert "--stdin" not in said.out and "standard input" not in said.out
    assert "--allow" not in said.out and "level" not in said.out
    assert "sent a test message: it is in Slack, under Apps" in said.out
    assert "typed-secret" not in said.out + said.err
    assert asked == ["auth", "user", "open", "U0OWNER"]
    assert home._secrets() == {"SLACK_BOT_TOKEN": "xoxb-typed-secret",
                               "SLACK_APP_TOKEN": "xapp-typed-secret"}


def test_leaving_the_terminals_questions_saves_nothing_and_says_how_to_pick_it_up(
    home, monkeypatch, capsys
):
    """Ctrl-C or Ctrl-D at a prompt: one sentence, which is not called a failure."""
    from keryx.cli import auth as cli

    asked = fake_slack(monkeypatch)
    at_a_terminal(monkeypatch, ["xapp-typed-secret", cli.typer.Abort])

    with pytest.raises(cli.typer.Exit) as stopped:
        cli.auth_login("slack", headless=None, client_file=None, callback_url=None,
                       stdin=False, test=True, allow=["requests"])

    said = capsys.readouterr()
    assert stopped.value.exit_code == 1
    assert said.err.strip() == ("Nothing was saved: run `keryx auth login slack --allow "
                                "requests` again to pick this up.")
    assert "failed" not in said.err and "typed-secret" not in said.out + said.err
    assert asked == [] and home.stored() == {}


def test_leaving_the_boxes_changes_nothing_and_is_not_called_a_failure(
    home, monkeypatch, capsys
):
    from keryx.cli import auth as cli
    from keryx.setup import ui

    fake_slack(monkeypatch)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)

    def left(question, choices):
        raise ui.Aborted

    monkeypatch.setattr(ui, "ask_checkbox", left)

    with pytest.raises(cli.typer.Exit) as stopped:
        cli.auth_login("slack", headless=None, client_file=None, callback_url=None,
                       stdin=False, test=True)

    assert stopped.value.exit_code == 1
    assert capsys.readouterr().err.strip() == (
        "Nothing was saved: run `keryx auth login slack` again to pick this up.")
    assert home.stored() == {}


def test_unticking_a_box_at_a_terminal_is_applied_at_once_with_no_token_asked_for(
    home, monkeypatch, capsys
):
    from keryx.cli import auth as cli

    fake_slack(monkeypatch)
    run("auth", "login", "slack", "--stdin", "--allow", "requests", "--no-test",
        input="xoxb-bot-secret\nxapp-app-secret\nxoxp-user-secret\n")
    prompts = at_a_terminal(monkeypatch, [], ticked=[])

    cli.auth_login("slack", headless=None, client_file=None, callback_url=None, stdin=False,
                   test=True)

    # The boxes, with what the workspace has ticked, and nothing after them.
    assert prompts == [("What else may Keryx do in your Slack?",
                        [("requests", True), ("read", False), ("send", False)])]
    said = capsys.readouterr().out
    assert "Acme: acting on what you type to the app is off, from this moment." in said
    assert "The app in Slack still holds the permissions it was made with" in said
    assert "SLACK_APP_TOKEN" not in home._secrets()


def test_without_a_terminal_the_login_prints_the_steps_names_stdin_and_ends(home, monkeypatch):
    """A coding agent or a pipe: nothing is asked, and `--stdin` is named as the way to
    hand the tokens over. The one place that sentence is printed."""
    asked = fake_slack(monkeypatch)

    result = run("auth", "login", "slack", "--allow", "requests")

    assert result.exit_code == 0, result.output
    assert ("Then hand the tokens over on standard input, never on the command line, one "
            "to a line in any order:\n  keryx auth login slack --stdin --allow requests"
            ) in result.output
    assert "come back to this terminal" not in result.output
    assert asked == [] and home.stored() == {}


def test_at_a_terminal_each_token_still_needed_is_asked_for_and_a_saved_one_may_be_kept(
    home, monkeypatch, capsys
):
    from keryx.cli import auth as cli

    fake_slack(monkeypatch)
    home.set({"SLACK_BOT_TOKEN": "xoxb-saved"})
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    prompts = []

    def prompt(key, hide_input, **more):
        prompts.append((key, hide_input))
        if key.startswith("Bot"):
            return ""
        return "xapp-typed-secret" if key.startswith("App") else "xoxp-typed-secret"

    monkeypatch.setattr(cli.typer, "prompt", prompt)

    cli.auth_login("slack", headless=None, client_file=None, callback_url=None, stdin=True,
                   test=False, allow=["requests"])

    assert prompts == [
        ("App-level token (xapp-…, Basic Information > App-Level Tokens)", True),
        ("User token (xoxp-…, OAuth & Permissions > OAuth Tokens > User OAuth Token)", True),
        ("Bot token (xoxb-…, OAuth & Permissions > OAuth Tokens > Bot User OAuth Token), or "
         "Enter to keep the one saved", True),
    ]
    assert home._secrets() == {"SLACK_BOT_TOKEN": "xoxb-saved",
                               "SLACK_APP_TOKEN": "xapp-typed-secret"}
    assert "xapp-typed-secret" not in "".join(capsys.readouterr())


def test_an_allow_or_a_workspace_name_that_is_not_one_stops_before_a_token_is_asked_for(
    home, monkeypatch
):
    from keryx.cli import auth as cli

    asked = fake_slack(monkeypatch)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.typer, "prompt", lambda *a, **k: pytest.fail("asked for a token"))

    for flags in ({"allow": ["everything"]}, {"allow": ["none", "read"]},
                  {"workspace": "My Work", "allow": ["none"]}):
        with pytest.raises(cli.typer.Exit) as stopped:
            cli.auth_login("slack", headless=None, client_file=None, callback_url=None,
                           stdin=True, test=True, **flags)
        assert stopped.value.exit_code == 1
    assert asked == [] and home.stored() == {}


def test_auth_login_slack_takes_what_is_ticked_and_its_tokens_one_to_a_line(
    home, tmp_path, monkeypatch
):
    asked = fake_slack(monkeypatch)

    result = run("auth", "login", "slack", "--stdin", "--allow", "requests", "--no-test",
        input="xapp-app-secret\nxoxb-bot-secret\nxoxp-user-secret\n")

    assert result.exit_code == 0, result.output
    assert "On: sending you reports and files, acting on what you type to the app" in (
        result.output)
    assert "level" not in result.output and "secret" not in result.output
    assert asked == ["auth", "user", "open"]
    assert home._secrets() == {"SLACK_BOT_TOKEN": "xoxb-bot-secret",
                               "SLACK_APP_TOKEN": "xapp-app-secret"}
    text = (tmp_path / "keryx" / "tools" / "slack_report.toml").read_text()
    assert 'allow = ["requests"]' in text and 'owner_id = "U0OWNER"' in text
    assert "access =" not in text
    status = run("auth", "status").output
    assert ("Acme: on: sending you reports and files, acting on what you type to the app; "
            "off: reading Slack as you, sending messages as you, you are U0OWNER") in status
    assert "secret" not in status


def test_auth_login_slack_that_unticks_is_done_at_once_and_asks_slack_nothing(
    home, monkeypatch
):
    asked = fake_slack(monkeypatch)
    run("auth", "login", "slack", "--stdin", "--allow", "requests", "--no-test",
        input="xapp-app-secret\nxoxb-bot-secret\nxoxp-user-secret\n")
    asked.clear()

    result = run("auth", "login", "slack", "--allow", "none")

    assert result.exit_code == 0, result.output
    assert "Acme: acting on what you type to the app is off, from this moment." in result.output
    assert "SLACK_APP_TOKEN is forgotten" in result.output
    assert asked == [] and home._secrets() == {"SLACK_BOT_TOKEN": "xoxb-bot-secret"}


def test_auth_login_slack_for_a_further_workspace_stores_it_under_its_name(
    home, tmp_path, monkeypatch
):
    fake_slack(monkeypatch)
    run("auth", "login", "slack", "--stdin", "--allow", "none", "--no-test",
        input="xoxb-first-secret\nxoxp-user-secret\n")

    result = run("auth", "login", "slack", "--stdin", "--workspace", "Work", "--allow", "none",
                 "--no-test", input="xoxb-work-secret\nxoxp-user-secret\n")

    assert result.exit_code == 0, result.output
    assert "connected to the Acme workspace as work" in result.output
    assert home._secrets() == {
        "SLACK_BOT_TOKEN": "xoxb-first-secret",
        "SLACK_WORKSPACE_TOKENS": '{"work": {"bot": "xoxb-work-secret"}}',
    }
    assert "[workspace-work]" in (tmp_path / "keryx" / "tools" / "slack_report.toml").read_text()


def test_slack_turned_off_with_its_token_kept_is_said_and_does_not_fail_auth_status(
    home, monkeypatch
):
    """Soft, as in `doctor`: `auth status` exited 0 here before it listed Slack at all."""
    fake_slack(monkeypatch)
    run("auth", "login", "slack", "--stdin", "--allow", "none",
                 input="xoxb-very-secret\nxoxp-user-secret\n")
    assert run("plugins", "remove", "slack_report", "--yes").exit_code == 0

    result = run("auth", "status")
    report = json.loads(run("auth", "status", "--json").output)

    assert result.exit_code == 0, result.output
    line = next(line for line in result.output.splitlines() if line.startswith("slack"))
    assert "failed" in line and "slack_report is off" in line
    assert report["slack"]["state"] == "failed" and report["slack"]["optional"] is True
    assert "optional" not in report["openai"]


def test_a_google_sign_in_that_connected_nothing_is_said_and_does_not_fail_auth_status(
    home, tmp_path
):
    """Google is optional in `doctor` (soft, and `missing` when nobody signed in), so it is
    here: the one state of it that is `failed` is reported, under all three names."""
    from keryx.integrations import google as account
    from keryx.plugins import current_settings

    account.write_token(current_settings(), account.GoogleToken("rt", "cid", "cs", (), "a@b.c"))

    result = run("auth", "status")
    report = json.loads(run("auth", "status", "--json").output)

    assert result.exit_code == 0, result.output
    assert report["google"]["state"] == "failed" and report["google"]["services"] == []
    for name in ("google", "gmail", "google-workspace", "slack"):
        assert report[name]["optional"] is True
    for name in ("openai", "claude", "codex", "twilio"):
        assert "optional" not in report[name]


def test_auth_status_still_fails_for_a_sign_in_keryx_needs(home, monkeypatch):
    monkeypatch.setattr(
        "keryx.setup.auth.status",
        lambda settings, store, smoke: {
            "slack": {"state": "failed", "detail": "off", "optional": True},
            "claude": {"state": "failed", "detail": "no key"},
        },
    )

    assert run("auth", "status").exit_code == 1


# --- setup ----------------------------------------------------------------------------------------


def test_setup_needs_a_terminal_and_says_what_an_agent_should_run(home):
    result = run("setup")

    assert result.exit_code == 2
    assert "--agent-instructions" in result.output


def test_setup_plan_json_is_the_document_the_app_reads(home):
    result = run("setup", "plan", "--json")

    assert result.exit_code == 0, result.output
    plan = json.loads(result.stdout)
    assert plan["schema"] == 1 and plan["ready"] is False
    voice = plan["steps"][0]
    assert (voice["id"], voice["state"]) == ("voice", "needed")


def test_setup_plan_prints_a_checklist(home):
    result = run("setup", "plan")

    assert result.exit_code == 0, result.output
    assert result.output.startswith("Not ready:")
    assert "○  Voice — OpenAI API key: not set" in result.output

def test_setup_plan_answers_without_settings_to_plan_from(home):
    result = run("setup", "plan", "--json", env={"PORT": "not-a-port"})

    assert result.exit_code == 0, result.output
    plan = json.loads(result.stdout)
    assert plan["schema"] == 1 and plan["ready"] is False
    assert plan["steps"][0]["state"] == "failed"
    assert plan["steps"][0]["why"].startswith("Settings: PORT ")
    assert "not-a-port" not in result.stdout


def test_setup_plan_answers_with_a_config_that_does_not_parse(home):
    home.home.mkdir(parents=True, exist_ok=True)
    home.config_path.write_text("this = = is not toml\n")

    result = run("setup", "plan", "--json")

    assert result.exit_code == 0, result.output
    plan = json.loads(result.stdout)
    assert plan["ready"] is False
    service = next(step for step in plan["steps"] if step["id"] == "service")
    assert service["state"] == "failed" and "Settings file" in service["why"]


def test_setup_mark_says_when_the_config_does_not_parse(home):
    home.home.mkdir(parents=True, exist_ok=True)
    home.config_path.write_text("this = = is not toml\n")

    result = run("setup", "mark", "google")

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "config.toml" in result.output


def test_setup_mark_refuses_a_required_step(home):
    result = run("setup", "mark", "owner", "--json")

    assert result.exit_code == 2
    assert "Owner is required; finish it in the app" in result.output
    assert home.walked_sections() == []


def test_setup_plan_asks_the_checks_doctor_asks(home, monkeypatch):

    asked = []
    patch_cli(monkeypatch, "_twilio_admin", lambda settings: asked.append("twilio"))

    run("setup", "plan", "--json")

    assert asked == ["twilio"]


def test_setup_mark_records_a_step(home):
    result = run("setup", "mark", "google", "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"id": "google", "walked": True, "deferred": False}
    assert "google" in home.walked_sections()
    assert run("setup", "mark", "pin").output == "pin: walked\n"


def test_setup_mark_leaves_the_phone_for_later(home):
    result = run("setup", "mark", "phone", "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"id": "phone", "walked": True, "deferred": True}
    assert run("setup", "mark", "service").output == "service: left for later\n"
    assert {"phone", "service"} <= set(home.walked_sections())


def test_setup_mark_refuses_a_step_that_is_not_one(home):
    result = run("setup", "mark", "nope", "--json")

    assert result.exit_code == 2
    assert "no setup step called nope" in result.output
    assert home.walked_sections() == []

def test_setup_agent_instructions_print_without_asking(home):
    result = run("setup", "--agent-instructions")

    assert result.exit_code == 0
    assert "keryx config list --json" in result.output
    assert str(home.home) in result.output


# --- the rest of the wiring ------------------------------------------------------------------


def test_doctor_asks_twilio_only_with_credentials_and_a_host(
    home, monkeypatch, _no_twilio_from_doctor
):

    patch_cli(monkeypatch, "_twilio_admin", _no_twilio_from_doctor)
    settings = common._load_settings_optional()
    assert common._twilio_admin(settings) is None

    configured = settings.model_copy(
        update={"twilio_account_sid": "AC1", "twilio_auth_token": "t", "public_host": "h.io"}
    )
    assert common._twilio_admin(configured) is not None


def test_doctor_fix_with_nothing_loose_says_so(home):
    result = run("doctor", "--fix")

    assert "fix: nothing to tighten" in result.output


def test_setup_runs_the_wizard_on_a_terminal(home, monkeypatch):

    patch_cli(monkeypatch, "_interactive", lambda: True)
    monkeypatch.setattr("keryx.setup.ui.RichPrompter", lambda: object())
    reviews = []
    patch_cli(monkeypatch, "run_wizard", lambda ctx, review_all: reviews.append(review_all) or 1)

    result = run("setup", "--all")

    assert reviews == [True]
    assert result.exit_code == 1


def test_ctrl_c_in_setup_says_what_was_kept(home, monkeypatch):
    from keryx.setup.ui import Aborted

    patch_cli(monkeypatch, "_interactive", lambda: True)
    monkeypatch.setattr("keryx.setup.ui.RichPrompter", lambda: object())

    def stop(ctx, review_all):
        raise Aborted

    patch_cli(monkeypatch, "run_wizard", stop)

    result = run("setup")

    assert result.exit_code == 130
    assert "What was saved stays saved" in result.output


def test_a_secret_typed_at_a_terminal_is_asked_for_hidden(home, monkeypatch):

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    asked = []
    monkeypatch.setattr(
        typer, "prompt", lambda key, hide_input: asked.append(hide_input) or " sk-typed "
    )

    assert common._read_secret_input("OPENAI_API_KEY") == "sk-typed"
    assert asked == [True]


def test_lock_of_a_key_that_is_not_there_is_refused(home):
    assert run("config", "lock", "KERYX_PIN").exit_code == 1


def test_auth_status_prints_a_table_and_exits_1_on_a_failure(home, monkeypatch):
    monkeypatch.setattr(
        "keryx.setup.auth.status",
        lambda settings, store, smoke: {"claude": {"state": "failed", "detail": "no key"}},
    )

    result = run("auth", "status")

    assert result.exit_code == 1
    assert "claude  failed    no key" in result.output


def test_auth_status_says_off_for_an_agent_that_is_not_enabled(home, monkeypatch):
    monkeypatch.setattr(
        "keryx.setup.auth.status",
        lambda settings, store, smoke: {
            "codex": {"state": "missing", "detail": "not enabled", "enabled": False}
        },
    )

    result = run("auth", "status")

    assert result.exit_code == 0
    assert "codex  off       not enabled" in result.output


@pytest.mark.parametrize(
    "args",
    [
        ("auth", "login", "google"),
        ("auth", "login", "google-workspace"),
        ("auth", "logout", "google"),
        ("auth", "login", "slack", "--stdin"),
        ("memory", "seed", "--file", "-", "--force"),
        ("setup",),
        ("setup", "mark", "pin", "--json"),
    ],
)
def test_inside_a_task_the_owners_commands_are_refused(home, monkeypatch, args):
    monkeypatch.setenv("KERYX_ACTOR", "service")

    result = run(*args, input="A fact.\n")

    assert result.exit_code == 1
    assert "only the owner" in result.output
    assert home.stored() == {}


def test_config_get_refuses_a_config_that_does_not_parse(home):
    home.home.mkdir(parents=True, exist_ok=True)
    home.config_path.write_text("PORT = \n")

    result = run("config", "get", "PORT")

    assert result.exit_code == 1 and "does not parse" in result.output


def test_serve_refuses_a_config_that_does_not_parse_in_one_line(home):
    home.home.mkdir(parents=True, exist_ok=True)
    home.config_path.write_text("PORT = \n")

    result = run("serve")

    assert result.exit_code == 2
    assert "keryx cannot start" in result.output and "Traceback" not in result.output


def test_doctor_reports_a_config_that_does_not_parse_rather_than_crashing(home):
    home.home.mkdir(parents=True, exist_ok=True)
    home.config_path.write_text("PORT = \n")

    result = run("doctor", "--json")

    document = json.loads(result.output)
    check = next(c for c in document["checks"] if c["name"] == "config.toml")
    assert (check["state"], check["severity"]) == ("failed", "hard")
    assert result.exit_code == 1


# --- config options ------------------------------------------------------------------------


@pytest.fixture
def option_sources(monkeypatch):
    """Every source `config options` reads, faked: nothing leaves the process."""
    import dataclasses

    import httpx

    from keryx.config import options
    from keryx.localmodels.hardware import Hardware

    asked: list[tuple[str, dict]] = []

    def get(url, **kwargs):
        asked.append((url, kwargs))
        if "anthropic" in url:
            return httpx.Response(401, json={"error": "invalid x-api-key sk-ant-live"})
        return httpx.Response(200, json={"data": [
            {"id": "gpt-realtime-2.1"}, {"id": "gpt-realtime-mini"}, {"id": "gpt-6-luna"},
        ]})

    fake = options.Sources(
        get=get,
        codex_models=lambda env, timeout: [
            options.CodexModel("gpt-6-astra", "GPT-6-Astra", "Frontier.")
        ],
        hardware=lambda: Hardware("metal", "Apple silicon", 0.0, 32.0),
        downloaded=lambda entry: False,
    )
    monkeypatch.setattr(options, "default_sources", lambda settings: dataclasses.replace(fake))
    return asked


OPTION_FIELDS = ["key", "current", "options", "source", "live", "free_form", "error"]


@pytest.mark.parametrize(
    ("key", "source", "live"),
    [
        ("OPENAI_REALTIME_MODEL", "openai", True),
        ("CLAUDE_MODEL", "builtin", False),
        ("CODEX_MODEL", "codex", True),
        ("LOCAL_AGENT_MODEL", "builtin", False),
        ("AGENT_SERVER_MODEL", "catalog", False),
        ("OPENAI_VOICE", "builtin", False),
    ],
)
def test_options_json_has_the_contract_shape(home, option_sources, key, source, live):
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live-openai")

    result = run("config", "options", key, "--json")

    assert result.exit_code == 0, result.output
    document = json.loads(result.stdout)
    assert list(document) == OPTION_FIELDS
    assert (document["key"], document["source"], document["live"]) == (key, source, live)
    assert isinstance(document["free_form"], bool)
    assert all(set(option) == {"value", "label", "detail"} for option in document["options"])


def test_options_resolves_a_key_the_way_get_does(home, option_sources):
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live-openai")

    document = json.loads(run("config", "options", "openai_realtime_model", "--json").stdout)

    assert document["key"] == "OPENAI_REALTIME_MODEL"
    assert [option["value"] for option in document["options"]] == [
        "gpt-realtime-mini", "gpt-realtime-2.1"
    ]


def test_options_never_prints_a_key(home, option_sources):
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live-openai")
    run("config", "set", "ANTHROPIC_API_KEY", "--stdin", input="sk-ant-live")

    for key in ("OPENAI_REALTIME_MODEL", "CLAUDE_MODEL"):
        for flags in (["--json"], []):
            result = run("config", "options", key, *flags)
            assert result.exit_code == 0
            assert "sk-live-openai" not in result.output
            assert "sk-ant-live" not in result.output
    assert any(
        kwargs["headers"].get("x-api-key") == "sk-ant-live" for _, kwargs in option_sources
    )


def test_options_falls_back_and_still_exits_0(home, option_sources):
    run("config", "set", "ANTHROPIC_API_KEY", "--stdin", input="sk-ant-live")

    result = run("config", "options", "CLAUDE_MODEL", "--json")

    assert result.exit_code == 0
    document = json.loads(result.stdout)
    assert (document["live"], document["error"]) == (False, "Anthropic didn't accept the API key.")
    assert document["current"] in [option["value"] for option in document["options"]]


def test_options_as_text_is_one_option_a_line_the_error_first(home, option_sources):
    lines = run("config", "options", "CLAUDE_MODEL").output.splitlines()

    assert lines[0] == (
        "There's no Anthropic API key, so Keryx can't ask which models exist."
    )
    assert lines[1].split() == ["claude-opus-5-5", "Claude", "Opus", "(opus)"]


def test_options_as_text_shows_a_blank_value(home, option_sources):
    lines = run("config", "options", "CODEX_MODEL").output.splitlines()

    assert lines[0].startswith('""') and "Codex's default" in lines[0]


def test_options_refuses_a_setting_without_a_list(home):
    result = run("config", "options", "PORT", "--json")

    assert result.exit_code == 2
    assert "PORT has no list of options" in result.output
    assert result.stdout == ""


def test_options_refuses_a_setting_that_does_not_exist(home):
    assert run("config", "options", "NOPE").exit_code == 2


def test_list_json_says_which_settings_have_options(home):
    from keryx.config.options import OPTION_KEYS

    rows = json.loads(run("config", "list", "--json").output)

    assert {row["key"] for row in rows if row["has_options"]} == set(OPTION_KEYS)
    assert all(isinstance(row["has_options"], bool) for row in rows)


def test_options_survives_a_server_that_answers_with_a_json_array(home, monkeypatch):
    """Any supported key exits 0 with the JSON document, whatever the source said."""
    import httpx

    from keryx.config import options
    from keryx.localmodels.hardware import Hardware

    def get(url, **kwargs):
        if "gpu-box" in url:
            return httpx.Response(200, json=["x"])
        raise RuntimeError("an odd failure")

    monkeypatch.setattr(options, "default_sources", lambda settings: options.Sources(
        get=get, codex_models=lambda env, timeout: [],
        hardware=lambda: Hardware("metal", "Apple silicon", 0.0, 32.0),
        downloaded=lambda entry: False,
    ))
    run("config", "set", "LOCAL_AGENT_BASE_URL", "http://gpu-box:11434")
    run("config", "set", "OPENAI_API_KEY", "--stdin", input="sk-live-openai")

    local = run("config", "options", "LOCAL_AGENT_MODEL", "--json")
    realtime = run("config", "options", "OPENAI_REALTIME_MODEL", "--json")

    assert local.exit_code == 0, local.output
    assert json.loads(local.stdout)["error"] == (
        "The server at gpu-box didn't answer with a list of models."
    )
    assert realtime.exit_code == 0, realtime.output
    assert json.loads(realtime.stdout)["error"] == "Keryx couldn't read the list (RuntimeError)."


# --- config verify -------------------------------------------------------------------------

PLANTED = "sk-planted-0123456789abcdef"
TWILIO_SID = "AC0123456789abcdef0123456789abcdef"


@pytest.fixture
def credential_checks(monkeypatch):
    """Every check `config verify` makes, faked: OpenAI and Anthropic refuse anything but
    `good`, and Twilio knows one account. What each was handed is recorded."""
    import httpx

    from keryx.config import verify
    from keryx.notify.twilio_out import TwilioError

    asked: list[tuple[str, str]] = []

    def openai(key):
        asked.append(("openai", key))
        return None if key == "good" else "OpenAI does not recognise that key"

    def get(url, **kwargs):
        key = kwargs["headers"]["x-api-key"]
        asked.append(("anthropic", key))
        status = 200 if key == "good" else 401
        return httpx.Response(status, json={"data": [], "error": f"bad {key}"})

    class Admin:
        def __init__(self, sid, token):
            asked.append(("twilio", f"{sid}:{token}"))
            self.token = token

        def account_name(self):
            if self.token != "good":
                raise TwilioError(f"Authenticate {self.token}", status=401)
            return "Ada's account"

    fake = verify.Checks(openai_key_problem=openai, get=get, twilio=Admin)
    monkeypatch.setattr(verify, "default_checks", lambda: fake)
    return asked


def store_bytes(home):
    return [path.read_bytes() if path.exists() else None
            for path in (home.config_path, home.secrets_path)]


@pytest.mark.parametrize("key", ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_API_KEY"])
def test_verify_stdin_checks_the_value_given_and_saves_nothing(home, credential_checks, key):
    run("config", "set", "ASSISTANT_NAME", "Vega")
    before = store_bytes(home)

    result = run("config", "verify", key, "--stdin", "--json", input="good\n")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"key": key, "ok": True, "problem": None, "detail": None}
    assert credential_checks[-1][1] == "good"
    assert store_bytes(home) == before


def test_verify_a_twilio_token_with_the_stored_sid(home, credential_checks):
    run("config", "set", "TWILIO_ACCOUNT_SID", TWILIO_SID)
    before = store_bytes(home)

    result = run("config", "verify", "TWILIO_AUTH_TOKEN", "--stdin", "--json", input="good\n")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "key": "TWILIO_AUTH_TOKEN", "ok": True, "problem": None, "detail": "Ada's account",
    }
    assert credential_checks == [("twilio", f"{TWILIO_SID}:good")]
    assert store_bytes(home) == before


def test_verify_a_twilio_pair_checks_both_and_saves_neither(home, credential_checks):
    run("config", "set", "TWILIO_ACCOUNT_SID", "AC" + "0" * 32)
    before = store_bytes(home)

    result = run("config", "verify", "TWILIO_AUTH_TOKEN", "--stdin", "--pair", "--json",
                 input=f"{TWILIO_SID}\ngood\n")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "key": "TWILIO_AUTH_TOKEN", "ok": True, "problem": None, "detail": "Ada's account",
    }
    assert credential_checks == [("twilio", f"{TWILIO_SID}:good")]
    assert store_bytes(home) == before


def test_a_twilio_pair_refused_is_a_result_and_quotes_nothing(home, credential_checks):
    result = run("config", "verify", "TWILIO_AUTH_TOKEN", "--stdin", "--pair", "--json",
                 input=f"{TWILIO_SID}\n{PLANTED}\n")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "key": "TWILIO_AUTH_TOKEN", "ok": False,
        "problem": "Twilio didn't accept the account SID and auth token.", "detail": None,
    }
    assert PLANTED not in result.output
    assert not home.config_path.exists() and not home.secrets_path.exists()


@pytest.mark.parametrize(
    "argv",
    [["OPENAI_API_KEY", "--stdin", "--pair"], ["TWILIO_AUTH_TOKEN", "--pair"]],
)
def test_a_pair_is_only_the_twilio_token_on_stdin(home, credential_checks, argv):
    result = run("config", "verify", *argv, "--json", input=f"{TWILIO_SID}\ngood\n")

    assert result.exit_code == 2
    assert result.stdout == "" and credential_checks == []


@pytest.mark.parametrize(
    "sid", ["", "AC123", "PN0123456789abcdef0123456789abcdef", TWILIO_SID + "0",
            "AC0123456789abcdef0123456789abcdeg"],
)
def test_a_pair_whose_sid_is_not_an_account_sid_asks_nobody(home, credential_checks, sid):
    result = run("config", "verify", "TWILIO_AUTH_TOKEN", "--stdin", "--pair", "--json",
                 input=f"{sid}\ngood\n")

    assert result.exit_code == 2
    assert result.stdout == "" and credential_checks == []
    assert "AC and 32 hexadecimal characters" in result.stderr


def test_at_a_terminal_a_pair_asks_for_the_sid_then_the_token_hidden(monkeypatch):
    from types import SimpleNamespace


    asked = []
    answers = iter([" AC1 ", " tok "])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(typer, "prompt", lambda text, hide_input=False: asked.append(
        (text, hide_input)) or next(answers))

    assert cli_config._read_twilio_pair() == ("AC1", "tok")
    assert asked == [("TWILIO_ACCOUNT_SID", False), ("TWILIO_AUTH_TOKEN", True)]


def test_verify_without_stdin_checks_the_stored_value(home, credential_checks):
    run("config", "set", "ANTHROPIC_API_KEY", "--stdin", input="good\n")

    result = run("config", "verify", "anthropic_api_key", "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["ok"] is True
    assert credential_checks == [("anthropic", "good")]


def test_a_key_that_does_not_work_is_a_result_not_a_failure(home, credential_checks):
    result = run("config", "verify", "OPENAI_API_KEY", "--stdin", "--json", input=PLANTED)

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {
        "key": "OPENAI_API_KEY", "ok": False,
        "problem": "OpenAI does not recognise that key.", "detail": None,
    }


def test_nothing_stored_is_a_result_too(home, credential_checks):
    result = run("config", "verify", "ANTHROPIC_API_KEY", "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["problem"] == "There's no ANTHROPIC_API_KEY to check."
    assert credential_checks == []


def test_verify_never_prints_a_key(home, credential_checks):
    run("config", "set", "TWILIO_ACCOUNT_SID", TWILIO_SID)
    run("config", "set", "TWILIO_AUTH_TOKEN", "--stdin", input=PLANTED)
    run("config", "set", "ANTHROPIC_API_KEY", "--stdin", input=PLANTED)

    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "TWILIO_AUTH_TOKEN"):
        for flags in (["--json"], []):
            stdin = ["--stdin"] if key == "OPENAI_API_KEY" else []
            result = run("config", "verify", key, *stdin, *flags, input=PLANTED)
            assert result.exit_code == 0, result.output
            assert PLANTED not in result.output


def test_verify_as_text_says_whether_it_worked(home, credential_checks):
    run("config", "set", "TWILIO_ACCOUNT_SID", TWILIO_SID)

    worked = run("config", "verify", "TWILIO_AUTH_TOKEN", "--stdin", input="good\n")
    refused = run("config", "verify", "OPENAI_API_KEY", "--stdin", input="nope\n")

    assert worked.exit_code == refused.exit_code == 0
    assert "TWILIO_AUTH_TOKEN works (Ada's account)" in worked.output
    assert "OPENAI_API_KEY does not work: OpenAI does not recognise that key." in refused.output


@pytest.mark.parametrize("key", ["TWILIO_ACCOUNT_SID", "OPENAI_REALTIME_MODEL", "NO_SUCH_KEY"])
def test_a_key_that_cannot_be_checked_is_a_wrong_command_line(home, credential_checks, key):
    result = run("config", "verify", key, "--json")

    assert result.exit_code == 2
    assert result.stdout == ""
    assert credential_checks == []


def test_the_sid_alone_points_at_the_token(home, credential_checks):
    result = run("config", "verify", "TWILIO_ACCOUNT_SID", "--json")

    assert "TWILIO_AUTH_TOKEN" in result.output


def test_verify_writes_nothing_and_so_needs_no_owner(home, credential_checks, monkeypatch):
    monkeypatch.setenv("KERYX_ACTOR", "service")

    result = run("config", "verify", "CODEX_API_KEY", "--stdin", "--json", input="good\n")

    assert result.exit_code == 0, result.output
    assert not home.config_path.exists() and not home.secrets_path.exists()


def test_at_a_terminal_verify_asks_for_the_key_hidden(monkeypatch):
    from types import SimpleNamespace


    asked = []
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(typer, "prompt",
                        lambda text, hide_input: asked.append((text, hide_input)) or " sk-1 ")

    assert cli_config._read_secret_line("OPENAI_API_KEY") == "sk-1"
    assert asked == [("OPENAI_API_KEY", True)]
