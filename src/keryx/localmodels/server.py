"""The model server set up on this machine: the wizard's Local models section and `keryx
models start` share every step here, so the two cannot drift.

Three steps, each told to a report before its slow work: llama.cpp installed when it is
missing (`install_llama` — Homebrew's on a Mac that has it, else its pinned release build),
the `--llm` unit installed (`serve_here`, through the checkout's installer, as the voice's
unit is), and the wait for it to load the model. Ollama is the other runtime: the model is
pulled into it (`pull_into_ollama`) and the local agent pointed at it (`ollama_values`).

`start` is the whole of `keryx models start`, and exists because of a setup that stopped
halfway: a model chosen and downloaded, llama.cpp never installed and no server ever
started, so the voice server built on it crash-looped. It refuses (2) until a model is
chosen and downloaded, installs what is missing, starts the server, and ends by checking
that the server names the chosen model. A server that does not come up, or serves another
model, has its unit removed before the error is told: no unit is left restarting in a loop.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Protocol

import httpx

from keryx import endpoints
from keryx.child_env import redact_known
from keryx.config import Settings
from keryx.endpoints import Endpoint, Probe
from keryx.localmodels import catalog, download, hardware, runtimes, servers, use, voice
from keryx.localmodels.catalog import ModelEntry
from keryx.localmodels.hardware import Hardware
from keryx.localmodels.runtimes import LLAMA_CPP_BUILD
from keryx.localmodels.servers import HOST
from keryx.localmodels.use import messages_harness
from keryx.localmodels.voice import FAILED, OK, REFUSED

#: How long a model server may take to load.
LLM_START_S = 600.0
OLLAMA_URL = "http://127.0.0.1:11434"
BREW_INSTALL = ("brew", "install", "llama.cpp")
#: The model server's own log, which the unit writes.
LOG_NAME = "keryx-llm.err.log"
LLAMA, OLLAMA = "llama", "ollama"
RUNTIMES = (LLAMA, OLLAMA)
#: The steps of `start`, in order, as the JSON lines name them.
STEPS = ("runtime", "unit", "start", "check")
#: What `start` says, first, while there is no model it could serve.
NOT_READY = "Choose and download a model first."
#: Said of a unit `start` removed rather than leave it restarting a server that fails.
REMOVED = voice.REMOVED
#: What `start` says, refusing, while a call is live on a voice that takes its words from it.
LIVE_CALL = ("A call is going on, and starting the model server restarts it, which would cut "
             "off the call's words: try again once the line is clear.")


class InstallError(RuntimeError):
    """llama.cpp could not be installed, in a sentence."""


class Report(Protocol):
    """How the steps are told: each before its slow work, warnings, and what stopped them."""

    def step(self, step: str, message: str, *,
             detail: str | None = None) -> AbstractContextManager[None]: ...

    def warn(self, message: str, *, detail: str | None = None) -> None: ...

    def error(self, message: str, *, log: Path | None = None,
              detail: str | None = None) -> None: ...


class StartReport(Report, Protocol):
    """…and, for `start`, a download's progress and the server it ended with."""

    def progress(self, done: int, total: int | None) -> None: ...

    def done(self, url: str, served_model: str) -> None: ...


class Probes(Protocol):
    """What `start` asks of the machine: `machine()`, or a test's fakes."""

    llama_server: Callable[[Path], str | None]
    ollama: Callable[[], str | None]
    which: Callable[[str], str | None]
    hardware: Callable[[], Hardware]
    download_llama_cpp: Callable[[Path, Hardware, Callable[[int, int | None], None]], str]
    run_script: Callable[[Sequence[str]], int]
    wait_for_server: Callable[[Endpoint, str, float], str | None]
    served: Callable[[str], tuple[bool, str | None]]
    models: Callable[[Endpoint], Probe]
    unit_installed: Callable[[str], bool]
    #: How many calls the running Keryx has live, or None when it is not answering.
    live_calls: Callable[[Settings], int | None]


# --- llama.cpp -----------------------------------------------------------------------------


def uses_brew(*, platform: str, which: Callable[[str], str | None]) -> bool:
    """Whether llama.cpp is installed with Homebrew: on a Mac that has it."""
    return platform == "darwin" and bool(which("brew"))


