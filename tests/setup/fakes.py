"""A scripted terminal and a fake outside world for `keryx setup`.

`ScriptedPrompter` answers each question from a list of `(fragment, answer)` pairs, taken
in order: the question's text must contain the fragment, so a test that drifts out of step
with the wizard fails at the question that moved rather than three questions later. An
answer that is an exception is raised instead (`Aborted`, for ctrl-c). Everything the
wizard says is kept in `said`, one `(kind, text)` per line.
"""

import contextlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from keryx.agents.base import RunResult
from keryx.endpoints import Probe
from keryx.integrations.slack import Connection, SlackResult, Workspace
from keryx.issues import GhStatus
from keryx.localmodels.hardware import Hardware
from keryx.notify.twilio_out import TwilioError, TwilioNumber
from keryx.setup.context import Probes
from keryx.setup.service import ServiceError
from keryx.setup.ui import Choice


class ScriptedPrompter:
    def __init__(self, answers: Sequence[tuple[str, Any]] = ()) -> None:
        self.answers = list(answers)
        self.said: list[tuple[str, str]] = []
        self.asked: list[tuple[str, str]] = []
        self.choices: dict[str, list[Choice]] = {}
        #: What each secret question offered to keep.
        self.currents: dict[str, str] = {}

    # --- saying ----------------------------------------------------------------------

    def _say(self, kind: str, text: str) -> None:
        self.said.append((kind, text))

    def intro(self, title: str, subtitle: str = "") -> None:
        self._say("intro", f"{title} {subtitle}")

    def section(self, title: str, step=None) -> None:
        self._say("section", title)

    def note(self, text: str) -> None:
        self._say("note", text)

    def success(self, text: str) -> None:
        self._say("success", text)

    def warn(self, text: str) -> None:
        self._say("warn", text)

    def error(self, text: str) -> None:
        self._say("error", text)

    def markdown(self, text: str) -> None:
        self._say("markdown", text)

    def panel(self, title: str, body: str) -> None:
        self._say("panel", f"{title}\n{body}")

    def link(self, url: str) -> None:
        self._say("link", url)

    def table(self, headers, rows) -> None:
        for row in rows:
            self._say("table", " | ".join(row))

    def outro(self, text: str) -> None:
        self._say("outro", text)

    @contextlib.contextmanager
    def spinner(self, message: str):
        self._say("spinner", message)
        yield

    @contextlib.contextmanager
    def progress(self, message: str, total: int):
        self._say("progress", message)
        self.progressed: list[int] = []
        yield self.progressed.append

    # --- asking ----------------------------------------------------------------------

    def _answer(self, kind: str, message: str) -> Any:
        self.asked.append((kind, message))
        if not self.answers:
            raise AssertionError(f"unscripted {kind}: {message!r}")
        fragment, answer = self.answers.pop(0)
        if fragment not in message:
            raise AssertionError(f"expected a question with {fragment!r}, got {kind}: {message!r}")
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, Lazy):
            return answer.read()
        return answer

    def select(self, message, choices, *, default=None) -> str:
        self.choices[message] = list(choices)
        answer = self._answer("select", message)
        if answer is DEFAULT and default is None:
            raise AssertionError(f"{message!r} has no default to take")
        return default if answer is DEFAULT else answer

    def checkbox(self, message, choices) -> list[str]:
        self.choices[message] = list(choices)
        answer = self._answer("checkbox", message)
        if answer is DEFAULT:
            return [choice.value for choice in choices if choice.checked]
        return answer

    def text(self, message, *, default="", validate=None, multiline=False) -> str:
        answer = self._answer("text", message)
        answer = default if answer is DEFAULT else answer
        if validate is not None and (problem := validate(answer)):
            raise AssertionError(f"{message!r} refused {answer!r}: {problem}")
        return answer

    def secret(self, message, *, validate=None, current="") -> str:
        self.currents[message] = current
        answer = self._answer("secret", message)
        if answer is DEFAULT:
            if not current:
                raise AssertionError(f"{message!r} has nothing to keep")
            return current
        if validate is not None and (problem := validate(answer)):
            raise AssertionError(f"{message!r} refused a secret: {problem}")
        return answer

    def confirm(self, message, *, default=True) -> bool:
        answer = self._answer("confirm", message)
        return default if answer is DEFAULT else answer

    # --- reading back ----------------------------------------------------------------

    def lines(self, kind: str | None = None) -> list[str]:
        return [text for said, text in self.said if kind is None or said == kind]

    def done(self) -> bool:
        return not self.answers


