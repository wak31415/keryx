"""The checks behind `keryx doctor`: is this machine actually able to run Keryx?

`run_doctor_checks` is a pure function over `Settings` (plus the filesystem, `PATH`, the
configuration store and, when one is handed in, a Twilio client) returning a list of
`Check`s, so the CLI is left with printing and an exit code.

Each check belongs to a `section`, named after the `keryx setup` section that would fix
it, so the wizard can read this list to decide what is left to do. And each one that is
not fine is one of two kinds: **missing** (`unset`: nothing is configured yet, which setup
fills in) or **failed** (something is configured and does not work).

Severity: a `hard` failure means Keryx will not work and `doctor` exits non-zero; a
`soft` one is a warning (no mic on this machine, no PIN, no Google) that merely narrows what
Keryx can do. The last few checks are about what Keryx knows and offers rather than
whether it runs — the owner's name, the memory, the projects root, and which plugins are on
and whether each loads — so somebody who did not write it can find out why a tool is missing
without reading the source. The `security` ones look at where
secrets live and who can read them; `keryx doctor --fix` tightens a mode and does nothing
else.
"""

import os
import re
import shutil
import stat
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from keryx import fixes, plugins
from keryx.agents.registry import (
    BACKENDS,
    auth_status,
    cli_path,
    install_hint,
    installed,
)
from keryx.agents.registry import harness as agent_harness
from keryx.child_env import redact_known
from keryx.config import (
    DATA_DIR_MODE,
    DATA_FILE_MODE,
    OWNER_FALLBACK,
    PIN_FROM_ENV,
    PIN_FROM_FILE,
    Settings,
    env_var_name,
    field_for,
    field_title,
    pin_file,
)
from keryx.config.permissions import is_protected
from keryx.config.settings import env_var_names, is_secret
from keryx.config.store import ConfigStore
from keryx.continuity.memory import memory_path, read_memory
from keryx.endpoints import Endpoint, Probe, probe, warnings
from keryx.install import Install, how_installed
from keryx.integrations import google
from keryx.integrations.gmail import legacy_token_path
from keryx.issues import GH_INSTALL_URL, SKILL, gh_status
from keryx.localmodels import catalog, runtimes, servers
from keryx.localmodels import voice as local_voice
from keryx.localmodels.server import OLLAMA_URL
from keryx.logging_util import mask_number
from keryx.realtime.openai import realtime_problem
from keryx.restart.service import (
    candidate_target,
    is_present,
    is_stopped,
    resolve_target,
)

Severity = Literal["hard", "soft"]

#: The file `doctor` writes and deletes to prove `data_dir` is writable.
WRITE_PROBE_NAME = ".doctor-write-probe"

MARKERS = {"ok": "✅", "hard": "❌", "soft": "⚠️", "optional": "○ "}

PLATFORM = sys.platform


def tunnel_binaries() -> tuple[str, ...]:
    """The tunnels that can put `/twilio/*` in front of Twilio, best first. On macOS ngrok
    alone, since it is what `keryx service install` runs there. On Linux that is Cloudflare
    Tunnel; ngrok still counts, so a dev machine set up before the move passes."""
    return ("ngrok",) if PLATFORM == "darwin" else ("cloudflared", "ngrok")

#: What gives a terminal's text away — a command, a prompt, a traceback — which nothing the
#: Mac app shows may hold (`app_facing`).
SHELL_TEXT = ("`", "keryx ", "claude ", "brew ", "uv ", "scripts/", "$ ", "/login",
              "Traceback")
#: A path on this machine: a word that starts at the root, or at home.
_PATH = re.compile(r"(?:^|[\s(\[\"'])~?/(?!/)\S")

#: The webhook paths Twilio must be pointed at, under `https://PUBLIC_HOST`.
VOICE_PATH = "/twilio/voice"
STATUS_PATH = "/twilio/status"


@dataclass(frozen=True)
class Check:
    """One diagnostic: what was looked at, whether it is fine, and what was found."""

    name: str
    ok: bool
    detail: str = ""
    severity: Severity = "hard"
    #: The `keryx setup` section that would fix it (`wizard.SECTIONS`), or a label of its own.
    section: str = "service"
    #: Not fine because nothing is configured yet, rather than because something configured
    #: does not work.
    unset: bool = False
    #: Not fine because what it asks did not answer this time (Twilio unreachable): it says
    #: nothing either way about the setup, so it holds no section or setup step back.
    unknown: bool = False
    #: What a terminal adds to `detail`: the command that mends it, or where the thing is on
    #: disk. `detail` is written for a person at the Mac app — no command, no path, no
    #: traceback — and `keryx doctor` prints the two together (`text`).
    hint: str | None = None
    #: What the Mac app can do about it, as one of `keryx.fixes`' ids; None when it can do
    #: nothing, or nothing is wrong.
    fix: str | None = None

    @property
    def state(self) -> str:
        """`ok`, `missing` or `failed` — what `--json` and the wizard read."""
        return "ok" if self.ok else ("missing" if self.unset else "failed")

    @property
    def text(self) -> str:
        """The detail with the terminal's hint after it: what `keryx doctor` prints."""
        if self.hint and self.detail:
            return f"{self.detail} — {self.hint}"
        return self.detail or self.hint or ""

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "state": self.state, "title": check_title(self.name)}


#: Check names too terse to read beside the settings' titles, as the Overview shows them.
CHECK_TITLES = {
    "data dir writable": "Data folder writable",
    "data dir private": "Data folder private",
    "outside git": "Settings outside Git",
    "config.toml": "Settings file",
}


def app_facing(text: str) -> bool:
    """Whether `text` is fit for the Mac app: no command, no traceback, no path. What a
    check's `detail` and the setup plan's `why` must be; a terminal's goes in `hint`."""
    return not any(shell in text for shell in SHELL_TEXT) and not _PATH.search(text)


def check_title(name: str) -> str:
    """What `--json` calls a check where a person reads it (the Mac app's Overview).

    In order: a check named by a setting's key (`OPENAI_API_KEY`, or an older name for one)
    takes that setting's title, and one named by a plugin the plugin's; then
    `CHECK_TITLES`; any other is its name with the first letter capitalised, unless it holds
    a `.` or a `_` — a file or an identifier, left as written. Only a key in capitals counts
    as a setting's, so a check that happened to be called `port` would not be one.
    """
    field = field_for(name) if name == name.upper() else None
    if field is not None:
        return field_title(field)
    if name in plugins.PLUGINS:
        return plugins.PLUGINS[name].title
    if name in CHECK_TITLES:
        return CHECK_TITLES[name]
    if "." in name or "_" in name:
        return name
    return name[:1].upper() + name[1:]


@dataclass(frozen=True)
class EndpointReach:
    """The two reads `doctor` makes of a model server, over the network: the model list, and
    a Realtime session opened and closed. Only `keryx doctor` hands one in; the wizard, which
    reads these checks on every screen, stays off the network."""

    models: Callable[[Endpoint], Probe] = probe
    realtime: Callable[[Endpoint], str | None] = realtime_problem


def format_check(check: Check) -> str:
    """One printable line: a marker, the check's name, and the detail and hint behind it."""
    if check.ok:
        marker = MARKERS["ok"]
    elif check.unset and check.severity == "soft":
        marker = MARKERS["optional"]
    else:
        marker = MARKERS[check.severity]
    return f"{marker}  {check.name}: {check.text}" if check.text else f"{marker}  {check.name}"