def install_llama(
    cache_dir: Path,
    machine: Hardware,
    *,
    brew: bool,
    run_script: Callable[[Sequence[str]], int],
    install: Callable[[Path, Hardware], str],
) -> str | None:
    """Install llama.cpp: with Homebrew when `brew` (None: it is on PATH now), else its
    release build into `CACHE_DIR/llama.cpp` (the path of its `llama-server`).
    `InstallError` with a sentence when it could not be."""
    if brew:
        if run_script(list(BREW_INSTALL)) != 0:
            raise InstallError("brew install llama.cpp did not finish")
        return None
    try:
        return install(cache_dir, machine)
    except Exception as exc:  # a network or archive failure, said in a sentence
        raise InstallError(f"could not install llama.cpp: {exc}") from exc


# --- its unit, and waiting for it ------------------------------------------------------------


def endpoint(settings: Settings) -> Endpoint:
    """The model server on this machine, at `AGENT_SERVER_PORT`."""
    return Endpoint.parse(f"http://{HOST}:{settings.agent_server_port}/v1")


def log_path(settings: Settings) -> Path:
    return settings.state_dir / "logs" / LOG_NAME


def serve_here(
    settings: Settings,
    report: Report,
    *,
    run_script: Callable[[Sequence[str]], int],
    wait_for_server: Callable[[Endpoint, str, float], str | None],
    root: Path,
    platform: str | None = None,
) -> bool:
    """Install the model server's unit from the checkout at `root` and wait for it to load
    `AGENT_SERVER_MODEL`; False once the report has been told why it did not."""
    here = endpoint(settings)
    # One guard from the unit to the server answering (`voice.here`'s rule).
    with _removed_if_stopped(run_script, root=root, platform=platform):
        if not voice.install_unit_step("--llm", "Installing the model server's service",
                                       run_script, report, root=root, platform=platform):
            return False
        with report.step("start", f"Loading the model into llama.cpp at {here.base_url}"):
            problem = wait_for_server(here, "models", LLM_START_S)
    if problem is not None:
        removed = remove_unit(run_script, root=root, platform=platform)
        report.error(voice.did_not_come_up("The model server", removed),
                     detail=f"{problem}; {removed}", log=log_path(settings))
        return False
    return True


def _removed_if_stopped(
    run_script: Callable[[Sequence[str]], int], *, root: Path, platform: str | None
) -> AbstractContextManager[None]:
    """The model server's unit removed when what this wraps is stopped (`voice`'s rule)."""
    return voice.removed_if_stopped("--llm", run_script, root=root, platform=platform)


def retire_llama(
    run_script: Callable[[Sequence[str]], int], *, installed: bool, root: Path,
    platform: str | None = None,
) -> str | None:
    """Once Ollama serves the model, the llama.cpp server's unit is removed when there is one:
    with `AGENT_SERVER_MODEL` cleared it cannot start, and its manager would start it again and
    again. None when there was none; else what became of it, in a clause."""
    if not installed:
        return None
    return remove_unit(run_script, root=root, platform=platform)


def remove_unit(
    run_script: Callable[[Sequence[str]], int], *, root: Path, platform: str | None = None
) -> str:
    """Remove the model server's unit; what became of it, in a clause."""
    return voice.remove_unit("--llm", run_script, root=root, platform=platform)


# --- Ollama --------------------------------------------------------------------------------


def pull_into_ollama(
    entry: ModelEntry, run_script: Callable[[Sequence[str]], int]
) -> str | None:
    """`ollama pull` the catalog model; None, or what went wrong."""
    if run_script(["ollama", "pull", entry.ollama]) != 0:
        return "ollama pull did not finish"
    return None


def ollama_values(entry: ModelEntry) -> dict[str, Any]:
    """The settings that make Ollama's copy of `entry` the local agent's model."""
    return {"LOCAL_AGENT_BASE_URL": f"{OLLAMA_URL}/v1", "LOCAL_AGENT_MODEL": entry.ollama,
            "AGENT_SERVER_MODEL": None, **messages_harness()}


# --- keryx models start --------------------------------------------------------------------