#: Take whatever the question offers by default.
DEFAULT = object()

#: A Client ID and Secret of the shapes Google issues, put together from parts so that no
#: secret scanner takes the source for a real pair.
FAKE_ID = "123-abc" + ".apps." + "googleusercontent.com"
FAKE_SECRET = "GOCSPX" + "-" + "x" * 28


class Lazy:
    """An answer worked out when its question is asked, from what the wizard has done by
    then: the address to paste for a link that did not exist when the test was written."""

    def __init__(self, read) -> None:
        self.read = read


@dataclass
class FakeTwilioAdmin:
    numbers_: list[TwilioNumber] = field(
        default_factory=lambda: [TwilioNumber("PN1", "+15550001111", None, None)]
    )
    refuse: bool = False
    #: Raised by every call, and by the webhook write alone.
    error: TwilioError | None = None
    write_error: TwilioError | None = None
    updates: list[tuple[str, str, str]] = field(default_factory=list)

    def account_name(self) -> str:
        if self.refuse:
            raise TwilioError("HTTP 401: Authenticate", status=401)
        if self.error:
            raise self.error
        return "My account"

    def numbers(self) -> list[TwilioNumber]:
        if self.error:
            raise self.error
        return list(self.numbers_)

    def set_webhooks(self, number_sid: str, *, voice_url: str, status_url: str) -> None:
        if self.error or self.write_error:
            raise self.error or self.write_error
        self.updates.append((number_sid, voice_url, status_url))


