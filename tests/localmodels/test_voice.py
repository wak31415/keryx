"""The voice, set up and asked about: the one implementation `keryx setup` and `keryx voice`
share (`keryx.localmodels.voice`), driven here through fake probes and a recording report."""

import contextlib
from pathlib import Path

import httpx
import pytest
from wording import for_the_app

from keryx.config import Settings
from keryx.config.store import ConfigStore
from keryx.endpoints import Endpoint
from keryx.localmodels import voice
from keryx.localmodels.runtimes import s2s_install_argv

WORDS = {"local_agent_base_url": "http://127.0.0.1:8090/v1",
         "local_agent_model": "qwen3-coder-30b-a3b"}


class Log:
    """What the probes were asked and what the report was told, in one order."""

    def __init__(self) -> None:
        self.lines: list[tuple] = []
        #: Each step's or warning's `detail` that was not None, as (message, detail).
        self.details: list[tuple[str, str]] = []

    def kinds(self) -> list[str]:
        return [line[0] for line in self.lines]

    def of(self, kind: str) -> list[tuple]:
        return [line[1:] for line in self.lines if line[0] == kind]


class FakeMachine:
    def __init__(self, log: Log, *, s2s=None, free=500 * 10**9, script_code=0,
                 ports=None, server_problem=None, realtime=None, words=True,
                 ready=True, live=None) -> None:
        self.log, self.s2s, self.free, self.script_code = log, s2s, free, script_code
        self.live = live
        self.ports, self.server_problem, self.realtime = ports or {}, server_problem, realtime
        self.words, self.ready = words, ready

    def speech_to_speech(self):
        return self.s2s

    def free_bytes(self, path: Path) -> int:
        return self.free

    def run_script(self, argv) -> int:
        self.log.lines.append(("script", list(argv)))
        return self.script_code

    def free_port(self, port: int) -> int:
        self.log.lines.append(("free_port", port))
        return self.ports.get(port, port)

    def wait_for_server(self, endpoint: Endpoint, kind: str, timeout: float):
        self.log.lines.append(("wait", kind, endpoint.base_url, timeout))
        if isinstance(self.server_problem, BaseException):
            raise self.server_problem
        return self.server_problem

    def live_calls(self, settings) -> int | None:
        self.log.lines.append(("live_calls",))
        return self.live

    def words_up(self, endpoint: Endpoint | None) -> bool:
        self.log.lines.append(("words", endpoint.base_url if endpoint else None))
        return self.words

    def voice_llm_up(self, endpoint: Endpoint | None) -> bool:
        self.log.lines.append(("voice_llm", endpoint.base_url if endpoint else None))
        return self.words

    #: speech-to-speech's own Python, and what fetching the speech models says.
    python: str | None = "/tools/s2s/bin/python"
    fetched: str | None = None

    def speech_python(self) -> str | None:
        return self.python

    def fetch_speech(self, python, repos, progress) -> str | None:
        self.log.lines.append(("fetch", python, [repo.id for repo in repos]))
        progress(0, 100)
        if isinstance(self.fetched, BaseException):
            raise self.fetched
        progress(100, 100)
        self.repos = list(repos)
        return self.fetched

    def models_ready(self, settings) -> bool:
        self.log.lines.append(("ready", settings.voice_server_stt))
        return self.ready

    def realtime_problem(self, endpoint: Endpoint):
        self.log.lines.append(("realtime", endpoint.base_url, endpoint.api_key))
        return self.realtime


class Recorder:
    def __init__(self, log: Log) -> None:
        self.log = log

    @contextlib.contextmanager
    def step(self, step: str, message: str, *, detail: str | None = None):
        # A step and a warning are shown by the app as they are: no command, no path.
        assert for_the_app(message), message
        self.log.lines.append(("step", step, message))
        if detail is not None:
            self.log.details.append((message, detail))
        yield

    def warn(self, message: str, *, detail: str | None = None) -> None:
        assert for_the_app(message), message
        self.log.lines.append(("warn", message))
        if detail is not None:
            self.log.details.append((message, detail))

    def error(self, message: str, *, log: Path | None = None,
              detail: str | None = None) -> None:
        # Every way `here` and `download` stop is a sentence the app can show as it is.
        assert for_the_app(message), message
        self.log.lines.append(("error", message, detail, log))

    def done(self, *ended: str) -> None:
        self.log.lines.append(("done", *ended))

    def progress(self, done: int, total: int | None) -> None:
        self.log.lines.append(("progress", done, total))


@pytest.fixture
def root(tmp_path) -> Path:
    """A checkout with both installers in it."""
    scripts = tmp_path / "checkout" / "scripts"
    scripts.mkdir(parents=True)
    for name in ("install-launchd.sh", "install-systemd.sh"):
        (scripts / name).write_text("#!/bin/sh\n")
    return tmp_path / "checkout"


def run_here(settings, machine, log, root, *, chosen="af_heart", save_ok=True,
             platform="linux", **kwargs):
    saved: list[dict] = []

    def save(values):
        log.lines.append(("save", dict(values)))
        saved.append(dict(values))
        return save_ok

    code = voice.here(settings, machine, Recorder(log), choose_voice=lambda: chosen, save=save,
                      root=root, platform=platform, **kwargs)
    return code, saved


# --- here ----------------------------------------------------------------------------------


def test_here_installs_saves_installs_the_unit_starts_and_only_then_is_the_voice(
    settings, root
):
    log = Log()
    machine = FakeMachine(log)
    words = settings.model_copy(update=WORDS)

    code, saved = run_here(words, machine, log, root)

    assert code == 0
    steps = [step for step, _message in log.of("step")]
    assert steps == ["install", "configure", "unit", "start"]
    # Each step is told before the slow work it names begins.
    kinds = log.kinds()
    assert kinds.index("step") < kinds.index("script")
    install, unit = log.of("script")
    assert install == (s2s_install_argv(),)
    assert unit == ([str(root / "scripts" / "install-systemd.sh"), "--voice"],)
    start = next(i for i, line in enumerate(log.lines) if line[:2] == ("step", "start"))
    assert log.lines[start + 1][0] == "wait"
    # Its models are in the cache: the start loads them, and downloads nothing.
    assert log.of("wait") == [("realtime", "http://127.0.0.1:8765/v1",
                               voice.VOICE_READY_START_S)]
    assert voice.VOICE_READY_START_S == 180.0
    # `VOICE_MODE` says it; the loopback address too, for a build rolled back to read.
    assert saved == [
        {"VOICE_SERVER_VOICE": "af_heart", "VOICE_SERVER_PORT": 8765},
        {"VOICE_MODE": "here", "VOICE_BASE_URL": "http://127.0.0.1:8765/v1",
         "VOICE_API_KEY": None},
    ]
    assert log.of("done") == [("http://127.0.0.1:8765/v1",)]
    assert log.of("error") == [] and log.of("warn") == []


