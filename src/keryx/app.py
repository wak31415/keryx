"""The wiring every entry point shares: one `AppState` per process.

The phone server, the loopback harness and the task manager all need the same handful
of long-lived objects — settings, the event bus, the live-session registry, the tool
registry, a way to make a realtime provider, the stream-token store, and the task store
and manager behind the tools. Bundling them here keeps `create_app` and the CLI free of
construction logic and gives tests one seam to swap a fake provider (or a fake subagent
runner) in.

It also builds the `ApprovalBroker`, which is the other direction entirely: not Keryx
telling them what a subagent did, but a Claude Code session on their own screen that has been
waiting on them and has given up expecting an answer at the keyboard. It is built here so
the voice tools can bind to it and started only by `keryx serve`, because starting it
binds a Unix socket and two processes cannot both own that.

`build_app_state` also starts the Notifier, which is what turns a finished task into
something the user actually hears: an announcement into the live sessions, a text, or a
call back, and builds the `RestartCoordinator` that does the same for a
restart of the service itself.

It starts the `MemoryWriter` on the same bus, which is the other half of continuity: the
Notifier carries a result *outwards* while somebody is listening, and the MemoryWriter
writes down what happened so the *next* call opens knowing it. What neither route
delivered is what `Briefer` puts at the top of the next call.

And it builds the `PinGuard`, the count of wrong PINs that every phone session shares, with
the `PinLockoutAlerter` that tells the owner when that count locks PIN entry.

Last, the `SlackInbox`: what the owner types to their app on Slack, where a workspace
has it ticked for Keryx to hear. Built here and, like the approval bridge, started
only by `keryx serve`: it opens a connection to Slack, and a CLI command must not.
"""

from dataclasses import dataclass, field

from keryx.agents.registry import build_agent_runner, offered_agents
from keryx.approvals.broker import ApprovalBroker
from keryx.config import Settings
from keryx.continuity.briefing import Briefer
from keryx.continuity.memory import MemoryWriter
from keryx.continuity.recall import Recaller
from keryx.events import EventBus
from keryx.inline_waits import InlineWaits
from keryx.integrations.web_search import OpenAIWebSearch
from keryx.notify.notifier import Notifier
from keryx.notify.pin_alert import PinLockoutAlerter
from keryx.notify.twilio_out import TwilioOut
from keryx.pin_guard import PinGuard
from keryx.plugins.slack import report_route, slack_sender
from keryx.realtime import make_provider
from keryx.realtime.base import ProviderFactory
from keryx.restart.coordinator import RestartCoordinator
from keryx.session import SessionRegistry
from keryx.slack_inbox import SlackInbox
from keryx.stream_tokens import StreamTokenStore
from keryx.tasks.manager import TaskManager
from keryx.tasks.store import TaskStore
from keryx.tools import ToolRegistry
from keryx.tools.builtin import register_builtin_tools
from keryx.tools.custom import register_custom_tools

TASK_DB_NAME = "tasks.db"


@dataclass
class AppState:
    """Everything a running Keryx process shares.

    `provider_factory` makes one fresh (unconnected) realtime provider per session.
    `twilio_out` exists even without Twilio credentials — its `configured` flag is what
    says whether anything can actually be sent.
    """

    settings: Settings
    bus: EventBus
    sessions: SessionRegistry
    registry: ToolRegistry
    provider_factory: ProviderFactory
    stream_tokens: StreamTokenStore = field(default_factory=StreamTokenStore)
    inline_waits: InlineWaits = field(default_factory=InlineWaits)
    store: TaskStore | None = None
    manager: TaskManager | None = None
    notifier: Notifier | None = None
    twilio_out: TwilioOut | None = None
    restart: RestartCoordinator | None = None
    #: Built per session by whoever opens one, so a call knows what it was never told.
    briefer: Briefer | None = None
    memory: MemoryWriter | None = None
    #: Built here so the tools can bind to it, but it binds no socket until `start()` —
    #: which only `keryx serve` calls, so a CLI command never takes the bridge over.
    approvals: ApprovalBroker | None = None
    #: Wrong PINs across every call; one per process, so every phone session counts into it.
    pin_guard: PinGuard | None = None
    pin_alerts: PinLockoutAlerter | None = None
    #: Built here, and listening to nothing until `start()`, which only `keryx serve` calls.
    slack_inbox: SlackInbox | None = None


