"""Tests for `keryx doctor`'s checks: pure functions, no hardware and no network."""

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from wording import for_the_app

from keryx import doctor as doctor_module
from keryx import fixes, plugins
from keryx.agents.registry import BACKENDS
from keryx.config import Settings, pin_file
from keryx.config.store import ConfigStore
from keryx.continuity.memory import memory_path, seed_memory
from keryx.doctor import (
    Check,
    EndpointReach,
    _data_dir_privacy_check,
    check_title,
    endpoint_checks,
    format_check,
    has_hard_failure,
    run_doctor_checks,
)
from keryx.endpoints import Probe
from keryx.integrations import google
from keryx.integrations.gmail import legacy_token_path
from keryx.issues import GhStatus
from keryx.logging_util import mask_number
from keryx.notify.twilio_out import TwilioError


@pytest.fixture(autouse=True)
def every_check_has_a_title(monkeypatch):
    """Every check any test here makes carries a title for `doctor --json` — and, for each
    one doctor makes, across every state these tests put it in, a detail the Mac app can
    show and a `fix` it knows: the walk over every check function's states is this file."""
    made = Check.__init__

    def titled(self, *args, **kwargs):
        made(self, *args, **kwargs)
        assert self.as_dict()["title"].strip(), self
        if sys._getframe(1).f_globals.get("__name__") == "keryx.doctor":
            assert for_the_app(self.detail), self
            assert fixes.is_valid(self.fix), self
            assert self.fix is None or not self.ok, self  # nothing to mend when ok
            assert set(self.as_dict()) >= {"hint", "fix"}

    monkeypatch.setattr(Check, "__init__", titled)


def sign_in(settings, services=tuple(google.SERVICES)):
    """A Google sign-in as `keryx auth login google` leaves it: the token and its export."""
    settings.google_workspace_mcp = True
    token = google.GoogleToken(
        refresh_token="rt",
        client_id="client-id",
        client_secret="client-secret",
        scopes=google.requested_scopes(services),
        email="sam@example.com",
    )
    google.write_token(settings, token)
    google.export_for_mcp(settings, token)


def sign_out(settings):
    google.token_path(settings).unlink()
    google.mcp_credential_path(settings, "sam@example.com").unlink()


@pytest.fixture
def healthy(tmp_path, monkeypatch, every_agent_installed):
    """Settings + environment where every check passes, so tests can break one at a time."""
    monkeypatch.chdir(tmp_path)

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/local/bin/{name}")
    # The service is installed. Asked of a fake: the real question goes to `systemctl`.
    monkeypatch.setattr("keryx.restart.service.is_installed", lambda target: True)

    settings = Settings(
        _env_file=None,
        openai_api_key="sk-test",
        anthropic_api_key="sk-ant-test",
        twilio_account_sid="AC123",
        twilio_auth_token="token",
        twilio_number="+15550000000",
        allowed_callers=["+15551234567"],
        pin="123456",
        public_host="keryx.example.com",
        data_dir=tmp_path / "keryx",
        google_oauth_client_id="client-id",
        google_oauth_client_secret="client-secret",
        owner_name="Sam",
        projects_root=tmp_path / "projects",
        slack_bot_token="xoxb-test",
        slack_app_token="xapp-test",
        slack_user_token="xoxp-test",
        openai_admin_key="sk-admin-test",
    )
    sign_in(settings)
    # As every entry point does before running anything — it is what makes `data_dir`
    # owner-only, which the privacy check then looks at.
    settings.ensure_dirs()
    settings.projects_root.mkdir()
    seed_memory(settings.data_dir, owner="Sam", assistant="Lyra", facts=["Works nights."])
    # Every plugin on: loading them contacts nothing (Slack posts, Gmail reads, ssh runs
    # only when a tool is called).
    with_agent(monkeypatch, "claude", cli="/bin/claude")
    for name, values in {
        "slack_report": {"channel_id": "D123", "allow": ["requests", "read", "send"],
                         "owner_id": "U0OWNER",
                         "team_id": "T0ACME", "bot_user_id": "U0KERYX"},
        "slack_read": {},
        "slack_message": {},
        "check_email": {},
        "check_calendar": {},
        "add_calendar_event": {"default_minutes": 45},
        "find_document": {"effort": "medium"},
        "check_billing": {"monthly_budget": 40},
        "cluster_stats": {"clusters": {"alpha": "gpu"}},
    }.items():
        plugins.write_config(settings, name, values)
        plugins.install(settings, name)
    return settings


def by_name(checks: list[Check]) -> dict[str, Check]:
    return {check.name: check for check in checks}


# --- the happy path --------------------------------------------------------


def test_a_fully_configured_install_passes_every_check(healthy):
    checks = run_doctor_checks(healthy)

    failed = [check.name for check in checks if not check.ok]
    assert failed == []
    assert has_hard_failure(checks) is False


def test_a_missing_openai_key_is_reported_not_raised(healthy, monkeypatch):
    from keryx.config import PLACEHOLDER_KEY

    for missing in (PLACEHOLDER_KEY, None):
        settings = healthy.model_copy(update={"openai_api_key": missing})

        check = by_name(run_doctor_checks(settings))["OPENAI_API_KEY"]
        assert (check.ok, check.severity, check.unset) == (False, "hard", True)


def test_a_voice_server_of_your_own_needs_no_openai_key(healthy):
    settings = healthy.model_copy(
        update={"openai_api_key": None, "voice_base_url": "http://127.0.0.1:8765/v1",
                **AGENT_WORDS}
    )

    checks = by_name(run_doctor_checks(settings))
    assert checks["voice"].ok and "127.0.0.1:8765" in checks["voice"].text
    key = checks["OPENAI_API_KEY"]
    assert (key.ok, key.severity) == (False, "soft") and "web_search" in key.text
    assert not has_hard_failure([key])


def test_a_server_voice_with_no_address_fails_and_says_which_setting(healthy):
    settings = healthy.model_copy(update={"voice_mode_explicit": "server"})

    check = by_name(run_doctor_checks(settings))["voice"]
    assert (check.ok, check.severity) == (False, "hard") and "VOICE_BASE_URL" in check.hint
    assert check.fix == fixes.setting("VOICE_BASE_URL")


def test_the_voice_set_to_openai_ignores_an_address_left_behind(healthy):
    settings = healthy.model_copy(update={"voice_mode_explicit": "openai", "openai_api_key": None,
                                          "voice_base_url": "http://127.0.0.1:8765/v1"})

    checks = by_name(run_doctor_checks(settings))
    assert "voice" not in checks and "voice server program" not in checks
    assert checks["OPENAI_API_KEY"].severity == "hard"
    ok, _ = _reach()
    assert endpoint_checks(settings, ok) == []


#: A local agent with a model: the words a voice here shares by default.
AGENT_WORDS = {"local_agent_base_url": "http://127.0.0.1:8090/v1",
               "local_agent_model": "qwen3-coder"}


def test_the_voice_set_to_here_is_this_machines_pipeline_whatever_the_address(healthy):
    settings = healthy.model_copy(update={"voice_mode_explicit": "here", **AGENT_WORDS})

    assert "127.0.0.1:8765" in by_name(run_doctor_checks(settings))["voice"].text
    refused, _ = _reach(realtime="no")
    failed = by_name(endpoint_checks(settings, refused))["voice server"]
    assert (failed.ok, failed.fix) == (False, "voice:here")


def test_with_a_voice_server_of_your_own_the_openai_key_is_for_web_search(healthy):
    settings = healthy.model_copy(update={"voice_base_url": "http://127.0.0.1:8765/v1"})

    key = by_name(run_doctor_checks(settings))["OPENAI_API_KEY"]
    assert key.ok and "web_search" in key.text


CLAUDE = "Claude Code agent (default)"


def with_agent(monkeypatch, name, *, cli="/bin/agent", login=True):
    """Pretend `name`'s CLI is at `cli` (None: missing) and its stored login is `login`."""
    spec = BACKENDS[name]
    monkeypatch.setitem(
        BACKENDS,
        name,
        dataclasses.replace(
            spec,
            find_cli=lambda: cli,
            auth=dataclasses.replace(spec.auth, stored_login=lambda: login),
        ),
    )


def test_an_api_key_satisfies_the_default_agent(healthy):
    check = by_name(run_doctor_checks(healthy))[CLAUDE]
    assert (check.ok, "pay per token" in check.text) == (True, True)


def test_an_oauth_token_satisfies_the_default_agent(healthy):
    settings = healthy.model_copy(
        update={"anthropic_api_key": None, "claude_code_oauth_token": "tok"}
    )

    check = by_name(run_doctor_checks(settings))[CLAUDE]
    assert (check.ok, "subscription" in check.text) == (True, True)


def test_a_stored_login_satisfies_the_default_agent(healthy, monkeypatch):
    with_agent(monkeypatch, "claude", login=True)
    settings = healthy.model_copy(update={"anthropic_api_key": None})

    check = by_name(run_doctor_checks(settings))[CLAUDE]
    assert (check.ok, "login" in check.text) == (True, True)


def test_a_default_agent_with_no_auth_at_all_is_a_hard_failure(healthy, monkeypatch):
    """Every task nobody named an agent for goes to it."""
    with_agent(monkeypatch, "claude", login=False)
    settings = healthy.model_copy(update={"anthropic_api_key": None})

    check = by_name(run_doctor_checks(settings))[CLAUDE]
    assert (check.ok, check.severity) == (False, "hard")
    assert "claude setup-token" in check.text


def test_a_default_agent_that_is_not_installed_says_how_to_install_it(healthy, monkeypatch):
    with_agent(monkeypatch, "claude", cli=None)

    check = by_name(run_doctor_checks(healthy))[CLAUDE]
    assert (check.ok, check.severity) == (False, "hard")
    assert "uv sync" in check.text


def test_the_agents_cli_is_named_when_it_is_there(healthy, monkeypatch):
    with_agent(monkeypatch, "claude", cli="/opt/claude")

    check = by_name(run_doctor_checks(healthy))[CLAUDE]
    assert (check.detail, check.hint) == ("ANTHROPIC_API_KEY set (pay per token)", "/opt/claude")


