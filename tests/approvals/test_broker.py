"""The broker, driven through its real Unix socket.

Every test here speaks the wire protocol the Claude Code hook speaks, because the socket
*is* the interface: a test that called the methods directly would not catch the thing that
matters most — that a hook which is told nothing leaves the on-screen prompt alone.

Nothing touches the network: Twilio is a recording double, and the "live session" is a stub
with the two attributes the broker looks at.
"""

import asyncio
import contextlib
import json
import os
import stat
from dataclasses import dataclass, field

import pytest
from fakes import FakeProvider, FakeTransport, eventually
from test_session import make_settings, running

from keryx.approvals.broker import ARM_TTL_S, ApprovalBroker
from keryx.config import Settings
from keryx.events import EventBus
from keryx.session import VoiceSession
from keryx.stream_tokens import StreamTokenStore, confers_possession
from keryx.tools import ToolRegistry
from keryx.transports.base import Dtmf
from keryx.trust import TrustLevel

TIMEOUT = 3.0


# --- harness ---------------------------------------------------------------


@dataclass
class FakeTwilio:
    configured: bool = True
    calls: list[dict] = field(default_factory=list)
    error: Exception | None = None

    async def place_call(self, to, *, twiml, status_callback=None):
        if self.error is not None:
            raise self.error
        self.calls.append({"to": to, "twiml": twiml})
        return f"CA{len(self.calls)}"


@dataclass
class FakeSession:
    session_id: str = "call1"
    announcements: list[str] = field(default_factory=list)
    #: What `announce` answers. False is what a phone call that has not given the PIN says.
    accepts: bool = True

    #: What this call has proved. An approval may only be announced into one that can
    #: answer it, which is POSSESSION or better (`keryx.trust`).
    trust: TrustLevel = TrustLevel.FULL

    async def announce(
        self, text: str, *, needs: TrustLevel = TrustLevel.FULL, task_id: int | None = None
    ) -> bool:
        if not self.accepts or self.trust < needs:
            return False
        self.announcements.append(text)
        return True


@dataclass
class FakeSessions:
    sessions: list[FakeSession] = field(default_factory=list)

    def live(self):
        return list(self.sessions)


class FakeClock:
    """A monotonic clock that only moves when a test says so."""

    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value


@pytest.fixture
def settings(tmp_path, short_tmp_path):
    (tmp_path / "roots" / "myproject").mkdir(parents=True)
    return Settings(
        _env_file=None,
        openai_api_key="test",
        data_dir=tmp_path / "data",
        state_dir=short_tmp_path / "keryx",
        google_client_secrets_file=tmp_path / "none.json",
        approval_roots=[str(tmp_path / "roots")],
        public_host="keryx.example",
        owner_number_explicit="+15557000000",
        approval_escalate_seconds=0.05,
        approval_call_window_seconds=1.5,
    )


@pytest.fixture
def twilio():
    return FakeTwilio()


@pytest.fixture
def sessions():
    return FakeSessions()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
async def broker(settings, sessions, twilio, clock):
    settings.ensure_dirs()
    made = ApprovalBroker(settings, sessions, twilio, StreamTokenStore(), now=clock)
    assert await made.start()
    try:
        yield made
    finally:
        await made.stop()


async def test_a_state_dir_too_deep_for_a_unix_socket_is_explained(settings, sessions, twilio):
    """`OSError: AF_UNIX path too long` says nothing anyone can act on; this says the fix."""
    deep = settings.state_dir.joinpath(*["a-fairly-long-directory-name"] * 5)
    broker = ApprovalBroker(
        settings.model_copy(update={"state_dir": deep}), sessions, twilio, StreamTokenStore()
    )

    assert await broker.start() is False
    assert not broker.socket_path.exists()


def permission_event(tool="Bash", tool_input=None, session_id="claude1", cwd=None, **over):
    event = {
        "hook_event_name": "PermissionRequest",
        "session_id": session_id,
        "cwd": cwd or "/tmp",
        "permission_mode": "default",
        "tool_name": tool,
        "tool_input": tool_input if tool_input is not None else {"command": "git push"},
        "truncated": False,  # what the hook says when it sent the input whole
    }
    event.update(over)
    return event


class Hook:
    """One connection, held open the way the real hook holds it open."""

    def __init__(self, path):
        self._path = path
        self.reader = self.writer = None

    async def send(self, payload):
        self.reader, self.writer = await asyncio.open_unix_connection(str(self._path))
        self.writer.write((json.dumps(payload) + "\n").encode())
        await self.writer.drain()

    async def reply(self, timeout=TIMEOUT):
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        return json.loads(line)

    async def close(self):
        if self.writer is None:
            return
        self.writer.close()
        with contextlib.suppress(Exception):
            await self.writer.wait_closed()