def has_hard_failure(checks: list[Check]) -> bool:
    """True when something failed that stops Keryx from working at all."""
    return any(not check.ok and check.severity == "hard" for check in checks)


def run_doctor_checks(
    settings: Settings,
    *,
    config_problems: Mapping[str, str] | None = None,
    store: ConfigStore | None = None,
    twilio: Any | None = None,
    reach: EndpointReach | None = None,
) -> list[Check]:
    """Every check, in the order they are printed. Never raises: problems come back as checks.

    `config_problems` maps a `Settings` field name to why its configured value was refused,
    for the fields the CLI had to replace to load at all (see `cli.DOCTOR_FALLBACKS`).
    Without it a rejected value is indistinguishable from an unset one. `twilio` is a
    `notify.twilio_out.TwilioAdmin`; without one the webhook is not looked at, and without
    `reach` no model server is asked anything.
    """
    problems = config_problems or {}
    store = store or ConfigStore()
    checks = [
        _config_check(store),
        *_voice_checks(settings),
        _agent_config_check(settings),
        *_agent_checks(settings),
        _local_overview_check(settings),
        *_local_server_checks(settings),
        *endpoint_checks(settings, reach),
        _twilio_check(settings),
        _signature_check(settings),
        _public_host_check(settings),
        _tunnel_check(),
    ]
    if twilio is not None:
        checks.append(_webhook_check(settings, twilio))
    checks += [
        _allowed_callers_check(settings),
        _pin_check(settings, problems.get("pin")),
        _owner_name_check(settings),
        service_manager_check(settings),
        _data_dir_check(settings),
        _data_dir_privacy_check(settings),
        _file_modes_check(settings, store),
        _git_check(settings, store),
        _secrets_in_config_check(store),
        _unlocked_check(store),
        google_check(settings),
        _memory_check(settings),
        _projects_root_check(settings),
        *plugin_checks(settings),
        _old_names_check(store),
        _issues_check(settings),
    ]
    return checks


# --- configuration ---------------------------------------------------------


def _config_check(store: ConfigStore) -> Check:
    """Where the configuration lives."""
    if store.config_path.is_file():
        return Check("configuration", True, "saved", severity="soft", section="settings",
                     hint=str(store.config_path))
    return Check("configuration", True, "nothing saved yet", severity="soft",
                 section="settings", hint=str(store.home))


def _voice_checks(settings: Settings) -> list[Check]:
    """Where a call's voice goes, and the OpenAI key it may or may not need.

    With the voice on OpenAI (`Settings.voice_mode`) the key is the voice, and Keryx cannot
    take a call without it. With a voice server of the owner's own it buys only the voice
    model's `web_search`, so its absence is a warning.
    """
    key = settings.openai_key
    if settings.voice_mode == "openai":
        if key is None:
            return [
                Check(
                    "OPENAI_API_KEY",
                    False,
                    "not set — the voice session cannot start",
                    section="voice",
                    unset=True,
                    fix=fixes.secret("OPENAI_API_KEY"),
                )
            ]
        return [Check("OPENAI_API_KEY", True, "set", section="voice")]
    voice = settings.voice_endpoint
    needs = local_voice.needs(settings) if settings.voice_mode == "here" else None
    if voice is None:
        checks = [Check("voice", False, "no voice server address", section="voice",
                        hint=settings.voice_refusal(), unset=True,
                        fix=fixes.setting("VOICE_BASE_URL"))]
    elif needs == local_voice.NEEDS_WORDS:
        # Shared with a local agent that has no model: the voice unit could never start.
        checks = [Check("voice", False, "The voice here uses the local agent's model, and "
                        "the local agent has no model yet.", section="voice",
                        hint=local_voice.NO_WORDS_HINT, unset=True, fix="models:choose")]
    elif needs is not None:
        checks = [_no_words_check(settings, settings.voice_llm_refusal()
                                  or local_voice.NO_VOICE_LLM_HINT)]
    else:
        checks = [Check("voice", True, f"your own server at {voice.base_url}", section="voice")]
    if settings.voice_mode == "server":
        checks.append(_server_voice_check(settings))
    if key is None:
        checks.append(Check("OPENAI_API_KEY", False, "not set — calls have no web_search",
                            severity="soft", section="voice", unset=True,
                            fix=fixes.secret("OPENAI_API_KEY")))
    else:
        checks.append(Check("OPENAI_API_KEY", True, "set, for web_search", severity="soft",
                            section="voice"))
    return checks


def _no_words_check(settings: Settings, refusal: str) -> Check:
    """The voice here with no setting for its words (`Settings.voice_llm_refusal`), which
    `keryx serve` refuses: a model of its own still to choose, or a server elsewhere still
    to name, or its model there."""
    if settings.voice_llm == "here":
        detail, fix = "the voice LLM has no model chosen", "voice:llm"
    elif not settings.voice_llm_base_url:
        detail = "the voice LLM has no server address"
        fix = fixes.setting("VOICE_LLM_BASE_URL")
    else:
        detail = "the voice LLM has no model named on its server"
        fix = fixes.setting("VOICE_LLM_MODEL")
    return Check("voice", False, detail, section="voice", hint=refusal, unset=True, fix=fix)


def _server_voice_check(settings: Settings) -> Check:
    """The voice a server elsewhere is sent: `VOICE_SERVER_VOICE` when it was set, else
    `OPENAI_VOICE`, read for `server` for one release only (`Settings.voice`) — a soft
    warning while that is what it is sent."""
    name = "voice server's voice"
    if "voice_server_voice" in settings.model_fields_set:
        return Check(name, True, f"VOICE_SERVER_VOICE, {settings.voice_server_voice}",
                     severity="soft", section="settings")
    if settings.openai_voice:
        return Check(name, False, "the voice server elsewhere is sent OPENAI_VOICE, which a "
                     "later release stops sending to it: set VOICE_SERVER_VOICE instead",
                     severity="soft", section="settings",
                     hint="`keryx config set VOICE_SERVER_VOICE …` (`keryx models list` names "
                          "Kokoro's voices)",
                     fix=fixes.setting("VOICE_SERVER_VOICE"))
    return Check(name, True, "its own: none is sent", severity="soft", section="settings")


def _agent_config_check(settings: Settings) -> Check:
    """`AGENT_BACKEND` among `AGENTS_ENABLED`, which `keryx serve` refuses to start without."""
    refusal = settings.agent_refusal()
    if refusal is not None:
        detail, _, hint = refusal.partition(" — ")
        if settings.agents_enabled and settings.agent_backend not in settings.agents_enabled:
            fix = fixes.setting("AGENTS_ENABLED")
        elif installed(settings.agent_backend, settings):
            fix = "models:choose"  # the local agent with no server: choosing a model sets one
        else:
            fix = fixes.setting("AGENT_BACKEND")  # another agent; installing one is a terminal's
        return Check("coding agents", False, detail, section="agents", hint=hint or None,
                     fix=fix)
    enabled = ", ".join(settings.enabled_agents)
    return Check(
        "coding agents",
        True,
        f"{settings.agent_backend} by default; enabled: {enabled}",
        section="agents",
    )