def test_an_agent_that_is_not_installed_says_which_extra_installs_it(healthy, monkeypatch):
    monkeypatch.setattr("keryx.doctor.installed", lambda agent, settings=None: agent != "codex")
    settings = healthy.model_copy(update={"agents_enabled": ["claude", "codex"]})

    check = by_name(run_doctor_checks(settings))["Codex agent"]

    assert (check.ok, check.severity) == (False, "soft")
    assert check.text == (
        "not installed — uv sync --extra codex (the openai-codex SDK bundles the codex CLI)"
    )


@pytest.mark.skipif(importlib.util.find_spec("openai_codex") is None, reason="codex extra")
def test_codex_is_named_by_its_bundled_binary_and_version(healthy, monkeypatch):
    with_agent(monkeypatch, "codex", cli="/venv/codex_cli_bin/bin/codex")
    settings = healthy.model_copy(update={"agents_enabled": ["claude", "codex"]})

    check = by_name(run_doctor_checks(settings))["Codex agent"]

    assert check.hint == "/venv/codex_cli_bin/bin/codex (codex-cli 0.163.0)"


def test_a_second_agent_that_is_not_ready_is_only_a_warning(healthy, monkeypatch):
    with_agent(monkeypatch, "codex", login=False)
    settings = healthy.model_copy(update={"agents_enabled": ["claude", "codex"]})

    checks = by_name(run_doctor_checks(settings))
    assert (checks["Codex agent"].ok, checks["Codex agent"].severity) == (False, "soft")
    assert "codex login" in checks["Codex agent"].text
    assert checks[CLAUDE].ok is True
    assert checks["coding agents"].text == "claude by default; enabled: claude, codex"


def test_a_default_agent_that_is_not_enabled_is_a_hard_failure(healthy):
    settings = healthy.model_copy(
        update={"agents_enabled": ["claude"], "agent_backend": "codex"}
    )

    check = by_name(run_doctor_checks(settings))["coding agents"]
    assert (check.ok, check.severity) == (False, "hard")


def test_codex_without_a_google_sign_in_has_no_mailbox_and_says_so(healthy, monkeypatch):
    with_agent(monkeypatch, "codex")
    settings = healthy.model_copy(update={"agents_enabled": ["claude", "codex"]})
    sign_out(settings)

    check = by_name(run_doctor_checks(settings))["Google"]
    assert (check.ok, check.severity, check.state) == (False, "soft", "missing")
    assert "Codex tasks have no Gmail or Calendar" in check.text
    assert "`keryx auth login google` signs in with your own Google client" in check.text


def test_cloudflared_satisfies_the_tunnel_check(healthy, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None if name == "ngrok" else "/bin/" + name)

    check = by_name(run_doctor_checks(healthy))["tunnel"]
    assert (check.ok, check.detail, check.hint) == (True, "cloudflared is installed",
                                                    "/bin/cloudflared")


def test_ngrok_still_counts_as_a_tunnel(healthy, monkeypatch):
    """The deployment moved to Cloudflare, but a machine with only ngrok is not broken."""
    monkeypatch.setattr(
        "shutil.which", lambda name: None if name == "cloudflared" else "/bin/" + name
    )

    check = by_name(run_doctor_checks(healthy))["tunnel"]
    assert (check.ok, check.detail, check.hint) == (True, "ngrok is installed", "/bin/ngrok")


def test_a_mac_needs_ngrok_signed_in(healthy, monkeypatch):
    """The installer there runs ngrok alone: cloudflared passing would end in a dead stop."""
    from keryx import doctor, phone

    monkeypatch.setattr(doctor, "PLATFORM", "darwin")
    monkeypatch.setattr("shutil.which", lambda name: None if name == "ngrok" else "/bin/" + name)
    missing = by_name(run_doctor_checks(healthy))["tunnel"]
    assert (missing.ok, missing.fix) == (False, "phone:tunnel")
    assert "ngrok, is not installed" in missing.detail

    monkeypatch.setattr("shutil.which", lambda name: "/bin/" + name)
    unsigned = by_name(run_doctor_checks(healthy))["tunnel"]
    assert (unsigned.ok, unsigned.fix) == (False, "phone:tunnel")

    phone.save_ngrok_token("2abcDEFghiJKLmnoPQRstu_4VwXyZ0123456789ab")
    assert by_name(run_doctor_checks(healthy))["tunnel"].ok


def test_no_tunnel_binary_at_all_is_a_hard_failure(healthy, monkeypatch):
    monkeypatch.setattr(
        "shutil.which", lambda name: None if name in {"cloudflared", "ngrok"} else "/bin/" + name
    )

    check = by_name(run_doctor_checks(healthy))["tunnel"]
    assert (check.ok, check.severity) == (False, "hard")
    assert "cloudflared" in check.text


def test_incomplete_twilio_credentials_name_what_is_missing(healthy):
    settings = healthy.model_copy(update={"twilio_auth_token": None, "twilio_number": None})

    check = by_name(run_doctor_checks(settings))["Twilio credentials"]
    assert check.ok is False
    assert "TWILIO_AUTH_TOKEN" in check.text
    assert "TWILIO_NUMBER" in check.text
    assert "TWILIO_ACCOUNT_SID" not in check.text


def test_a_missing_public_host_is_a_hard_failure(healthy):
    settings = healthy.model_copy(update={"public_host": None})

    assert by_name(run_doctor_checks(settings))["PUBLIC_HOST"].ok is False


def test_an_empty_caller_allowlist_is_a_hard_failure(healthy):
    settings = healthy.model_copy(update={"allowed_callers": []})

    assert by_name(run_doctor_checks(settings))["allowed callers"].ok is False


def test_skipping_signature_checks_behind_a_public_host_is_a_hard_failure(healthy):
    settings = healthy.model_copy(update={"debug_skip_twilio_validation": True})

    checks = run_doctor_checks(settings)
    check = by_name(checks)["Twilio signatures"]
    assert (check.ok, check.severity) == (False, "hard")
    assert "DEBUG_SKIP_TWILIO_VALIDATION" in check.text
    assert has_hard_failure(checks) is True


def test_skipping_signature_checks_without_a_public_host_only_warns(healthy):
    settings = healthy.model_copy(
        update={"debug_skip_twilio_validation": True, "public_host": None}
    )

    check = by_name(run_doctor_checks(settings))["Twilio signatures"]
    assert (check.ok, check.severity) == (False, "soft")


def test_signature_checks_left_on_pass(healthy):
    assert by_name(run_doctor_checks(healthy))["Twilio signatures"].ok is True


def test_the_numbers_doctor_prints_are_masked(healthy):
    """A terminal is somewhere a number gets written down too (`logging_util`)."""
    checks = by_name(run_doctor_checks(healthy))

    assert checks["allowed callers"].text == mask_number("+15551234567")
    assert checks["Twilio credentials"].text == mask_number("+15550000000")


def test_a_missing_pin_only_warns_and_says_the_first_call_can_set_one(healthy):
    """Unset is no longer a dead end: the phone can enrol one, and until it does the
    machine reads nothing of theirs out loud."""
    settings = healthy.model_copy(update={"pin": None})

    checks = run_doctor_checks(settings)
    check = by_name(checks)["PIN"]
    assert (check.ok, check.severity) == (False, "soft")
    assert "no PIN yet" in check.text
    assert "the first call can set one" in check.detail
    assert check.hint == "`keryx setup` sets one now" and check.fix == "pin"
    assert "nothing of yours is read out until then" in check.text
    assert check.state == "missing"
    assert has_hard_failure(checks) is False


def test_a_pin_from_the_environment_says_so(healthy):
    check = by_name(run_doctor_checks(healthy))["PIN"]

    assert check.ok is True
    assert check.text.startswith("set from the environment")
    assert "123456" not in check.text


def test_a_pin_in_its_own_file_says_when_and_where(healthy):
    """`KERYX_HOME/pin` is the PIN's store now, whoever wrote it — setup or a first call."""
    settings = healthy.model_copy(update={"pin": None})
    assert settings.enrol_pin("987654") is True

    check = by_name(run_doctor_checks(settings))["PIN"]

    assert check.ok is True
    assert check.text.startswith("set on ")
    assert str(pin_file(settings.config_dir)) in check.text
    assert "987654" not in check.text


def test_the_environment_wins_over_the_same_digits_in_the_file(healthy):
    """The same digits in both places are the environment's: a source read off the file's
    contents would say otherwise."""
    copied = healthy.model_copy(update={"pin": None})
    assert copied.enrol_pin("123456") is True  # the digits `healthy` has in its environment

    check = by_name(run_doctor_checks(healthy))["PIN"]

    assert check.text.startswith("set from the environment")


def test_a_pin_file_that_is_not_a_pin_is_reported_as_the_dead_end_it_is(healthy):
    settings = healthy.model_copy(update={"pin": None})
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    pin_file(settings.config_dir).write_text("not-a-pin\n", encoding="utf-8")

    checks = run_doctor_checks(settings)
    check = by_name(checks)["PIN"]

    assert (check.ok, check.severity) == (False, "soft")
    assert str(pin_file(settings.config_dir)) in check.text
    assert "no call can set one" in check.text
    assert has_hard_failure(checks) is False


def test_an_installed_service_is_reported(healthy):
    check = by_name(run_doctor_checks(healthy))["background process"]

    assert check.ok is True
    assert check.text.split()[0] in {"systemd", "launchd"}


def test_a_service_manager_with_nothing_installed_is_not_a_tick(healthy, monkeypatch):
    """`systemctl` on PATH used to be enough for a ✅ naming a unit that did not exist."""
    monkeypatch.setattr("keryx.restart.service.is_installed", lambda target: False)

    check = by_name(run_doctor_checks(healthy))["background process"]

    assert (check.ok, check.severity) == (False, "soft")
    assert "not installed" in check.text
    assert "keryx service install" in check.hint  # what puts it there
    assert "restart_service" in check.text


def stopped_by_the_owner(settings, monkeypatch):
    """`keryx service stop` done: the agent's plist kept, launchd holding it unloaded."""
    from keryx.restart.service import ServiceTarget, unit_file

    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    monkeypatch.setattr("keryx.restart.service.is_installed", lambda target, **_: False)
    plist = unit_file(ServiceTarget("launchd", "dev.keryx.agent"))
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_text("<plist/>")
    return settings.model_copy(update={"service_manager": "launchd"})