@pytest.fixture
async def hooks(broker):
    """Opens hook connections and always closes them: an unclosed one is a test error."""
    opened: list[Hook] = []

    class Hooks:
        async def raise_request(self, event):
            hook = Hook(broker.socket_path)
            opened.append(hook)
            await hook.send({"op": "raise", "protocol": 1, "event": event})
            return hook

        async def resolve(self, event):
            hook = Hook(broker.socket_path)
            opened.append(hook)
            await hook.send({"op": "resolve", "protocol": 1, "event": event})
            await hook.reply()
            await hook.close()

        async def pending_one(self, tmp_path, **over):
            hook = await self.raise_request(
                permission_event(cwd=str(tmp_path / "roots" / "myproject"), **over)
            )
            await until(lambda: broker.pending_requests())
            return hook

    yield Hooks()
    for hook in opened:
        await hook.close()


async def until(predicate, timeout=TIMEOUT):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("still false after the timeout")
        await asyncio.sleep(0.01)


# --- the socket ------------------------------------------------------------


async def test_the_socket_is_private(broker):
    assert os.stat(broker.socket_path).st_mode & 0o777 == 0o600


async def test_a_malformed_client_is_told_nothing(broker):
    reader, writer = await asyncio.open_unix_connection(str(broker.socket_path))
    writer.write(b"not json at all\n")
    await writer.drain()
    answer = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT))
    assert answer["decision"] == "none"
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()


async def test_an_unknown_protocol_is_told_nothing(broker):
    reader, writer = await asyncio.open_unix_connection(str(broker.socket_path))
    writer.write(json.dumps({"op": "raise", "protocol": 99, "event": {}}).encode() + b"\n")
    await writer.drain()
    answer = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT))
    assert answer["decision"] == "none"
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()


async def test_a_second_broker_does_not_take_the_socket(broker, settings, sessions, twilio):
    """Two brokers answering the same hook would both try to ring them."""
    other = ApprovalBroker(settings, sessions, twilio, StreamTokenStore())
    assert await other.start() is False


# --- eligibility -----------------------------------------------------------


async def test_an_ineligible_prompt_is_answered_at_once_and_never_pends(broker, hooks):
    hook = await hooks.raise_request(permission_event("WebFetch", {"url": "http://x"}))
    assert (await hook.reply())["decision"] == "none"
    assert broker.pending_requests() == []
    assert not (broker.state_dir / "PENDING").exists()


async def test_the_kill_switch_stops_everything(broker, hooks):
    (broker.state_dir / "DISABLED").touch()
    hook = await hooks.raise_request(permission_event(cwd=str(broker._settings.approval_roots[0])))
    assert (await hook.reply())["decision"] == "none"
    assert broker.pending_requests() == []


async def test_an_eligible_prompt_pends_and_marks(broker, tmp_path, hooks):
    await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    await until(lambda: broker.pending_requests())
    waiting = broker.pending_requests()
    assert waiting[0]["request_id"] == 1
    assert "git push" in waiting[0]["summary"]
    assert "press 1 for approve" in waiting[0]["options"]
    assert (broker.state_dir / "PENDING").exists()
    assert stat.S_IMODE((broker.state_dir / "PENDING").stat().st_mode) == 0o600
    assert stat.S_IMODE(broker.state_dir.stat().st_mode) == 0o700


# --- escalation ------------------------------------------------------------


async def test_it_rings_them_when_nobody_answers(broker, twilio, tmp_path, hooks):
    await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    await until(lambda: twilio.calls)
    assert twilio.calls[0]["to"] == "+15557000000"
    assert "keryx.example" in twilio.calls[0]["twiml"]


async def test_the_call_carries_the_request_and_the_menu(broker, twilio, tmp_path, hooks):
    await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    await until(lambda: twilio.calls)
    token = broker._stream_tokens._entries  # the only copy of the context before it is redeemed
    context = next(iter(token.values())).info.extra["opening_context"]
    assert "Request 1" in context
    assert "git push" in context
    assert "press 1 for approve" in context
    assert "keypad" in context
    assert "give the PIN" not in context  # the call needs none, and asking first starts a PIN
    info = next(iter(token.values())).info
    assert confers_possession(info, "+15557000000") is True