def start(
    settings: Settings,
    probes: Probes,
    report: StartReport,
    *,
    save: Callable[[dict[str, Any]], bool],
    root: Path,
    runtime: str = LLAMA,
    platform: str | None = None,
) -> int:
    """Serve `AGENT_SERVER_MODEL` on this machine and check that it is what is served; the
    exit code. 2 for what refuses it before anything is tried — no model chosen and
    downloaded, no installer for the unit — 1 for what stopped it, 0 once the server
    names the chosen model. `save` (Ollama's only) stores values and says why it could not.
    """
    platform = platform or voice.PLATFORM
    if busy(settings, probes, report):
        return FAILED
    if runtime == OLLAMA:
        return _start_ollama(settings, probes, report, save=save, root=root, platform=platform)
    if not settings.agent_server_model and on_ollama(settings):
        report.error(f"Ollama serves {settings.local_agent_model}; there is no llama.cpp "
                     "server to start.",
                     detail="`keryx models use NAME` moves the model back to llama.cpp")
        return REFUSED
    if problem := _not_ready(settings):
        report.error(NOT_READY, detail=problem)
        return REFUSED
    alias = servers.llm_model(settings)[0]
    script, problem = voice.installer("--llm", root=root, platform=platform)
    if script is None:
        voice.no_installer(report, problem)
        return REFUSED
    if not have_llama(settings, probes, report, platform=platform):
        return FAILED
    served = switch(settings, probes, report, alias=alias,
                    previous=serving_before(settings, probes, alias), save=save, root=root,
                    platform=platform)
    if served is None:
        return FAILED
    report.done(endpoint(settings).base_url, served)
    return OK


def busy(settings: Settings, probes: Probes, report: Report) -> bool:
    """Whether a call is live on a voice here that shares this server, which loses its words
    while it restarts: told to `report` (`voice.busy_with_calls`)."""
    return settings.voice_llm == "shared" and voice.busy_with_calls(
        settings, probes.live_calls, report, LIVE_CALL)


def switch(
    settings: Settings,
    probes: Probes,
    report: Report,
    *,
    alias: str,
    previous: ModelEntry | None,
    save: Callable[[dict[str, Any]], bool],
    root: Path,
    platform: str | None = None,
) -> str | None:
    """Serve `AGENT_SERVER_MODEL`, saved already, and check it is served as `alias`; the
    model served, or None once the report has been told why not. `previous`
    (`serving_before`, asked before the save) is put back on failure, started again and
    said, and on a Cancel its settings and unit go back together, not waited for."""
    here = endpoint(settings)
    told = _Held(report)
    served: str | None = None
    # The unit guarded from its install to the check, with no moment between unguarded.
    try:
        with _removed_if_stopped(probes.run_script, root=root, platform=platform):
            if serve_here(settings, told, run_script=probes.run_script,
                          wait_for_server=probes.wait_for_server, root=root,
                          platform=platform):
                with report.step("check",
                                 f"Asking the model server which model it serves, {alias}"):
                    _up, served = probes.served(here.base_url)
    except BaseException:
        if previous is not None:  # its settings and unit back together, not waited for
            with suppress(Exception), voice.cancel_held_off():
                if save(_values(previous)):
                    voice.reinstall_unit("--llm", probes.run_script, root=root,
                                         platform=platform)
        raise
    if told.held is None and served != alias:
        removed = remove_unit(probes.run_script, root=root, platform=platform)
        gone = "so its service was removed" if removed == REMOVED else (
            "and its service could not be removed")
        told.error(f"The model server serves {served or 'no model it names'}, not {alias}, "
                   f"{gone}.", detail=f"{here.base_url}; {removed}", log=log_path(settings))
    if told.held is None:
        return served
    message, detail, log = told.held
    if previous is not None and save(_values(previous)):
        try:
            back = serve_here(
                settings.model_copy(update={"agent_server_model": previous.key}),
                _Held(report), run_script=probes.run_script,
                wait_for_server=probes.wait_for_server, root=root, platform=platform)
        except BaseException:  # the settings point at it again: its unit stays
            with suppress(Exception):
                voice.reinstall_unit("--llm", probes.run_script, root=root,
                                     platform=platform)
            raise
        message += (f" The model it had, {previous.title}, "
                    f"{'is running again' if back else 'did not come back either'}.")
    report.error(message, detail=detail, log=log)
    return None