def test_a_keryx_its_owner_stopped_is_installed_not_running_and_started_not_installed(
    healthy, monkeypatch
):
    settings = stopped_by_the_owner(healthy, monkeypatch)

    check = by_name(run_doctor_checks(settings))["background process"]

    assert (check.ok, check.state, check.severity) == (False, "failed", "soft")
    assert check.detail.startswith("dev.keryx.agent is installed, not running")
    assert check.fix == "service:start" and "keryx service start" in check.hint


def test_an_auto_manager_finds_a_stopped_unit_by_its_file(healthy, monkeypatch):
    """`auto` from outside asks whether it is installed: a plist on disk says so."""
    from keryx.restart import service

    settings = stopped_by_the_owner(healthy, monkeypatch).model_copy(
        update={"service_manager": "auto"})
    monkeypatch.setattr(service, "candidate_target",
                        lambda settings, **_: service.ServiceTarget("launchd",
                                                                    "dev.keryx.agent"))

    assert by_name(run_doctor_checks(settings))["background process"].fix == "service:start"


def test_nothing_supervising_the_process_is_a_warning_that_says_what_is_lost(healthy):
    """`SERVICE_MANAGER=none` is a supported way to run; the consequence is just silent."""
    settings = healthy.model_copy(update={"service_manager": "none"})

    check = by_name(run_doctor_checks(settings))["background process"]

    assert (check.ok, check.severity) == (False, "soft")
    assert "restart_service" in check.text


def test_no_service_manager_at_all_says_so_rather_than_naming_a_unit(healthy, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)

    check = by_name(run_doctor_checks(healthy))["background process"]

    assert (check.ok, check.severity) == (False, "soft")
    assert check.text.startswith("no service manager on this machine")


def test_a_missing_git_is_reported_next_to_the_service_manager(healthy, monkeypatch):
    """Version reporting degrades quietly without it, which is worth saying once."""
    monkeypatch.setattr("shutil.which", lambda name: None if name == "git" else f"/bin/{name}")

    check = by_name(run_doctor_checks(healthy))["background process"]

    assert check.ok is True
    assert "no git on PATH" in check.text


def test_an_unwritable_data_dir_is_a_hard_failure(healthy, tmp_path):
    settings = healthy.model_copy(update={"data_dir": Path("/dev/null/nope")})

    check = by_name(run_doctor_checks(settings))["data dir writable"]
    assert (check.ok, check.severity) == (False, "hard")


def test_a_world_readable_data_dir_only_warns(healthy):
    """A shared host is where this matters; a single-user one is not worth refusing over."""
    healthy.data_dir.chmod(0o755)

    check = by_name(run_doctor_checks(healthy))["data dir private"]

    assert (check.ok, check.severity) == (False, "soft")
    assert "0755" in check.text
    assert "keryx doctor --fix" in check.text


def test_a_group_readable_data_dir_is_reported_too(healthy):
    healthy.data_dir.chmod(0o740)

    check = by_name(run_doctor_checks(healthy))["data dir private"]

    assert check.ok is False


def test_an_owner_only_data_dir_passes(healthy):
    check = by_name(run_doctor_checks(healthy))["data dir private"]

    assert (check.ok, check.text) == (True, "0700 (owner only)")


def test_doctor_creates_a_missing_data_dir_owner_only(healthy, tmp_path):
    """The write probe creates the directory; it must not leave a loose one behind."""
    settings = healthy.model_copy(update={"data_dir": tmp_path / "never-created"})

    check = by_name(run_doctor_checks(settings))["data dir private"]

    assert (check.ok, check.text) == (True, "0700 (owner only)")


def test_a_data_dir_that_cannot_be_read_is_reported_not_raised(healthy):
    check = _data_dir_privacy_check(healthy.model_copy(update={"data_dir": Path("/dev/null/nope")}))

    assert (check.ok, check.severity) == (False, "soft")


def test_google_says_who_signed_in_and_what_is_connected(healthy):
    check = by_name(run_doctor_checks(healthy))["Google"]

    assert (check.ok, check.severity, check.section) == (True, "soft", "google")
    assert check.text == (
        "signed in as sam@example.com; connected: Gmail, "
        "Calendar, Drive, Docs, Sheets and Slides"
    )


def test_google_names_what_is_not_connected_and_how_to_add_it(healthy):
    sign_in(healthy, ["gmail", "calendar"])

    check = by_name(run_doctor_checks(healthy))["Google"]

    assert check.ok and "connected: Gmail and Calendar; not connected: Drive, Docs" in check.detail
    assert "`keryx auth login google` adds the rest" in check.hint


def test_google_says_when_the_agents_tools_are_switched_off(healthy):
    healthy.google_workspace_mcp = False

    check = by_name(run_doctor_checks(healthy))["Google"]

    assert check.ok and "Google tools for agents are off" in check.detail


def test_google_says_when_the_saved_address_is_not_the_account_that_signed_in(healthy):
    healthy.user_google_email = "old@example.com"

    check = by_name(run_doctor_checks(healthy))["Google"]

    assert check.ok and "the saved account is still old@example.com" in check.detail


def test_google_says_when_a_client_with_no_secret_keeps_the_tools_from_agents(healthy):
    google.write_token(
        healthy,
        google.GoogleToken("rt", "client-id", "", google.requested_scopes(["gmail"]), "a@b.c"),
    )

    check = by_name(run_doctor_checks(healthy))["Google"]

    assert "agents do not get the Google tools from a client with no secret" in check.detail


def test_a_sign_in_that_connected_nothing_is_a_failure(healthy):
    google.write_token(healthy, google.GoogleToken("rt", "client-id", "cs", ("openid",), "a@b.c"))

    check = by_name(run_doctor_checks(healthy))["Google"]

    assert (check.ok, check.state) == (False, "failed")


def test_google_not_signed_in_is_missing_and_never_a_hard_failure(healthy):
    sign_out(healthy)

    checks = run_doctor_checks(healthy)
    check = by_name(checks)["Google"]

    assert (check.ok, check.severity, check.state) == (False, "soft", "missing")
    assert check.text == (
        "not signed in (optional) — `keryx auth login google` signs in with your own Google client"
    )
    assert has_hard_failure(checks) is False


def test_google_with_no_client_at_all_points_at_setup(healthy):
    sign_out(healthy)
    settings = healthy.model_copy(
        update={"google_oauth_client_id": None, "google_oauth_client_secret": None}
    )

    check = by_name(run_doctor_checks(settings))["Google"]

    assert check.state == "missing"
    assert "`keryx auth login google` makes a Google client of your own" in check.hint


def test_an_install_that_signed_its_agents_in_the_older_way_is_fine_and_told_so(healthy):
    sign_out(healthy)
    older = google.mcp_credentials_dir(healthy) / "sam@example.com.json"
    older.write_text(
        '{"refresh_token": "r", "client_id": "c", "client_secret": "s", "scopes": ['
        f'"{google.GMAIL_MODIFY}", "{google.CALENDAR_FULL}"]}}'
    )

    check = by_name(run_doctor_checks(healthy))["Google"]

    assert check.ok and "the older way, for agents only (Gmail and Calendar)" in check.text
    assert "`keryx auth login google` connects everything" in check.text


def test_an_older_gmail_only_sign_in_is_fine_and_told_so(healthy):
    sign_out(healthy)
    legacy_token_path(healthy).write_text("{}")

    check = by_name(run_doctor_checks(healthy))["Google"]

    assert check.ok and "an older Gmail-only sign-in" in check.text


# --- what a stranger needs to know about their own install -----------------
#
# Every one of these is a warning at most. A Keryx with no name for its owner, no memory,
# no projects root, no cluster and no Slack still works — it just knows less and offers less,
# and this is where somebody who did not write it finds out why.


def test_no_owner_name_only_warns(healthy):
    settings = healthy.model_copy(update={"owner_name": None})

    check = by_name(run_doctor_checks(settings))["owner name"]
    assert (check.ok, check.severity) == (False, "soft")
    assert "OWNER_NAME" in check.text and "the owner" in check.text


def test_an_owner_name_is_reported(healthy):
    check = by_name(run_doctor_checks(healthy))["owner name"]
    assert (check.ok, check.text) == (True, "Sam")


def test_an_empty_memory_points_at_setup(healthy):
    memory_path(healthy.data_dir).unlink()

    checks = run_doctor_checks(healthy)
    check = by_name(checks)["memory"]
    assert (check.ok, check.severity) == (False, "soft")
    assert "keryx setup" in check.text
    assert has_hard_failure(checks) is False


def test_a_seeded_memory_says_how_much_every_call_carries(healthy):
    check = by_name(run_doctor_checks(healthy))["memory"]
    assert check.ok is True
    assert "characters" in check.text


def test_a_missing_projects_root_only_warns_and_says_where_tasks_go(healthy):
    healthy.projects_root.rmdir()

    check = by_name(run_doctor_checks(healthy))["projects root"]
    assert (check.ok, check.severity) == (False, "soft")
    assert "PROJECTS_ROOT" in check.text
    assert "workspace" in check.text
    assert not healthy.projects_root.exists()  # reported, never created