def test_here_saves_what_it_is_also_given_with_the_voice_and_only_then(settings, root):
    """The first set-up's `VOICE_LLM`: saved with the voice once it answers, never before."""
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log, s2s="/b/s2s"),
                           log, root, also_save={"VOICE_LLM": "shared"})

    assert code == 0
    assert [values.get("VOICE_LLM") for values in saved] == [None, "shared"]
    assert saved[-1]["VOICE_MODE"] == "here"


def test_here_that_does_not_come_up_saves_nothing_it_was_also_given(settings, root):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS),
                           FakeMachine(log, s2s="/b/s2s", server_problem="no socket"), log,
                           root, also_save={"VOICE_LLM": "shared"})

    assert code == 1
    assert all("VOICE_LLM" not in values and "VOICE_MODE" not in values for values in saved)


def test_here_already_installed_skips_the_install(settings, root):
    log = Log()
    code, _saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log, s2s="/bin/s2s"),
                            log, root)

    assert code == 0
    assert "install" not in [step for step, _ in log.of("step")]
    assert [argv[0][1:] for argv in log.of("script")] == [["--voice"]]


def test_here_wants_a_local_model_for_its_words(settings, root):
    log = Log()

    code, saved = run_here(settings, FakeMachine(log), log, root)

    assert code == voice.REFUSED == 2
    assert log.lines == [("error", voice.NO_WORDS, voice.NO_WORDS_HINT, None)] and saved == []
    assert voice.NO_WORDS == ("Set up a local model first: the voice server takes its words "
                              "from it.")
    assert voice.NO_WORDS_HINT == "`keryx models use NAME` sets one up"


def test_here_says_no_words_in_the_callers_own_sentence(settings, root):
    log = Log()

    run_here(settings, FakeMachine(log), log, root, no_words="choose one first")

    assert log.of("error") == [("choose one first", voice.NO_WORDS_HINT, None)]


def test_here_with_too_little_disk_installs_nothing(settings, root):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log, free=10**9),
                           log, root)

    assert code == 1 and saved == [] and log.of("script") == []
    [(message, _detail, _log)] = log.of("error")
    assert "needs about 5 GB free" in message and "there is 1.0 GB" in message


def test_an_install_that_fails_saves_nothing(settings, root):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log, script_code=1),
                           log, root)

    assert code == 1 and saved == []
    assert log.of("error") == [("speech-to-speech could not be installed.",
                                "uv tool install exited with 1", None)]


def test_no_installer_beside_the_code_refuses_before_anything_is_installed(settings, tmp_path):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log), log,
                           tmp_path / "not-a-checkout")

    assert code == voice.REFUSED
    [(message, detail, _log)] = log.of("error")
    assert message == voice.NO_CHECKOUT
    assert detail.startswith("scripts/install-systemd.sh is not here")
    assert "from a clone of Keryx" in detail
    assert saved == [] and log.of("script") == [] and log.of("step") == []


def test_a_machine_with_neither_launchd_nor_systemd_is_refused(settings, root):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log), log, root,
                           platform="freebsd14")

    assert code == voice.REFUSED and saved == [] and log.of("script") == []
    assert log.of("error") == [("Keryx runs its servers under launchd or systemd, and "
                                "freebsd14 has neither", None, None)]
    told = Log()
    assert voice.install_unit_step("--llm", "Installing", FakeMachine(told).run_script,
                                   Recorder(told), root=root, platform="freebsd14") is False
    assert told.of("error")[0][0].startswith("Keryx runs its servers")
    assert told.of("script") == []


@pytest.mark.parametrize(("name", "problem"), [
    ("af_heart", False), ("zf_xiaoxiao", False), ("af_new2", False),
    ("", True), ("heart", True), ("af heart", True), ("--af_heart", True), ("AF_HEART", True),
])
def test_a_kokoro_voice_name_has_its_shape(name, problem):
    assert (voice.voice_name_problem(name) is not None) is problem


def test_a_unit_that_will_not_install_is_said_and_no_voice_is_saved(settings, root):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS),
                           FakeMachine(log, s2s="/bin/s2s", script_code=3), log, root,
                           platform="darwin")

    assert code == 1
    assert log.of("error") == [("The voice server's service could not be installed.",
                                "install-launchd.sh --voice exited with 3", None)]
    assert log.of("script")[0][0][0].endswith("install-launchd.sh")
    assert [values for values in saved if "VOICE_BASE_URL" in values] == []
    # Its installer writes the plist before loading it: what it left is removed, and said.
    script = str(root / "scripts" / "install-launchd.sh")
    assert log.of("script")[-1] == ([script, "--voice", "--uninstall"],)
    assert len(log.of("warn")) == 1 and "could not be removed" in log.of("warn")[0][0]
    assert "install-launchd.sh --voice --uninstall exited with 3" in log.details[0][1]
    assert log.kinds().index("warn") < log.kinds().index("error")


def test_a_unit_install_that_times_out_is_removed(settings, root):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s")
    machine.run_script = lambda argv: (log.lines.append(("script", list(argv)))
                                       or (0 if argv[-1] == "--uninstall" else voice.TIMED_OUT))

    code, _saved = run_here(settings.model_copy(update=WORDS), machine, log, root,
                            platform="darwin")

    assert code == 1
    assert log.of("error")[0][1] == "install-launchd.sh --voice did not finish within 120 s"
    assert log.of("warn") == [("The voice server's service was removed, so it does not "
                               "restart in a loop.",)]
    assert log.of("script")[-1][0][-1] == "--uninstall"


class CancelledAt(Recorder):
    """A report whose telling of one step is where the Cancel lands."""

    def __init__(self, log, at: str) -> None:
        super().__init__(log)
        self.at = at

    @contextlib.contextmanager
    def step(self, step: str, message: str, *, detail: str | None = None):
        if step == self.at:
            raise KeyboardInterrupt
        with super().step(step, message, detail=detail):
            yield


def test_a_cancel_as_the_start_is_told_still_removes_the_unit(settings, root):
    """No window between the unit and the start: the unit is guarded before the start
    step is told."""
    log = Log()
    script = str(root / "scripts" / "install-launchd.sh")

    with pytest.raises(KeyboardInterrupt):
        voice.here(settings.model_copy(update=WORDS), FakeMachine(log, s2s="/bin/s2s"),
                   CancelledAt(log, "start"), choose_voice=lambda: "af_heart",
                   save=lambda values: True, root=root, platform="darwin")

    assert [argv for (argv,) in log.of("script")] == [
        [script, "--voice"], [script, "--voice", "--uninstall"]]
    assert log.of("wait") == []


