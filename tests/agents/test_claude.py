"""Tests for the Claude backend: the Agent SDK options, runner and session.

The real SDK is never started: `ClaudeAgentRunner` takes a `client_factory`, and the
double below yields real `claude_agent_sdk` message dataclasses so the parsing code is
exercised against the actual shapes the SDK emits.
"""

import stat
import subprocess

import pytest
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    UserMessage,
)

from agents.fakes import sign_in_to_google
from keryx import plugins
from keryx.agents.base import AgentOpenError, RunResult, SteerUnavailable, TokenUsage
from keryx.agents.claude import (
    SUBAGENT_MAX_BUFFER_BYTES,
    ClaudeAdapter,
    ClaudeAgentRunner,
    ClaudeAgentSession,
    build_options,
    claude_usage,
    resolve_model,
)
from keryx.agents.session import AdapterSession
from keryx.endpoints import PLACEHOLDER_BEARER, Endpoint
from keryx.plugins.slack import slack_route
from keryx.tasks.models import Task, TaskKind


def turn_on_slack(settings, server: str) -> None:
    """The `slack_report` plugin on, naming `server` as the subagents' Slack."""
    settings.ensure_dirs()
    plugins.write_config(settings, "slack_report", {"mcp_server": server})
    plugins.install(settings, "slack_report")


def make_task(**overrides) -> Task:
    values = {
        "id": 7,
        "kind": TaskKind.AGENT,
        "description": "find out when the next full moon is",
    }
    values.update(overrides)
    return Task(**values)


def assistant(*blocks) -> AssistantMessage:
    return AssistantMessage(content=list(blocks), model="claude-opus-5")


def result_message(**overrides) -> ResultMessage:
    values = {
        "subtype": "success",
        "duration_ms": 1200,
        "duration_api_ms": 900,
        "is_error": False,
        "num_turns": 3,
        "session_id": "sess-1",
        "total_cost_usd": 0.42,
        "result": "All done.\n\nSPOKEN_SUMMARY: The moon is full on Tuesday.",
    }
    values.update(overrides)
    return ResultMessage(**values)


class FakeSdkClient:
    """Stand-in for `ClaudeSDKClient`: scripted messages in, recorded calls out."""

    def __init__(self, options=None, messages=(), *, fail_on=None, error=None):
        self.options = options
        self.messages = list(messages)
        self.error = error
        self.fail_on = set(fail_on or ())
        self.connects = 0
        self.queries: list[str] = []
        self.interrupts = 0
        self.disconnects = 0

    async def connect(self) -> None:
        if "connect" in self.fail_on:
            raise RuntimeError("no CLI on PATH")
        self.connects += 1

    async def query(self, prompt: str, session_id: str = "default") -> None:
        if "query" in self.fail_on:
            raise RuntimeError("query failed")
        self.queries.append(prompt)

    async def receive_response(self):
        for message in self.messages:
            yield message
        if self.error is not None:
            raise self.error

    async def interrupt(self) -> None:
        self.interrupts += 1
        if "interrupt" in self.fail_on:
            raise RuntimeError("cannot interrupt")

    async def disconnect(self) -> None:
        self.disconnects += 1
        if "disconnect" in self.fail_on:
            raise RuntimeError("cannot disconnect")


# --------------------------------------------------------------------------- summaries


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("opus", "claude-opus-5-5"),
        ("sonnet", "claude-sonnet-5-5"),
        ("fable", "claude-fable-5-1"),
        ("haiku", "claude-haiku-4-5-20251001"),
        (" Opus ", "claude-opus-5-5"),
        ("claude-3-5-haiku-20241022", "claude-3-5-haiku-20241022"),
    ],
)
def test_resolve_model_maps_aliases_and_passes_ids_through(settings, name, expected):
    assert resolve_model(name, settings) == expected


@pytest.mark.parametrize("name", [None, "", "   "])
def test_resolve_model_defaults_to_the_configured_model(settings, name):
    settings.claude_model = "claude-sonnet-5"

    assert resolve_model(name, settings) == "claude-sonnet-5"