async def test_a_live_call_is_told_instead_of_a_second_one_being_placed(
    broker, hooks, sessions, twilio, tmp_path
):
    """The duplicate this feature exists to avoid: ringing a phone they are already on."""
    session = FakeSession()
    sessions.sessions.append(session)
    await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    await until(lambda: session.announcements)
    assert twilio.calls == []
    assert "Request 1" in session.announcements[0]


async def test_a_call_that_has_not_given_the_pin_is_not_told_and_they_are_rung_instead(
    broker, hooks, sessions, twilio, tmp_path
):
    """Caller id is spoofable: a live call proves nothing until the PIN, so the command
    waiting on their screen is not read into it, and it does not count as telling them."""
    unauthorized = FakeSession(accepts=False)
    sessions.sessions.append(unauthorized)
    await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    await until(lambda: twilio.calls)
    assert unauthorized.announcements == []
    assert twilio.calls[0]["to"] == "+15557000000"


async def test_a_second_request_rides_the_call_already_going_out(broker, twilio, tmp_path, hooks):
    cwd = str(tmp_path / "roots" / "myproject")
    await hooks.raise_request(permission_event(cwd=cwd, session_id="a"))
    await until(lambda: twilio.calls)
    await hooks.raise_request(
        permission_event(cwd=cwd, session_id="b", tool_input={"command": "git commit"})
    )
    await asyncio.sleep(0.2)
    assert len(twilio.calls) == 1


async def test_the_hourly_cap_stops_it_ringing_again(broker, twilio, clock, tmp_path, hooks):
    cwd = str(tmp_path / "roots" / "myproject")
    for index in range(broker._settings.approval_max_per_hour):
        await hooks.raise_request(
            permission_event(
                cwd=cwd,
                session_id=f"s{index}",
                tool_input={"command": f"git commit -m {index}"},
            )
        )
        await until(lambda expected=index + 1: len(twilio.calls) == expected)
        clock.value += 300  # past the "a call is already going out" window
    await hooks.raise_request(
        permission_event(cwd=cwd, session_id="last", tool_input={"command": "git commit -m last"})
    )
    await asyncio.sleep(0.2)
    assert len(twilio.calls) == broker._settings.approval_max_per_hour
    assert any("already rang" in line for line in _audit(broker, "escalation_skipped"))


async def test_quiet_hours_are_honoured(broker, twilio, tmp_path, monkeypatch, hooks):
    broker._settings.approval_quiet_hours = "00:00-23:59"
    await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    await asyncio.sleep(0.2)
    assert twilio.calls == []


async def test_a_twilio_failure_leaves_the_prompt_where_it_was(broker, twilio, tmp_path, hooks):
    twilio.error = RuntimeError("no credit")
    hook = await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    assert (await hook.reply())["decision"] == "none"


# --- resolution ------------------------------------------------------------


async def test_answering_at_the_keyboard_releases_the_hook(broker, tmp_path, hooks):
    """The sharp edge: the hook is not killed when they answer, so it has to be told."""
    cwd = str(tmp_path / "roots" / "myproject")
    event = permission_event(cwd=cwd)
    hook = await hooks.raise_request(event)
    await until(lambda: broker.pending_requests())
    await hooks.resolve(
        {
            "hook_event_name": "PostToolUse",
            "session_id": "claude1",
            "tool_name": "Bash",
            "tool_input": event["tool_input"],
        },
    )
    assert (await hook.reply())["decision"] == "none"
    assert broker.pending_requests() == []


async def test_a_different_tool_call_does_not_resolve_it(broker, tmp_path, hooks):
    cwd = str(tmp_path / "roots" / "myproject")
    await hooks.raise_request(permission_event(cwd=cwd))
    await until(lambda: broker.pending_requests())
    await hooks.resolve(
        {
            "hook_event_name": "PostToolUse",
            "session_id": "claude1",
            "tool_name": "Bash",
            "tool_input": {"command": "something else entirely"},
        },
    )
    assert broker.pending_requests()


# --- answered at the keyboard before the call (issue #56) --------------------
#
# The shapes below are what Claude Code 2.1.284 sends, measured under a pty: the question
# tools come back from `PostToolUse` with a different input from the one they were raised
# with, which is why a hash of the whole input never matched and every answered question
# was rung about anyway.

QUESTION = {
    "questions": [
        {
            "question": "Red or blue?",
            "header": "Color",
            "options": [{"label": "Red"}, {"label": "Blue"}],
            "multiSelect": False,
        }
    ]
}
PLAN = {"plan": "1. do the thing", "planFilePath": "/home/me/.claude/plans/plan.md"}