def test_a_unit_is_removed_with_cancel_held_off_until_it_is_done(root):
    """A second Cancel during the removal would kill the uninstaller and keep the unit:
    SIGTERM and SIGINT wait until it has finished, then land."""
    import signal

    held: list[set] = []

    def run(argv):
        held.append(set(signal.pthread_sigmask(signal.SIG_BLOCK, [])))
        return 0

    before = set(signal.pthread_sigmask(signal.SIG_BLOCK, []))

    assert voice.remove_unit("--voice", run, root=root, platform="darwin") == voice.REMOVED

    assert {signal.SIGTERM, signal.SIGINT} <= held[0]
    assert set(signal.pthread_sigmask(signal.SIG_BLOCK, [])) == before


def test_a_unit_guarded_twice_is_removed_once(root):
    """Guards nest — the start's inside the one that spans unit and start — and a Cancel
    removes the unit once."""
    ran: list = []

    def run(argv):
        ran.append(list(argv))
        return 0

    with pytest.raises(KeyboardInterrupt), \
            voice.removed_if_stopped("--voice", run, root=root, platform="darwin"), \
            voice.removed_if_stopped("--voice", run, root=root, platform="darwin"):
        raise KeyboardInterrupt

    assert len(ran) == 1 and ran[0][-1] == "--uninstall"


def test_a_cancel_while_the_unit_installs_removes_it(settings, root):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s")
    script = str(root / "scripts" / "install-launchd.sh")

    def run(argv):
        log.lines.append(("script", list(argv)))
        if argv[-1] == "--voice":
            raise KeyboardInterrupt
        return 0

    machine.run_script = run

    with pytest.raises(KeyboardInterrupt):
        run_here(settings.model_copy(update=WORDS), machine, log, root, platform="darwin")

    assert [argv for (argv,) in log.of("script")] == [
        [script, "--voice"], [script, "--voice", "--uninstall"]]
    assert log.of("error") == [] and log.of("wait") == []


def test_a_server_that_never_answers_points_at_its_log(settings, root):
    log = Log()
    problem = "could not open 127.0.0.1's Realtime socket"

    code, saved = run_here(settings.model_copy(update=WORDS),
                           FakeMachine(log, s2s="/bin/s2s", server_problem=problem), log, root)

    assert code == 1
    assert log.of("error") == [("The voice server did not come up, so its service was removed.",
                                f"{problem}; {voice.REMOVED}",
                                settings.state_dir / "logs" / "keryx-voice.err.log")]
    assert [values for values in saved if "VOICE_BASE_URL" in values] == []
    assert log.of("done") == []


def test_a_server_that_never_answers_has_its_unit_removed_before_the_error(settings, root):
    """No unit is left behind for launchd's KeepAlive to restart in a loop."""
    log = Log()
    script = str(root / "scripts" / "install-launchd.sh")

    code, _saved = run_here(settings.model_copy(update=WORDS),
                            FakeMachine(log, s2s="/bin/s2s", server_problem="no answer"),
                            log, root, platform="darwin")

    assert code == 1
    assert [argv for (argv,) in log.of("script")] == [
        [script, "--voice"], [script, "--voice", "--uninstall"]]
    assert log.kinds().index("error") > max(
        i for i, kind in enumerate(log.kinds()) if kind == "script")


def test_a_unit_that_cannot_be_removed_says_so(settings, root):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s", server_problem="no answer")
    machine.run_script = lambda argv: (log.lines.append(("script", list(argv)))
                                       or (4 if argv[-1] == "--uninstall" else 0))

    run_here(settings.model_copy(update=WORDS), machine, log, root, platform="darwin")

    [(message, detail, _log)] = log.of("error")
    assert message == "The voice server did not come up, and its service could not be removed."
    assert detail.endswith("its service could not be removed: install-launchd.sh --voice "
                           "--uninstall exited with 4")


@pytest.mark.parametrize("removal", [0, 4, OSError("gone")])
def test_a_cancel_while_the_server_starts_removes_its_unit_and_stays_a_cancel(
    settings, root, removal
):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s", server_problem=KeyboardInterrupt())
    script = str(root / "scripts" / "install-launchd.sh")

    def run(argv):
        log.lines.append(("script", list(argv)))
        if argv[-1] == "--uninstall" and isinstance(removal, BaseException):
            raise removal
        return removal if argv[-1] == "--uninstall" else 0

    machine.run_script = run

    with pytest.raises(KeyboardInterrupt):
        run_here(settings.model_copy(update=WORDS), machine, log, root, platform="darwin")

    assert [argv for (argv,) in log.of("script")] == [
        [script, "--voice"], [script, "--voice", "--uninstall"]]
    assert log.of("error") == [] and log.of("done") == []  # the cancel is the caller's to tell


def test_here_refuses_while_its_words_server_does_not_answer(settings, root):
    """The crash loop of 2026-10-07: a voice server installed while nothing served its
    words. Refused before anything is installed, saved or started."""
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log, words=False),
                           log, root)

    assert code == voice.REFUSED
    assert voice.NO_WORDS_SERVER == "The local model server isn't running: start it first."
    assert log.lines == [("words", "http://127.0.0.1:8090/v1"),
                         ("error", voice.NO_WORDS_SERVER, None, None)]
    assert saved == []


@pytest.mark.parametrize(("values", "asked", "said"), [
    ({"voice_llm": "here", "voice_llm_model": "qwen3.5-4b"},
     ("voice_llm", "http://127.0.0.1:8091/v1"), voice.NO_VOICE_LLM_SERVER),
    ({"voice_llm": "remote", "voice_llm_base_url": "http://gpu-box:11434/v1",
      "voice_llm_model": "qwen3:4b"}, ("words", "http://gpu-box:11434/v1"),
     voice.NO_REMOTE_VOICE_LLM),
])
def test_here_asks_the_voice_llm_it_takes_its_words_from(settings, root, values, asked, said):
    """No local agent is needed when the voice LLM is not the agent's: it is that server
    that has to answer before anything is installed — the voice's own one serving its own
    model (`voice_llm_up`), not merely answering on its port."""
    log = Log()

    code, saved = run_here(settings.model_copy(update=values), FakeMachine(log, words=False),
                           log, root)

    assert code == voice.REFUSED and saved == []
    assert log.lines[0] == asked
    asked = asked[1]
    assert log.of("error") == [(said, asked, None)]


@pytest.mark.parametrize(("values", "missing"), [
    ({"voice_llm": "here"}, "VOICE_LLM_MODEL"),
    ({"voice_llm": "remote", "voice_llm_model": "m"}, "VOICE_LLM_BASE_URL"),
])
def test_here_wants_the_voice_llm_it_names_before_anything(settings, root, values, missing):
    log = Log()

    code, saved = run_here(settings.model_copy(update={**WORDS, **values}), FakeMachine(log),
                           log, root, no_words="choose one first")

    assert code == voice.REFUSED and saved == []
    [(message, detail, _log)] = log.of("error")
    assert message == voice.NO_VOICE_LLM and missing in detail
    assert log.kinds() == ["error"]  # nothing asked, nothing installed


