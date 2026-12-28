"""The configuration store: what goes in which file, what `Settings` reads back, and in
what order it looks."""

import json
import os
import re
import stat
import tomllib
from pathlib import Path

import pytest

from keryx.config import (
    Settings,
    keryx_home,
    permissions,
    write_enrolled_pin,
)
from keryx.config.files import dump_toml, read_toml, write_private
from keryx.config.settings import ConfigFileError, _TomlLayer, field_for
from keryx.config.store import (
    FROM_DEFAULT,
    FROM_ENV,
    FROM_PIN_FILE,
    FROM_SECRETS,
    ConfigError,
    ConfigStore,
    validate,
)


@pytest.fixture
def store():
    return ConfigStore()


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def load() -> Settings:
    return Settings(_env_file=None, openai_api_key="test")


# --- where things go ------------------------------------------------------------------


def test_the_home_is_keryx_home(monkeypatch, tmp_path):
    monkeypatch.setenv("KERYX_HOME", str(tmp_path / "elsewhere"))
    assert keryx_home() == tmp_path / "elsewhere"
    monkeypatch.delenv("KERYX_HOME")
    assert keryx_home() == Path.home() / ".config" / "keryx"


def test_a_plain_setting_goes_in_config_and_a_secret_in_secrets(store):
    store.set({"OPENAI_VOICE": "marin", "TWILIO_AUTH_TOKEN": "tok-123"})

    assert read_toml(store.config_path) == {"OPENAI_VOICE": "marin"}
    assert read_toml(store.secrets_path) == {"TWILIO_AUTH_TOKEN": "tok-123"}


def test_both_files_are_owner_only_in_an_owner_only_directory(store):
    os.umask(0o022)
    store.set({"OPENAI_VOICE": "marin", "OPENAI_API_KEY": "sk-1"})

    assert mode(store.home) == 0o700
    assert mode(store.config_path) == 0o600
    assert mode(store.secrets_path) == 0o600


def test_a_write_leaves_no_temporary_file_behind(store):
    store.set({"OPENAI_VOICE": "marin"})
    store.set({"OPENAI_VOICE": "cedar"})

    assert sorted(path.name for path in store.home.iterdir()) == ["config.toml"]