def _agent_checks(settings: Settings) -> list[Check]:
    """Per enabled agent: is its CLI installed, and which credential will it run on?

    Hard for the default agent — every task nobody named an agent for goes to it — and
    soft for the rest, which only narrow what can be asked for by name. The stored-login
    probe is a heuristic (an odd Keychain setup could hide a working Claude login), and
    `keryx auth status --smoke` is the test that actually runs one. The `local` agent's
    CLI is its harness's, and its "credential" is the address of its server.
    """
    checks = []
    for name in settings.enabled_agents:
        spec = BACKENDS[name]
        severity: Severity = "hard" if name == settings.agent_backend else "soft"
        label = f"{spec.label} agent" + (" (default)" if name == settings.agent_backend else "")
        section = "local" if spec.harness is not None else "agents"
        if not installed(name, settings):
            checks.append(
                Check(
                    label,
                    False,
                    "not installed",
                    severity=severity,
                    section=section,
                    unset=True,
                    hint=install_hint(name, settings),
                )
            )
            continue
        cli = cli_path(name, settings)
        harness = BACKENDS[agent_harness(name, settings)]
        if cli is None:
            checks.append(Check(label, False, f"the {harness.name} program is missing",
                                severity=severity, section=section,
                                hint=install_hint(name, settings)))
            continue
        status = auth_status(name, settings)
        # A credential that is not there says so, then what to run: the terminal's half.
        login = status.detail.partition(" — ")[2] or status.detail
        version = harness.cli_version()
        where = f"{cli} ({version})" if version else cli
        if spec.harness is not None:
            # Its "credential" is its server's address, which is no secret and no path.
            checks.append(Check(label, status.ready,
                                f"in {harness.label}; {status.detail}" if status.ready
                                else "no server set", severity=severity, section=section,
                                unset=not status.ready,
                                hint=None if status.ready else login,
                                fix=None if status.ready else "models:choose"))
            continue
        checks.append(
            Check(
                label,
                status.ready,
                status.detail if status.ready else "not signed in",
                severity=severity,
                section=section,
                unset=not status.ready,
                hint=where if status.ready else login,
                fix=None if status.ready else fixes.signin(name),
            )
        )
    return checks


def _local_overview_check(settings: Settings) -> Check:
    """Optional, and what the Local models section is for: is anything on your own hardware?"""
    parts = []
    voice = settings.voice_endpoint if settings.voice_mode != "openai" else None
    if voice is not None:
        parts.append(f"voice at {voice.base_url}")
    if settings.local_agent_endpoint is not None:
        parts.append(f"agent {settings.local_agent_model or '?'} at "
                     f"{settings.local_agent_endpoint.base_url}")
    if not parts:
        return Check("local models", True, "none (optional) — the voice and the agent can run "
                     "on your own hardware", severity="soft", section="local",
                     hint="`keryx setup` sets them up")
    return Check("local models", True, "; ".join(parts), severity="soft", section="local")


def _local_server_checks(settings: Settings) -> list[Check]:
    """The servers `keryx setup` runs here: the model on disk and the programs installed."""
    checks = []
    if settings.agent_server_model:
        severity: Severity = "hard" if settings.agent_backend == "local" else "soft"
        try:
            alias, path, _context = servers.llm_model(settings)
        except servers.ServerConfigError as error:
            checks.append(Check("model server", False, "the chosen model is not on disk",
                                severity=severity, section="local", hint=str(error),
                                fix="models:choose"))
        else:
            if runtimes.llama_server(settings.cache_dir) is None:
                checks.append(Check("model server", False, "llama-server is not installed",
                                    severity=severity, section="local",
                                    hint="`keryx models start` or `keryx setup` installs it",
                                    fix="models:start"))
            else:
                checks.append(Check("model server", True, f"{alias}, on disk",
                                    severity=severity, section="local", hint=str(path)))
    if (settings.voice_mode == "here" and settings.voice_llm == "here"
            and settings.voice_llm_model):
        checks.append(_voice_llm_model_check(settings))
    if settings.voice_mode == "here":
        found = runtimes.speech_to_speech()
        if found is None:
            checks.append(Check("voice server program", False,
                                "speech-to-speech is not installed", section="local",
                                hint="`keryx voice use here` or `keryx setup` installs it",
                                fix="voice:here"))
        else:
            checks.append(Check("voice server program", True, "speech-to-speech is installed",
                                section="local", hint=found))
    return checks


def _voice_llm_model_check(settings: Settings) -> Check:
    """The voice's own model on disk and llama.cpp here to serve it (`VOICE_LLM=here`): what
    `keryx models start --voice-llm` needs. Never asked over the network; whether its server
    answers is `endpoint_checks`'."""
    name = "voice LLM model"
    entry = catalog.by_key(settings.voice_llm_model or "")
    title = entry.title if entry is not None else "a GGUF file of your own"
    try:
        _alias, path, _context = servers.voice_llm_model(settings)
    except servers.ServerConfigError as error:
        return Check(name, False, "the voice's own model is not on disk", section="local",
                     hint=f"{error} — `keryx voice llm here {settings.voice_llm_model}` "
                          "downloads it", fix="voice:llm")
    if runtimes.llama_server(settings.cache_dir) is None:
        return Check(name, False, "llama-server is not installed to serve the voice's model",
                     section="local",
                     hint="`keryx models start --voice-llm` installs it", fix="voice:llm")
    return Check(name, True, f"{title}, on disk", section="local", hint=str(path))


def endpoint_checks(settings: Settings, reach: EndpointReach | None = None) -> list[Check]:
    """A voice server and a local agent's server: where they are, and, given `reach`,
    whether they answer.

    Where each is only ever warns (`endpoints.warnings`): a public address with no key may
    be behind a firewall nobody can see from here. Whether it answers is hard for whatever
    a call or the default agent cannot do without.
    """
    checks: list[Check] = []
    voice = settings.voice_endpoint if settings.voice_mode != "openai" else None
    if voice is not None:
        checks += [
            Check("voice server", False, warning, severity="soft", section="local",
                  fix=_warning_fix(warning, "VOICE_BASE_URL", "VOICE_API_KEY"))
            for warning in warnings(voice, carries_voice=True)
        ]
        if reach is not None:
            problem = reach.realtime(voice)
            if problem is None:
                checks.append(Check("voice server", True,
                                    f"{voice.base_url} opens a Realtime session",
                                    section="local"))
            else:
                # Its own words go to the terminal: a server's error can be a traceback.
                here = settings.voice_mode == "here"
                checks.append(Check("voice server", False,
                                    f"{voice.host} did not open a Realtime session",
                                    section="local", hint=problem,
                                    fix="voice:here" if here
                                    else fixes.setting("VOICE_BASE_URL")))
    checks += _voice_llm_checks(settings, reach)
    agent = settings.local_agent_endpoint
    if agent is None:
        return checks
    severity: Severity = "hard" if settings.agent_backend == "local" else "soft"
    name = "local agent server"
    checks += [
        Check(name, False, warning, severity="soft", section="local",
              fix=_warning_fix(warning, "LOCAL_AGENT_BASE_URL", "LOCAL_AGENT_API_KEY"))
        for warning in warnings(agent)
    ]
    # A server Keryx runs here is started from the app; one elsewhere is only an address.
    ours = agent.base_url in (f"http://{servers.HOST}:{settings.agent_server_port}/v1",
                              f"{OLLAMA_URL}/v1")
    model_fix = "models:choose" if ours else fixes.setting("LOCAL_AGENT_MODEL")
    if reach is None:
        if not agent.model:
            checks.append(Check(name, False, "LOCAL_AGENT_MODEL is not set",
                                severity=severity, section="local", unset=True, fix=model_fix))
        return checks
    found = reach.models(agent)
    listed = ", ".join(found.models[:6]) + (", …" if len(found.models) > 6 else "")
    if not found.ok:
        checks.append(Check(name, False, found.problem or "no answer", severity=severity,
                            section="local", fix="models:start" if ours
                            else fixes.setting("LOCAL_AGENT_BASE_URL")))
    elif not agent.model:
        checks.append(Check(name, False, f"LOCAL_AGENT_MODEL is not set — it serves {listed}",
                            severity=severity, section="local", unset=True, fix=model_fix))
    elif found.models and agent.model not in found.models:
        checks.append(Check(name, False, f"{agent.model} is not one it serves ({listed})",
                            severity=severity, section="local",
                            fix="models:start" if ours else model_fix))
    else:
        checks.append(Check(name, True, f"{agent.base_url} serves {agent.model}",
                            severity=severity, section="local"))
    return checks