def test_a_voice_llm_here_goes_ahead_without_a_local_agent(settings, root):
    log = Log()
    values = {"voice_llm": "here", "voice_llm_model": "qwen3.5-4b"}

    code, _saved = run_here(settings.model_copy(update=values), FakeMachine(log), log, root)

    assert code == voice.OK
    assert log.lines[0] == ("voice_llm", "http://127.0.0.1:8091/v1")


def test_the_voice_says_whose_words_it_takes(settings):
    assert voice.words_model(settings.model_copy(update=WORDS)) == "qwen3-coder-30b-a3b"
    own = settings.model_copy(update={**WORDS, "voice_llm": "here",
                                      "voice_llm_model": "qwen3.5-4b"})
    assert voice.words_model(own) == "qwen3.5-4b"
    assert voice.words_model(settings.model_copy(update={"voice_llm": "here"})) is None


def test_the_voice_llms_own_server_is_up_only_serving_its_own_model(monkeypatch):
    """The agent's model server on the voice LLM's port answers too: it is not the voice's."""
    from keryx.localmodels import use

    served = {"http://127.0.0.1:8091/v1": (True, "qwen3.5-4b"),
              "http://127.0.0.1:8092/v1": (True, "qwen3-coder-30b-a3b"),
              "http://127.0.0.1:8093/v1": (False, None)}
    monkeypatch.setattr(use, "probe", lambda url: served[url])

    def at(port, model="qwen3.5-4b"):
        return Endpoint(f"http://127.0.0.1:{port}/v1", model=model)

    assert voice.voice_llm_up(at(8091)) is True
    assert voice.voice_llm_up(at(8092)) is False  # another model answers there
    assert voice.voice_llm_up(at(8093)) is False
    assert voice.voice_llm_up(Endpoint("http://gpu-box:11434/v1", model="m")) is False
    assert voice.voice_llm_up(None) is False
    assert voice.machine().voice_llm_up is voice.voice_llm_up


def test_the_voice_servers_port_steps_past_the_model_servers(settings, root):
    """A free port is not a port nobody is set to: the model servers may not be up yet."""
    log = Log()
    words = settings.model_copy(update={**WORDS, "voice_server_port": 8090})

    _code, saved = run_here(words, FakeMachine(log), log, root)

    assert saved[0]["VOICE_SERVER_PORT"] == 8092  # past the agent's 8090, the voice LLM's 8091
    assert log.of("free_port") == [(8090,), (8091,), (8092,)]


def test_the_voice_llms_unit_is_removed_when_its_start_is_stopped(root):
    """The crash-loop guard is the same for the voice LLM's unit as for the others."""
    ran: list = []

    with pytest.raises(KeyboardInterrupt), \
            voice.removed_if_stopped("--voice-llm", lambda argv: ran.append(argv) or 0,
                                     root=root, platform="darwin"):
        raise KeyboardInterrupt

    script = str(root / "scripts" / "install-launchd.sh")
    assert ran == [[script, "--voice-llm", "--uninstall"]]
    assert voice.SERVERS["--voice-llm"] == "The voice LLM server"


def test_the_words_server_is_asked_on_loopback_without_a_proxy_and_elsewhere_with_its_key(
    monkeypatch
):
    from keryx.localmodels import use

    asked: list = []
    monkeypatch.setattr(use, "probe", lambda url: asked.append(("probe", url)) or (True, "m"))
    monkeypatch.setattr(voice, "server_reachable",
                        lambda endpoint: asked.append(("server", endpoint.api_key)) or False)

    assert voice.words_up(Endpoint.parse("http://127.0.0.1:8090/v1")) is True
    assert voice.words_up(Endpoint.parse("http://gpu-box:11434/v1", api_key="lk")) is False
    assert voice.words_up(None) is False
    assert asked == [("probe", "http://127.0.0.1:8090/v1"), ("server", "lk")]
    assert voice.machine().words_up is voice.words_up


def test_a_save_that_is_refused_stops_there(settings, root):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log, s2s="/bin/s2s"),
                           log, root, save_ok=False)

    assert code == 1 and len(saved) == 1
    assert log.of("script") == [] and log.of("done") == []


def test_a_voice_kokoro_is_not_known_to_have_is_kept_with_a_warning(settings, root):
    log = Log()

    code, saved = run_here(settings.model_copy(update=WORDS), FakeMachine(log, s2s="/bin/s2s"),
                           log, root, chosen="zf_xiaoxiao")

    assert code == 0 and saved[0]["VOICE_SERVER_VOICE"] == "zf_xiaoxiao"
    [(warning,)] = log.of("warn")
    assert "zf_xiaoxiao" in warning and "keryx" not in warning
    assert log.details == [(warning, "`keryx models list` shows the listed ones")]
    # Said while the voice is configured, which is the step it belongs to.
    configure = next(i for i, line in enumerate(log.lines) if line[:2] == ("step", "configure"))
    assert log.lines.index(("warn", warning)) > configure


def test_a_port_taken_by_another_is_moved_and_our_own_is_kept(settings, root):
    log = Log()
    words = settings.model_copy(update=WORDS)
    _code, saved = run_here(words, FakeMachine(log, s2s="/bin/s2s", ports={8765: 8766}), log, root)
    assert saved[0]["VOICE_SERVER_PORT"] == 8766
    assert saved[-1]["VOICE_BASE_URL"] == "http://127.0.0.1:8766/v1"

    log = Log()
    ours = words.model_copy(update={"voice_base_url": "http://127.0.0.1:18765/v1",
                                    "voice_server_port": 18765})
    _code, saved = run_here(ours, FakeMachine(log, s2s="/bin/s2s", ports={18765: 18766}),
                            log, root)
    assert saved[0]["VOICE_SERVER_PORT"] == 18765 and log.of("free_port") == []


def test_here_downloads_the_speech_models_before_it_configures_anything(settings, root):
    """The server's first start is never a long silent download: the models come first, as
    `voice download` fetches them, for the voice chosen."""
    log = Log()
    machine = FakeMachine(log, ready=False)

    code, saved = run_here(settings.model_copy(update=WORDS), machine, log, root,
                           chosen="bm_george", platform="darwin")

    assert code == 0
    assert [step for step, _message in log.of("step")] == [
        "install", "download", "configure", "unit", "start"]
    assert log.of("progress") == [(0, 100), (100, 100)]
    assert "voices/bm_george.safetensors" in machine.repos[1].needs
    assert log.of("wait")[0][-1] == voice.VOICE_READY_START_S  # just fetched: loaded, quickly
    assert log.kinds().index("fetch") < log.kinds().index("save")
    assert len(log.of("script")) == 2  # the install and the unit


def test_here_with_its_models_downloaded_does_not_download(settings, root):
    log = Log()

    run_here(settings.model_copy(update=WORDS), FakeMachine(log, s2s="/bin/s2s"), log, root)

    assert log.of("fetch") == [] and log.of("ready") == [("parakeet-tdt",)]


@pytest.mark.parametrize("fetched", ["a/one could not be downloaded: OSError: full",
                                     KeyboardInterrupt()])