def test_a_failed_write_leaves_the_old_file_whole(store, monkeypatch):
    store.set({"OPENAI_VOICE": "marin"})

    def broken(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("keryx.config.files.os.replace", broken)
    with pytest.raises(OSError):
        store.set({"OPENAI_VOICE": "cedar"})

    assert read_toml(store.config_path) == {"OPENAI_VOICE": "marin"}
    assert sorted(path.name for path in store.home.iterdir()) == ["config.toml"]


def test_values_are_stored_typed_and_read_back(store):
    store.set(
        {
            "PORT": "9000",
            "SMS_ENABLED": "true",
            "AGENTS_ENABLED": "Claude, codex",
            "PROJECTS": '{"orchard": "/srv/orchard", "two words": "/srv/two"}',
        }
    )

    raw = tomllib.loads(store.config_path.read_text())
    assert raw["PORT"] == 9000 and raw["SMS_ENABLED"] is True
    assert raw["AGENTS_ENABLED"] == ["claude", "codex"]
    assert raw["PROJECTS"] == {"orchard": "/srv/orchard", "two words": "/srv/two"}
    settings = load()
    assert settings.port == 9000
    assert settings.projects == {"orchard": "/srv/orchard", "two words": "/srv/two"}


def test_setting_none_removes_a_key(store):
    store.set({"OPENAI_VOICE": "marin", "PORT": 9000})
    store.set({"OPENAI_VOICE": None})

    assert read_toml(store.config_path) == {"PORT": 9000}


def test_unset_says_which_keys_were_there(store):
    store.set({"OPENAI_VOICE": "marin"})

    assert store.unset(["openai_voice", "PORT"]) == ["OPENAI_VOICE"]
    assert store.stored() == {}


def test_a_secret_found_in_config_moves_to_secrets_when_it_is_set(store):
    write_private(store.config_path, dump_toml({"OPENAI_API_KEY": "hand-edited"}))
    assert store.secrets_in_config() == ["OPENAI_API_KEY"]

    store.set({"OPENAI_API_KEY": "sk-new"})

    assert store.secrets_in_config() == []
    assert read_toml(store.secrets_path) == {"OPENAI_API_KEY": "sk-new"}


# --- validation -----------------------------------------------------------------------


def test_an_invalid_value_is_refused_and_nothing_is_written(store):
    with pytest.raises(ConfigError, match="PORT"):
        store.set({"OPENAI_VOICE": "marin", "PORT": "eighty"})

    assert not store.config_path.exists()


def test_an_unknown_key_is_refused(store):
    with pytest.raises(ConfigError, match="no setting called NOPE"):
        store.set({"NOPE": "1"})


def test_the_pin_is_never_a_stored_setting(store):
    with pytest.raises(ConfigError, match="keryx setup"):
        store.set({"KERYX_PIN": "482915"})


def test_a_pin_hand_written_into_a_file_is_not_read(store, tmp_path):
    write_private(store.secrets_path, dump_toml({"KERYX_PIN": "482915"}))

    assert Settings(_env_file=None, openai_api_key="x", data_dir=tmp_path / "d").pin is None


def test_a_refused_value_is_not_quoted_back(store):
    with pytest.raises(ConfigError) as caught:
        store.set({"PORT": "sk-secret-looking"})

    assert "sk-secret-looking" not in str(caught.value)


def test_validate_reports_every_problem_at_once():
    with pytest.raises(ConfigError) as caught:
        validate({"PORT": "x", "MAX_PHONE_SESSIONS": "0"})

    assert "PORT" in str(caught.value) and "MAX_PHONE_SESSIONS" in str(caught.value)


# --- precedence -----------------------------------------------------------------------


def test_the_environment_beats_both_files_and_secrets_beat_config(store, monkeypatch):
    write_private(store.config_path, dump_toml({"OPENAI_VOICE": "from-config"}))
    write_private(store.secrets_path, dump_toml({"OPENAI_VOICE": "from-secrets"}))
    assert load().openai_voice == "from-secrets"
    assert store.source_of("OPENAI_VOICE") == FROM_SECRETS

    monkeypatch.setenv("OPENAI_VOICE", "from-env")

    assert load().openai_voice == "from-env"
    assert store.source_of("OPENAI_VOICE") == FROM_ENV


def test_a_env_in_the_working_directory_is_never_read(store):
    """A checkout is the one place a secret must never live."""
    Path(".env").write_text("OPENAI_VOICE=from-dotenv\nPORT=7000\n")

    settings = Settings(openai_api_key="x")

    assert (settings.openai_voice, settings.port) == ("", 8080)
    assert store.source_of("PORT") == FROM_DEFAULT


def test_the_code_beats_everything(store):
    store.set({"PORT": 9000})

    assert Settings(_env_file=None, openai_api_key="x", port=1234).port == 1234


def test_the_pin_file_is_a_source_of_its_own(store, settings):
    assert store.source_of("KERYX_PIN", settings) == FROM_DEFAULT
    write_enrolled_pin(settings.config_dir, "482915")

    assert store.source_of("KERYX_PIN", settings) == FROM_PIN_FILE


def test_a_config_file_that_does_not_parse_says_so(store):
    store.home.mkdir(parents=True)
    store.config_path.write_text("PORT = = 1\n")

    with pytest.raises(ConfigFileError, match="does not parse"):
        load()


def test_a_config_file_that_cannot_be_opened_says_so(tmp_path, monkeypatch):
    """`PermissionError`, `IsADirectoryError` and friends become `ConfigFileError` too,
    named by the path and the OS error's `strerror` — never a traceback, and never the
    file's own content (there is none to leak: the open never got that far)."""
    path = tmp_path / "config.toml"
    layer = _TomlLayer(Settings, path)
    monkeypatch.setattr(
        "keryx.config.settings.read_toml",
        lambda _path: (_ for _ in ()).throw(PermissionError(13, "Permission denied")),
    )

    with pytest.raises(ConfigFileError, match=re.escape(str(path))) as error:
        layer()

    assert "Permission denied" in str(error.value)


def test_an_unparseable_config_file_still_says_does_not_parse(tmp_path, monkeypatch):
    """The existing behaviour for a file that is there but not valid TOML is unchanged:
    only a read failure (an `OSError`) gets the new wording above."""
    path = tmp_path / "config.toml"
    path.write_text("PORT = = 1\n")
    layer = _TomlLayer(Settings, path)

    with pytest.raises(ConfigFileError, match="does not parse"):
        layer()


# --- service permissions --------------------------------------------------------------


def test_the_service_may_write_a_service_writable_key(store):
    store.set({"OPENAI_VOICE": "marin"}, actor="service")

    assert store.stored() == {"OPENAI_VOICE": "marin"}


def test_the_service_may_not_write_a_key_nobody_unlocked(store):
    with pytest.raises(ConfigError, match="not unlocked"):
        store.set({"PROJECTS_ROOT": "/tmp"}, actor="service")


def test_the_service_may_not_write_a_protected_key_even_unlocked_by_hand(store):
    write_private(
        store.config_path, dump_toml({"service_writable": {"ALLOWED_CALLERS": True}})
    )

    with pytest.raises(ConfigError, match="protected"):
        store.set({"ALLOWED_CALLERS": "+15550000000"}, actor="service")


def test_lock_and_unlock_are_the_owners_override(store):
    store.lock("OPENAI_VOICE")
    with pytest.raises(ConfigError):
        store.set({"OPENAI_VOICE": "marin"}, actor="service")

    store.unlock("PROJECTS_ROOT")
    store.set({"PROJECTS_ROOT": "/srv"}, actor="service")

    assert store.overrides() == {"OPENAI_VOICE": False, "PROJECTS_ROOT": True}


@pytest.mark.parametrize("key", ["OPENAI_API_KEY", "ALLOWED_CALLERS", "PIN_LOCKOUT_MINUTES"])
def test_a_protected_key_cannot_be_unlocked(store, key):
    with pytest.raises(ConfigError, match="protected"):
        store.unlock(key)
    assert store.overrides() == {}


def test_the_service_may_switch_agents_only_among_those_enabled(store, settings):
    with pytest.raises(ConfigError, match="enabled agents"):
        store.set({"AGENT_BACKEND": "codex"}, actor="service", settings=settings)

    both = settings.model_copy(update={"agents_enabled": ["claude", "codex"]})
    store.set({"AGENT_BACKEND": "codex"}, actor="service", settings=both)


def test_walked_sections_are_remembered(store):
    store.mark_walked("google")
    store.mark_walked("phone")
    store.mark_walked("google", walked=False)

    assert store.walked_sections() == ["phone"]
    assert store.stored() == {}



# --- what the review found -------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "value"),
    [("LOG_LEVEL", "verbose"), ("MAX_CONCURRENT_TASKS", "0"), ("VAD_THRESHOLD", "7"),
     ("MAX_CALL_SECONDS", "-5"), ("PORT", "0")],
)
def test_a_value_that_would_stop_serve_is_refused(store, key, value):
    with pytest.raises(ConfigError, match=key):
        store.set({key: value}, actor="service")
    assert store.stored() == {}