def _voice_llm_checks(settings: Settings, reach: EndpointReach | None) -> list[Check]:
    """The voice LLM of a voice here, when its words are not the local agent's (that one is
    "local agent server"): where it is (`endpoints.warnings`, for one elsewhere), and, given
    `reach`, whether it answers serving its model. Hard: a voice with no words answers a
    call with silence. Its own server here is brought up from the app (`voice:llm`); one
    elsewhere is readdressed."""
    if (settings.voice_mode != "here" or settings.voice_llm == "shared"
            or settings.voice_llm_refusal() is not None):
        return []
    words = settings.voice_llm_endpoint
    assert words is not None  # named, or refused above
    name, own = "voice LLM server", settings.voice_llm == "here"
    checks = [] if own else [
        Check(name, False, warning, severity="soft", section="local",
              fix=_warning_fix(warning, "VOICE_LLM_BASE_URL", "VOICE_LLM_API_KEY"))
        for warning in warnings(words)
    ]
    if reach is None:
        return checks
    found = reach.models(words)
    listed = ", ".join(found.models[:6]) + (", …" if len(found.models) > 6 else "")
    if not found.ok:
        checks.append(Check(
            name, False, "the voice's own server here is not answering" if own
            else "the voice LLM's server is not answering", section="local",
            hint=redact_known(found.problem or "no answer", settings),
            fix="voice:llm" if own else fixes.setting("VOICE_LLM_BASE_URL")))
    elif found.models and words.model not in found.models:
        checks.append(Check(
            name, False, "it does not serve the voice's model", section="local",
            hint=redact_known(f"{words.model} is not one of {listed}", settings),
            fix="voice:llm" if own else fixes.setting("VOICE_LLM_MODEL")))
    else:
        checks.append(Check(name, True, f"{words.base_url} answers, serving the voice's model",
                            section="local", hint=words.model))
    return checks


def _warning_fix(warning: str, address: str, key: str) -> str:
    """What mends a warning about where a server is: its key, when it has none, else its
    address."""
    return fixes.secret(key) if "no key is set" in warning else fixes.setting(address)


def _twilio_check(settings: Settings) -> Check:
    """All three Twilio settings, naming the ones that are missing."""
    missing = [
        name
        for name, value in (
            ("TWILIO_ACCOUNT_SID", settings.twilio_account_sid),
            ("TWILIO_AUTH_TOKEN", settings.twilio_auth_token),
            ("TWILIO_NUMBER", settings.twilio_number),
        )
        if not value
    ]
    if missing:
        return Check(
            "Twilio credentials",
            False,
            f"missing {', '.join(missing)} — no phone channel",
            section="phone",
            unset=True,
            fix="phone:account",
        )
    return Check("Twilio credentials", True, mask_number(settings.twilio_number), section="phone")


def _signature_check(settings: Settings) -> Check:
    """Is every Twilio webhook signature-checked? Off behind a tunnel, `serve` refuses.

    Hard when `PUBLIC_HOST` is set, because that is exactly the configuration `keryx serve`
    will not start in; a warning without one, where it is the local-development switch it
    was meant to be.
    """
    if not settings.debug_skip_twilio_validation:
        return Check("Twilio signatures", True, "validated", section="phone")
    fix = fixes.setting("DEBUG_SKIP_TWILIO_VALIDATION")
    refusal = settings.phone_refusal()
    if refusal is not None:
        return Check("Twilio signatures", False, refusal, section="phone", fix=fix)
    return Check(
        "Twilio signatures",
        False,
        "DEBUG_SKIP_TWILIO_VALIDATION is on — for a machine nothing outside can reach",
        severity="soft",
        section="phone",
        fix=fix,
    )


def _public_host_check(settings: Settings) -> Check:
    if not settings.public_host:
        return Check(
            "PUBLIC_HOST",
            False,
            "not set — Twilio cannot reach this machine",
            section="phone",
            unset=True,
            fix="phone:tunnel",
        )
    return Check("PUBLIC_HOST", True, settings.public_host, section="phone")


def _webhook_check(settings: Settings, twilio: Any) -> Check:
    """Is the number pointed at this machine? Read-only, and soft: Twilio may be down.

    Pointed here is both webhooks, the voice URL and the status callback, compared as
    `keryx phone webhooks` compares them (`phone.matches`), so doctor, `setup plan` and the
    phone screen agree. Only asked when there is a number and a host to compare; `keryx
    setup` is what sets it, after asking.
    """
    # Late: `keryx.phone` reads this module.
    from keryx.phone import (
        BAD_HOST,
        hostname_problem,
        matches,
        refused_credentials,
        twilio_problem,
        webhook_urls,
    )

    if not (settings.twilio_number and settings.public_host):
        return Check("Twilio webhook", True, "not checked — no number or PUBLIC_HOST yet",
                     severity="soft", section="phone")
    if hostname_problem(settings.public_host):
        return Check("Twilio webhook", False, BAD_HOST, severity="soft", section="phone",
                     fix="phone:tunnel")
    want, want_status = webhook_urls(settings.public_host)
    try:
        numbers = {number.phone_number: number for number in twilio.numbers()}
    except Exception as exc:  # a warning, never a crash; by its cause: its text may quote the token
        if refused_credentials(exc):  # an answer: these credentials do not work
            return Check("Twilio webhook", False, twilio_problem(exc), severity="soft",
                         section="phone", fix="phone:account")
        return Check("Twilio webhook", False, f"could not ask Twilio: {twilio_problem(exc)}",
                     severity="soft", section="phone", unknown=True)
    number = numbers.get(settings.twilio_number)
    if number is None:
        return Check(
            "Twilio webhook",
            False,
            f"{mask_number(settings.twilio_number)} is not a number on this Twilio account",
            section="phone",
            fix="phone:account",
        )
    if not matches(number, settings.public_host):
        if (number.voice_url or "").rstrip("/") != want:
            found = f"calls go to {number.voice_url or 'nothing'}, not {want}"
        else:
            found = f"call status goes to {number.status_callback or 'nothing'}, not {want_status}"
        return Check(
            "Twilio webhook",
            False,
            found,
            severity="soft",
            section="phone",
            hint="`keryx setup` can point it here",
            fix="phone:webhooks",
        )
    return Check("Twilio webhook", True, want, severity="soft", section="phone")