def post_tool_use(tool, tool_input, session_id="claude1"):
    return {
        "hook_event_name": "PostToolUse",
        "session_id": session_id,
        "tool_name": tool,
        "tool_input": tool_input,
    }


def _settled(broker):
    return [json.loads(line) for line in _audit(broker, "settled")]


async def _raise_then_answer_before_the_deadline(broker, twilio, tmp_path, hooks, tool, raised,
                                                 answered):
    broker._settings.approval_escalate_seconds = 0.3
    hook = await hooks.pending_one(tmp_path, tool=tool, tool_input=raised)
    await hooks.resolve(post_tool_use(tool, answered))

    assert (await hook.reply())["decision"] == "none"
    assert broker.pending_requests() == []
    await asyncio.sleep(0.4)  # past the deadline the call would have gone out at
    assert twilio.calls == []
    assert broker._timers == {}
    return _settled(broker)


async def test_a_question_answered_at_the_keyboard_is_not_rung_about(
    broker, twilio, tmp_path, hooks
):
    answered = {**QUESTION, "answers": {"Red or blue?": "Red"}, "annotations": {}}

    settled = await _raise_then_answer_before_the_deadline(
        broker, twilio, tmp_path, hooks, "AskUserQuestion", QUESTION, answered
    )

    assert settled[-1]["outcome"] == "resolved_elsewhere"
    assert settled[-1]["via"] == "PostToolUse"
    assert settled[-1]["escalation"] == "cancelled"
    assert "waited_s" in settled[-1]


async def test_a_plan_approved_at_the_keyboard_is_not_rung_about(broker, twilio, tmp_path, hooks):
    settled = await _raise_then_answer_before_the_deadline(
        broker, twilio, tmp_path, hooks, "ExitPlanMode", PLAN, {}
    )

    assert settled[-1]["escalation"] == "cancelled"


async def test_an_edit_approved_at_the_keyboard_is_not_rung_about(broker, twilio, tmp_path, hooks):
    target = str(tmp_path / "roots" / "myproject" / "notes.md")
    edit = {"file_path": target, "old_string": "alpha", "new_string": "beta", "replace_all": False}

    settled = await _raise_then_answer_before_the_deadline(
        broker, twilio, tmp_path, hooks, "Edit", edit, edit
    )

    assert settled[-1]["escalation"] == "cancelled"


async def test_two_questions_asked_together_resolve_one_by_one(broker, tmp_path, hooks):
    other = {"questions": [{**QUESTION["questions"][0], "question": "Tea or coffee?"}]}
    await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=QUESTION)
    await hooks.raise_request(
        permission_event(
            tool="AskUserQuestion", tool_input=other, cwd=str(tmp_path / "roots" / "myproject")
        )
    )
    await until(lambda: len(broker.pending_requests()) == 2)

    await hooks.resolve(post_tool_use("AskUserQuestion", {**other, "answers": {}}))

    assert [item["summary"] for item in broker.pending_requests()] == [
        "Claude is asking: Red or blue?"
    ]


async def test_a_question_the_cli_reshaped_again_still_resolves_and_says_so(
    broker, twilio, tmp_path, hooks
):
    """Should the CLI rewrite `questions` too, the answer still stops the call — audited."""
    await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=QUESTION)

    await hooks.resolve(post_tool_use("AskUserQuestion", {"questions": [{"question": "?"}]}))

    assert broker.pending_requests() == []
    assert _audit(broker, "resolve_fallback")
    assert _settled(broker)[-1]["outcome"] == "resolved_elsewhere"


async def test_a_question_in_another_session_is_left_alone(broker, tmp_path, hooks):
    await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=QUESTION)

    await hooks.resolve(post_tool_use("AskUserQuestion", QUESTION, session_id="somebody-else"))

    assert broker.pending_requests()


async def test_a_prompt_answered_while_live_calls_are_asked_is_not_dialled(
    broker, sessions, twilio, tmp_path, hooks
):
    """The last window: an answer landing between the deadline and the dial."""

    @dataclass
    class AnsweredMeanwhile(FakeSession):
        async def announce(self, text, *, needs=TrustLevel.FULL, task_id=None):
            broker._resolve_from_event(post_tool_use("Bash", {"command": "git push"}))
            return False  # a call that has not proved enough: it would have been dialled

    sessions.sessions.append(AnsweredMeanwhile(trust=TrustLevel.NONE))
    await hooks.pending_one(tmp_path)

    await until(lambda: _audit(broker, "escalation_skipped"))
    assert twilio.calls == []
    assert "answered before the call" in _audit(broker, "escalation_skipped")[0]