@pytest.mark.parametrize("key", ["SUBAGENT_TIMEOUT_S", "MAX_CALL_SECONDS", "LOCAL_SILENCE_TIMEOUT"])
def test_the_service_may_tune_a_limit_but_never_lift_it(store, key):
    store.set({key: "120"}, actor="service")

    with pytest.raises(ConfigError, match="switch .* off"):
        store.set({key: "0"}, actor="service")
    store.set({key: "0"})  # the owner may


@pytest.mark.parametrize("key", ["SUBAGENT_TIMEOUT_S", "MAX_CALL_SECONDS", "LOCAL_SILENCE_TIMEOUT"])
def test_the_service_may_not_lift_a_limit_by_setting_it_huge(store, key):
    with pytest.raises(ConfigError, match="ten times"):
        store.set({key: "1e12"}, actor="service")
    assert store.stored() == {}
    store.set({key: "1e12"})  # the owner may


def test_the_service_names_an_agent_in_any_case(store, settings):
    both = settings.model_copy(update={"agents_enabled": ["claude", "codex"]})

    store.set({"AGENT_BACKEND": " Codex "}, actor="service", settings=both)

    assert store.stored()["AGENT_BACKEND"] == "codex"

# --- a renamed setting ------------------------------------------------------------------

#: Each rename of 2026-10-07, the old name first: read for a release, never created.
RENAMES = [("SUBAGENT_MODEL", "CLAUDE_MODEL", "claude-sonnet-5"),
           ("LLM_SERVER_MODEL", "AGENT_SERVER_MODEL", "qwen3-coder-30b-a3b"),
           ("LLM_SERVER_PORT", "AGENT_SERVER_PORT", 8099)]


@pytest.mark.parametrize(("old", "new", "value"), RENAMES)
def test_a_setting_set_under_its_old_name_is_stored_under_the_new_one(store, old, new, value):
    assert store.set({old: value}) == {new: value}

    assert read_toml(store.config_path) == {new: value}