def _allowed_callers_check(settings: Settings) -> Check:
    """Without an allowlist every inbound call is refused."""
    if not settings.allowed_callers:
        return Check(
            "allowed callers",
            False,
            "ALLOWED_CALLERS is empty — every call is refused",
            section="owner",
            unset=True,
            fix=fixes.setting("ALLOWED_CALLERS"),
        )
    return Check(
        "allowed callers",
        True,
        ", ".join(map(mask_number, settings.allowed_callers)),
        section="owner",
    )


def _pin_check(settings: Settings, problem: str | None = None) -> Check:
    """Where the PIN came from, or what to do about there not being one. Never the digits.

    Four states, and they are four different sentences. A malformed `KERYX_PIN` is hard:
    `keryx serve` raises on load, and `doctor` is the command whose whole job is to be
    runnable when nothing else is. No PIN at all is a warning and not a dead end — `keryx
    setup` or the first call can set one, and until then nothing of the owner's is read
    out on the phone. A PIN from the environment is simply set, and so is one in
    `KERYX_HOME/pin`, the PIN's own store. An unusable file is the one dead end left, and
    only the owner can clear it.
    """
    if problem is not None:
        return Check(
            "PIN", False, f"{env_var_name('pin')} is set but unusable — {problem}", section="owner"
        )
    if settings.pin_source == PIN_FROM_ENV:
        return Check(
            "PIN", True, "set from the environment, which wins over KERYX_HOME/pin",
            severity="soft", section="owner",
        )
    path = pin_file(settings.config_dir)
    if settings.pin_source == PIN_FROM_FILE:
        return Check(
            "PIN",
            True,
            f"set on {_enrolled_on(path)}",
            severity="soft",
            section="owner",
            hint=f"kept in {path}",
        )
    if settings.pin_enrolment_open:
        return Check(
            "PIN",
            False,
            "no PIN yet — the first call can set one, and nothing of yours is read out "
            "until then",
            severity="soft",
            section="owner",
            unset=True,
            hint="`keryx setup` sets one now",
            fix="pin",
        )
    return Check(
        "PIN",
        False,
        "the PIN file is not 6-8 digits, so there is no PIN and no call can set one",
        severity="soft",
        section="owner",
        hint=f"{path}; `keryx setup` replaces it",
        fix="pin",
    )


def _enrolled_on(path: Path) -> str:
    """The day a PIN was set, from the file's own timestamp. Never its contents."""
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
    except OSError:  # pragma: no cover - it was read moments ago
        return "an unknown date"


def _owner_name_check(settings: Settings) -> Check:
    """Warn-only: without a name the prompts say `OWNER_FALLBACK`, which still works."""
    if not settings.owner_name:
        return Check(
            "owner name",
            False,
            f'{env_var_name("owner_name")} is not set — the prompts call you "{OWNER_FALLBACK}"',
            severity="soft",
            section="owner",
            unset=True,
            fix=fixes.setting(env_var_name("owner_name")),
        )
    return Check("owner name", True, settings.owner_label, severity="soft", section="owner")


# --- the machine -----------------------------------------------------------


def _tunnel_check() -> Check:
    """Is a tunnel binary on `PATH`, and on macOS is ngrok signed in? Without either Twilio
    cannot reach this machine."""
    from keryx.phone import ngrok_signed_in

    names = tunnel_binaries()
    found = next(((name, path) for name in names if (path := shutil.which(name))), None)
    if found is None:
        return Check(
            "tunnel",
            False,
            f"the tunnel program, {names[0]}, is not installed — Twilio cannot reach "
            "this machine without one",
            section="phone",
            unset=True,
            hint=f"none of {', '.join(names)} on PATH; `brew install {names[0]}`",
            fix="phone:tunnel",
        )
    if PLATFORM == "darwin" and not ngrok_signed_in():
        return Check(
            "tunnel", False, "ngrok has no authtoken yet, so it cannot open the tunnel",
            section="phone", unset=True, fix="phone:tunnel",
            hint="`keryx phone tunnel --authtoken-stdin` saves one from "
            "https://dashboard.ngrok.com/get-started/your-authtoken")
    return Check("tunnel", True, f"{found[0]} is installed", section="phone", hint=found[1])


def service_manager_check(settings: Settings) -> Check:
    """Whether a service is installed to supervise Keryx, and what is lost when none is.

    Warn-only: running without one — `SERVICE_MANAGER=none`, no `systemctl`/`launchctl`,
    or simply no unit installed — is a supported way to run Keryx, just a narrower one.
    It is worth saying out loud because the consequence is silent: `keryx restart` and the
    voice model's `restart_service` both refuse, so a subagent that changes Keryx's own
    code has no way to make the change take effect.

    Asked from outside, like `keryx restart`: `doctor` runs in a terminal, never inside
    the unit, so the question is whether the unit is installed — not merely whether its
    manager's command is on PATH, which on Linux it nearly always is. Installed is loaded
    *or* its unit file on disk (`is_present`): a Keryx `keryx service stop` stopped is
    installed and not running, failed, and the app's answer is to start it, not install.
    """
    candidate = candidate_target(settings)
    target = (resolve_target(settings, from_outside=True, installed=is_present)
              if candidate is not None else None)
    if target is None:
        refused = "`keryx restart` and the voice's restart_service refuse"
        fix: str | None = None
        if settings.service_manager == "none":
            why, hint = "SERVICE_MANAGER is none", refused
            fix = fixes.setting("SERVICE_MANAGER")
        elif candidate is None:
            why, hint = "no service manager on this machine", refused
        else:
            why = f"{candidate.unit} is not installed"
            hint = f"`keryx service install` installs it; until then {refused}"
            fix = "service:install"
        return Check(
            "background process",
            False,
            f"{why} — Keryx cannot restart itself, and nothing restarts it if it dies",
            severity="soft",
            section="service",
            unset=True,
            hint=hint,
            fix=fix,
        )
    if is_stopped(target):
        return Check(
            "background process",
            False,
            f"{target.unit} is installed, not running — Keryx is stopped, and does not "
            "start at login until it is started again",
            severity="soft",
            section="service",
            hint="`keryx service start` starts it",
            fix="service:start",
        )
    detail = target.describe()
    if shutil.which("git") is None and how_installed() is Install.CLONE:
        # `current_version` is decoration and degrades quietly; say so once, here, rather
        # than leave someone wondering why every restart reports an unknown version.
        detail += " — but no git on PATH, so versions will report as unknown"
    return Check("background process", True, detail, severity="soft", section="service")


def _data_dir_check(settings: Settings) -> Check:
    """Can we actually write tasks, transcripts and logs where they are meant to go?"""
    path = settings.data_dir
    probe = path / WRITE_PROBE_NAME
    try:
        # `mode=` rather than `secure_dir`: `doctor` must not leave a world-readable
        # data directory behind on a machine that did not have one, and it must not quietly
        # tighten one that does — the privacy check's job is to report what is there.
        path.mkdir(mode=DATA_DIR_MODE, parents=True, exist_ok=True)
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        return Check("data dir writable", False, "Keryx cannot write to its data folder",
                     section="security", hint=f"{path}: {exc}")
    return Check("data dir writable", True, "yes", section="security", hint=str(path))