def test_slack_says_which_way_subagents_send_when_the_file_names_a_server(
    healthy, monkeypatch, tmp_path
):
    """The file may name an MCP server from before Keryx had an app of its own: with a
    bot token saved the server is not used, and `doctor` says that, not the file."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    (tmp_path / "claude").mkdir()
    (tmp_path / "claude" / ".claude.json").write_text(json.dumps({"mcpServers": {"chat": {
        "env": {"SLACK_BOT_TOKEN": "xoxb-server", "SLACK_CHANNEL_ID": "D999"}}}}))
    plugins.write_config(healthy, "slack_report", {"mcp_server": "chat"})
    servers_only = healthy.model_copy(update={"slack_bot_token": None})
    monkeypatch.setattr(plugins, "current_settings", lambda: servers_only)

    own = by_name(run_doctor_checks(healthy))["slack_report"].text
    theirs = by_name(run_doctor_checks(servers_only))["slack_report"].text

    assert own == (
        "on — posts to D123 — subagents send with `keryx slack report` (the chat MCP server "
        "named in the file is not used while Keryx has an app of its own)")
    assert theirs.endswith("subagents send through the chat MCP server")


def test_every_plugin_on_names_what_it_does(healthy):
    checks = by_name(run_doctor_checks(healthy))

    assert checks["slack_report"].text == "on — posts to D123"
    assert checks["slack_read"].text == (
        "on — reads Slack as you, only when you ask; claude-sonnet-5-5 answers a question "
        "about what it read"
    )
    assert checks["check_email"].text == "on — claude-sonnet-5-5, low effort"
    assert checks["check_calendar"].text == (
        "on — reads every calendar ticked in Google Calendar, up to 25 events an answer"
    )
    assert checks["add_calendar_event"].text == (
        "on — one event on your own calendar, 45 minutes when no end is said, nobody invited"
    )
    assert checks["find_document"].text == "on — claude-opus-5-5, medium effort"
    assert checks["check_billing"].text == "on — auto, budget $40"
    assert checks["cluster_stats"].text == "on — alpha through the built-in guard"
    assert all(checks[name].section == "plugins" for name in plugins.PLUGINS)
    assert "xoxb-test" not in str(checks)


def test_each_slack_workspace_has_a_check_that_says_what_is_on_and_what_it_lacks(settings):
    settings = settings.model_copy(update={
        "slack_bot_token": "xoxb-first-secret",
        "slack_workspace_tokens": {"work": {"bot": "xoxb-work-secret", "app": "xapp-work-secret"}},
    })
    plugins.write_config(settings, "slack_report", {
        "channel_id": "U0OWNER", "allow": ["requests"], "owner_id": "U0OWNER", "team": "Acme",
        "team_id": "T0ACME", "bot_user_id": "U0KERYX",
        "workspaces": {"work": {"allow": ["requests"], "channel_id": "U0WORK",
                                "owner_id": "U0WORK", "bot_user_id": "U0WORKBOT"}},
    })
    plugins.install(settings, "slack_report")

    checks = {check.name: check for check in doctor_module.plugin_checks(settings)}

    first, work = checks["slack_report: default"], checks["slack_report: work"]
    assert (first.state, first.severity, first.section) == ("failed", "soft", "plugins")
    on_and_off = ("on: sending you reports and files, acting on what you type to the app; "
                  "off: reading Slack as you, sending messages as you")
    assert first.text == (
        f"Acme, {on_and_off}; but without its app token — `keryx auth login slack`"
    )
    # Nothing says which workspace it is, so no message could be held to it: not heard.
    assert not work.ok and work.text == (
        f"{on_and_off}; but without the workspace's id — "
        "`keryx auth login slack --workspace work`"
    )
    assert not any("secret" in check.text for check in checks.values())
    # In plain words: no level, no option, and no name out of the code.
    for check in (first, work):
        assert not any(word in check.text for word in (
            "converse", "announce", "level", "--access", "--allow", "requests"))


def test_an_install_from_before_the_boxes_is_one_workspace_with_none_ticked_and_fine(settings):
    settings = settings.model_copy(update={"slack_bot_token": "xoxb-first-secret"})
    settings.custom_tools_dir.mkdir(parents=True, exist_ok=True)
    plugins.config_path(settings, "slack_report").write_text('channel_id = "D123"\n')
    plugins.install(settings, "slack_report")

    checks = {check.name: check for check in doctor_module.plugin_checks(settings)}

    assert checks["slack_report"].detail == "on — posts to D123"
    assert checks["slack_report: default"].ok
    assert checks["slack_report: default"].text == (
        "posts to D123; on: sending you reports and files; off: acting on what you type "
        "to the app, reading Slack as you, sending messages as you; no owner on file yet "
        "(it was connected before Keryx asked for a user token) — `keryx auth login slack` "
        "adds one"
    )


def test_a_workspace_with_no_owner_on_file_is_said_in_one_line_and_never_fails(settings):
    """An install from before user tokens goes on posting: nothing it does needs an
    owner, so doctor says how to add one and passes."""
    settings = settings.model_copy(update={"slack_bot_token": "xoxb-first-secret"})
    settings.custom_tools_dir.mkdir(parents=True, exist_ok=True)
    plugins.config_path(settings, "slack_report").write_text('channel_id = "D123"\n')
    plugins.install(settings, "slack_report")

    older = {check.name: check for check in doctor_module.plugin_checks(settings)}
    plugins.write_config(settings, "slack_report", {"owner_id": "U0OWNER"})
    with_owner = {check.name: check for check in doctor_module.plugin_checks(settings)}

    assert older["slack_report: default"].ok and older["slack_report: default"].state == "ok"
    assert older["slack_report: default"].detail.count("\n") == 0
    assert "no owner on file" not in with_owner["slack_report: default"].detail
    assert with_owner["slack_report: default"].detail == (
        "posts to D123; on: sending you reports and files; off: acting on what you type "
        "to the app, reading Slack as you, sending messages as you")


def test_slack_workspaces_that_cannot_be_read_are_said_not_raised(settings, monkeypatch):
    from keryx import doctor

    def broken(settings, values):
        raise RuntimeError("no")

    monkeypatch.setattr("keryx.plugins.slack.workspaces", broken)

    [check] = doctor.slack_workspace_checks(settings, {})

    assert not check.ok and check.text == "could not be read — no"


def test_a_plugin_that_is_off_is_optional_and_says_how(healthy):
    plugins.remove(healthy, "cluster_stats")
    checks = run_doctor_checks(healthy)
    check = by_name(checks)["cluster_stats"]

    assert (check.ok, check.state, check.severity) == (False, "missing", "soft")
    assert "keryx plugins install cluster_stats" in check.text
    assert format_check(check).startswith("○")
    assert has_hard_failure(checks) is False


def test_a_plugin_that_is_on_and_refused_says_why(healthy):
    plugins.config_path(healthy, "cluster_stats").write_text("[clusters]\n")

    check = by_name(run_doctor_checks(healthy))["cluster_stats"]

    assert (check.ok, check.state) == (False, "failed")
    assert "names no host" in check.text


@pytest.mark.parametrize(
    ("name", "says"),
    [
        ("slack_report", "SLACK_BOT_TOKEN is set but slack_report is off, so PIN-lockout "
                          "alerts are not going to Slack"),
        ("check_billing", "OPENAI_ADMIN_KEY is set but check_billing is off"),
        ("check_email", "an older Gmail-only sign-in is set but check_email is off"),
    ],
)
def test_a_secret_set_for_a_plugin_that_is_off_is_a_warning(healthy, name, says):
    legacy_token_path(healthy).write_text("{}")
    plugins.remove(healthy, name)

    check = by_name(run_doctor_checks(healthy))[name]

    assert (check.ok, check.state, check.severity) == (False, "failed", "soft")
    assert says in check.text
    assert f"keryx plugins install {name}" in check.text


def test_slack_that_was_never_connected_is_pointed_at_its_sign_in(healthy):
    """`plugins install slack_report` has no token and nowhere to send; the sign-in gets both."""
    bare = healthy.model_copy(update={"slack_bot_token": None})
    for name in ("slack_report", "check_billing"):
        plugins.remove(bare, name)
        plugins.off_path(bare, name).unlink()

    checks = by_name(run_doctor_checks(bare))

    slack = checks["slack_report"]
    assert (slack.state, slack.severity) == ("missing", "soft")
    assert slack.text == "off (optional) — `keryx setup` → Plugins, or `keryx auth login slack`"
    assert "`keryx plugins install check_billing`" in checks["check_billing"].hint


def test_a_slack_voice_tool_that_is_off_is_pointed_at_the_one_command_that_turns_it_on(
    healthy,
):
    """It named two commands, a login and then an install, whatever was ticked: with the
    box ticked the login changes nothing (the tool was turned off by hand), and without
    it the login, and ticking it there, is all it takes."""
    for name in ("slack_read", "slack_message"):
        plugins.remove(healthy, name)
        plugins.off_path(healthy, name).unlink()

    ticked = by_name(run_doctor_checks(healthy))
    plugins.write_config(healthy, "slack_report", {"allow": ["requests"]})
    unticked = by_name(run_doctor_checks(healthy))

    assert ticked["slack_read"].text == (
        "off (optional) — `keryx setup` → Plugins, or `keryx plugins install slack_read`")
    assert ticked["slack_message"].text.endswith("`keryx plugins install slack_message`")
    assert unticked["slack_read"].text == (
        "off (optional) — `keryx setup` → Plugins, or `keryx auth login slack`, and tick "
        "reading Slack as you")
    assert unticked["slack_message"].text.endswith(
        "`keryx auth login slack`, and tick sending messages as you")
    said = unticked["slack_read"].text + unticked["slack_message"].text
    assert "and then" not in said and "--access" not in said and "level" not in said


def test_a_google_sign_in_does_not_nag_about_email_answers_being_off(healthy):
    """The sign-in is the agents' as well: having it says nothing about wanting the plugin."""
    plugins.remove(healthy, "check_email")

    check = by_name(run_doctor_checks(healthy))["check_email"]

    assert check.state == "missing" and "off (optional)" in check.detail


def test_a_calendar_plugin_reading_only_their_own_says_so(healthy):
    plugins.write_config(healthy, "check_calendar", {"calendars": "primary", "max_events": 5})

    check = by_name(run_doctor_checks(healthy))["check_calendar"]

    assert check.detail == "on — reads your own calendar, up to 5 events an answer"


def test_a_calendar_plugin_on_without_calendar_in_the_sign_in_says_which(healthy):
    sign_in(healthy, ("gmail",))

    checks = by_name(run_doctor_checks(healthy))

    for name in ("check_calendar", "add_calendar_event"):
        assert (checks[name].ok, checks[name].state, checks[name].severity) == (
            False, "failed", "soft",
        )
        assert checks[name].text == (
            "on, but it does not load — refused: Calendar is not part of your Google sign-in: "
            "`keryx auth login google`"
        )


def test_a_google_sign_in_does_not_nag_about_calendar_answers_being_off(healthy):
    plugins.remove(healthy, "check_calendar")

    check = by_name(run_doctor_checks(healthy))["check_calendar"]

    assert check.state == "missing" and "off (optional)" in check.detail


@pytest.mark.parametrize("name", ["check_email", "find_document"])
def test_signed_in_without_the_claude_cli_is_refused_with_how(healthy, monkeypatch, name):
    with_agent(monkeypatch, "claude", cli=None)

    check = by_name(run_doctor_checks(healthy))[name]

    assert (check.ok, check.severity) == (False, "soft")
    assert "uv sync --extra claude" in check.text


def test_documents_on_without_drive_in_the_sign_in_says_which(healthy):
    sign_in(healthy, ("gmail", "calendar"))

    check = by_name(run_doctor_checks(healthy))["find_document"]

    assert (check.ok, check.state) == (False, "failed")
    assert check.text == (
        "on, but it does not load — refused: Drive is not part of your Google sign-in: "
        "`keryx auth login google`"
    )