def test_here_whose_download_stops_installs_no_unit_and_saves_nothing(settings, root, fetched):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s", ready=False)
    machine.fetched = fetched

    if isinstance(fetched, BaseException):
        with pytest.raises(KeyboardInterrupt):
            run_here(settings.model_copy(update=WORDS), machine, log, root)
        assert log.of("error") == []  # the cancel is the caller's to tell
    else:
        code, _saved = run_here(settings.model_copy(update=WORDS), machine, log, root)
        assert code == 1 and log.of("error") == [
            ("The voice's speech models could not be downloaded.", fetched, None)]
    assert log.of("script") == [] and log.of("save") == [] and log.of("done") == []


def test_here_without_speech_to_speechs_python_installs_no_unit(settings, root):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s", ready=False)
    machine.python = None

    code, _saved = run_here(settings.model_copy(update=WORDS), machine, log, root)

    assert code == 1 and log.of("script") == [] and log.of("save") == []


def test_here_with_a_speech_model_keryx_cannot_name_leaves_it_to_the_first_start(
    settings, root
):
    """An owner's whisper-mlx, kept from before: it is no longer offered, but it is still
    set up — its models come with its first start, as they always did."""
    log = Log()
    chosen = settings.model_copy(update={**WORDS, "voice_server_stt": "whisper-mlx"})

    code, _saved = run_here(chosen, FakeMachine(log, s2s="/bin/s2s", ready=False), log, root)

    assert code == 0 and log.of("fetch") == []
    [(warning,)] = log.of("warn")
    assert "--stt whisper-mlx" in warning
    # Its first start downloads them: it is given the long wait.
    assert log.of("wait")[0][-1] == voice.VOICE_START_S == 1200.0


def test_models_ready_is_asked_of_the_voice_chosen_not_the_one_before(settings, root):
    """A Kokoro voice is a file of its own: the models ready for af_heart are not ready for
    a newly chosen bm_george whose file is missing."""
    from keryx.localmodels import speech

    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s")
    asked: list[str] = []

    def models_ready(chosen):
        asked.append(chosen.voice_server_voice)
        return chosen.voice_server_voice == "af_heart"

    machine.models_ready = models_ready

    run_here(settings.model_copy(update=WORDS), machine, log, root, chosen="bm_george",
             platform="darwin")

    assert asked == ["bm_george"] and log.of("fetch")
    assert "voices/bm_george.safetensors" in machine.repos[1].needs
    # And the real check says so, with only that voice's file missing.
    [kokoro] = speech.tts_repos("kokoro", "bm_george", platform="darwin")
    assert "voices/bm_george.safetensors" in kokoro.needs


def test_an_installer_that_times_out_is_killed_with_everything_it_started(
    tmp_path, monkeypatch
):
    """A timed-out install leaves no launchctl or uv running behind it."""
    import os
    import sys
    import time

    monkeypatch.setattr(voice, "INSTALL_TIMEOUT_S", 0.5)
    pidfile = tmp_path / "child.pid"
    script = tmp_path / "install-launchd.sh"
    script.write_text(f"#!/bin/sh\n{sys.executable} -c 'import time; time.sleep(60)' &\n"
                      f"echo $! > {pidfile}\nwait\n")
    script.chmod(0o755)

    assert voice.run_detached([str(script), "--voice"]) == voice.TIMED_OUT

    child = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the installer's own child outlived it")


def test_an_installer_cancelled_is_stopped_with_everything_it_started(tmp_path, monkeypatch):
    import subprocess

    killed: list = []
    monkeypatch.setattr("os.killpg", lambda pgid, sig: killed.append((pgid, sig)))

    class Child:
        pid = 4242
        waited = 0

        def wait(self, timeout=None):
            self.waited += 1
            if self.waited == 1:
                raise KeyboardInterrupt
            return -9

        def poll(self):
            return None

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: Child())

    with pytest.raises(KeyboardInterrupt):
        voice.run_detached(["/repo/scripts/install-launchd.sh", "--voice"])

    assert killed and killed[0][0] == 4242


# --- the speech models --------------------------------------------------------------------


def run_download(settings, machine, log, **kwargs):
    return voice.download(settings, machine, Recorder(log), platform="darwin", **kwargs)


def test_download_installs_speech_to_speech_then_fetches_what_the_settings_need(settings):
    from keryx.localmodels import speech

    log = Log()

    code = run_download(settings, FakeMachine(log), log)

    assert code == 0
    assert [step for step, _message in log.of("step")] == ["install", "download"]
    assert log.of("script") == [(s2s_install_argv(),)]
    assert log.of("fetch") == [("/tools/s2s/bin/python",
                                [repo.id for repo in speech.needed(settings, platform="darwin")])]
    assert log.of("progress") == [(0, 100), (100, 100)]
    assert log.of("done") == [("parakeet-tdt", "kokoro")]
    # Each step is told before the slow work it names begins.
    assert log.kinds().index("step") < log.kinds().index("script")
    assert log.kinds().index("fetch") > [i for i, k in enumerate(log.kinds()) if k == "step"][1]


def test_download_with_speech_to_speech_installed_only_fetches(settings):
    log = Log()

    code = run_download(settings, FakeMachine(log, s2s="/bin/s2s"), log)

    assert code == 0 and log.of("script") == []
    assert [step for step, _message in log.of("step")] == ["download"]


def test_download_of_models_keryx_cannot_name_is_refused_before_anything(settings):
    log = Log()

    code = run_download(settings.model_copy(update={"voice_server_stt": "whisper-mlx"}),
                        FakeMachine(log), log)

    assert code == voice.REFUSED
    [(message, _detail, _log)] = log.of("error")
    assert "--stt whisper-mlx" in message
    assert log.of("script") == [] and log.of("step") == [] and log.of("fetch") == []


@pytest.mark.parametrize(("arrange", "said"), [
    ({"script_code": 1}, "speech-to-speech could not be installed"),
    ({"free": 10**9}, "needs about 5 GB free"),
])
def test_download_whose_install_fails_fetches_nothing(settings, arrange, said):
    log = Log()

    code = run_download(settings, FakeMachine(log, **arrange), log)

    assert code == 1 and log.of("fetch") == [] and log.of("done") == []
    assert said in log.of("error")[0][0]


def test_download_without_speech_to_speechs_own_python_says_so(settings):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s")
    machine.python = None

    code = run_download(settings, machine, log)

    assert code == 1 and log.of("fetch") == []
    assert "its own Python" in log.of("error")[0][0]


def test_download_that_stops_says_why_and_is_not_done(settings):
    log = Log()
    machine = FakeMachine(log, s2s="/bin/s2s")
    machine.fetched = "a/one could not be downloaded: OSError: disk full"

    code = run_download(settings, machine, log)

    assert code == 1 and log.of("done") == []
    assert log.of("error") == [("The voice's speech models could not be downloaded.",
                                "a/one could not be downloaded: OSError: disk full", None)]