def _data_dir_privacy_check(settings: Settings) -> Check:
    """Who besides the owner can read the call transcripts.

    Warn-only: on a single-user machine a loose mode costs nothing, and refusing to run
    over it would be out of proportion. On a shared host it is the whole story —
    `calls/*.log` is every word of every call. `ensure_dirs` tightens the directory on
    every start, so a warning here means something else loosened it afterwards.
    """
    path = settings.data_dir
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as exc:
        return Check("data dir private", False, "Keryx cannot look at its data folder",
                     severity="soft", section="security", hint=f"{path}: {exc}")

    exposed = mode & (stat.S_IRWXG | stat.S_IRWXO)
    if exposed:
        return Check(
            "data dir private",
            False,
            f"the data folder is {mode:04o} — transcripts and reports are readable by others",
            severity="soft",
            section="security",
            hint=f"{path}; `keryx doctor --fix` makes it owner-only",
        )
    return Check("data dir private", True, f"{mode:04o} (owner only)", severity="soft",
                 section="security")


# --- where the secrets are ---------------------------------------------------


def private_paths(settings: Settings, store: ConfigStore) -> list[tuple[Path, int]]:
    """Every path that holds a secret, with the mode it should have. Only those that exist.

    All four of Keryx's directories are here: the logs quote tool calls and the socket
    beside them is what a keypad approval arrives through, so the state directory is no
    less private than the data one.
    """
    candidates: list[tuple[Path, int]] = [
        (store.home, DATA_DIR_MODE),
        (store.config_path, DATA_FILE_MODE),
        (store.secrets_path, DATA_FILE_MODE),
        (settings.data_dir, DATA_DIR_MODE),
        (settings.state_dir, DATA_DIR_MODE),
        (settings.state_dir / "logs", DATA_DIR_MODE),
        (settings.cache_dir, DATA_DIR_MODE),
        (pin_file(settings.config_dir), DATA_FILE_MODE),
        (google.token_path(settings), DATA_FILE_MODE),
        (legacy_token_path(settings), DATA_FILE_MODE),
        (settings.data_dir / google.PENDING_FILE, DATA_FILE_MODE),
        (settings.data_dir / "report_secret", DATA_FILE_MODE),
    ]
    if (client := settings.google_client_file()) is not None:
        candidates.append((client, DATA_FILE_MODE))
    exported = google.mcp_credentials_dir(settings)
    if exported.is_dir():
        candidates.append((exported, DATA_DIR_MODE))
        candidates += [(path, DATA_FILE_MODE) for path in sorted(exported.iterdir())
                       if path.is_file()]
    seen: set[Path] = set()
    found = []
    for path, mode in candidates:
        if path.exists() and path not in seen:
            seen.add(path)
            found.append((path, mode))
    return found


def loose_paths(settings: Settings, store: ConfigStore) -> list[tuple[Path, int, int]]:
    """`(path, mode it has, mode it should have)` for each secret others can reach."""
    loose = []
    for path, wanted in private_paths(settings, store):
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:  # pragma: no cover - it existed a moment ago
            continue
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            loose.append((path, mode, wanted))
    return loose


def fix_permissions(settings: Settings, store: ConfigStore) -> list[str]:
    """`keryx doctor --fix`: tighten every loose secret to owner-only. Nothing else.

    Returns a line per path changed, or per path that could not be.
    """
    done = []
    for path, mode, wanted in loose_paths(settings, store):
        try:
            os.chmod(path, wanted)
            done.append(f"{path}: {mode:04o} → {wanted:04o}")
        except OSError as exc:
            done.append(f"{path}: could not change {mode:04o} ({exc})")
    return done


def _file_modes_check(settings: Settings, store: ConfigStore) -> Check:
    loose = loose_paths(settings, store)
    if loose:
        names = ", ".join(f"{path} ({mode:04o})" for path, mode, _ in loose)
        count = f"{len(loose)} file{'s' * (len(loose) != 1)} or folder{'s' * (len(loose) != 1)}"
        return Check(
            "secret files private",
            False,
            f"{count} holding secrets can be read by others",
            severity="soft",
            section="security",
            hint=f"{names}; `keryx doctor --fix` makes them owner-only",
        )
    return Check("secret files private", True, "owner only", severity="soft", section="security")


def _inside_git(path: Path) -> Path | None:
    """The work tree `path` is inside, found by looking for `.git` upwards. No subprocess.

    Resolved first, existing or not: `fresh/../jh` has `fresh` among its lexical parents
    and is not inside it.
    """
    path = path.resolve()
    for parent in [path, *path.parents]:
        if (parent / ".git").exists():
            return parent
    return None


def _git_check(settings: Settings, store: ConfigStore) -> Check:
    """A secret under version control is one `git add .` from being pushed somewhere."""
    for path in (store.home, settings.data_dir):
        tree = _inside_git(path)
        if tree is not None:
            return Check(
                "outside git",
                False,
                "Keryx's settings or data are inside a git work tree, one commit from being "
                "pushed somewhere",
                severity="soft",
                section="security",
                hint=f"{path} is inside the git work tree at {tree} — move it (KERYX_HOME, "
                "DATA_DIR) somewhere a commit cannot reach",
            )
    return Check("outside git", True, "not in a git work tree", severity="soft",
                 section="security")


def _secrets_in_config_check(store: ConfigStore) -> Check:
    try:
        found = store.secrets_in_config()
    except Exception as exc:  # a config.toml that does not parse: `serve` will not start
        return Check("config.toml", False, "the settings file does not parse, and only an "
                     "edit by hand can mend it", section="security",
                     hint=f"{redact_known(str(exc))}; fix it by hand")
    if found:
        return Check(
            "config.toml",
            False,
            f"holds {', '.join(found)}, which belong in secrets.toml",
            severity="soft",
            section="security",
            hint=f"`keryx config set {found[0]} --stdin` moves one",
            fix=_secret_fix(found[0]),
        )
    return Check("config.toml", True, "no secrets in it", severity="soft", section="security")


def _secret_fix(key: str) -> str | None:
    """Saving a secret again, which puts it where it belongs; None for a key that is none."""
    fix = f"secret:{key}"
    return fix if fixes.is_valid(fix) else None


def _unlocked_check(store: ConfigStore) -> Check:
    try:
        unlocked = sorted(
            key for key, writable in store.overrides().items() if writable and is_protected(key)
        )
    except Exception:  # reported by `_secrets_in_config_check` already
        unlocked = []
    if unlocked:
        return Check(
            "protected settings",
            False,
            f"config.toml unlocks {', '.join(unlocked)}, which nothing may unlock — ignored, "
            "but somebody tried",
            severity="soft",
            section="security",
            hint="remove it from [service_writable]",
        )
    return Check("protected settings", True, "none unlocked", severity="soft",
                 section="security")


# --- google, and what Keryx knows -----------------------------------------------


#: The one Google check's name, which `keryx auth status` finds it by.
GOOGLE_CHECK = "Google"
SIGN_IN_TO_GOOGLE = "`keryx auth login google`"