def test_build_options_sets_the_shared_agent_configuration(settings):
    settings.subagent_max_turns = 42
    settings.subagent_max_budget_usd = 2.5
    task = make_task(kind=TaskKind.AGENT, project="keryx", description="read the spec")

    options = build_options(task, settings)

    assert options.permission_mode == "bypassPermissions"
    assert options.setting_sources == ["user", "project"]
    assert options.max_turns == 42
    assert options.max_budget_usd == 2.5
    assert options.model == "claude-opus-5-5"
    assert options.resume is None
    assert options.include_partial_messages is False


def test_build_options_lifts_the_sdk_message_size_limit(settings):
    # One `Read` of a figure echoes back as a single base64 NDJSON line; at the SDK's
    # 1 MiB default that line killed tasks 68-98 mid-turn.
    options = build_options(make_task(), settings)

    assert options.max_buffer_size == SUBAGENT_MAX_BUFFER_BYTES
    assert SUBAGENT_MAX_BUFFER_BYTES > 1024 * 1024


def test_build_options_appends_the_rendered_subagent_suffix(settings):
    task = make_task(project="keryx", description="add a README")

    options = build_options(task, settings)

    assert options.system_prompt["type"] == "preset"
    assert options.system_prompt["preset"] == "claude_code"
    append = options.system_prompt["append"]
    assert "SPOKEN_SUMMARY:" in append
    assert "add a README" in append
    assert "keryx" in append
    assert "{" not in append and "}" not in append


def test_build_options_defaults_cwd_to_a_created_workspace(settings):
    options = build_options(make_task(), settings)

    expected = settings.data_dir / "workspace"
    assert options.cwd == str(expected)
    assert expected.is_dir()
    assert stat.S_IMODE(expected.stat().st_mode) == 0o700  # it is under data_dir


def test_a_task_directory_that_is_gone_is_never_created(settings, tmp_path):
    """A projects root that was never there, or a checkout since deleted: Keryx does not
    invent a folder in somebody's home directory, it starts in its own workspace."""
    gone = tmp_path / "projects"

    options = build_options(make_task(cwd=str(gone)), settings)

    assert options.cwd == str(settings.data_dir / "workspace")
    assert not gone.exists()


def test_build_options_uses_the_task_cwd_when_set(settings, tmp_path):
    project_dir = tmp_path / "repo"
    project_dir.mkdir()

    options = build_options(make_task(cwd=str(project_dir)), settings)

    assert options.cwd == str(project_dir)


def test_build_options_passes_the_resume_session_id(settings):
    options = build_options(make_task(), settings, resume="sess-9")

    assert options.resume == "sess-9"


def test_build_options_omits_the_env_without_an_api_key(settings):
    settings.anthropic_api_key = None

    # Nothing but which task this is: no credential, so the stored login is used.
    assert build_options(make_task(), settings).env == {"KERYX_TASK_ID": "7"}


def test_build_options_passes_the_anthropic_key_in_the_env(settings):
    settings.anthropic_api_key = "sk-ant-test"

    assert build_options(make_task(), settings).env == {
        "KERYX_TASK_ID": "7", "ANTHROPIC_API_KEY": "sk-ant-test"}


def test_build_options_falls_back_to_the_oauth_token(settings):
    settings.anthropic_api_key = None
    settings.claude_code_oauth_token = "tok-1"

    assert build_options(make_task(), settings).env == {
        "KERYX_TASK_ID": "7", "CLAUDE_CODE_OAUTH_TOKEN": "tok-1"}


def test_build_options_prefers_the_api_key_over_the_oauth_token(settings):
    settings.anthropic_api_key = "sk-ant-test"
    settings.claude_code_oauth_token = "tok-1"

    assert build_options(make_task(), settings).env == {
        "KERYX_TASK_ID": "7", "ANTHROPIC_API_KEY": "sk-ant-test"}


def test_build_options_resolves_the_task_model(settings):
    options = build_options(make_task(model="sonnet"), settings)

    assert options.model == "claude-sonnet-5-5"


def test_build_options_never_restricts_the_built_in_tools(settings):
    """One kind of task, and it keeps every tool: skills and subagents included.

    `tools` is the restricting option (`allowed_tools` only auto-approves), so leaving it
    unset is what gives the subagent the full set.
    """
    options = build_options(make_task(), settings)

    assert options.tools is None