def serving_before(settings: Settings, probes: Probes, alias: str) -> ModelEntry | None:
    """The catalog model the model server's unit serves now, on disk, when it is not `alias`:
    the one a failed switch puts back. shortcut: a GGUF of the owner's own is known only by
    the name it serves, so it is not put back; upgrade if switching from one is common."""
    if not probes.unit_installed("llm"):
        return None
    _up, served = probes.served(endpoint(settings).base_url)
    entry = catalog.by_key(served or "")
    if entry is None or entry.key == alias or not download.is_downloaded(settings.cache_dir,
                                                                          entry):
        return None
    return entry


def _values(entry: ModelEntry) -> dict[str, Any]:
    """What `keryx models use` changed, put back to `entry` (the port and harness stay)."""
    return {"AGENT_SERVER_MODEL": entry.key, "LOCAL_AGENT_MODEL": entry.key}


class _Held:
    """A report whose error is held, so a model put back is told before the one ending."""

    def __init__(self, report: Report) -> None:
        self._report = report
        self.held: tuple[str, str | None, Path | None] | None = None

    def step(self, step: str, message: str, *,
             detail: str | None = None) -> AbstractContextManager[None]:
        return self._report.step(step, message, detail=detail)

    def warn(self, message: str, *, detail: str | None = None) -> None:
        self._report.warn(message, detail=detail)

    def error(self, message: str, *, log: Path | None = None,
              detail: str | None = None) -> None:
        self.held = self.held or (message, detail, log)


def _not_ready(settings: Settings) -> str | None:
    """Why `AGENT_SERVER_MODEL` cannot be served yet, or None: unchosen, or not on disk whole."""
    entry = catalog.by_key(settings.agent_server_model or "")
    if entry is not None and not download.is_downloaded(settings.cache_dir, entry):
        return f"{entry.key} is not downloaded (keryx models pull {entry.key})"
    try:
        servers.llm_model(settings)
    except servers.ServerConfigError as error:
        return str(error)
    return None


def have_llama(settings: Settings, probes: Probes, report: StartReport, *, platform: str
                ) -> bool:
    """llama.cpp's `llama-server` here, installed when it was missing; False once told."""
    found = probes.llama_server(settings.cache_dir)
    if found is None:
        brew = uses_brew(platform=platform, which=probes.which)
        how = "with Homebrew" if brew else f"build {LLAMA_CPP_BUILD}, from its releases"
        with report.step("runtime", f"Installing llama.cpp {how}"):
            try:
                install_llama(settings.cache_dir, probes.hardware(), brew=brew,
                              run_script=probes.run_script,
                              install=lambda cache, machine: probes.download_llama_cpp(
                                  cache, machine, report.progress))
            except InstallError as error:
                report.error("llama.cpp could not be installed.",
                             detail=redact_known(str(error), settings))
                return False
        found = probes.llama_server(settings.cache_dir)
        if found is None:
            report.error("llama.cpp was installed, but its llama-server cannot be found.",
                         detail="not on PATH, nor in CACHE_DIR/llama.cpp")
            return False
    with report.step("runtime", "llama.cpp is installed.", detail=found):
        pass
    return True