def google_check(settings: Settings) -> Check:
    """Optional: the one Google sign-in, and what it connected.

    Not signed in is `missing`, never a failure. Two older installs are fine as they are and
    said to be: one that signed its agents in through `workspace-mcp` itself, and one with
    the Gmail-only token `check_email` used to have.
    """

    def check(ok: bool, detail: str, *, unset: bool = False, hint: str | None = None,
              fix: str | None = None) -> Check:
        return Check(GOOGLE_CHECK, ok, detail, severity="soft", section="google", unset=unset,
                     hint=hint, fix=fix)

    signin = fixes.signin("google")
    token = google.read_token(settings)
    if token is not None:
        missing = [name for name in google.SERVICES if name not in token.connected]
        detail = f"signed in as {token.email or 'an unnamed account'}"
        detail += f"; connected: {google.labels(token.connected)}" if token.connected else ""
        detail += f"; not connected: {google.labels(missing)}" if missing else ""
        if token.connected and not settings.google_workspace_mcp:
            detail += "; Google tools for agents are off"
        elif token.connected and not token.client_secret:
            detail += "; agents do not get the Google tools from a client with no secret"
        saved = settings.user_google_email
        if saved and token.email and saved.lower() != token.email.lower():
            detail += f"; the saved account is still {saved}"
        return check(bool(token.connected), detail,
                     hint=f"{SIGN_IN_TO_GOOGLE} adds the rest" if missing else None,
                     fix=None if token.connected else signin)
    older = google.mcp_server(settings)
    if older is not None:
        return check(
            True,
            f"signed in the older way, for agents only ({google.labels(older.services)})",
            hint=f"{SIGN_IN_TO_GOOGLE} connects everything with one sign-in",
        )
    if legacy_token_path(settings).is_file():
        return check(
            True,
            "an older Gmail-only sign-in, for email answers on a call",
            hint=f"{SIGN_IN_TO_GOOGLE} connects everything with one sign-in",
        )
    codex = "; Codex tasks have no Gmail or Calendar" if "codex" in settings.enabled_agents else ""
    if google.resolve_client(settings) is None:
        hint = f"{SIGN_IN_TO_GOOGLE} makes a Google client of your own with you, then signs in"
    else:
        hint = f"{SIGN_IN_TO_GOOGLE} signs in with your own Google client"
    return check(False, f"not signed in (optional){codex}", unset=True, hint=hint, fix=signin)


def _memory_check(settings: Settings) -> Check:
    """Warn-only: a Keryx with no memory opens every call knowing nothing about its owner.

    Read, never created: `doctor` reports what is there.
    """
    memory = read_memory(settings.data_dir)
    if not memory:
        return Check(
            "memory",
            False,
            "nothing remembered yet — every authorized call adds to it",
            severity="soft",
            section="profile",
            unset=True,
            hint="`keryx setup` writes a first memory",
        )
    path = memory_path(settings.data_dir)
    return Check(
        "memory",
        True,
        f"{len(memory)} characters, sent on every call",
        severity="soft",
        section="profile",
        hint=str(path),
    )


def _projects_root_check(settings: Settings) -> Check:
    """Warn-only, and never created: a missing root sends unscoped tasks to the workspace."""
    root = settings.projects_root
    if not root.is_dir():
        key = env_var_name("projects_root")
        return Check(
            "projects root",
            False,
            "the projects folder does not exist — a task with no project starts in Keryx's "
            "own workspace",
            severity="soft",
            section="projects",
            unset=True,
            hint=f"{root}; tasks start in {settings.data_dir / 'workspace'}; set {key}",
            fix=fixes.setting(key),
        )
    return Check("projects root", True, f"the {root.name or 'projects'} folder",
                 severity="soft", section="projects", hint=str(root))


# --- plugins ---------------------------------------------------------------------


#: What turning each plugin on does not reach while it is off, when its secret is set anyway.
_UNUSED_SECRET = {
    "slack_report": "PIN-lockout alerts are not going to Slack",
    "check_billing": "nothing reads it",
    "check_email": "questions about your email are dispatched as tasks instead",
}


def _turn_on(settings: Settings, name: str) -> str:
    """The one command that turns an optional plugin on from off, as a hint's ending.

    `keryx plugins install NAME` for most. Slack's cannot start that way: `slack_report`
    needs a token and somewhere to send, which its sign-in gets before turning it on;
    and the two that act as the owner follow what is ticked in that sign-in, which
    turns each on with its box. Where the box is ticked and the tool is off, it was
    turned off by hand, and the install is all there is to do.
    """
    from keryx.plugins.slack import can_read, can_write

    if name == "slack_report":
        return "`keryx auth login slack`"
    ticked = {"slack_read": ("reading Slack as you", can_read),
              "slack_message": ("sending messages as you", can_write)}
    if name in ticked and not ticked[name][1](settings):
        return f"`keryx auth login slack`, and tick {ticked[name][0]}"
    return f"`keryx plugins install {name}`"


def _secret_without_plugin(settings: Settings, name: str) -> str | None:
    """The secret (or sign-in) this plugin uses that is there while the plugin is off."""
    if name == "slack_report" and settings.slack_bot_token:
        return env_var_name("slack_bot_token")
    if name == "check_billing":
        for field in ("openai_admin_key", "anthropic_admin_key"):
            if getattr(settings, field):
                return env_var_name(field)
    # The Google sign-in is the agents' too, so only the Gmail-only token an older sign-in
    # left says that somebody meant to have email answers.
    if name == "check_email" and legacy_token_path(settings).is_file():
        return "an older Gmail-only sign-in"
    return None


def _plugin_detail(status: plugins.Status, settings: Settings) -> str:
    values = status.values or {}
    if status.name == "slack_report":
        return f"posts to {values.get('channel_id') or "the MCP server's channel"}"
    if status.name == "slack_message":
        return "sends one message as you, after saying who to and what and hearing a yes"
    if status.name == "slack_read":
        return (f"reads Slack as you, only when you ask; {values.get('model')} answers a "
                "question about what it read")
    if status.name in ("check_email", "find_document"):
        return f"{values.get('model')}, {values.get('effort')} effort"
    if status.name == "check_calendar":
        which = "your own calendar" if values.get("calendars") == "primary" else (
            "every calendar ticked in Google Calendar"
        )
        return f"reads {which}, up to {values.get('max_events'):g} events an answer"
    if status.name == "add_calendar_event":
        return (f"one event on your own calendar, {values.get('default_minutes'):g} minutes "
                "when no end is said, nobody invited")
    if status.name == "check_billing":
        budget = values.get("monthly_budget")
        return f"{values.get('provider')}" + (f", budget ${budget:g}" if budget else "")
    guard = "a guard script of your own" if values.get("guard") else "the built-in guard"
    return f"{', '.join(values.get('clusters') or {})} through {guard}"


def _plugin_hint(status: plugins.Status, settings: Settings) -> str | None:
    """What a terminal is told besides about a plugin that is on: its guard script, or which
    way subagents send to Slack where the file names a server — the name alone does not say,
    since a bot token of Keryx's own outranks it."""
    values = status.values or {}
    if status.name == "slack_report" and values.get("mcp_server"):
        from keryx.plugins.slack import agents_send_with

        return agents_send_with(settings, values)
    guard = values.get("guard")
    return str(guard) if guard else None