def test_the_machine_downloads_through_speech_to_speechs_own_python(monkeypatch):
    from keryx.localmodels import runtimes, speech

    monkeypatch.setattr(runtimes, "speech_to_speech_python", lambda: "/tool/bin/python")
    monkeypatch.setattr(speech, "fetch", lambda python, repos, progress: f"{python} asked")
    machine = voice.machine()

    assert machine.speech_python() == "/tool/bin/python"
    assert machine.fetch_speech("/p", [], lambda done, total: None) == "/p asked"


def test_the_download_is_told_as_json_lines_ending_once():
    lines: list[str] = []
    events = voice.DownloadJsonSteps(lines.append)

    events.step("install", "Installing")
    events.progress(5, None)
    events.step("download", "Downloading")
    events.progress(50, 100)
    events.done("parakeet-tdt", "kokoro")
    events.error("late")

    import json

    told = [json.loads(line) for line in lines]
    assert told[1] == {"event": "progress", "step": "install", "done": 5, "total": None}
    assert told[-2] == {"event": "progress", "step": "download", "done": 50, "total": 100}
    assert told[-1] == {"event": "done", "stt": "parakeet-tdt", "tts": "kokoro"}


def test_the_download_is_told_in_lines_on_a_terminal():
    said: list[tuple] = []
    steps = voice.DownloadTextSteps(lambda message, err=False: said.append((message, err)))

    steps.progress(0, None)
    steps.progress(1 * 10**9, 4 * 10**9)
    steps.progress(int(1.1 * 10**9), 4 * 10**9)  # not a tenth further on: not said
    steps.progress(4 * 10**9, 4 * 10**9)
    steps.done("parakeet-tdt", "kokoro")

    assert [message for message, _err in said] == [
        "1.0 of 4.0 GB", "4.0 of 4.0 GB",
        "the voice's speech models are downloaded: parakeet-tdt to hear, kokoro to speak",
    ]


# --- the voice the wizard offers first -----------------------------------------------------


def test_the_current_voice_is_the_one_chosen_else_the_personas():
    store = ConfigStore()
    assert voice.current_voice(Settings(_env_file=None, openai_api_key="t"), store) == "af_heart"

    store.set({"ASSISTANT_NAME": "Jarvis"})
    assert voice.current_voice(Settings(_env_file=None, openai_api_key="t"), store) == "bm_george"

    store.set({"VOICE_SERVER_VOICE": "bf_emma"})
    assert voice.current_voice(Settings(_env_file=None, openai_api_key="t"), store) == "bf_emma"


# --- a server elsewhere, and OpenAI --------------------------------------------------------


def test_a_server_elsewhere_is_warned_about_and_asked_for_a_session():
    log = Log()
    machine = FakeMachine(log, realtime="could not open gpu's Realtime socket")

    check = voice.check_server("http://192.168.1.20:8765", "vk", probes=machine,
                               report=Recorder(log))

    assert check.endpoint.base_url == "http://192.168.1.20:8765/v1"
    assert check.problem == "could not open gpu's Realtime socket"
    assert len(check.warnings) == 1 and "spoken PIN" in check.warnings[0]
    assert log.of("warn") == [(check.warnings[0],)]
    assert log.of("realtime") == [("http://192.168.1.20:8765/v1", "vk")]
    assert log.kinds().index("step") < log.kinds().index("realtime")
    assert check.values(Settings()) == {"VOICE_MODE": "server",
                                        "VOICE_BASE_URL": "http://192.168.1.20:8765/v1",
                                        "VOICE_API_KEY": "vk"}
    blank = voice.check_server("http://gpu:8765", "", probes=machine, report=Recorder(Log()))
    assert blank.values(Settings())["VOICE_API_KEY"] is None


def test_an_address_with_credentials_in_it_is_refused():
    with pytest.raises(ValueError, match="user or password"):
        voice.check_server("http://me:pw@gpu:8765", None, probes=FakeMachine(Log()),
                           report=Recorder(Log()))


def test_openai_keeps_the_voice_servers_address_and_key_for_the_way_back():
    """`VOICE_MODE` says where the voice is, so the server's address and key can stay: a
    switch back to it finds them where they were."""
    assert voice.to_openai(Settings()) == {"VOICE_MODE": "openai"}


@pytest.mark.parametrize(("where", "pipeline", "cleared"), [
    ("openai", "three-model", True), ("server", "three-model", True),
    ("here", "speech-to-speech", True), ("here", "three-model", False),
    ("openai", "speech-to-speech", False), ("openai", None, False),
])
def test_each_mode_clears_a_pipeline_it_does_not_offer(where, pipeline, cleared):
    """The store refuses a `VOICE_PIPELINE` the mode does not offer, so moving the voice
    takes one the new mode would not have along with it."""
    values = voice.as_mode(Settings(voice_pipeline=pipeline), where)

    assert values["VOICE_MODE"] == where
    assert ("VOICE_PIPELINE" in values) is cleared
    if cleared:
        assert values["VOICE_PIPELINE"] is None


# --- status --------------------------------------------------------------------------------


class Asked:
    def __init__(self, *, program=None, unit=False, up=False, server=True,
                 ready=False, llm_unit=False, words=True, own=True) -> None:
        self.program, self.unit, self.up, self.server = program, unit, up, server
        self.ready, self.llm_unit, self.words, self.own = ready, llm_unit, words, own
        self.probed: list[str] = []
        self.servers: list[Endpoint] = []
        #: The voice LLM's servers asked, as (which probe, its address).
        self.llms: list[tuple[str, str]] = []

    def status(self, settings):
        return voice.status(
            settings, program=lambda: self.program,
            installed=lambda kind: (kind == "voice" and self.unit
                                    or kind == "voice_llm" and self.llm_unit),
            probe=lambda url: self.probed.append(url) or (self.up, None),
            server_reachable=lambda endpoint: self.servers.append(endpoint) or self.server,
            models_ready=lambda settings: self.ready,
            llm_up=lambda endpoint: self.llms.append(("words", endpoint.base_url))
            or self.words,
            own_llm_up=lambda endpoint: self.llms.append(("own", endpoint.base_url))
            or self.own,
        )


def test_status_on_openai_without_a_local_model_needs_one(settings):
    asked = Asked()

    document = asked.status(settings)

    assert document == {
        "mode": "openai", "base_url": None,
        "realtime_model": settings.openai_realtime_model, "voice": settings.voice,
        "assistant": settings.assistant_name, "openai_key_set": True,
        "here": {"installed": False, "program": None, "voice": settings.voice_server_voice,
                 "port": 8765, "unit_installed": False, "reachable": False,
                 "words_model": None, "stt": "parakeet-tdt", "tts": "kokoro",
                 "models_ready": False},
        "needs": "local_agent_model",
        "server": {"reachable": None},
        "llm": {"source": "shared", "model": None, "url": None, "reachable": None,
                "unit_installed": False},
        "pipelines": {"openai": ["speech-to-speech"], "here": ["three-model"],
                      "server": ["speech-to-speech"]},
    }
    assert asked.servers == []  # nothing elsewhere is asked when it is not the voice