def _start_ollama(settings: Settings, probes: Probes, report: StartReport, *,
                  save: Callable[[dict[str, Any]], bool], root: Path, platform: str) -> int:
    """Ollama's own copy of the chosen catalog model, made the local agent's once listed —
    or, once Ollama serves it, the one it serves — and the llama.cpp server's unit removed."""
    entry = _ollama_entry(settings)
    if entry is None:
        report.error(f"{NOT_READY} Ollama runs a model from Keryx's list.",
                     detail="AGENT_SERVER_MODEL names none; `keryx models list` shows them")
        return REFUSED
    with report.step("runtime", "Looking for Ollama"):
        found = probes.ollama()
    if found is None:
        report.error("Ollama is not installed.", detail="install it from ollama.com, or run "
                     "the model with llama.cpp (--runtime llama)")
        return FAILED
    with report.step("start", f"Pulling {entry.title} into Ollama ({entry.size_gb} GB)"):
        problem = pull_into_ollama(entry, probes.run_script)
    if problem is not None:
        report.error(f"Ollama could not pull {entry.title}.", detail=problem)
        return FAILED
    here = Endpoint.parse(f"{OLLAMA_URL}/v1")
    with report.step("check", f"Asking Ollama for {entry.ollama}"):
        listed = probes.models(here)
    if entry.ollama not in listed.models:
        why = listed.problem or f"it lists {', '.join(listed.models) or 'nothing'}"
        report.error(f"Ollama does not list {entry.ollama}.", detail=why)
        return FAILED
    if not save(ollama_values(entry)):
        return FAILED
    if probes.unit_installed("llm"):
        with report.step("unit", "Removing the llama.cpp model server's service: Ollama "
                                 "serves the model now"):
            said = retire_llama(probes.run_script, installed=True, root=root,
                                platform=platform)
        if said != REMOVED:
            report.warn("The llama.cpp model server's service is still installed: it could "
                        "not be removed, and may start again at the next login.", detail=said)
    report.done(here.base_url, entry.ollama)
    return OK


def on_ollama(settings: Settings) -> bool:
    """Whether the local agent's model is Ollama's, on this machine."""
    current = settings.local_agent_endpoint
    return current is not None and current.base_url == f"{OLLAMA_URL}/v1"


def _ollama_entry(settings: Settings) -> ModelEntry | None:
    """The catalog model to serve under Ollama: the chosen one, else the one it serves."""
    entry = catalog.by_key(settings.agent_server_model or "")
    if entry is None and on_ollama(settings):
        entry = next((e for e in catalog.MODELS if e.ollama == settings.local_agent_model),
                     None)
    return entry


# --- the command line ----------------------------------------------------------------------


@dataclass(frozen=True)
class Machine:
    """This machine, as `Probes`."""

    llama_server: Callable[[Path], str | None]
    ollama: Callable[[], str | None]
    which: Callable[[str], str | None]
    hardware: Callable[[], Hardware]
    download_llama_cpp: Callable[[Path, Hardware, Callable[[int, int | None], None]], str]
    run_script: Callable[[Sequence[str]], int]
    wait_for_server: Callable[[Endpoint, str, float], str | None]
    served: Callable[[str], tuple[bool, str | None]]
    models: Callable[[Endpoint], Probe]
    unit_installed: Callable[[str], bool]
    live_calls: Callable[[Settings], int | None]


def machine() -> Machine:
    """The real machine, each probe looked up now, through its module. A server here is
    never asked through a proxy, which would carry even a loopback request off the machine."""
    install = runtimes.install_llama_cpp
    return Machine(
        llama_server=runtimes.llama_server, ollama=runtimes.ollama, which=runtimes.which,
        hardware=hardware.detect,
        download_llama_cpp=lambda cache, machine, progress: install(
            cache, machine, get=partial(runtimes.fetch, progress=progress)),
        run_script=voice.run_detached, wait_for_server=servers.wait_for, served=use.probe,
        models=partial(endpoints.probe, get=partial(httpx.get, trust_env=False)),
        unit_installed=use.unit_installed, live_calls=voice.live_calls,
    )


class TextSteps(voice.TextSteps):
    """For a terminal: each step a line, what stopped it on stderr, and where it ended."""

    def progress(self, done: int, total: int | None) -> None:
        pass  # llama.cpp's archive is a few tens of megabytes: the step's line says it

    def done(self, url: str, served_model: str) -> None:  # type: ignore[override]
        self._echo(f"the model server is running at {url}, serving {served_model}; "
                   "`keryx restart` to have Keryx take it up")


class JsonSteps(voice.JsonSteps):
    """For the Mac app: a `step` before each step's slow work, `progress` while llama.cpp
    downloads (`total` null when the server does not say), then exactly one of `done`
    (`url`, `served_model`), `error`, `cancelled`."""

    def __init__(self, write: Callable[[str], None]) -> None:
        super().__init__(write)
        self._current = STEPS[0]

    def done(self, url: str, served_model: str) -> None:  # type: ignore[override]
        self._end({"event": "done", "url": url, "served_model": served_model})