@pytest.mark.parametrize(("old", "new", "value"), RENAMES)
def test_a_store_that_still_has_the_old_name_keeps_working(store, old, new, value):
    write_private(store.config_path, dump_toml({old: value}, ""))

    settings = load()

    assert getattr(settings, field_for(new)) == value
    assert store.source_of(old) == store.source_of(new) == "config.toml"


def _stale(value):
    return {int: 8098, bool: False}.get(type(value), "/srv/stale" if str(value).startswith("/")
                                        else "stale")


@pytest.mark.parametrize(("old", "new", "value"), RENAMES)
def test_an_old_name_already_stored_is_kept_in_step_with_the_new_one(store, old, new, value):
    """An older build running behind reads only the old name: it must see the new value,
    and an unset must not leave it holding the stale one."""
    write_private(store.config_path, dump_toml({old: _stale(value)}, ""))

    store.set({new: value})
    assert read_toml(store.config_path) == {old: value, new: value}

    store.unset([new])
    assert read_toml(store.config_path) == {}
    assert store.source_of(new) == FROM_DEFAULT


@pytest.mark.parametrize(("old", "new", "value"), RENAMES)
def test_a_store_without_the_old_name_never_gains_it(store, old, new, value):
    store.set({new: value})
    store.set({old: value})
    store.unset([old])
    store.set({new: value})

    assert read_toml(store.config_path) == {new: value}


@pytest.mark.parametrize(("old", "new", "writable"), [
    ("SUBAGENT_MODEL", "CLAUDE_MODEL", False),  # a lock: CLAUDE_MODEL is writable by default
    ("LLM_SERVER_MODEL", "AGENT_SERVER_MODEL", True),  # an unlock: it is not
])
def test_an_override_under_an_old_name_still_holds(store, old, new, writable):
    write_private(store.config_path, dump_toml({"service_writable": {old: writable}}, ""))

    assert store.overrides() == {new: writable}
    assert permissions.service_writable(new, store.overrides()) is writable
    if writable:
        store.set({new: "qwen3-coder-30b-a3b"}, actor="service")
    else:
        with pytest.raises(ConfigError, match="has not unlocked"):
            store.set({new: "claude-sonnet-5"}, actor="service")


def test_the_current_names_override_wins_over_the_old_ones(store):
    write_private(store.config_path, dump_toml({"service_writable": {
        "CLAUDE_MODEL": True, "SUBAGENT_MODEL": False}}, ""))

    assert store.overrides() == {"CLAUDE_MODEL": True}


def test_an_override_is_written_under_the_new_name_and_an_old_entry_kept_in_step(store):
    write_private(store.config_path, dump_toml({"service_writable": {
        "SUBAGENT_MODEL": False}}, ""))

    store.unlock("CLAUDE_MODEL")
    assert read_toml(store.config_path)["service_writable"] == {
        "SUBAGENT_MODEL": True, "CLAUDE_MODEL": True}

    store.lock("SUBAGENT_MODEL")  # either name, the same rule
    assert read_toml(store.config_path)["service_writable"] == {
        "SUBAGENT_MODEL": False, "CLAUDE_MODEL": False}


def test_an_override_never_creates_an_old_name(store):
    store.lock("CLAUDE_MODEL")

    assert read_toml(store.config_path)["service_writable"] == {"CLAUDE_MODEL": False}


# --- the Slack tokens -----------------------------------------------------------------


def test_every_slack_token_is_a_secret_in_the_secrets_file(store):
    tokens = {"work": {"bot": "xoxb-w", "app": "xapp-w"}, "lab": {"bot": "xoxb-l"}}

    store.set({"SLACK_APP_TOKEN": "xapp-1", "SLACK_USER_TOKEN": "xoxp-1",
               "SLACK_WORKSPACE_TOKENS": tokens})

    # The table is one line of JSON: a shape a build from before it writes back untouched.
    assert read_toml(store.secrets_path) == {
        "SLACK_APP_TOKEN": "xapp-1", "SLACK_USER_TOKEN": "xoxp-1",
        "SLACK_WORKSPACE_TOKENS": json.dumps(tokens, sort_keys=True),
    }
    assert "SLACK" not in store.config_path.read_text() if store.config_path.exists() else True
    settings = load()
    assert settings.slack_workspace_tokens == tokens
    assert (settings.slack_app_token, settings.slack_user_token) == ("xapp-1", "xoxp-1")
    assert "xoxb-w" not in repr(settings) and "xapp-1" not in repr(settings)
    rows = {row["key"]: row for row in store.describe(settings)}
    for key in ("SLACK_APP_TOKEN", "SLACK_USER_TOKEN", "SLACK_WORKSPACE_TOKENS"):
        assert rows[key]["secret"] and rows[key]["protected"] and rows[key]["value"] is None