async def test_rung_and_then_answered_elsewhere_is_told_apart(broker, twilio, tmp_path, hooks):
    """What is left of the bug — a tool that runs past the deadline — shows in the log."""
    await hooks.pending_one(tmp_path)
    await until(lambda: twilio.calls)

    await hooks.resolve(post_tool_use("Bash", {"command": "git push"}))

    assert _settled(broker)[-1]["escalation"] == "call"


async def test_a_resolution_that_matches_nothing_is_audited(broker, tmp_path, hooks):
    await hooks.pending_one(tmp_path)

    await hooks.resolve(post_tool_use("Bash", {"command": "git push --force"}))

    assert broker.pending_requests()
    assert _audit(broker, "resolve_unmatched")


async def test_the_session_ending_clears_everything_it_had_waiting(broker, tmp_path, hooks):
    cwd = str(tmp_path / "roots" / "myproject")
    await hooks.raise_request(permission_event(cwd=cwd))
    await until(lambda: broker.pending_requests())
    await hooks.resolve({"hook_event_name": "SessionEnd", "session_id": "claude1"})
    assert broker.pending_requests() == []


async def test_another_sessions_stop_leaves_it_alone(broker, tmp_path, hooks):
    cwd = str(tmp_path / "roots" / "myproject")
    await hooks.raise_request(permission_event(cwd=cwd))
    await until(lambda: broker.pending_requests())
    await hooks.resolve({"hook_event_name": "Stop", "session_id": "somebody-else"})
    assert broker.pending_requests()


async def test_a_hook_that_goes_away_abandons_its_request(broker, tmp_path, hooks):
    cwd = str(tmp_path / "roots" / "myproject")
    hook = await hooks.raise_request(permission_event(cwd=cwd))
    await until(lambda: broker.pending_requests())
    hook.writer.close()
    await until(lambda: not broker.pending_requests())


async def test_a_prompt_nobody_answers_expires_silently(broker, tmp_path, hooks):
    broker._settings.approval_call_window_seconds = 0.05
    hook = await hooks.raise_request(permission_event(cwd=str(tmp_path / "roots" / "myproject")))
    assert (await hook.reply())["decision"] == "none"
    assert broker.pending_requests() == []


# --- the keypad, which is the only thing that can answer -------------------


async def test_arming_answers_nothing_by_itself(broker, tmp_path, hooks):
    await hooks.pending_one(tmp_path)
    armed = broker.arm(1, "call1")
    assert armed["status"] == "awaiting_keypad"
    await asyncio.sleep(0.1)
    assert broker.pending_requests()  # still waiting: a menu is not an answer