def test_build_options_leaves_the_google_mcp_server_out_by_default(settings):
    """Nothing is attached until the owner signs in: a server that can only fail is worse."""
    options = build_options(make_task(), settings)

    assert options.mcp_servers == {}
    assert options.allowed_tools == []


def test_build_options_wires_the_google_mcp_server_from_the_sign_in(settings):
    settings.google_oauth_client_id = "client-id"
    settings.google_oauth_client_secret = "GOCSPX-a-real-looking-secret"
    sign_in_to_google(settings)

    options = build_options(make_task(), settings)

    assert options.allowed_tools == ["mcp__google__*"]
    google = options.mcp_servers["google"]
    assert google["type"] == "stdio"
    assert google["command"] == "env"
    start = google["args"].index("uvx")
    assert google["args"][start : start + 10] == [
        "uvx", "--from", "workspace-mcp==2.6.0", "workspace-mcp",
        "--tools", "gmail", "calendar",
        "--transport", "stdio",
        "--single-user",
    ]  # fmt: skip
    assert "start_google_auth" in google["args"]
    # The server is handed where its credential is and whose it is, and no OAuth client:
    # it can use the sign-in, and can never start one of its own. This whole config is
    # on the CLI's command line (`--mcp-config`), so nothing in it may be a secret.
    assert google["env"] == {
        "WORKSPACE_MCP_CREDENTIALS_DIR": str(settings.data_dir / "google"),
        "USER_GOOGLE_EMAIL": "mail@example.com",
    }
    assert (settings.data_dir / "google" / "mail@example.com.json").is_file()


def test_build_options_attaches_no_google_server_before_anyone_signs_in(settings):
    settings.google_workspace_mcp = True
    settings.google_oauth_client_id = "client-id"
    settings.google_oauth_client_secret = "client-secret"

    options = build_options(make_task(), settings)

    assert options.mcp_servers == {} and options.allowed_tools == []


async def test_runner_open_connects_a_client_built_from_the_task(settings):
    created: list[FakeSdkClient] = []

    def factory(options):
        client = FakeSdkClient(options)
        created.append(client)
        return client

    runner = ClaudeAgentRunner(settings, client_factory=factory)
    session = await runner.open(make_task(), resume="sess-3")

    assert isinstance(session, AdapterSession)
    assert created[0].connects == 1
    assert created[0].options.resume == "sess-3"
    assert created[0].options.tools is None  # nothing is held back


def test_the_default_client_is_the_sdks_own(settings):
    from claude_agent_sdk import ClaudeSDKClient

    from keryx.agents.claude import _default_client_factory

    client = _default_client_factory(build_options(make_task(), settings))

    assert isinstance(client, ClaudeSDKClient)


async def test_runner_open_propagates_a_connect_failure(settings):
    def factory(options):
        return FakeSdkClient(options, fail_on=["connect"])

    runner = ClaudeAgentRunner(settings, client_factory=factory)

    with pytest.raises(AgentOpenError, match="RuntimeError: no CLI on PATH"):
        await runner.open(make_task())


async def test_a_connect_failure_never_quotes_the_key(settings):
    settings.anthropic_api_key = "sk-ant-api03-secret-key"

    class Refusing(FakeSdkClient):
        async def connect(self):
            raise PermissionError("bad key sk-ant-api03-secret-key")

    runner = ClaudeAgentRunner(settings, client_factory=Refusing)

    with pytest.raises(AgentOpenError) as raised:
        await runner.open(make_task())

    assert "sk-ant-api03-secret-key" not in str(raised.value)


async def test_the_google_credentials_are_kept_out_of_a_failed_turn(settings):
    """They reach the server in a file, not its environment, and are redacted all the same."""
    sign_in_to_google(settings)
    client = FakeSdkClient(
        error=RuntimeError(
            "workspace-mcp: refresh with 1//google-refresh-token and "
            "GOCSPX-a-real-looking-secret failed"
        )
    )
    session = await ClaudeAgentRunner(settings, client_factory=lambda options: client).open(
        make_task()
    )

    outcome = await session.run("go", on_progress=lambda text: None)

    assert "GOCSPX" not in outcome.error and "1//google" not in outcome.error
    assert outcome.error.count("[redacted]") == 2