# --- formatting ------------------------------------------------------------


def test_each_severity_gets_its_own_marker():
    assert format_check(Check("a", True, "fine")).startswith("✅")
    assert format_check(Check("b", False, "broken")).startswith("❌")
    assert format_check(Check("c", False, "meh", severity="soft")).startswith("⚠️")


def test_a_formatted_check_carries_its_name_and_detail():
    line = format_check(Check("tunnel", True, "/usr/local/bin/cloudflared"))

    assert "tunnel" in line
    assert "/usr/local/bin/cloudflared" in line


# --- where the secrets are ----------------------------------------------------


def test_a_loose_secret_file_is_named_and_fix_tightens_only_modes(healthy):
    from keryx.doctor import fix_permissions

    store = ConfigStore()
    store.set({"OPENAI_API_KEY": "sk-1"})
    store.secrets_path.chmod(0o644)
    before = store.secrets_path.read_text()

    check = by_name(run_doctor_checks(healthy, store=store))[
        "secret files private"
    ]
    assert (check.ok, check.severity) == (False, "soft")
    assert str(store.secrets_path) in check.text and "0644" in check.text
    # After the checks: loading the email plugin tightens its token by itself.
    google.token_path(healthy).chmod(0o640)
    exported = google.mcp_credential_path(healthy, "sam@example.com")
    exported.chmod(0o644)

    changed = fix_permissions(healthy, store)

    assert len(changed) == 3
    assert store.secrets_path.stat().st_mode & 0o777 == 0o600
    assert google.token_path(healthy).stat().st_mode & 0o777 == 0o600
    assert exported.stat().st_mode & 0o777 == 0o600
    assert store.secrets_path.read_text() == before
    assert by_name(run_doctor_checks(healthy, store=store))[
        "secret files private"
    ].ok


def test_a_config_inside_a_git_work_tree_warns(healthy, tmp_path, monkeypatch):

    (tmp_path / "repo" / ".git").mkdir(parents=True)
    store = ConfigStore(tmp_path / "repo" / "keryx-home")

    check = by_name(run_doctor_checks(healthy, store=store))["outside git"]

    assert (check.ok, check.severity) == (False, "soft")
    assert str(tmp_path / "repo") in check.text


def test_a_relative_config_path_that_steps_out_of_a_work_tree_does_not_warn(healthy):
    """`fresh/../jh` is not inside `fresh`, even before it exists."""

    (Path("fresh") / ".git").mkdir(parents=True)
    store = ConfigStore(Path("fresh/../jh"))

    assert by_name(run_doctor_checks(healthy, store=store))["outside git"].ok


def test_a_secret_written_into_config_toml_by_hand_warns(healthy):
    from keryx.config.files import dump_toml, write_private

    store = ConfigStore()
    write_private(store.config_path, dump_toml({"TWILIO_AUTH_TOKEN": "tok"}))

    check = by_name(run_doctor_checks(healthy, store=store))["config.toml"]

    assert (check.ok, check.severity) == (False, "soft")
    assert "TWILIO_AUTH_TOKEN" in check.text and "tok" not in check.text


def test_a_protected_key_unlocked_by_hand_is_reported(healthy):
    from keryx.config.files import dump_toml, write_private

    store = ConfigStore()
    write_private(store.config_path, dump_toml({"service_writable": {"PORT": True}}))

    check = by_name(run_doctor_checks(healthy, store=store))[
        "protected settings"
    ]

    assert (check.ok, check.severity) == (False, "soft")
    assert "PORT" in check.text


# --- the Twilio webhook -----------------------------------------------------------


HERE_VOICE = "https://keryx.example.com/twilio/voice"
HERE_STATUS = "https://keryx.example.com/twilio/status"


class FakeTwilio:
    def __init__(self, voice_url=None, *, status_url=None, fail=False, error=None):
        from keryx.notify.twilio_out import TwilioNumber

        self.fail = fail
        self.error = error
        self.number = TwilioNumber("PN1", "+15550000000", voice_url, status_url)

    def numbers(self):
        if self.error is not None:
            raise self.error
        if self.fail:
            raise RuntimeError("network down")
        return [self.number]


def test_the_webhook_is_checked_only_when_a_client_is_given(healthy):
    assert "Twilio webhook" not in by_name(run_doctor_checks(healthy))


def test_a_webhook_pointed_here_passes(healthy):
    twilio = FakeTwilio(HERE_VOICE, status_url=HERE_STATUS)

    check = by_name(run_doctor_checks(healthy, twilio=twilio))["Twilio webhook"]

    assert check.ok is True


def test_a_status_callback_pointed_elsewhere_is_not_pointed_here(healthy):
    """Call-status data goes wherever it points: both webhooks, as `phone webhooks` says."""
    twilio = FakeTwilio(HERE_VOICE, status_url="https://old.example.com/status")

    check = by_name(run_doctor_checks(healthy, twilio=twilio))["Twilio webhook"]

    assert (check.ok, check.severity) == (False, "soft")
    assert "old.example.com" in check.text and HERE_STATUS in check.text


@pytest.mark.parametrize(("voice", "status"), [
    (HERE_VOICE, HERE_STATUS), (HERE_VOICE + "/", HERE_STATUS), (HERE_VOICE, None),
    (None, HERE_STATUS), ("https://old.example.com/voice", HERE_STATUS), (None, None),
])
def test_doctor_and_phone_webhooks_agree_on_a_match(healthy, voice, status):
    from keryx import phone

    twilio = FakeTwilio(voice, status_url=status)
    check = by_name(run_doctor_checks(healthy, twilio=twilio))["Twilio webhook"]
    report = phone.webhooks_report(healthy, lambda sid, token: twilio)

    assert check.ok is report["matches"] is phone.matches(twilio.number, "keryx.example.com")


def test_a_host_that_is_not_a_hostname_never_passes_the_webhook(healthy):
    host = "good.example@evil.example"
    twilio = FakeTwilio(f"https://{host}/twilio/voice", status_url=f"https://{host}/twilio/status")

    check = by_name(run_doctor_checks(healthy.model_copy(update={"public_host": host}),
                                      twilio=twilio))["Twilio webhook"]

    assert (check.ok, check.severity) == (False, "soft")
    assert "isn't a bare hostname" in check.text


def test_a_webhook_pointed_elsewhere_is_a_warning_that_says_setup_fixes_it(healthy):
    twilio = FakeTwilio("https://old.example.com/voice")

    check = by_name(run_doctor_checks(healthy, twilio=twilio))["Twilio webhook"]

    assert (check.ok, check.severity) == (False, "soft")
    assert "old.example.com" in check.text and "keryx setup" in check.text


def test_twilio_down_is_a_warning_not_a_crash(healthy):
    check = by_name(
        run_doctor_checks(healthy, twilio=FakeTwilio(fail=True))
    )["Twilio webhook"]

    assert (check.ok, check.severity) == (False, "soft")


@pytest.mark.parametrize(("error", "said"), [
    (TwilioError("Unable to fetch: https://AC1:tok-SECRET@api.twilio.com", status=500,
                 cause="TwilioRestException"), "Twilio answered with HTTP 500."),
    (TwilioError("tok-SECRET", cause="ConnectError"),
     "Keryx couldn't reach Twilio (ConnectError)."),
    (RuntimeError("Basic tok-SECRET"), "Keryx couldn't reach Twilio (RuntimeError)."),
])
def test_twilio_failing_is_said_by_its_cause_never_its_text(healthy, error, said):
    """`doctor --json` and `setup plan --json` carry this detail to the app: an error's own
    text can quote the request, and the credential in it, back."""
    check = by_name(run_doctor_checks(healthy, twilio=FakeTwilio(error=error)))["Twilio webhook"]

    assert "SECRET" not in check.text
    assert said in check.text


def test_a_number_not_on_the_account_is_a_failure(healthy):
    settings = healthy.model_copy(update={"twilio_number": "+15559999999"})

    check = by_name(
        run_doctor_checks(settings, twilio=FakeTwilio("x"))
    )["Twilio webhook"]

    assert (check.ok, check.severity) == (False, "hard")
    assert "+15559999999" not in check.text


def test_a_check_named_by_a_setting_takes_that_settings_title(healthy):
    checks = by_name(run_doctor_checks(healthy))

    assert checks["OPENAI_API_KEY"].as_dict()["title"] == "OpenAI API key"
    assert checks["PUBLIC_HOST"].as_dict()["title"] == "Public hostname"
    assert checks["OPENAI_API_KEY"].as_dict()["name"] == "OPENAI_API_KEY"


def test_an_older_key_names_the_same_setting():
    assert check_title("KERYX_PIN") == "Phone PIN"
    assert check_title("SUBAGENT_MODEL") == check_title("CLAUDE_MODEL")


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("configuration", "Configuration"),
        ("coding agents", "Coding agents"),
        ("Twilio credentials", "Twilio credentials"),
        ("PIN", "PIN"),
        # Only a key in capitals is a setting's: a check called "port" is not `PORT`.
        ("port", "Port"),
    ],
)
def test_any_other_check_is_its_name_in_sentence_case(name, title):
    assert check_title(name) == title


def test_a_plugin_check_takes_the_plugins_title():
    for name, plugin in plugins.PLUGINS.items():
        assert check_title(name) == plugin.title


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("data dir writable", "Data folder writable"),
        ("data dir private", "Data folder private"),
        ("secret files private", "Secret files private"),
        ("outside git", "Settings outside Git"),
        ("config.toml", "Settings file"),
    ],
)
def test_a_terse_check_name_reads_like_the_settings_titles(name, title):
    assert check_title(name) == title


@pytest.mark.parametrize("name", ["keryx.log", "some_tool", "tasks.db"])
def test_a_file_or_identifier_name_is_left_as_written(name):
    assert check_title(name) == name


def test_every_check_has_a_section_and_a_state(healthy):
    for check in run_doctor_checks(healthy):
        assert check.section
        assert check.as_dict()["state"] in {"ok", "missing", "failed"}


# --- issue reports -----------------------------------------------------------


def _reporting(settings, monkeypatch, status):
    monkeypatch.setattr("keryx.doctor.gh_status", lambda: status)
    return by_name(run_doctor_checks(settings.model_copy(update={"issue_reporting": True})))[
        "issue reports"
    ]