def test_status_here_is_the_voice_server_on_this_machine(settings):
    asked = Asked(program="/bin/s2s", unit=True, up=True, ready=True)
    here = settings.model_copy(update={**WORDS, "voice_base_url": "http://127.0.0.1:8765/v1",
                                       "voice_server_voice": "bm_george"})

    document = asked.status(here)

    assert document["mode"] == "here" and document["voice"] == "bm_george"
    assert document["base_url"] == "http://127.0.0.1:8765/v1"
    assert document["here"] == {"installed": True, "program": "/bin/s2s", "voice": "bm_george",
                                "port": 8765, "unit_installed": True, "reachable": True,
                                "words_model": "qwen3-coder-30b-a3b", "stt": "parakeet-tdt",
                                "tts": "kokoro", "models_ready": True}
    assert document["needs"] is None and document["server"] == {"reachable": None}
    assert asked.probed == ["http://127.0.0.1:8765/v1"]
    assert document["llm"] == {"source": "shared", "model": "qwen3-coder-30b-a3b",
                               "url": "http://127.0.0.1:8090/v1", "reachable": True,
                               "unit_installed": False}
    assert asked.llms == [("words", "http://127.0.0.1:8090/v1")]


def test_status_says_a_voice_llm_of_its_own_and_asks_its_server_what_it_serves(settings):
    asked = Asked(llm_unit=True, own=False)
    own = settings.model_copy(update={"voice_llm": "here", "voice_llm_model": "qwen3.5-4b"})

    document = asked.status(own)

    assert document["llm"] == {"source": "here", "model": "qwen3.5-4b",
                               "url": "http://127.0.0.1:8091/v1", "reachable": False,
                               "unit_installed": True}
    assert asked.llms == [("own", "http://127.0.0.1:8091/v1")]
    assert document["needs"] is None and document["here"]["words_model"] == "qwen3.5-4b"


@pytest.mark.parametrize("update", [
    {"voice_llm": "here"},
    {"voice_llm": "remote", "voice_llm_model": "gpt-5-mini"},
    {"voice_llm": "remote", "voice_llm_base_url": "https://api.openai.com/v1"},
])
def test_status_needs_a_voice_llm_while_one_of_its_own_names_none(settings, update):
    """Not the local agent's model: the voice LLM is the voice's own, or elsewhere."""
    document = Asked().status(settings.model_copy(update={**WORDS, **update}))

    assert document["needs"] == "voice_llm"
    assert document["llm"]["model"] is None and document["here"]["words_model"] is None


@pytest.mark.parametrize(("mode", "asked_it"), [("openai", False), ("here", True)])
def test_status_asks_a_voice_llm_elsewhere_only_while_the_voice_is_here(settings, mode,
                                                                        asked_it):
    asked = Asked(words=True)
    there = settings.model_copy(update={
        "voice_llm": "remote", "voice_llm_base_url": "https://api.openai.com/v1",
        "voice_llm_model": "gpt-5-mini", "voice_mode_explicit": mode})

    llm = asked.status(there)["llm"]

    assert llm["source"] == "remote" and llm["url"] == "https://api.openai.com/v1"
    assert llm["reachable"] is (True if asked_it else None)
    assert asked.llms == ([("words", "https://api.openai.com/v1")] if asked_it else [])
    assert "sk-test" not in str(llm)


def test_status_server_asks_the_server_and_never_says_its_key(settings):
    asked = Asked(server=False)
    there = settings.model_copy(update={"voice_base_url": "http://gpu:8765/v1",
                                        "voice_api_key": "vk-secret", "openai_api_key": None})

    document = asked.status(there)

    assert document["mode"] == "server" and document["server"] == {"reachable": False}
    assert document["openai_key_set"] is False
    assert [endpoint.api_key for endpoint in asked.servers] == ["vk-secret"]
    assert "vk-secret" not in str(document)
    # A voice server elsewhere on our own port is still not ours.
    assert voice.mode(there.model_copy(update={"voice_base_url": "http://gpu:8765/v1"})) == "server"


def test_the_mode_is_voice_mode_once_it_is_set(settings):
    for mode in ("openai", "here", "server"):
        assert voice.mode(settings.model_copy(update={"voice_mode_explicit": mode})) == mode
    nowhere = Asked().status(settings.model_copy(update={"voice_mode_explicit": "server"}))
    assert nowhere["mode"] == "server" and nowhere["server"] == {"reachable": None}


def test_a_server_that_answers_anything_short_of_a_server_error_is_reachable():
    calls: list[dict] = []

    def answering(code):
        def get(url, **kwargs):
            calls.append({"url": url, **kwargs})
            return httpx.Response(code, request=httpx.Request("GET", url))
        return get

    endpoint = Endpoint.parse("http://gpu:8765", api_key="vk")
    assert voice.server_reachable(endpoint, get=answering(404)) is True
    assert voice.server_reachable(endpoint, get=answering(503)) is False
    assert voice.server_reachable(endpoint, get=answering(407)) is False  # a proxy, not it
    assert calls[0]["url"] == "http://gpu:8765/v1/models"
    assert calls[0]["headers"] == {"Authorization": "Bearer vk"}
    assert calls[0]["timeout"] == voice.SERVER_REACH_S == 2.0
    assert calls[0]["trust_env"] is True  # a server elsewhere may be reached through one

    tunnel = Endpoint.parse("http://127.0.0.1:18765")  # an ssh tunnel: never via a proxy
    assert voice.server_reachable(tunnel, get=answering(200)) is True
    assert calls[-1]["trust_env"] is False

    def refused(url, **kwargs):
        raise httpx.ConnectError("refused")

    assert voice.server_reachable(endpoint, get=refused) is False


def test_a_voice_that_answered_but_could_not_be_saved_is_not_done(settings, root):
    log = Log()
    answers = iter([True, False])
    code = voice.here(settings.model_copy(update=WORDS), FakeMachine(log, s2s="/bin/s2s"),
                      Recorder(log), choose_voice=lambda: "af_heart",
                      save=lambda values: next(answers), root=root, platform="linux")

    assert code == 1 and log.of("done") == [] and log.of("wait")


def test_an_installer_runs_with_nothing_on_its_stdin_and_its_output_off_stdout(capfd):
    import sys

    code = voice.run_detached([sys.executable, "-c",
                               "import sys; print('installing'); print(sys.stdin.read() == '')"])

    out, err = capfd.readouterr()
    assert code == 0 and out == "" and err.split() == ["installing", "True"]
    assert voice.run_detached(["/no/such/installer"]) == 127