@dataclass
class FakeWorld:
    """Every probe, recording what it was asked. Replace fields per test."""

    openai_problem: str | None = None
    twilio_admin: FakeTwilioAdmin = field(default_factory=FakeTwilioAdmin)
    smoke_result: RunResult = field(
        default_factory=lambda: RunResult(ok=True, spoken_summary="ready")
    )
    task_result: RunResult = field(default_factory=lambda: RunResult(ok=True))
    login_code: int = 0
    script_code: int = 0
    service_error: str | None = None
    headless: bool = False
    #: Whether a page opens in this machine's browser when asked (`open_browser`).
    browser_opens: bool = True
    #: What a Google sign-in grants (`google_services`), as whom, and the error it ends in
    #: instead when `google_error` is set. The fake writes the token a real one would.
    gmail: str = "sam@example.com"
    google_services: tuple = ("gmail", "calendar", "drive", "docs", "sheets", "slides")
    google_error: str | None = None
    #: `~/.ssh/config` as `plugins.ssh_hosts.discover` would read it, whose masters are up
    #: now, and what Slurm would say its partitions are.
    ssh_hosts: list = field(default_factory=list)
    masters_up: set = field(default_factory=set)
    partitions: dict = field(default_factory=dict)
    #: What `gh auth status` says, in order: the last one repeats.
    gh: list = field(default_factory=lambda: [GhStatus(installed=True, signed_in=True,
                                                     account="octocat")])
    #: The Local models section's machine, disk, runtimes and servers.
    machine: Hardware = field(
        default_factory=lambda: Hardware("cuda", "NVIDIA GeForce RTX 5090", 31.8, 62.0)
    )
    free: int = 500 * 10**9
    found_model: Any = None
    llama: str | None = "/usr/bin/llama-server"
    ollama: str | None = None
    s2s: str | None = None
    models: Probe = field(default_factory=lambda: Probe(True, ("qwen3-coder", "gpt-oss-20b")))
    realtime: str | None = None
    #: What `wait_for_server` says, by kind ("models", "realtime"); None is "it answered".
    server_problem: dict = field(default_factory=dict)
    download_error: BaseException | None = None
    #: What `free_port` hands back for each port asked about; the port itself otherwise.
    ports: dict = field(default_factory=dict)
    #: The servers' units ("llm", "voice") the service manager would say are installed.
    units: set = field(default_factory=set)
    #: Whether the local model server, the voice server's words, answers.
    words: bool = True
    #: Whether the voice's speech models are in the cache, and what fetching them says.
    speech_ready: bool = True
    fetched: str | None = None
    #: How many calls the running Keryx has live (None: it is not answering).
    live: int | None = None
    #: The model the model server, or the voice LLM's own, says it serves once started.
    serving: str | None = None
    #: What Slack says of each token it is shown, and whether it takes a message. With
    #: one answer here, it is what a bot token is told and `slack_user` what a user token
    #: is; with several, they are every token's answers in order (the last one repeats).
    #: A token is never in `calls`.
    slack_workspaces: list = field(
        default_factory=lambda: [Workspace(team="Acme", team_id="T0ACME", user_id="U0KERYX")]
    )
    slack_user: Workspace = field(
        default_factory=lambda: Workspace(team="Acme", team_id="T0ACME", user_id="U0OWNER")
    )
    slack_scripted: bool = False
    slack_sent: SlackResult = field(default_factory=SlackResult)
    #: What Slack says of each app-level token it is asked to open a connection with.
    slack_connections: list = field(
        default_factory=lambda: [Connection(url="wss://slack.example/?ticket=t")]
    )
    calls: list[tuple] = field(default_factory=list)

    def probes(self) -> Probes:
        def slack_auth_test(token):
            self.calls.append(("slack_auth",))
            if len(self.slack_workspaces) > 1:
                self.slack_scripted = True
                return self.slack_workspaces.pop(0)
            if token.startswith("xoxp-") and not self.slack_scripted:
                return self.slack_user
            return self.slack_workspaces[0]

        def slack_post(token, channel, text):
            self.calls.append(("slack_post", channel, text))
            return self.slack_sent

        def slack_connection(token):
            self.calls.append(("slack_open",))
            many = len(self.slack_connections) > 1
            return self.slack_connections.pop(0) if many else self.slack_connections[0]

        async def smoke(settings, agent):
            self.calls.append(("smoke", agent))
            return self.smoke_result

        async def run_task(settings, agent, prompt):
            self.calls.append(("task", agent, prompt))
            return self.task_result

        def google_grant(settings, asked):
            from keryx.integrations import google
            from keryx.setup.google import GoogleSetupError, Grant

            if self.google_error:
                return GoogleSetupError(self.google_error)  # a failure is a value, as it is live
            granted = tuple(name for name in self.google_services if name in asked)
            token = google.GoogleToken(
                refresh_token="rt",
                client_id="cid",
                client_secret="csecret",
                scopes=google.requested_scopes(granted),
                email=self.gmail,
            )
            # A grant is in memory only: the wizard keeps it, or does not.
            return Grant(token=token, asked=tuple(asked))

        def google_browser(settings, chosen, announce):
            self.calls.append(("google_browser", chosen.services))
            announce("https://accounts.google.com/o/oauth2/v2/auth?fake", True)
            return google_grant(settings, chosen.services)

        def google_finish(settings, redirected_to):
            from keryx.integrations.google import SERVICES

            self.calls.append(("google_finish", redirected_to))
            return google_grant(settings, tuple(SERVICES))

        def google_discard(settings, grant):
            self.calls.append(("google_discard", grant.email))
            return True

        def record(kind, code):
            def run(argv):
                self.calls.append((kind, list(argv)))
                return code

            return run

        def gh_status():
            self.calls.append(("gh",))
            return self.gh.pop(0) if len(self.gh) > 1 else self.gh[0]

        def install_service(settings, echo):
            self.calls.append(("service",))
            if self.service_error:
                raise ServiceError(self.service_error)

        def openai(key):
            self.calls.append(("openai", key))
            return self.openai_problem

        return Probes(
            openai_key_problem=openai,
            twilio=lambda sid, token: self.calls.append(("twilio", sid)) or self.twilio_admin,
            smoke=smoke,
            run_task=run_task,
            run_login=record("login", self.login_code),
            run_script=record("script", self.script_code),
            install_service=install_service,
            headless=lambda: self.headless,
            open_browser=lambda url: self.calls.append(("open", url)) or self.browser_opens,
            google_browser_signin=google_browser,
            google_finish=google_finish,
            google_discard=google_discard,
            ssh_hosts=lambda: self.calls.append(("ssh_hosts",)) or list(self.ssh_hosts),
            ssh_master_alive=lambda alias: self.calls.append(("master", alias))
            or alias in self.masters_up,
            cluster_partitions=lambda alias: self.calls.append(("partitions", alias))
            or list(self.partitions.get(alias, [])),
            gh_status=gh_status,
            slack_auth_test=slack_auth_test,
            slack_post=slack_post,
            slack_connection=slack_connection,
            hardware=lambda: self.machine,
            free_bytes=lambda path: self.free,
            llama_server=lambda cache: self.llama,
            install_llama_cpp=self._install_llama,
            ollama=lambda: self.ollama,
            speech_to_speech=lambda: self.s2s,
            free_port=lambda port: self.ports.get(port, port),
            endpoint_models=lambda endpoint: self.calls.append(("models", endpoint.base_url))
            or self.models,
            realtime_problem=lambda endpoint: self.calls.append(("realtime", endpoint.base_url))
            or self.realtime,
            wait_for_server=self._wait,
            unit_installed=lambda kind: self.calls.append(("unit_installed", kind))
            or kind in self.units,
            words_up=lambda endpoint: self.calls.append(
                ("words", endpoint.base_url if endpoint else None)) or self.words,
            voice_llm_up=lambda endpoint: self.calls.append(
                ("voice_llm", endpoint.base_url if endpoint else None)) or self.words,
            speech_python=lambda: "/tools/s2s/bin/python",
            fetch_speech=lambda python, repos, progress: self.calls.append(
                ("fetch", [repo.id for repo in repos])) or self.fetched,
            models_ready=lambda settings: self.speech_ready,
            live_calls=lambda settings: self.calls.append(("live_calls",)) or self.live,
            served=lambda url: self.calls.append(("served", url)) or (True, self.serving),
            which=lambda name: None,
            download_llama_cpp=lambda cache, machine, progress: "/cache/llama-server",
            pull=self._pull,
            models=lambda endpoint: self.models,
            remote_models=lambda endpoint: self.calls.append(("models", endpoint.base_url))
            or self.models,
        )

    def _pull(self, settings, name, report) -> int:
        """`keryx models pull`'s own steps, on this world's disk, copies and download."""
        from unittest import mock

        from keryx.localmodels import download, hardware, pull

        self.calls.append(("pull", name))
        with mock.patch.object(download, "already_on_disk", lambda entry: self.found_model), \
                mock.patch.object(download, "download", self._download), \
                mock.patch.object(hardware, "free_bytes", lambda path: self.free):
            return pull.pull(settings, name, report)

    def _download(self, url, dest, *, size, sha256, progress):
        self.calls.append(("download", url))
        if self.download_error is not None:
            raise self.download_error
        progress(size)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\0")
        return dest

    def _install_llama(self, cache, machine):
        self.calls.append(("install_llama_cpp",))
        self.llama = str(cache / "llama.cpp" / "llama-server")
        return self.llama

    def _wait(self, endpoint, kind, timeout):
        self.calls.append(("wait", kind, endpoint.base_url))
        return self.server_problem.get(kind)