def test_issue_reports_off_pass_and_never_ask_gh(healthy, monkeypatch):
    monkeypatch.setattr("keryx.doctor.gh_status", lambda: pytest.fail("gh was asked"))

    check = by_name(run_doctor_checks(healthy))["issue reports"]

    assert check.ok and check.section == "issues" and "off" in check.text


def test_issue_reports_on_with_gh_signed_in(healthy, monkeypatch):
    check = _reporting(healthy, monkeypatch, GhStatus(True, True, "octocat"))

    assert check.ok
    assert check.text == f"filed as octocat on {healthy.issue_repo}"


def test_a_token_in_the_keyring_is_named_not_failed(healthy, monkeypatch):
    check = _reporting(healthy, monkeypatch, GhStatus(True, True, "octocat", keyring=True))

    assert check.ok and "--insecure-storage" in check.text


@pytest.mark.parametrize(
    ("status", "says"),
    [(GhStatus(False), "gh, is not installed"), (GhStatus(True, False), "`gh auth login`")],
)
def test_issue_reports_on_without_gh_are_missing_and_soft(healthy, monkeypatch, status, says):
    check = _reporting(healthy, monkeypatch, status)

    assert check.state == "missing" and check.severity == "soft"
    assert says in check.text


def test_issue_reports_on_with_no_checkout_to_read(healthy, monkeypatch, tmp_path):
    monkeypatch.setattr("keryx.doctor.gh_status", lambda: pytest.fail("gh was asked"))
    settings = healthy.model_copy(update={"issue_reporting": True, "keryx_checkout": tmp_path})

    check = by_name(run_doctor_checks(settings))["issue reports"]

    assert check.state == "missing" and "KERYX_CHECKOUT" in check.text


# --- model servers of your own ----------------------------------------------------------


def _reach(*, models=("qwen3-coder",), ok=True, problem=None, realtime=None):
    asked: list[str] = []

    def list_models(endpoint):
        asked.append(endpoint.base_url)
        return Probe(ok, tuple(models), problem)

    return EndpointReach(models=list_models, realtime=lambda endpoint: realtime), asked


def local_agent(healthy, **update):
    return healthy.model_copy(
        update={
            "local_agent_base_url": "http://127.0.0.1:8080/v1",
            "local_agent_model": "qwen3-coder",
            **update,
        }
    )


def test_no_server_of_your_own_means_no_endpoint_checks(healthy):
    reach, asked = _reach()
    assert endpoint_checks(healthy, reach) == [] and asked == []


def test_the_wizard_never_reaches_a_server(healthy):
    """Without `reach`, only what the settings say is checked."""
    settings = local_agent(healthy, local_agent_model=None)

    checks = endpoint_checks(settings)
    assert [(c.name, c.state) for c in checks] == [("local agent server", "missing")]


def test_a_local_agent_serving_its_model_passes(healthy):
    reach, asked = _reach()

    (check,) = endpoint_checks(local_agent(healthy), reach)
    assert check.ok and check.section == "local" and "serves qwen3-coder" in check.text
    assert asked == ["http://127.0.0.1:8080/v1"]


def test_a_model_the_server_does_not_serve_is_named_with_what_it_does(healthy):
    reach, _ = _reach(models=("gpt-oss-20b", "llama3"))

    (check,) = endpoint_checks(local_agent(healthy), reach)
    assert check.state == "failed" and "gpt-oss-20b, llama3" in check.text
    assert check.severity == "soft"  # not the default agent


def test_an_unreachable_server_is_hard_when_local_is_the_default(healthy):
    reach, _ = _reach(ok=False, models=(), problem="could not reach 127.0.0.1 (ConnectError)")

    (check,) = endpoint_checks(local_agent(healthy, agent_backend="local"), reach)
    assert (check.ok, check.severity) == (False, "hard") and "ConnectError" in check.text


def test_an_unset_model_is_missing_and_lists_the_choices(healthy):
    reach, _ = _reach(models=("a", "b"))

    (check,) = endpoint_checks(local_agent(healthy, local_agent_model=None), reach)
    assert check.state == "missing" and "a, b" in check.text


def test_a_public_server_without_a_key_is_only_warned_about(healthy):
    reach, _ = _reach()
    settings = local_agent(healthy, local_agent_base_url="http://gpu.example.com:8080")

    checks = endpoint_checks(settings, reach)
    warned = [c for c in checks if c.severity == "soft" and not c.ok]
    assert len(warned) == 2 and checks[-1].ok


def test_a_voice_server_is_asked_for_a_session(healthy):
    voice = healthy.model_copy(update={"voice_base_url": "http://127.0.0.1:8765/v1"})

    ok, _ = _reach()
    (opened,) = endpoint_checks(voice, ok)
    assert opened.ok and "opens a Realtime session" in opened.text

    refused, _ = _reach(realtime="could not open 127.0.0.1's Realtime socket")
    (failed,) = endpoint_checks(voice, refused)
    assert (failed.ok, failed.severity) == (False, "hard")


def test_a_lan_voice_server_over_http_warns_about_the_pin(healthy):
    voice = healthy.model_copy(update={"voice_base_url": "http://192.168.1.20:8765"})

    (warning,) = endpoint_checks(voice)
    assert warning.severity == "soft" and "PIN" in warning.text


# --- the servers `keryx setup` runs here -----------------------------------------------


def test_local_models_none_passes_and_some_are_described(healthy):
    checks = by_name(run_doctor_checks(healthy))
    assert checks["local models"].ok and "optional" in checks["local models"].text

    both = healthy.model_copy(update={"voice_base_url": "http://127.0.0.1:8765/v1",
                                      "local_agent_base_url": "http://127.0.0.1:8090/v1",
                                      "local_agent_model": "qwen"})
    detail = by_name(run_doctor_checks(both))["local models"].text
    assert "voice at http://127.0.0.1:8765/v1" in detail and "agent qwen at" in detail


def test_the_model_server_needs_its_file_and_llama_server(healthy, monkeypatch, tmp_path):
    from keryx.localmodels import runtimes
    from keryx.localmodels.catalog import by_key
    from keryx.localmodels.download import model_path

    entry = by_key("gpt-oss-20b")
    settings = healthy.model_copy(update={"agent_server_model": entry.key,
                                          "cache_dir": tmp_path / "cache"})
    missing = by_name(run_doctor_checks(settings))["model server"]
    assert not missing.ok and "keryx models pull gpt-oss-20b" in missing.text
    assert missing.severity == "soft"

    path = model_path(settings.cache_dir, entry)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"gguf")
    monkeypatch.setattr(runtimes, "llama_server", lambda cache: None)
    no_binary = by_name(run_doctor_checks(settings))["model server"]
    assert not no_binary.ok and "llama-server is not installed" in no_binary.text

    monkeypatch.setattr(runtimes, "llama_server", lambda cache: "/bin/llama-server")
    ok = by_name(run_doctor_checks(settings))["model server"]
    assert ok.ok and str(path) in ok.text


def test_the_voice_server_on_this_machine_needs_its_program(healthy, monkeypatch):
    from keryx.localmodels import runtimes

    settings = healthy.model_copy(update={"voice_base_url": "http://127.0.0.1:8765/v1"})
    monkeypatch.setattr(runtimes, "speech_to_speech", lambda: None)
    check = by_name(run_doctor_checks(settings))["voice server program"]
    assert (check.ok, check.severity) == (False, "hard")

    monkeypatch.setattr(runtimes, "speech_to_speech", lambda: "/bin/s2s")
    assert by_name(run_doctor_checks(settings))["voice server program"].ok
    elsewhere = healthy.model_copy(update={"voice_base_url": "http://gpu:8765/v1"})
    assert "voice server program" not in by_name(run_doctor_checks(elsewhere))


# --- what the Mac app can do about each ---------------------------------------------------
#
# The autouse fixture above holds every check doctor makes in this file to a detail the app
# can show and a `fix` from `keryx.fixes`. These say which fix each problem gets: the button
# the app offers, never a command.


def _twilio_refusing(healthy):
    error = TwilioError("refused", status=401)
    return run_doctor_checks(healthy, twilio=FakeTwilio(error=error))


def _plugin_refused(healthy):
    plugins.config_path(healthy, "cluster_stats").write_text("[clusters]\n")
    return run_doctor_checks(healthy)


def _email_signed_out(healthy):
    sign_out(healthy)
    return run_doctor_checks(healthy)


def _slack_unconnected(healthy):
    return run_doctor_checks(healthy.model_copy(update={"slack_bot_token": None}))


def _pin_file_broken(healthy):
    settings = healthy.model_copy(update={"pin": None})
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    pin_file(settings.config_dir).write_text("not-a-pin\n", encoding="utf-8")
    return run_doctor_checks(settings)


def _projects_root_gone(healthy):
    healthy.projects_root.rmdir()
    return run_doctor_checks(healthy)


def _secret_in_config(healthy):
    from keryx.config.files import dump_toml, write_private

    store = ConfigStore()
    write_private(store.config_path, dump_toml({"TWILIO_AUTH_TOKEN": "tok"}))
    return run_doctor_checks(healthy, store=store)


def _with(**update):
    return lambda healthy: run_doctor_checks(healthy.model_copy(update=update))