def test_the_service_may_never_write_a_slack_token(store):
    for values in ({"SLACK_APP_TOKEN": "xapp-1"}, {"SLACK_USER_TOKEN": "xoxp-1"},
                   {"SLACK_WORKSPACE_TOKENS": {"work": {"bot": "xoxb-w"}}}):
        with pytest.raises(ConfigError, match="it is protected"):
            store.set(values, actor="service")
    with pytest.raises(ConfigError, match="protected"):
        store.unlock("SLACK_WORKSPACE_TOKENS")


@pytest.mark.parametrize(
    "tokens",
    [
        {"default": {"app": "xapp-1"}},
        {"Work Space": {"bot": "xoxb-1"}},
        {"work": {"robot": "xoxb-1"}},
        {"work": {"bot": "  "}},
    ],
)
def test_workspace_tokens_of_the_wrong_shape_are_refused_without_repeating_one(store, tokens):
    with pytest.raises(ConfigError) as refused:
        store.set({"SLACK_WORKSPACE_TOKENS": tokens})

    assert "SLACK_WORKSPACE_TOKENS" in str(refused.value)
    assert "xoxb-1" not in str(refused.value) and "xapp-1" not in str(refused.value)
    assert not store.secrets_path.exists()


def test_workspace_tokens_may_come_from_the_environment_as_json(monkeypatch):
    monkeypatch.setenv("SLACK_WORKSPACE_TOKENS", '{"work": {"bot": "xoxb-env"}}')

    assert load().slack_workspace_tokens == {"work": {"bot": "xoxb-env"}}


def _older_dump_toml(data: dict) -> str:
    """`dump_toml` as the build before the workspace tokens had it, kept here to play the
    part of an older worktree writing the same `secrets.toml`."""
    from keryx.config.files import _toml_string, toml_key

    def value(item):
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, int | float):
            return repr(item)
        if isinstance(item, list | tuple):
            return "[" + ", ".join(value(each) for each in item) + "]"
        return _toml_string(str(item))

    tables = {key: item for key, item in data.items() if isinstance(item, dict)}
    lines = [f"{toml_key(key)} = {value(item)}" for key, item in data.items()
             if key not in tables]
    for name, table in tables.items():
        lines += ["", f"[{toml_key(name)}]"]
        lines += [f"{toml_key(key)} = {value(item)}" for key, item in table.items()]
    return "\n".join(lines).strip("\n") + "\n"


def test_an_older_build_saving_any_secret_leaves_the_workspace_tokens_as_they_were(store):
    """This machine runs several worktrees against one `KERYX_HOME`. A build from before
    the setting reads the file, changes one key and writes it all back: the tokens of a
    further workspace must come through that, and the newer build must still start."""
    tokens = {"work": {"bot": "xoxb-w", "app": "xapp-w"}}
    store.set({"SLACK_BOT_TOKEN": "xoxb-1", "SLACK_WORKSPACE_TOKENS": tokens})

    older = read_toml(store.secrets_path)
    older["TWILIO_AUTH_TOKEN"] = "tok-123"
    write_private(store.secrets_path, _older_dump_toml(older))

    assert load().slack_workspace_tokens == tokens
    assert load().twilio_auth_token == "tok-123"


def test_emptying_the_workspace_tokens_removes_the_line(store):
    store.set({"SLACK_WORKSPACE_TOKENS": {"work": {"bot": "xoxb-w"}}})

    store.set({"SLACK_WORKSPACE_TOKENS": {}})

    assert "SLACK_WORKSPACE_TOKENS" not in read_toml(store.secrets_path)
    assert load().slack_workspace_tokens == {}


def test_workspace_tokens_somebody_wrote_as_a_table_by_hand_are_still_read(store):
    store.home.mkdir(parents=True, exist_ok=True)
    write_private(store.secrets_path, '[SLACK_WORKSPACE_TOKENS.work]\nbot = "xoxb-w"\n')

    assert load().slack_workspace_tokens == {"work": {"bot": "xoxb-w"}}
    # And the next write puts them in the shape every build carries through.
    store.set({"SLACK_APP_TOKEN": "xapp-1"})
    assert read_toml(store.secrets_path)["SLACK_WORKSPACE_TOKENS"] == (
        '{"work": {"bot": "xoxb-w"}}'
    )