async def test_session_run_returns_the_result_and_reports_progress():
    client = FakeSdkClient(
        messages=[
            SystemMessage(subtype="init", data={}),
            assistant(TextBlock(text="Looking it up.")),
            assistant(ToolUseBlock(id="t1", name="WebSearch", input={"query": "full moon"})),
            UserMessage(content="tool result"),
            assistant(TextBlock(text="It is on Tuesday.")),
            result_message(),
        ]
    )
    progress: list[str] = []
    session = ClaudeAgentSession(client)

    outcome = await session.run("when is the full moon?", on_progress=progress.append)

    assert client.queries == ["when is the full moon?"]
    assert outcome == RunResult(
        ok=True,
        final_text="All done.\n\nSPOKEN_SUMMARY: The moon is full on Tuesday.",
        spoken_summary="The moon is full on Tuesday.",
        session_id="sess-1",
        cost_usd=0.42,
        error=None,
    )
    assert progress[0] == "Looking it up."
    assert progress[1].startswith("[tool] WebSearch ")
    assert "full moon" in progress[1]
    assert progress[2] == "It is on Tuesday."


async def test_session_run_falls_back_to_the_last_assistant_text():
    client = FakeSdkClient(
        messages=[
            assistant(TextBlock(text="First pass.")),
            assistant(TextBlock(text="Report.\n\nSPOKEN_SUMMARY: I checked the calendar.")),
            result_message(result=None),
        ]
    )

    outcome = await ClaudeAgentSession(client).run("go", on_progress=lambda text: None)

    assert outcome.ok is True
    assert outcome.final_text == "Report.\n\nSPOKEN_SUMMARY: I checked the calendar."
    assert outcome.spoken_summary == "I checked the calendar."


async def test_session_run_awaits_an_async_progress_callback():
    client = FakeSdkClient(messages=[assistant(TextBlock(text="hi")), result_message()])
    seen: list[str] = []

    async def on_progress(text: str) -> None:
        seen.append(text)

    await ClaudeAgentSession(client).run("go", on_progress=on_progress)

    assert seen == ["hi"]


async def test_session_run_ignores_a_failing_progress_callback():
    client = FakeSdkClient(messages=[assistant(TextBlock(text="hi")), result_message()])

    def on_progress(text: str) -> None:
        raise ValueError("boom")

    outcome = await ClaudeAgentSession(client).run("go", on_progress=on_progress)

    assert outcome.ok is True


async def test_the_usage_and_the_cost_come_from_the_result():
    usage = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 200,
        "cache_read_input_tokens": 3000,
        "output_tokens": 45,
    }
    client = FakeSdkClient(messages=[result_message(usage=usage, total_cost_usd=0.07)])

    outcome = await ClaudeAgentSession(client).run("go", on_progress=lambda text: None)

    assert outcome.cost_usd == 0.07
    assert outcome.usage == TokenUsage(
        input_tokens=3210, output_tokens=45, cached_input_tokens=3000
    )


def test_no_usage_reported_is_none():
    assert claude_usage(None) is None
    assert claude_usage({}) is None


async def test_an_error_result_speaks_the_failure_not_a_summary():
    """The unified rule: a failed turn is spoken as the failure, whatever text it carries."""
    failed = result_message(is_error=True, subtype="error_during_execution", result="API down")
    client = FakeSdkClient(messages=[failed])

    outcome = await ClaudeAgentSession(client).run("go", on_progress=lambda text: None)

    assert outcome.ok is False
    assert outcome.error == "API down"
    assert outcome.final_text == "API down"
    assert outcome.spoken_summary == "The task failed: API down"


async def test_session_run_reports_an_error_result():
    client = FakeSdkClient(
        messages=[result_message(is_error=True, subtype="error_max_turns", result=None)]
    )

    outcome = await ClaudeAgentSession(client).run("go", on_progress=lambda text: None)

    assert outcome.ok is False
    assert outcome.error == "error_max_turns"
    assert outcome.session_id == "sess-1"
    assert outcome.spoken_summary.startswith("The task failed")


async def test_session_run_survives_a_transport_exception():
    client = FakeSdkClient(
        messages=[assistant(TextBlock(text="Partial work."))],
        error=RuntimeError("stream closed"),
    )

    outcome = await ClaudeAgentSession(client).run("go", on_progress=lambda text: None)

    assert outcome.ok is False
    assert outcome.error == "RuntimeError: stream closed"
    assert outcome.final_text == "Partial work."
    assert outcome.spoken_summary == "The task failed: RuntimeError: stream closed"