#: Each problem the app has a button for, as (how to make it, the check, its fix).
FIXED = [
    (_with(openai_api_key=None), "OPENAI_API_KEY", "secret:OPENAI_API_KEY"),
    (_with(openai_api_key=None, voice_base_url="http://127.0.0.1:8765/v1"), "OPENAI_API_KEY",
     "secret:OPENAI_API_KEY"),
    (_with(agents_enabled=["claude"], agent_backend="codex"), "coding agents",
     "setting:AGENTS_ENABLED"),
    (_with(agent_backend="local", agents_enabled=["local"]), "coding agents", "models:choose"),
    (_with(agent_backend="local", agents_enabled=["local"]), "Local model agent (default)",
     "models:choose"),
    (_with(twilio_number=None), "Twilio credentials", "phone:account"),
    (_with(debug_skip_twilio_validation=True), "Twilio signatures",
     "setting:DEBUG_SKIP_TWILIO_VALIDATION"),
    (_with(public_host=None), "PUBLIC_HOST", "phone:tunnel"),
    (_twilio_refusing, "Twilio webhook", "phone:account"),
    (lambda h: run_doctor_checks(h, twilio=FakeTwilio("https://elsewhere.example.com/v")),
     "Twilio webhook", "phone:webhooks"),
    (lambda h: run_doctor_checks(h.model_copy(update={"public_host": "https://x.example.com"}),
                                 twilio=FakeTwilio()), "Twilio webhook", "phone:tunnel"),
    (_with(allowed_callers=[]), "allowed callers", "setting:ALLOWED_CALLERS"),
    (_with(pin=None), "PIN", "pin"),
    (_pin_file_broken, "PIN", "pin"),
    (_with(owner_name=None), "owner name", "setting:OWNER_NAME"),
    (_with(service_manager="none"), "background process", "setting:SERVICE_MANAGER"),
    (_secret_in_config, "config.toml", "secret:TWILIO_AUTH_TOKEN"),
    (_email_signed_out, "Google", "signin:google"),
    (_projects_root_gone, "projects root", "setting:PROJECTS_ROOT"),
    (_plugin_refused, "cluster_stats", "plugin:cluster_stats"),
    (_email_signed_out, "check_email", "signin:google"),
    (_slack_unconnected, "slack_report", "integration:slack"),
    (_with(issue_reporting=True, keryx_checkout=Path("/nowhere")), "issue reports",
     "setting:KERYX_CHECKOUT"),
    (_with(voice_mode_explicit="here", voice_llm="here"), "voice", "voice:llm"),
    (_with(voice_mode_explicit="here"), "voice", "models:choose"),
    (_with(voice_mode_explicit="here", voice_llm="remote"), "voice",
     "setting:VOICE_LLM_BASE_URL"),
    (_with(voice_mode_explicit="here", voice_llm="remote",
           voice_llm_base_url="http://gpu-box:8000/v1"), "voice", "setting:VOICE_LLM_MODEL"),
    (lambda h: run_doctor_checks(_own_voice_llm(h)), "voice LLM model", "voice:llm"),
    (lambda h: run_doctor_checks(_own_voice_llm(h), reach=_reach(ok=False)[0]),
     "voice LLM server", "voice:llm"),
    (lambda h: run_doctor_checks(_remote_voice_llm(h), reach=_reach(ok=False)[0]),
     "voice LLM server", "setting:VOICE_LLM_BASE_URL"),
    (lambda h: run_doctor_checks(_remote_voice_llm(h), reach=_reach(models=("other",))[0]),
     "voice LLM server", "setting:VOICE_LLM_MODEL"),
    (lambda h: run_doctor_checks(h, store=_stored_under({"SUBAGENT_MODEL": "opus"})),
     "old setting names", "setting:CLAUDE_MODEL"),
    (_with(voice_mode_explicit="server", voice_base_url="http://gpu-box:8765/v1",
           openai_voice="cedar"), "voice server's voice", "setting:VOICE_SERVER_VOICE"),
]


@pytest.mark.parametrize(("make", "name", "fix"), FIXED,
                         ids=[f"{name}->{fix}" for _, name, fix in FIXED])
def test_each_problem_the_app_can_mend_carries_its_fix(healthy, make, name, fix):
    check = by_name(make(healthy))[name]

    assert not check.ok and check.fix == fix
    assert fixes.is_valid(check.fix)


def test_a_check_that_is_fine_has_nothing_to_mend(healthy):
    assert [check.fix for check in run_doctor_checks(healthy)] == [None] * len(
        run_doctor_checks(healthy)
    )


def test_a_service_not_installed_is_installed_from_the_app(healthy, monkeypatch):
    monkeypatch.setattr("keryx.restart.service.is_installed", lambda target: False)

    check = by_name(run_doctor_checks(healthy))["background process"]

    assert check.fix == "service:install" and "service install" in check.hint


def test_a_plugin_that_is_off_or_half_set_up_is_turned_on_from_the_app(healthy):
    plugins.remove(healthy, "cluster_stats")
    plugins.remove(healthy, "slack_report")

    checks = by_name(run_doctor_checks(healthy))

    assert checks["cluster_stats"].fix == "plugin:cluster_stats"
    assert checks["slack_report"].fix == "plugin:slack_report"


def test_issue_reports_without_gh_have_nothing_the_app_can_do(healthy, monkeypatch):
    """The GitHub card turns reports on; it neither installs gh nor signs it in."""
    for status in (GhStatus(False), GhStatus(True, False)):
        check = _reporting(healthy, monkeypatch, status)
        assert (check.ok, check.fix) == (False, None) and check.hint


def test_the_agents_fixes(healthy, monkeypatch):
    """Signed out is a sign-in; a default that is not installed is another agent chosen."""
    with_agent(monkeypatch, "claude", login=False)
    signed_out = healthy.model_copy(update={"anthropic_api_key": None})
    assert by_name(run_doctor_checks(signed_out))[CLAUDE].fix == "signin:claude"

    monkeypatch.setattr("keryx.doctor.installed", lambda agent, settings=None: agent != "codex")
    monkeypatch.setattr("keryx.agents.registry.installed",
                        lambda agent, settings=None: agent != "codex")
    codex = healthy.model_copy(update={"agent_backend": "codex", "agents_enabled": []})
    checks = by_name(run_doctor_checks(codex))
    assert checks["coding agents"].fix == "setting:AGENT_BACKEND"
    assert checks["Codex agent (default)"].fix is None  # installing an extra is a terminal's
    assert "uv sync --extra codex" in checks["Codex agent (default)"].hint


def test_the_local_servers_fixes(healthy, monkeypatch, tmp_path):
    from keryx.localmodels import runtimes
    from keryx.localmodels.catalog import by_key
    from keryx.localmodels.download import model_path

    entry = by_key("gpt-oss-20b")
    settings = healthy.model_copy(update={"agent_server_model": entry.key,
                                          "cache_dir": tmp_path / "cache"})
    assert by_name(run_doctor_checks(settings))["model server"].fix == "models:choose"
    path = model_path(settings.cache_dir, entry)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"gguf")
    monkeypatch.setattr(runtimes, "llama_server", lambda cache: None)
    assert by_name(run_doctor_checks(settings))["model server"].fix == "models:start"

    here = healthy.model_copy(update={"voice_base_url": "http://127.0.0.1:8765/v1"})
    monkeypatch.setattr(runtimes, "speech_to_speech", lambda: None)
    assert by_name(run_doctor_checks(here))["voice server program"].fix == "voice:here"


def test_a_server_here_is_started_and_one_elsewhere_is_readdressed(healthy):
    down, _ = _reach(ok=False, models=(), problem="could not reach 127.0.0.1 (ConnectError)")
    here = local_agent(healthy, local_agent_base_url="http://127.0.0.1:8090/v1")
    elsewhere = local_agent(healthy, local_agent_base_url="http://10.0.0.5:8080/v1")

    assert endpoint_checks(here, down)[-1].fix == "models:start"
    assert endpoint_checks(elsewhere, down)[-1].fix == "setting:LOCAL_AGENT_BASE_URL"

    wrong, _ = _reach(models=("other",))
    assert endpoint_checks(here, wrong)[-1].fix == "models:start"
    assert endpoint_checks(elsewhere, wrong)[-1].fix == "setting:LOCAL_AGENT_MODEL"

    unset = local_agent(healthy, local_agent_base_url="http://127.0.0.1:8090/v1",
                        local_agent_model=None)
    assert endpoint_checks(unset)[-1].fix == "models:choose"
    assert endpoint_checks(unset, wrong)[-1].fix == "models:choose"


def test_a_server_warning_mends_its_key_or_its_address(healthy):
    public = local_agent(healthy, local_agent_base_url="http://gpu.example.com:8080")
    lan_voice = healthy.model_copy(update={"voice_base_url": "http://192.168.1.20:8765"})

    warned = [c.fix for c in endpoint_checks(public) if c.severity == "soft" and not c.ok]

    assert warned == ["secret:LOCAL_AGENT_API_KEY", "setting:LOCAL_AGENT_BASE_URL"]
    assert endpoint_checks(lan_voice)[0].fix == "setting:VOICE_BASE_URL"


def test_a_voice_server_that_will_not_open_a_session_never_shows_its_traceback(healthy):
    """A server's error can be a Python traceback: the terminal's, never the app's."""
    here = healthy.model_copy(update={"voice_base_url": "http://127.0.0.1:8765/v1"})
    elsewhere = healthy.model_copy(update={"voice_base_url": "https://voice.example.com/v1",
                                           "voice_api_key": "k"})
    said = "127.0.0.1 refused the session: RuntimeError: CUDA out of memory"
    failing, _ = _reach(realtime=said)

    (check,) = endpoint_checks(here, failing)
    assert (check.ok, check.detail) == (False, "127.0.0.1 did not open a Realtime session")
    assert check.hint == said and check.fix == "voice:here"
    assert endpoint_checks(elsewhere, failing)[-1].fix == "setting:VOICE_BASE_URL"

def test_a_config_toml_that_does_not_parse_is_mended_by_hand(healthy):
    store = ConfigStore()
    store.config_path.parent.mkdir(parents=True, exist_ok=True)
    store.config_path.write_text("this is = = not toml\n")

    checks = by_name(run_doctor_checks(healthy, store=store))

    assert checks["config.toml"].state == "failed" and checks["config.toml"].fix is None
    assert "fix it by hand" in checks["config.toml"].hint
    assert checks["protected settings"].ok


def test_a_malformed_pin_in_the_environment_is_the_terminals_to_mend(healthy):
    check = by_name(run_doctor_checks(healthy, config_problems={"pin": "6-8 digits"}))["PIN"]

    assert (check.ok, check.fix) == (False, None) and "6-8 digits" in check.detail


def test_google_signed_in_says_so_with_nothing_left_to_do(healthy):
    check = by_name(run_doctor_checks(healthy))["Google"]

    assert check.ok and check.hint is None and check.fix is None
    assert check.detail.startswith("signed in as sam@example.com; connected: Gmail")


def test_the_terminal_still_reads_the_command_after_the_detail(healthy):
    """`keryx doctor` prints the detail, then the hint: what the terminal used to read."""
    check = by_name(_email_signed_out(healthy))["check_email"]

    assert format_check(check) == (
        f"⚠️  check_email: {check.detail} — {check.hint}"
    )
    assert "keryx auth login google" in check.hint
    assert Check("a", True, hint="only a hint").text == "only a hint"