def build_app_state(settings: Settings) -> AppState:
    """The production wiring: a real OpenAI provider per session and a live task stack."""
    settings.ensure_dirs()
    bus = EventBus()
    store = TaskStore(settings.data_dir / TASK_DB_NAME)
    # One runner per enabled coding agent behind a router, or the scripted one behind
    # `--demo`.
    manager = TaskManager(store, build_agent_runner(settings), bus, settings)

    registry = ToolRegistry()
    inline_waits = InlineWaits()
    # Built before the tools, because `restart_service` is bound to the coordinator the
    # way the task tools are bound to the manager; the outbound half is the Notifier's.
    sessions = SessionRegistry()
    stream_tokens = StreamTokenStore()
    twilio_out = TwilioOut(settings)
    restart = RestartCoordinator(settings, sessions, twilio_out, stream_tokens, store)
    approvals = ApprovalBroker(settings, sessions, twilio_out, stream_tokens)

    register_builtin_tools(
        registry,
        manager=manager,
        settings=settings,
        inline_waits=inline_waits,
        # OpenAI's Responses API is the search; a voice server of the owner's own has none,
        # so without an OpenAI key the voice model simply has no `web_search` tool.
        searcher=(
            OpenAIWebSearch(settings.openai_key, settings.openai_web_search_model)
            if settings.openai_key
            else None
        ),
        restarter=restart,
        recaller=Recaller(settings.data_dir, manager, pin=settings.pin),
        approvals=approvals,
        # Asked once, at startup: which agents are installed and signed in does not change
        # under a running service, and `dispatch_task` names only those.
        agents=offered_agents(settings),
    )
    # The owner's own tools, from `DATA_DIR/tools`, and the plugins they turned on, which
    # are files of the same kind: read again at the top of every call, so one written
    # since the last call needs no restart.
    registry.set_loader(lambda call_tools: register_custom_tools(call_tools, settings))

    state = AppState(
        settings=settings,
        bus=bus,
        sessions=sessions,
        registry=registry,
        provider_factory=lambda: make_provider(settings),
        stream_tokens=stream_tokens,
        inline_waits=inline_waits,
        store=store,
        manager=manager,
    )
    state.twilio_out = twilio_out
    state.restart = restart
    state.approvals = approvals
    state.briefer = Briefer(settings, manager)
    state.memory = MemoryWriter(bus, manager, settings)
    state.memory.start()
    state.notifier = Notifier(
        bus,
        store,
        sessions,
        twilio_out,
        settings,
        stream_tokens,
        inline_waits,
        restart,
        # Asked when a report is posted, so Slack turned on since startup is honoured.
        reports=lambda task: report_route(settings, task),
    )
    state.notifier.start()
    state.pin_guard = PinGuard.for_settings(settings)
    # Asked at alert time, so Slack turned on (or off) since startup is honoured.
    state.pin_alerts = PinLockoutAlerter(
        bus, sessions, twilio_out, settings, slack=lambda: slack_sender(settings)
    )
    state.pin_alerts.start()
    state.slack_inbox = SlackInbox(settings, manager)
    return state


async def shutdown_app_state(state: AppState) -> None:
    """Take the bus subscribers off, stop the manager, close the store. Idempotent."""
    if state.notifier is not None:
        state.notifier.stop()
    if state.memory is not None:
        state.memory.stop()
    if state.pin_alerts is not None:
        state.pin_alerts.stop()
    if state.approvals is not None:
        await state.approvals.stop()
    if state.slack_inbox is not None:
        await state.slack_inbox.stop()
    if state.restart is not None:
        await state.restart.shutdown()
    if state.manager is not None:
        await state.manager.shutdown()
    if state.store is not None:
        await state.store.close()