async def test_session_run_survives_a_buffer_overflow():
    # The exact shape the SDK raises: a bare `Exception` re-raised from its query loop.
    client = FakeSdkClient(
        messages=[assistant(TextBlock(text="Opened the contact sheet."))],
        error=Exception(
            "Failed to decode JSON: JSON message exceeded maximum buffer size of "
            "1048576 bytes..."
        ),
    )

    outcome = await ClaudeAgentSession(client).run("go", on_progress=lambda text: None)

    assert outcome.ok is False
    assert outcome.final_text == "Opened the contact sheet."
    assert outcome.spoken_summary.startswith("The task failed")


async def test_a_follow_up_is_never_put_into_a_running_claude_turn():
    """A `query()` after the final text starts a turn `receive_response()` never reads."""
    client = FakeSdkClient(messages=[result_message()])

    with pytest.raises(SteerUnavailable):
        await ClaudeAgentSession(client).send("also check Wednesday")

    assert client.queries == []


async def test_session_interrupt_and_close_reach_the_client():
    client = FakeSdkClient(messages=[result_message()])
    session = ClaudeAgentSession(client)

    await session.interrupt()
    await session.close()

    assert client.interrupts == 1
    assert client.disconnects == 1


async def test_session_interrupt_and_close_swallow_client_errors():
    client = FakeSdkClient(fail_on=["interrupt", "disconnect"])
    session = ClaudeAgentSession(client)

    await session.interrupt()
    await session.close()
    await session.close()

    assert client.disconnects == 1


def test_the_subagent_suffix_makes_slack_opt_in(settings, unwrapped):
    """Subagents reach Slack through the MCP server the owner names; the suffix is the leash."""
    turn_on_slack(settings, "team-slack")
    options = build_options(make_task(description="review the diff"), settings)
    append = unwrapped(options.system_prompt["append"])

    assert "Do not send them anything on Slack unless they asked for Slack" in append
    assert "If they did not ask, do not send" in append
    assert "`team-slack` MCP server" in append
    assert "offers to send it" in append
    assert "{" not in append and "}" not in append


def test_without_a_slack_server_the_suffix_says_nothing_about_slack(settings, unwrapped):
    """No route configured is no route described: nothing to use, and nothing to offer."""
    options = build_options(make_task(description="review the diff"), settings)
    append = unwrapped(options.system_prompt["append"])

    assert slack_route(settings) is None
    assert "Slack" not in append
    assert "offers to send it" not in append
    assert "{" not in append and "}" not in append


def test_the_subagent_suffix_routes_unasked_output_to_the_report(settings, unwrapped):
    """What they may not be sent still has to land somewhere they can find it, Slack or not."""
    options = build_options(make_task(description="plot the losses"), settings)
    append = unwrapped(options.system_prompt["append"])

    assert "goes in the written report" in append


def test_build_options_hands_the_subagent_the_owners_name(settings):
    settings.owner_name = "Ada"

    options = build_options(make_task(), settings)

    assert "dispatched on Ada's behalf" in options.system_prompt["append"]


# ------------------------------------------------------------------ install and login


def test_the_claude_cli_is_the_one_the_sdk_bundles(monkeypatch, tmp_path):
    from keryx.agents import claude as claude_module

    bundled = tmp_path / "_bundled" / "claude"
    bundled.parent.mkdir()
    bundled.write_text("")
    import claude_agent_sdk

    monkeypatch.setattr(claude_agent_sdk, "__file__", str(tmp_path / "x.py"))
    assert claude_module.claude_cli() == str(bundled)

    bundled.unlink()
    monkeypatch.setattr(claude_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert claude_module.claude_cli() == "/usr/bin/claude"


def test_a_stored_login_is_the_credentials_file_or_the_keychain(monkeypatch, tmp_path):
    from keryx.agents import claude as claude_module

    monkeypatch.setenv("HOME", str(tmp_path))
    calls: list[list[str]] = []

    def keychain(code):
        def run(argv, **kwargs):
            calls.append(argv)
            if code is None:
                raise OSError("no security binary")
            return subprocess.CompletedProcess(argv, code)

        return run

    monkeypatch.setattr(claude_module.subprocess, "run", keychain(0))
    assert claude_module.claude_stored_login() is True
    monkeypatch.setattr(claude_module.subprocess, "run", keychain(44))
    assert claude_module.claude_stored_login() is False
    monkeypatch.setattr(claude_module.subprocess, "run", keychain(None))
    assert claude_module.claude_stored_login() is False

    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".credentials.json").write_text("{}")
    calls.clear()
    assert claude_module.claude_stored_login() is True
    assert calls == []  # the file answers; the keychain is never asked