def test_the_service_checks_are_titled_in_the_apps_words(healthy):
    from keryx.doctor import check_title
    from keryx.setup.plan import RUNNING_CHECK

    check = by_name(run_doctor_checks(healthy))["background process"]

    assert (check_title(check.name), check.section) == ("Background process", "service")
    assert check_title(RUNNING_CHECK) == "Keryx running"


# --- the voice's words: a mode without its settings, and the voice LLM's own server --------

VOICE_LLM = "qwen3.5-4b"


def _own_voice_llm(healthy, **update):
    """The voice here, with a voice LLM of its own on this machine."""
    return healthy.model_copy(update={"voice_mode_explicit": "here", "voice_llm": "here",
                                      "voice_llm_model": VOICE_LLM, **update})


def _remote_voice_llm(healthy, **update):
    return healthy.model_copy(update={
        "voice_mode_explicit": "here", "voice_llm": "remote",
        "voice_llm_base_url": "http://gpu-box:8000/v1", "voice_llm_model": "small", **update})


def _on_disk(settings, monkeypatch, *, llama="/usr/local/bin/llama-server"):
    from keryx.localmodels import runtimes
    from keryx.localmodels.catalog import by_key
    from keryx.localmodels.download import model_path

    path = model_path(settings.cache_dir, by_key(VOICE_LLM))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"gguf")
    monkeypatch.setattr(runtimes, "llama_server", lambda cache: llama)


def _stored_under(values):
    from keryx.config.files import dump_toml, write_private

    store = ConfigStore()
    write_private(store.config_path, dump_toml(values))
    return store


@pytest.mark.parametrize(("update", "missing", "fix"), [
    ({"voice_llm": "here"}, "VOICE_LLM_MODEL", "voice:llm"),
    ({"voice_llm": "remote"}, "VOICE_LLM_BASE_URL", "setting:VOICE_LLM_BASE_URL"),
    ({"voice_llm": "remote", "voice_llm_base_url": "http://gpu-box:8000/v1"},
     "VOICE_LLM_MODEL", "setting:VOICE_LLM_MODEL"),
])
def test_a_voice_here_whose_words_have_no_setting_fails_and_says_which(
    healthy, update, missing, fix
):
    settings = healthy.model_copy(update={"voice_mode_explicit": "here", **update})

    check = by_name(run_doctor_checks(settings))["voice"]

    assert (check.ok, check.severity, check.state) == (False, "hard", "missing")
    assert missing in check.hint and check.fix == fix
    assert check.detail.startswith("the voice LLM has no ")


def test_a_voice_here_whose_words_are_set_or_shared_passes(healthy):
    for settings in (_own_voice_llm(healthy), _remote_voice_llm(healthy),
                     healthy.model_copy(update={"voice_mode_explicit": "here",
                                                **AGENT_WORDS})):
        assert by_name(run_doctor_checks(settings))["voice"].ok


@pytest.mark.parametrize("agent", [{}, {"local_agent_base_url": "http://127.0.0.1:8090/v1"}])
def test_a_voice_here_sharing_a_local_agent_with_no_model_fails(healthy, agent):
    """The voice unit could never start: its words are the local agent's, which has none."""
    settings = healthy.model_copy(update={"voice_mode_explicit": "here", **agent})

    check = by_name(run_doctor_checks(settings))["voice"]

    assert (check.ok, check.severity, check.state) == (False, "hard", "missing")
    assert check.detail == ("The voice here uses the local agent's model, and the local agent "
                            "has no model yet.")
    assert check.fix == "models:choose" and "keryx models use" in check.hint


def test_the_voices_own_model_must_be_on_disk_with_llama_cpp_to_serve_it(
    healthy, monkeypatch
):
    settings = _own_voice_llm(healthy)

    missing = by_name(run_doctor_checks(settings))["voice LLM model"]
    assert (missing.ok, missing.severity, missing.fix) == (False, "hard", "voice:llm")
    assert VOICE_LLM in missing.hint

    _on_disk(settings, monkeypatch, llama=None)
    no_runtime = by_name(run_doctor_checks(settings))["voice LLM model"]
    assert (no_runtime.ok, no_runtime.fix) == (False, "voice:llm")
    assert "models start --voice-llm" in no_runtime.hint

    _on_disk(settings, monkeypatch)
    ready = by_name(run_doctor_checks(settings))["voice LLM model"]
    assert ready.ok and "Qwen3.5 4B" in ready.detail


def test_no_voice_llm_check_while_its_words_are_not_its_own_here(healthy):
    """Shared is the local agent's server, checked as that; with the voice elsewhere,
    nothing reads the voice LLM at all."""
    reach, asked = _reach()
    for settings in (healthy.model_copy(update={"voice_mode_explicit": "here"}),
                     healthy.model_copy(update={"voice_llm": "here",
                                                "voice_llm_model": VOICE_LLM})):
        names = by_name(run_doctor_checks(settings, reach=reach))
        assert "voice LLM model" not in names and "voice LLM server" not in names
    assert "http://127.0.0.1:8091/v1" not in asked


def test_the_voices_own_server_down_is_brought_up_from_the_app(healthy):
    reach, asked = _reach(ok=False, problem="could not reach 127.0.0.1 (ConnectError)")

    check = by_name(endpoint_checks(_own_voice_llm(healthy), reach))["voice LLM server"]

    assert (check.ok, check.severity, check.fix) == (False, "hard", "voice:llm")
    assert "ConnectError" in check.hint and asked == ["http://127.0.0.1:8091/v1"]


def test_the_voices_own_server_serving_another_model_is_brought_up_again(healthy):
    reach, _ = _reach(models=("qwen3-coder",))

    check = by_name(endpoint_checks(_own_voice_llm(healthy), reach))["voice LLM server"]

    assert (check.ok, check.fix) == (False, "voice:llm") and "qwen3-coder" in check.hint


def test_the_voices_own_server_serving_its_model_passes(healthy):
    reach, _ = _reach(models=(VOICE_LLM,))

    check = by_name(endpoint_checks(_own_voice_llm(healthy), reach))["voice LLM server"]

    assert check.ok and "127.0.0.1:8091" in check.detail


def test_a_remote_voice_llm_is_asked_with_its_key_and_readdressed_when_it_fails(healthy):
    reach, asked = _reach(models=("small",))
    settings = _remote_voice_llm(healthy, voice_llm_api_key="sk-voice")

    assert by_name(endpoint_checks(settings, reach))["voice LLM server"].ok
    assert asked == ["http://gpu-box:8000/v1"]
    # Without `reach` — the wizard — nothing is asked.
    assert "voice LLM server" not in by_name(endpoint_checks(settings))


def test_a_public_remote_voice_llm_with_no_key_is_warned_about(healthy):
    settings = _remote_voice_llm(healthy, voice_llm_base_url="http://words.example.com/v1")

    warned = {check.fix: check for check in endpoint_checks(settings)
              if check.name == "voice LLM server"}

    assert set(warned) == {"secret:VOICE_LLM_API_KEY", "setting:VOICE_LLM_BASE_URL"}
    assert all((c.ok, c.severity) == (False, "soft") for c in warned.values())


# --- names a setting had before ---------------------------------------------------------


def test_a_setting_stored_only_under_its_old_name_is_named_with_its_new_one(healthy):
    store = _stored_under({"SUBAGENT_MODEL": "opus", "LLM_SERVER_PORT": 8095})

    check = by_name(run_doctor_checks(healthy, store=store))["old setting names"]

    assert (check.ok, check.severity, check.section) == (False, "soft", "settings")
    assert "SUBAGENT_MODEL is CLAUDE_MODEL now" in check.detail
    assert "LLM_SERVER_PORT is AGENT_SERVER_PORT now" in check.detail
    assert "keryx config set" in check.hint
    assert check.fix == "setting:CLAUDE_MODEL"


def test_an_old_name_kept_in_step_beside_the_new_one_is_fine(healthy):
    """A write keeps an old name already stored in step, for a build running behind: with
    the new name there too, nothing is still said under the old one."""
    store = _stored_under({"SUBAGENT_MODEL": "opus", "CLAUDE_MODEL": "opus"})

    check = by_name(run_doctor_checks(healthy, store=store))["old setting names"]

    assert check.ok and check.detail == "none"


def test_an_old_name_in_the_environment_is_renamed_there(healthy, monkeypatch):
    monkeypatch.setenv("LLM_SERVER_MODEL", "gpt-oss-20b")

    check = by_name(run_doctor_checks(healthy))["old setting names"]

    assert (check.ok, check.fix) == (False, None)  # the app cannot edit an environment
    assert "LLM_SERVER_MODEL is AGENT_SERVER_MODEL now" in check.detail
    assert "environment" in check.hint

    monkeypatch.setenv("AGENT_SERVER_MODEL", "gpt-oss-20b")  # the new name wins, read alone
    assert by_name(run_doctor_checks(healthy))["old setting names"].ok


# --- the voice a server elsewhere is sent ---------------------------------------------------


def _server_voice(healthy, **update):
    return healthy.model_copy(update={"voice_mode_explicit": "server",
                                      "voice_base_url": "http://gpu-box:8765/v1", **update})


def test_a_server_elsewhere_still_sent_openai_voice_is_told_to_use_its_own_setting(healthy):
    check = by_name(run_doctor_checks(_server_voice(healthy, openai_voice="cedar")))[
        "voice server's voice"]

    assert (check.ok, check.severity, check.section) == (False, "soft", "settings")
    assert "VOICE_SERVER_VOICE" in check.detail and "OPENAI_VOICE" in check.detail
    assert check.fix == "setting:VOICE_SERVER_VOICE"


def test_a_server_elsewhere_with_its_own_voice_or_none_is_fine(healthy):
    own = by_name(run_doctor_checks(_server_voice(
        healthy, openai_voice="cedar", voice_server_voice="bm_george")))["voice server's voice"]
    assert own.ok and "bm_george" in own.detail
    server_own = by_name(run_doctor_checks(_server_voice(healthy)))["voice server's voice"]
    assert server_own.ok
    # Only a server elsewhere is sent either: OpenAI's voice and the pipeline here are not.
    for settings in (healthy.model_copy(update={"openai_voice": "cedar"}),
                     healthy.model_copy(update={"voice_mode_explicit": "here",
                                                "openai_voice": "cedar"})):
        assert "voice server's voice" not in by_name(run_doctor_checks(settings))
