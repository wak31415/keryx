"""`keryx config`, `keryx auth`, `keryx setup` and `keryx doctor --json`: the command line
a coding agent sets Keryx up with. The store is the test's own `KERYX_HOME`."""

import base64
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


# --- lock / unlock / path / import-env -------------------------------------------------------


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


def test_import_env_moves_a_legacy_file(home, tmp_path):
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-old\nOPENAI_VOICE=marin\nWHO=me\n")

    result = run("config", "import-env")

    assert result.exit_code == 0, result.output
    assert "imported: OPENAI_API_KEY, OPENAI_VOICE" in result.output
    assert "not settings, not imported: WHO" in result.output
    assert not (tmp_path / ".env").exists()
    assert home.stored()["OPENAI_VOICE"] == "marin"


def test_import_env_that_is_refused_exits_1(home, tmp_path):
    (tmp_path / ".env").write_text("PORT=eighty\n")

    assert run("config", "import-env").exit_code == 1
    assert (tmp_path / ".env").exists()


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
    assert set(report) == {"openai", "claude", "codex", "local", "google", "twilio"}
    assert report["openai"]["state"] == "missing"
    assert report["google"]["state"] == "missing"
    assert report["codex"]["enabled"] is False


def test_auth_login_knows_only_what_it_can_sign_in_to(home):
    assert run("auth", "login", "twitter").exit_code == 2


def test_auth_login_google_prints_a_link_then_finishes_with_the_callback(
    home, tmp_path, monkeypatch
):
    client = tmp_path / "client.json"
    client.write_text('{"installed": {"client_id": "cid", "client_secret": "cs"}}')

    first = run("auth", "login", "google", "--client-file", str(client))

    assert first.exit_code == 0, first.output
    assert "accounts.google.com" in first.output and "--callback-url" in first.output
    assert home.stored()["GOOGLE_CLIENT_SECRETS_FILE"].endswith("google_client_secret.json")

    state = first.output.split("state=")[1].split("&")[0]
    claims = base64.urlsafe_b64encode(b'{"email": "ada@example.com"}').decode().rstrip("=")
    body = {"refresh_token": "r", "id_token": f"h.{claims}.s"}

    def post(url, data, timeout):
        return type("R", (), {"status_code": 200, "json": lambda self: body})()

    monkeypatch.setattr("keryx.setup.google.httpx.post", post)
    second = run("auth", "login", "google", "--callback-url",
                 f"http://localhost:1/?state={state}&code=c")

    assert second.exit_code == 0, second.output
    assert "signed in as ada@example.com" in second.output
    assert (tmp_path / "keryx" / "google" / "ada@example.com.json").is_file()
    assert home.stored()["USER_GOOGLE_EMAIL"] == "ada@example.com"
    assert run("auth", "status", "--json").exit_code == 0
    assert json.loads(run("auth", "status", "--json").output)["google"]["state"] == "ok"


def test_auth_login_google_without_a_client_says_how_to_get_one(home):
    result = run("auth", "login", "google")

    assert result.exit_code == 1
    assert "--client-file" in result.output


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


def test_setup_plan_shows_a_pending_migration_as_its_first_step(home, tmp_path):
    (tmp_path / ".env").write_text("OWNER_NAME=Ada\n")

    result = run("setup", "plan", "--json")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["steps"][0]["id"] == "migrate"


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


def test_setup_mark_waits_for_the_migration(home, tmp_path):
    (tmp_path / ".env").write_text("OWNER_NAME=Ada\n")

    result = run("setup", "mark", "google")

    assert result.exit_code == 2
    assert "keryx migrate" in result.output
    assert not home.config_path.exists()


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


def test_import_env_says_where_the_pin_and_client_went(home, tmp_path):
    data_dir = tmp_path / "keryx"
    (tmp_path / ".env").write_text(f"KERYX_PIN=482915\nDATA_DIR={data_dir}\nPORT=8080\n")
    (tmp_path / ".secrets").mkdir()
    (tmp_path / ".secrets" / "client_secret.json").write_text(
        '{"installed": {"client_id": "i", "client_secret": "s"}}'
    )

    result = run("config", "import-env")

    assert "PIN: moved to KERYX_HOME/pin" in result.output
    assert "Google client file:" in result.output
    assert "left at their defaults: PORT" in result.output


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
        ("config", "import-env"),
        ("auth", "login", "google-workspace"),
        ("memory", "seed", "--file", "-", "--force"),
        ("setup",),
        ("setup", "mark", "pin", "--json"),
    ],
)
def test_inside_a_task_the_owners_commands_are_refused(home, tmp_path, monkeypatch, args):
    (tmp_path / ".env").write_text("ALLOWED_CALLERS=+15550000000\n")
    monkeypatch.setenv("KERYX_ACTOR", "service")

    result = run(*args, input="A fact.\n")

    assert result.exit_code == 1
    assert "only the owner" in result.output
    assert home.stored() == {}
    assert (tmp_path / ".env").exists()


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
    lines = run("config", "options", "OPENAI_VOICE").output.splitlines()

    assert lines[0].startswith('""') and "The assistant's own voice" in lines[0]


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