def test_a_units_installer_that_hangs_is_stopped_and_said_to_have_failed(
    tmp_path, monkeypatch, capfd
):
    import sys

    monkeypatch.setattr(voice, "INSTALL_TIMEOUT_S", 0.2)
    script = tmp_path / "install-launchd.sh"
    script.write_text(f"#!{sys.executable}\nimport time; time.sleep(30)\n")
    script.chmod(0o755)

    code = voice.run_detached([str(script), "--voice"])

    assert code == voice.TIMED_OUT == 124
    assert "install-launchd.sh did not finish within 0.2 s" in capfd.readouterr().err
    assert voice.exited("install-launchd.sh --voice", voice.TIMED_OUT) == (
        "install-launchd.sh --voice did not finish within 0.2 s")
    assert voice.exited("install-launchd.sh --voice", 3) == "install-launchd.sh --voice exited " \
                                                            "with 3"


def test_only_a_units_installer_is_timed_never_a_download(monkeypatch):
    """uv installing speech-to-speech, brew or ollama pulling take as long as they take."""
    import subprocess

    asked: dict = {}

    class Child:
        pid = 424242
        returncode = 0

        def __init__(self, argv, **kwargs):
            asked[argv[0]] = kwargs.get("start_new_session", False)

        def wait(self, timeout=None):
            asked[f"{self.argv0} timeout"] = timeout
            return 0

    def popen(argv, **kwargs):
        child = Child(argv, **kwargs)
        child.argv0 = argv[0]
        return child

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr("os.killpg", lambda pgid, sig: pytest.fail("nothing to kill"))

    voice.run_detached(["/repo/scripts/install-systemd.sh", "--voice", "--uninstall"])
    voice.run_detached(["uv", "tool", "install", "speech-to-speech"])

    assert asked == {"/repo/scripts/install-systemd.sh": True,
                     "/repo/scripts/install-systemd.sh timeout": voice.INSTALL_TIMEOUT_S,
                     "uv": False, "uv timeout": None}


# --- a live call is never cut off -----------------------------------------------------------


def test_here_over_a_voice_here_with_a_live_call_is_refused_before_anything(settings, root):
    log = Log()
    here_ = settings.model_copy(update={**WORDS, "voice_mode_explicit": "here"})

    code, saved = run_here(here_, FakeMachine(log, s2s="/b/s2s", live=1), log, root)

    assert code == 1 and saved == []
    assert log.kinds() == ["live_calls", "error"]
    assert log.of("error") == [(voice.LIVE_CALL, "1 live call(s)", None)]


@pytest.mark.parametrize(("mode", "live"), [("openai", 2), ("here", 0), ("here", None)])
def test_here_goes_on_when_no_call_could_be_cut_off(settings, root, mode, live):
    log = Log()
    chosen = settings.model_copy(update={**WORDS, "voice_mode_explicit": mode})

    code, _saved = run_here(chosen, FakeMachine(log, s2s="/b/s2s", live=live), log, root)

    assert code == 0
    assert (("live_calls",) in log.lines) is (mode == "here")


def test_the_machine_asks_keryx_how_many_calls_are_live(monkeypatch, settings):
    monkeypatch.setattr("keryx.restart.health.health_probe", lambda settings: 4)

    assert voice.machine().live_calls(settings) == 4


# --- a voice here that worked is put back, never removed -----------------------------------


#: A voice already here, on a voice and port of its own, which answered before.
WORKING = {**WORDS, "voice_mode_explicit": "here", "voice_server_voice": "af_heart",
           "voice_server_port": 8765, "voice_base_url": "http://127.0.0.1:8765/v1"}


def test_a_new_voice_that_does_not_come_up_puts_the_working_one_back(settings, root):
    log = Log()
    machine = FakeMachine(log, s2s="/b/s2s")
    answers = iter(["no answer", None])  # the new voice does not answer; the old one does
    machine.wait_for_server = lambda endpoint, kind, timeout: (
        log.lines.append(("wait", kind, endpoint.base_url, timeout)) or next(answers))
    script = str(root / "scripts" / "install-launchd.sh")

    code, saved = run_here(settings.model_copy(update=WORKING), machine, log, root,
                           chosen="bm_george", platform="darwin")

    assert code == 1
    assert [argv for (argv,) in log.of("script")] == [[script, "--voice"], [script, "--voice"]]
    assert saved == [{"VOICE_SERVER_VOICE": "bm_george", "VOICE_SERVER_PORT": 8765},
                     {"VOICE_SERVER_VOICE": "af_heart", "VOICE_SERVER_PORT": 8765}]
    [(message, detail, _log)] = log.of("error")
    assert "the voice it had answers again" in message and detail == "no answer"


def test_a_working_voice_that_does_not_come_back_either_has_its_unit_removed(settings, root):
    log = Log()
    script = str(root / "scripts" / "install-launchd.sh")

    code, _saved = run_here(settings.model_copy(update=WORKING),
                            FakeMachine(log, s2s="/b/s2s", server_problem="no answer"), log,
                            root, chosen="bm_george", platform="darwin")

    assert code == 1
    assert [argv for (argv,) in log.of("script")] == [
        [script, "--voice"], [script, "--voice"], [script, "--voice", "--uninstall"]]
    [(message, _detail, _log)] = log.of("error")
    assert "did not come back either" in message


def test_a_cancel_over_a_working_voice_puts_it_back_and_stays_a_cancel(settings, root):
    log = Log()
    saved: list[dict] = []
    script = str(root / "scripts" / "install-launchd.sh")

    with pytest.raises(KeyboardInterrupt):
        voice.here(settings.model_copy(update=WORKING),
                   FakeMachine(log, s2s="/b/s2s", server_problem=KeyboardInterrupt()),
                   Recorder(log), choose_voice=lambda: "bm_george",
                   save=lambda values: saved.append(dict(values)) or True, root=root,
                   platform="darwin")

    # The unit the new voice never answered on goes, and the old one's comes back.
    assert [argv for (argv,) in log.of("script")][-1] == [script, "--voice"]
    assert saved[-1] == {"VOICE_SERVER_VOICE": "af_heart", "VOICE_SERVER_PORT": 8765}


def test_a_cancel_over_a_voice_here_that_was_not_answering_removes_the_unit(settings, root):
    """`VOICE_MODE=here` with no server answering: nothing seen working is put back."""
    log = Log()
    saved: list[dict] = []
    script = str(root / "scripts" / "install-launchd.sh")

    with pytest.raises(KeyboardInterrupt):
        voice.here(settings.model_copy(update=WORKING),
                   FakeMachine(log, s2s="/b/s2s", server_problem=KeyboardInterrupt(),
                               realtime="no answer"),
                   Recorder(log), choose_voice=lambda: "bm_george",
                   save=lambda values: saved.append(dict(values)) or True, root=root,
                   platform="darwin")

    assert [argv for (argv,) in log.of("script")][-1] == [script, "--voice", "--uninstall"]
    assert saved == [{"VOICE_SERVER_VOICE": "bm_george", "VOICE_SERVER_PORT": 8765}]