def test_a_stored_login_follows_claude_config_dir(monkeypatch, tmp_path):
    from keryx.agents import claude as claude_module

    moved = tmp_path / "elsewhere"
    moved.mkdir()
    (moved / ".credentials.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(moved))
    monkeypatch.setattr(claude_module.subprocess, "run", lambda *a, **k: 1 / 0)

    assert claude_module.claude_stored_login() is True


# ------------------------------------------------------------------ the local model


LOCAL = Endpoint.parse("http://127.0.0.1:8080", api_key="lk-local-key", model="qwen3-coder")


def local_options(settings, task=None, endpoint=LOCAL) -> list:
    created: list[FakeSdkClient] = []

    def factory(options):
        created.append(FakeSdkClient(options))
        return created[-1]

    return created, ClaudeAgentRunner(settings, endpoint=endpoint, client_factory=factory)


async def test_the_owners_anthropic_credentials_never_reach_a_local_server(settings):
    """Both of them blanked, the local key as the Bearer, and every family name the CLI
    could ask for — background calls, its own subagents — the local model."""
    settings.anthropic_api_key = "sk-ant-owner"
    settings.claude_code_oauth_token = "sk-ant-oat-owner"
    created, runner = local_options(settings)

    await runner.open(make_task(model=""))

    env = created[0].options.env
    assert env["ANTHROPIC_API_KEY"] == "" and env["CLAUDE_CODE_OAUTH_TOKEN"] == ""
    assert "sk-ant" not in " ".join(env.values())
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8080"
    assert env["ANTHROPIC_AUTH_TOKEN"] == "lk-local-key"
    for family in ("OPUS", "SONNET", "HAIKU"):
        assert env[f"ANTHROPIC_DEFAULT_{family}_MODEL"] == "qwen3-coder"
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"


async def test_a_local_server_without_a_key_is_sent_the_placeholder(settings):
    created, runner = local_options(settings, endpoint=Endpoint.parse("http://box", model="m"))

    await runner.open(make_task())

    assert created[0].options.env["ANTHROPIC_AUTH_TOKEN"] == PLACEHOLDER_BEARER


async def test_a_local_task_runs_on_the_servers_model_without_a_dollar_cap(settings):
    created, runner = local_options(settings)

    await runner.open(make_task(model=""))
    await runner.open(make_task(model="gpt-oss-20b"))

    assert created[0].options.model == "qwen3-coder"
    assert created[1].options.model == "gpt-oss-20b"
    assert created[1].options.env["ANTHROPIC_MODEL"] == "gpt-oss-20b"
    assert created[0].options.max_budget_usd is None
    assert created[0].options.max_turns == settings.subagent_max_turns
    assert runner.name == "local"


async def test_a_local_run_has_no_price_however_the_sdk_prices_it(settings):
    """The SDK prices every token at Anthropic's rates, a local model's included."""
    client = FakeSdkClient(messages=[result_message(total_cost_usd=0.099)])

    outcome = await AdapterSession(ClaudeAdapter(client, priced=False)).run(
        "go", on_progress=lambda text: None
    )

    assert outcome.ok and outcome.cost_usd is None


async def test_the_local_key_is_kept_out_of_a_failed_open(settings):
    def factory(options):
        raise RuntimeError("401 from http://127.0.0.1:8080 for lk-local-key")

    runner = ClaudeAgentRunner(settings, endpoint=LOCAL, client_factory=factory)

    with pytest.raises(AgentOpenError) as raised:
        await runner.open(make_task())
    assert "lk-local-key" not in str(raised.value)