def slack_workspace_checks(settings: Settings, values: dict) -> list[Check]:
    """One soft check per Slack workspace: what is on and off there, in plain words, and
    whether everything that needs is there. Never a token, only which kind is missing. A workspace
    connected before user tokens has no owner on file: that is said, with how to add
    one, and is not a failure, because nothing it does needs one."""
    from keryx.plugins.slack import DEFAULT, in_words, workspaces

    try:
        found = workspaces(settings, values)
    except Exception as exc:  # a table somebody edited by hand: said, never raised
        return [Check("Slack workspaces", False, "could not be read", severity="soft",
                      section="plugins", hint=redact_known(str(exc), settings),
                      fix=fixes.integration("slack"))]
    checks = []
    for each in found:
        name = f"slack_report: {each.name}"
        team = f"{each.team}, " if each.team else ""
        said = in_words(each.allowed)
        login = "keryx auth login slack" + (
            "" if each.name == DEFAULT else f" --workspace {each.name}")
        if not each.missing:
            owner = "" if each.owner_id else (
                "; no owner on file yet (it was connected before Keryx asked for a user token)")
            checks.append(Check(name, True, f"{team}posts to {each.channel}; {said}{owner}",
                                severity="soft", section="plugins",
                                hint=None if each.owner_id else f"`{login}` adds one"))
            continue
        checks.append(Check(
            name, False, f"{team}{said}; but without {' or '.join(each.missing)}",
            severity="soft", section="plugins", hint=f"`{login}`",
            fix=fixes.integration("slack"),
        ))
    return checks


def plugin_checks(settings: Settings) -> list[Check]:
    """One soft check per plugin: does it load. Off is optional, not a failure.

    The same load a call makes (`plugins.status`), so a plugin whose file is refused — not
    signed in, a TOML that does not validate — says why here. A secret set for a plugin
    that is off is the one half-done state worth a warning: somebody meant to use it.
    """
    try:
        statuses = plugins.status(settings)
    except Exception as exc:  # the owner's own files are loaded too; never take doctor down
        return [Check("plugins", False, "the plugins could not be loaded", severity="soft",
                      section="plugins",
                      hint=f"{settings.custom_tools_dir}: {redact_known(str(exc), settings)}")]
    checks = []
    for status in statuses:
        name = status.name
        if status.on:
            checks.append(Check(name, True, f"on — {_plugin_detail(status, settings)}",
                                severity="soft", section="plugins",
                                hint=_plugin_hint(status, settings)))
            if name == "slack_report":
                checks.extend(slack_workspace_checks(settings, status.values or {}))
        elif status.installed:
            checks.append(_refused_plugin(settings, status))
        elif (secret := _secret_without_plugin(settings, name)) is not None:
            checks.append(Check(
                name, False,
                f"{secret} is set but {name} is off, so {_UNUSED_SECRET[name]}",
                severity="soft", section="plugins",
                hint=f"`keryx plugins install {name}`", fix=fixes.plugin(name),
            ))
        else:
            checks.append(Check(
                name, False, "off (optional)",
                severity="soft", section="plugins", unset=True,
                hint=f"`keryx setup` → Plugins, or {_turn_on(settings, name)}",
                fix=fixes.plugin(name),
            ))
    return checks


def _refused_plugin(settings: Settings, status: plugins.Status) -> Check:
    """A plugin that is on and refused: the account it needs when none is connected, which
    is the usual reason (Email with no Gmail sign-in), else that it does not load. The
    loader's own sentence, which can quote a command or a path, is the terminal's."""
    from keryx.integrations.accounts import INTEGRATIONS, connected

    spec = plugins.plugin(status.name)
    hint = f"refused: {redact_known(status.refused, settings)}" if status.refused else None
    if spec.needs and not any(connected(settings, spec.needs).values()):
        account = INTEGRATIONS[spec.needs[0]]
        signin = account.signin if account.signin in fixes.SIGNINS else None
        detail = (f"on, but not signed in to {account.called}" if signin
                  else f"on, but {account.called} is not connected")
        return Check(status.name, False, detail, severity="soft", section="plugins",
                     hint=hint, fix=fixes.signin(signin) if signin
                     else fixes.integration(account.id))
    return Check(status.name, False, "on, but it does not load", severity="soft",
                 section="plugins", hint=hint, fix=fixes.plugin(status.name))


def _old_names_check(store: ConfigStore) -> Check:
    """A setting still said only under the name it had before a rename (`SUBAGENT_MODEL`,
    `LLM_SERVER_MODEL`, `LLM_SERVER_PORT`, …): read for one release, so it works — and stops
    working with the release after. One kept in step beside its new name, for a build
    running behind, is not one: the new name is there. A soft warning, in the store the app
    rewrites under the new name, in the environment by whoever set it."""
    try:
        stored = set(store.stored())
    except Exception:  # a store that does not parse is `_config_check`'s to report
        stored = set()
    in_store: list[tuple[str, str]] = []
    in_env: list[tuple[str, str]] = []
    for field in Settings.model_fields:
        current, *older = env_var_names(field)
        for old in older:
            if os.environ.get(old, "").strip() and not os.environ.get(current, "").strip():
                in_env.append((old, current))
            elif old in stored and current not in stored:
                in_store.append((old, current))
    if not in_store and not in_env:
        return Check("old setting names", True, "none", severity="soft", section="settings")
    detail = "; ".join(f"{old} is {current} now" for old, current in in_store + in_env)
    hints = []
    if in_store:
        hints.append(f"`keryx config set {in_store[0][1]} …` saves it under its new name")
    if in_env:
        hints.append("rename it where Keryx's environment sets it")
    fix = None
    if in_store and field_for(in_store[0][1]) != "pin":
        key = in_store[0][1]
        fix = fixes.secret(key) if is_secret(field_for(key) or "") else fixes.setting(key)
    return Check("old setting names", False, detail, severity="soft", section="settings",
                 hint="; ".join(hints), fix=fix)


def _issues_check(settings: Settings) -> Check:
    """Whether a bug or feature request said on a call can become an issue: off, or `gh`.

    Soft: without it a report is still written up, into the task's own report. A token in
    the keyring is named rather than failed, because whether a background service can open
    it depends on the desktop, and `gh` says so itself when it cannot.
    """
    name = "issue reports"
    if not settings.issue_reporting:
        return Check(name, True, "off", severity="soft", section="issues",
                     hint="`keryx setup` turns them on")
    checkout = settings.checkout
    if checkout is None or not (checkout / SKILL).is_file():
        return Check(
            name,
            False,
            "there is no Keryx checkout with the report skill in it",
            severity="soft",
            section="issues",
            unset=True,
            hint="set KERYX_CHECKOUT to a clone",
            fix=fixes.setting("KERYX_CHECKOUT"),
        )
    status = gh_status()
    if not status.installed:
        # No fix: the app's GitHub card turns reports on, and installing gh is no setting.
        return Check(name, False, "the GitHub command-line tool, gh, is not installed, so "
                     "reports are not filed", severity="soft", section="issues", unset=True,
                     hint=GH_INSTALL_URL)
    if not status.signed_in:
        return Check(name, False, "gh is not signed in to GitHub", severity="soft",
                     section="issues", unset=True, hint="`gh auth login`")
    # The repository last: its name may end in "keryx", which is no command.
    detail = (f"filed as {status.account} on " if status.account else "filed on ") + (
        settings.issue_repo
    )
    hint = None
    if status.keyring:
        detail += (
            "; gh keeps its token in the keyring, which the background service may not open"
        )
        hint = "`gh auth login --insecure-storage` keeps it in a private file instead"
    return Check(name, True, detail, severity="soft", section="issues", hint=hint)