async def test_one_on_the_keypad_approves(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    assert "approved" in broker.digit("call1", "1")
    answer = await hook.reply()
    assert answer["decision"]["behavior"] == "allow"
    assert "keypad" in answer["decision"]["message"]
    assert "PIN" not in answer["decision"]["message"]  # the call that approved never needed it


async def test_two_on_the_keypad_rejects(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    assert "rejected" in broker.digit("call1", "2")
    answer = await hook.reply()
    assert answer["decision"]["behavior"] == "deny"


async def test_zero_leaves_it_on_their_screen(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    assert "left alone" in broker.digit("call1", "0")
    assert (await hook.reply())["decision"] == "none"


async def test_a_key_that_is_not_on_the_menu_decides_nothing(broker, tmp_path, hooks):
    """An unrecognised key must never be read as agreement."""
    await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    message = broker.digit("call1", "7")
    assert "not one of the options" in message
    assert broker.pending_requests()


async def test_a_digit_nobody_armed_is_dropped(broker, tmp_path, hooks):
    await hooks.pending_one(tmp_path)
    assert broker.digit("call1", "1") is None
    assert broker.pending_requests()


async def test_an_armed_confirmation_goes_stale(broker, tmp_path, clock, hooks):
    await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    clock.value += 1000
    assert broker.digit("call1", "1") is None
    assert broker.pending_requests()


async def test_a_second_digit_cannot_answer_the_same_request_twice(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    broker.digit("call1", "1")
    await hook.reply()
    assert broker.digit("call1", "2") is None


async def test_arming_something_already_answered_says_so(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    broker.digit("call1", "1")
    await hook.reply()
    assert broker.arm(1, "call1")["status"] == "gone"


async def test_arming_a_request_that_never_existed_says_so(broker):
    assert broker.arm(99, "call1")["status"] == "gone"
    assert broker.arm("one", "call1")["status"] == "gone"


async def test_a_question_is_answered_by_a_denial_carrying_the_answer(broker, tmp_path, hooks):
    """A plain `allow` falls through to the on-screen picker, so the answer rides a deny."""
    hook = await hooks.pending_one(
        tmp_path,
        tool="AskUserQuestion",
        tool_input={
            "questions": [
                {"question": "Tabs or spaces?", "options": [{"label": "Tabs"}, {"label": "Spaces"}]}
            ]
        },
    )
    broker.arm(1, "call1")
    broker.digit("call1", "2")
    answer = await hook.reply()
    assert answer["decision"]["behavior"] == "deny"
    assert "Spaces" in answer["decision"]["message"]


# --- an answer said out loud -----------------------------------------------

TABS_OR_SPACES = {
    "questions": [
        {"question": "Tabs or spaces?", "options": [{"label": "Tabs"}, {"label": "Spaces"}]}
    ]
}


async def test_an_option_said_out_loud_answers_a_question(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=TABS_OR_SPACES)
    assert broker.spoken(1, "call1", option=2)["status"] == "answered"
    decision = (await hook.reply())["decision"]
    assert decision["behavior"] == "deny"
    assert "Spaces" in decision["message"] and "keypad" not in decision["message"]


async def test_anything_else_said_goes_back_as_none_of_the_options(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=TABS_OR_SPACES)
    broker.spoken(1, "call1", other="whatever the formatter already does")
    decision = (await hook.reply())["decision"]
    assert decision["behavior"] == "deny"
    assert "none of the options" in decision["message"]
    assert "whatever the formatter already does" in decision["message"]


async def test_speech_can_never_approve_a_tool_call(broker, tmp_path, hooks):
    """The one that matters: only a key may turn into an `allow`."""
    hook = await hooks.pending_one(tmp_path)
    assert broker.spoken(1, "call1", option=1)["status"] == "keypad_only"
    assert broker.pending_requests()
    broker.arm(1, "call1")
    broker.digit("call1", "1")
    assert (await hook.reply())["decision"]["behavior"] == "allow"


@pytest.mark.parametrize("said", [{"option": 2}, {"other": "do it on a branch first"}])
async def test_speech_may_turn_a_tool_call_down(broker, tmp_path, hooks, said):
    hook = await hooks.pending_one(tmp_path)
    assert broker.spoken(1, "call1", **said)["status"] == "answered"
    decision = (await hook.reply())["decision"]
    assert decision["behavior"] == "deny"
    assert "Rejected" in decision["message"]
    assert said.get("other", "") in decision["message"]


@pytest.mark.parametrize("option", [0, 3, -1, None])
async def test_a_spoken_option_that_is_not_there_decides_nothing(broker, tmp_path, hooks, option):
    await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=TABS_OR_SPACES)
    assert "error" in broker.spoken(1, "call1", option=option)
    assert broker.pending_requests()


async def test_a_spoken_answer_to_something_dealt_with_says_so(broker):
    assert broker.spoken(99, "call1", other="tabs")["status"] == "gone"


async def test_pound_on_a_menu_lets_them_speak_and_decides_nothing(broker, tmp_path, hooks):
    """`#` is the one key that proves a person is there without picking an option."""
    await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=TABS_OR_SPACES)
    broker.arm(1, "call1")
    note = broker.digit("call1", "#")
    assert "pound" in note and "not one of the options" not in note
    assert broker.pending_requests() and broker.armed("call1")


async def test_the_audit_log_says_other_and_never_their_words(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=TABS_OR_SPACES)
    broker.spoken(1, "call1", other="a private remark")
    await hook.reply()
    settled = json.loads(_audit(broker, "settled")[0])
    assert (settled["via"], settled["answer"]) == ("spoken", "other")
    assert "a private remark" not in (broker.state_dir / "audit.jsonl").read_text()


# --- an open question, and a long option -----------------------------------


async def test_an_open_question_is_answered_in_their_own_words(broker, tmp_path, hooks):
    hook = await hooks.pending_one(
        tmp_path, tool="AskUserQuestion", tool_input={"questions": [{"question": "What name?"}]}
    )
    menu = broker.arm(1, "call1")["options"]
    assert "in your own words" in menu and "press 0" in menu and "press 1" not in menu
    assert "not one of the options" in broker.digit("call1", "1")
    assert "error" in broker.spoken(1, "call1", option=1)
    broker.spoken(1, "call1", other="call it Hermes")
    decision = (await hook.reply())["decision"]
    assert decision["behavior"] == "deny"
    assert "call it Hermes" in decision["message"]
    assert "none of the options" not in decision["message"]  # it had none


async def test_a_long_option_is_cut_in_the_menu_and_sent_whole(broker, tmp_path, hooks):
    label = "Keep the old table " + "and copy the rows across " * 10 + "then drop it"
    hook = await hooks.pending_one(
        tmp_path,
        tool="AskUserQuestion",
        tool_input={
            "questions": [{"question": "How?", "options": [{"label": label}, {"label": "No"}]}]
        },
    )
    assert "then drop it" not in broker.arm(1, "call1")["options"]
    assert "then drop it" not in broker.digit("call1", "1")  # nor in the note about the key
    assert label in (await hook.reply())["decision"]["message"]


# --- several questions in one prompt ---------------------------------------

THREE = {
    "questions": [
        {"question": "Which database?", "options": [{"label": "Postgres"}, {"label": "SQLite"}]},
        {"question": "Which port?", "options": [{"label": "8080"}, {"label": "9090"}]},
        {"question": "Add a test?", "options": [{"label": "Sure"}, {"label": "Skip it"}]},
    ]
}
#: Longer than it takes to read any question here out, far shorter than an armed menu lasts.
READ_OUT = 15


@pytest.fixture
async def three(broker, tmp_path, hooks):
    """The three questions, waiting, with the first one's menu read out on `call1`."""
    hook = await hooks.pending_one(tmp_path, tool="AskUserQuestion", tool_input=THREE)
    menu = broker.arm(1, "call1")
    assert (menu["question"], menu["questions"]) == (1, 3)
    assert "Which database?" in menu["summary"] and "Which port?" not in str(menu)
    return hook


async def test_questions_are_answered_one_key_at_a_time_and_sent_together(broker, clock, three):
    note = broker.digit("call1", "1")
    assert "Question 2 of 3" in note and "Which port?" in note and "press 2 for 9090" in note
    assert "Add a test?" not in note  # one at a time
    clock.value += READ_OUT
    assert "Add a test?" in broker.digit("call1", "2")
    assert not three.reader._buffer  # not a word to Claude until the last one is in
    clock.value += READ_OUT
    assert "answered" in broker.digit("call1", "1")

    decision = (await three.reply())["decision"]
    assert decision["behavior"] == "deny"
    pairs = decision["message"].splitlines()
    assert len(pairs) == 3
    for pair, question, answer in zip(
        pairs,
        ("Which database?", "Which port?", "Add a test?"),
        ("Postgres", "9090", "Sure"),
        strict=True,
    ):
        assert question in pair and answer in pair


async def test_keys_and_speech_can_be_mixed(broker, clock, three):
    first = broker.spoken(1, "call1", option=2, question=1)
    assert (first["status"], first["question"]) == ("next_question", 2)
    assert "Which port?" in first["message"]
    clock.value += READ_OUT
    broker.digit("call1", "1")  # armed by the hand-over: nothing had to ask for the menu
    last = broker.spoken(1, "call1", other="only for the parser", question=3)
    assert last["status"] == "answered"

    decision = (await three.reply())["decision"]
    assert decision["behavior"] == "deny"
    database, port, test = decision["message"].splitlines()
    assert "SQLite" in database and "said out loud" in database
    assert "8080" in port and "keypad" in port
    assert "none of the options" in test and "only for the parser" in test


async def test_a_second_press_does_not_answer_the_next_question(broker, clock, three):
    """A bounce, or a thumb that pressed twice, on a question nobody has heard yet."""
    broker.digit("call1", "1")
    for key in "11#0":
        assert broker.digit("call1", key) is None
        assert broker.armed("call1")  # still ours: it must not start a PIN either
    assert "Question 2 of 3" in broker.pending_requests()[0]["summary"]
    broker.arm(1, "call1")  # asking for the menu again does not open it early
    assert broker.digit("call1", "1") is None
    clock.value += READ_OUT
    assert "Question 3 of 3" in broker.digit("call1", "2")


async def test_every_question_has_a_window_of_its_own(broker, clock, three):
    for key in "11":
        clock.value += ARM_TTL_S - 5
        assert "from Claude" in broker.digit("call1", key)
    clock.value += ARM_TTL_S - 5
    assert "answered" in broker.digit("call1", "1")


@pytest.mark.parametrize("question", [1, 3, None])
async def test_a_spoken_answer_has_to_name_the_question_being_asked(broker, three, question):
    """The model repeats a call: the first question's answer must not become the second's."""
    broker.spoken(1, "call1", option=1, question=1)
    again = broker.spoken(1, "call1", option=1, question=question)
    assert again["status"] == "wrong_question"
    assert "Question 2 of 3" in broker.pending_requests()[0]["summary"]


async def test_leaving_one_question_leaves_them_all(broker, clock, three):
    broker.digit("call1", "1")
    clock.value += READ_OUT
    note = broker.digit("call1", "0")
    assert "left alone" in note and "None of their answers" in note
    assert (await three.reply())["decision"] == "none"


async def test_a_call_that_drops_half_way_sends_nothing(broker, three):
    broker.digit("call1", "1")
    assert (await three.reply())["decision"] == "none"  # the window runs out
    assert _settled(broker)[-1]["outcome"] == "expired"


async def test_another_call_carries_on_where_the_last_one_stopped(broker, clock, three):
    broker.digit("call1", "1")
    clock.value += READ_OUT
    assert broker.arm(1, "call2")["question"] == 2
    broker.digit("call2", "2")
    clock.value += READ_OUT
    broker.digit("call2", "2")
    assert "Postgres" in (await three.reply())["decision"]["message"]


async def test_a_menu_read_out_on_another_call_cannot_answer_the_next_question(
    broker, clock, three
):
    broker.arm(1, "call2")
    broker.digit("call1", "1")
    clock.value += READ_OUT
    assert broker.digit("call2", "1") is None
    assert "Question 2 of 3" in broker.pending_requests()[0]["summary"]


async def test_the_audit_log_has_a_line_for_each_answer_and_none_of_their_words(
    broker, clock, three
):
    broker.digit("call1", "1")
    broker.spoken(1, "call1", other="a private remark", question=2)
    broker.spoken(1, "call1", option=1, question=3)
    await three.reply()
    answered = [json.loads(line) for line in _audit(broker, "question_answered")]
    assert [(line["via"], line["answer"]) for line in answered] == [
        ("keypad", "Postgres"),
        ("spoken", "other"),
        ("spoken", "Sure"),
    ]
    assert "a private remark" not in (broker.state_dir / "audit.jsonl").read_text()


async def test_a_double_press_on_a_real_call_neither_answers_nor_starts_a_pin(
    broker, clock, three, tmp_path
):
    """The call Keryx places has not given the PIN, so a digit nobody wants goes into the
    PIN buffer, and the keys after it with it."""
    phone = FakeTransport(channel="phone", caller="+15557000000", audio_format="audio/pcmu")
    session = VoiceSession(
        phone,
        FakeProvider(),
        make_settings(tmp_path, pin="424242"),
        ToolRegistry(),
        EventBus(),
        authorized=False,
        possession=True,
        keypad=broker,
    )
    broker.arm(1, session.session_id)
    async with running(session):
        phone.feed(Dtmf("1"))
        phone.feed(Dtmf("1"))
        await eventually(lambda: _audit(broker, "keypad_too_soon"))
        assert session._dtmf_buffer == ""
        assert "Question 2 of 3" in broker.pending_requests()[0]["summary"]
        clock.value += READ_OUT
        phone.feed(Dtmf("2"))
        await eventually(lambda: "Question 3 of 3" in broker.pending_requests()[0]["summary"])
        assert session._dtmf_buffer == ""


# --- the audit log ---------------------------------------------------------


def _audit(broker, event=None):
    path = broker.state_dir / "audit.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [json.dumps(line) for line in lines if event is None or line["event"] == event]


async def test_every_step_lands_in_the_audit_log(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path)
    broker.arm(1, "call1")
    broker.digit("call1", "1")
    await hook.reply()
    events = [json.loads(line)["event"] for line in _audit(broker)]
    assert {"raised", "armed", "settled"} <= set(events)


async def test_the_audit_log_is_private_and_carries_no_file_contents(broker, tmp_path, hooks):
    target = tmp_path / "roots" / "myproject" / "notes.md"
    await hooks.pending_one(
        tmp_path,
        tool="Write",
        tool_input={"file_path": str(target), "content": "a very secret sentence"},
    )
    path = broker.state_dir / "audit.jsonl"
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert "a very secret sentence" not in path.read_text()


async def test_stopping_releases_every_waiting_hook(broker, tmp_path, hooks):
    hook = await hooks.pending_one(tmp_path)
    await broker.stop()
    assert (await hook.reply())["decision"] == "none"
    assert not broker.socket_path.exists()
