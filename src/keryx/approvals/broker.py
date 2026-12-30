"""The half of the approval bridge that lives inside Keryx.

A Claude Code hook runs on the owner's machine whenever the CLI is about to put a prompt on
their screen. It connects to the Unix socket this module listens on and *blocks*. Nothing
else happens: the prompt is drawn as it always was, and if they answer at the keyboard the
hook's answer is thrown away (measured — the keyboard always wins). Only when the prompt
has sat unanswered for `APPROVAL_ESCALATE_SECONDS` does the broker do anything at all, and
what it does is ring them.

Four rules hold the whole design up:

- **A Unix socket, never an HTTP route.** `cloudflared` forwards the whole of port 8080 to
  the public internet, so a `/approvals` endpoint would be reachable by anyone. A socket at
  `state_dir/approvals.sock`, mode 0600, is unreachable through the tunnel by construction,
  and filesystem permissions are the right authorization for a thing whose only legitimate
  client is a process already running as them.
- **Failure is always "do nothing".** Every path that is not an explicit answer from a call
  that has proved something ends with the waiting hook being told nothing — which leaves the
  ordinary on-screen prompt exactly as it is today. Broker down, socket missing, Twilio
  broken, call unanswered, wrong digit, timeout: all the same outcome.
- **Only the keypad approves, never the transcription.** `arm()` only offers the menu, and
  `digit()` is the one thing in this file that can let a tool call run. A television in the
  background cannot press a key, and neither can a mis-heard "yeah, sure". `spoken()` takes
  an answer said out loud, and all it can ever send is a denial carrying words: that is
  what answers a question, and it is a "no" to a tool call. A prompt that asks several
  questions takes them one at a time, by key or by voice, and sends one denial with every
  answer once the last is in (`_apply`).
- **Pending is a fact to be re-checked, never assumed.** The hook is *not* killed when they
  answer at the keyboard, so without the `resolve` path the broker would ring them about
  prompts they dealt with five minutes ago. Settling a request cancels its escalation
  timer, and pending is re-checked again before dialling and before any verdict is applied.
"""

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from keryx.approvals.models import (
    MAX_OPTION_CHARS,
    RESOLUTION_FIELDS,
    ApprovalRequest,
    Kind,
    Outcome,
    Verdict,
    resolution_digest,
    shorten,
)
from keryx.approvals.policy import classify
from keryx.config import Settings, secure_dir, secure_file
from keryx.notify.deliver import announce_to_live_sessions
from keryx.notify.twilio_out import TwilioOut, stream_twiml
from keryx.session import SessionRegistry
from keryx.stream_tokens import StreamTokenStore, outbound_extra
from keryx.trust import TrustLevel

log = logging.getLogger("keryx.approvals.broker")

SOCKET_NAME = "approvals.sock"
STATE_DIR_NAME = "approvals"
AUDIT_NAME = "audit.jsonl"
#: Touched while anything is pending. The `PostToolUse` hook runs on *every* tool call, so
#: its first act is to stat this file and exit — one syscall in the overwhelmingly common
#: case where nothing is waiting.
MARKER_NAME = "PENDING"
#: Its presence turns the whole bridge off without touching settings or restarting Keryx.
KILL_SWITCH_NAME = "DISABLED"

#: The `sun_path` limit for an `AF_UNIX` socket — 108 bytes on Linux, 104 on macOS, and
#: the *whole* path counts. `~/.local/state/keryx/approvals.sock` is nowhere near it; a
#: `STATE_DIR` nested somewhere deep is, and the bare `OSError: AF_UNIX path too long` it produces
#: says nothing anyone can act on. Checked here so the log line names the fix instead.
MAX_SOCKET_PATH_BYTES = 100

PROTOCOL = 1
#: How long the broker waits for a client to say what it wants before dropping it.
CLIENT_READ_TIMEOUT_S = 10.0
#: Twilio has to ring and be answered inside this, same as the Notifier's call-back.
CALL_TOKEN_TTL_S = 120.0
#: How long an armed keypad confirmation stays armed. Long enough to read a menu out and
#: have them find the key; short enough that a digit pressed later cannot land on it. Each
#: question of a prompt that asks several gets one of its own.
ARM_TTL_S = 90.0
#: No key counts for a prompt's next question until it can have been read out: this long to
#: get going, plus the question at more characters a second than anyone speaks. Anything
#: sooner is a second press of the key before, on a question they have not heard.
NEXT_QUESTION_LEAD_S = 2.0
SPOKEN_CHARS_PER_S = 25.0

#: Hook events that mean "that prompt is not waiting any more".
RESOLVING_EVENTS = frozenset({"PostToolUse", "PermissionDenied", "Stop", "SessionEnd"})
#: The ones precise enough to name a single tool call rather than a whole session.
PRECISE_EVENTS = frozenset({"PostToolUse", "PermissionDenied"})

APPROVED_MESSAGE = (
    "Approved by the user by phone: Keryx called them and they confirmed on the keypad. This "
    "approval covers this one tool call and nothing else."
)
REJECTED_MESSAGE = (
    "Rejected by the user by phone (Keryx, {how}). Do not retry it; ask them "
    "for another approach."
)
ANSWERED_MESSAGE = "Answered by the user over the phone (Keryx, {how}): {answer}."
#: `{answer}` is what the voice model heard, so it says that a word of it may be wrong.
OTHER_MESSAGE = (
    "Answered by the user over the phone (Keryx, said out loud): none of the options. In "
    "their own words, which a phone line may have misheard: {answer}"
)
#: The same for a question that offered no options to be none of.
OPEN_MESSAGE = (
    "Answered by the user over the phone (Keryx, said out loud), in their own words, which a "
    "phone line may have misheard: {answer}"
)
REJECTED_OTHER_MESSAGE = (
    "Rejected by the user by phone (Keryx, said out loud). Do not retry it. What they want "
    "instead, in their own words, which a phone line may have misheard: {answer}"
)

#: Read to them at the top of the escalation call. It has to carry the whole protocol: the
#: session it opens is brand new and knows nothing about why it was opened.
CALL_CONTEXT = (
    "You are calling them because Claude Code has been waiting about {waited} for an answer on "
    "their screen and has not had one. That is the only reason for this call.\n\n"
    "{requests}\n\n"
    "Greet them in a few words, say Claude is waiting on them, and read the request back once, "
    "as it is written above — do not paraphrase it and do not embellish it. Do not ask for the "
    "PIN: this call needs none to answer it. Call answer_approval with the request number: it "
    "hands you back the menu, which you read out, and tells you how they may answer that one. "
    "Only the keypad ever approves a command or an edit, never a spoken yes. "
    "Never guess which option they mean, never choose on their behalf, and if they "
    "would rather leave it, say so and end the call: it stays on their screen either way."
)
REQUEST_LINE = "Request {id}: {summary}. The options are: {menu}."
ANNOUNCE_TEXT = (
    "Claude Code has been waiting about {waited} for an answer on their screen. {line} Tell them "
    "that, read the request back once as written, and if they want to deal with it now call "
    "answer_approval with the request number and read out the menu it gives you."
)

DIGIT_LEFT = (
    "[system] They pressed zero: request {id} is being left alone. It is still on their screen. "
    "Say so in a few words and move on."
)
#: Added to it when some of a prompt's questions already had an answer.
DIGIT_LEFT_ANSWERS = (
    " None of their answers to its earlier questions were sent, so say all of it is still there."
)
DIGIT_APPLIED = (
    "[system] They pressed a key: request {id} is {outcome} and Claude has been told. Say so in "
    "a few words. Do not read the option back as if they had said it."
)
DIGIT_UNKNOWN = (
    "[system] That was not one of the options for request {id}. Read the menu out again: "
    "{menu}. Do not decide for them."
)
DIGIT_POUND = (
    "[system] They pressed pound, so what they say about request {id} counts now. If they have "
    "already told you their answer, send it with answer_approval; if not, say \"go ahead\" and "
    "listen."
)
DIGIT_GONE = (
    "[system] Request {id} is not waiting any more — it was dealt with at the keyboard or the "
    "session ended. Tell them there is nothing to answer and move on."
)


GONE = {"status": "gone", "message": "That request is not waiting any more."}
SPOKEN_APPLIED = (
    "Claude has been told: {outcome}. Confirm it in a few words and move on; do not repeat "
    "the request."
)
#: The hand-over between two questions of one prompt, after a key or a spoken answer alike.
NEXT_QUESTION = (
    "That question has its answer, and request {id} has another. Claude hears nothing until "
    "the last one is answered, so do not say it has been told, and do not repeat what they "
    "chose. Say a word or two at most, then read this one out once, as written, with its "
    "options, and wait: {summary}. The options are: {menu}. They may press the key or just "
    "tell you; if they tell you, call answer_approval with their answer and question {number}."
)
#: A spoken answer to a question that is not the one being asked, or that does not say: the
#: model repeating a call, most likely, and that answer must not land on the next question.
WRONG_QUESTION = (
    "Not recorded: request {id} is on question {number} of {total}, and an answer has to say "
    "which one it is for. If you were repeating an earlier answer, it already counts: say "
    "nothing about it and do not send it again. If they have answered question {number}, call "
    "this tool again with question {number}; if not, wait for them."
)
SPOKEN_NOT_AN_APPROVAL = (
    "A spoken yes cannot approve this one. Ask them, in one short sentence, to press the key "
    "for it."
)


class ApprovalBroker:
    """Pending prompts, the timers that escalate them, and the one keypad that answers them.

    `sessions`, `twilio_out` and `stream_tokens` are the same objects the Notifier uses, so
    an approval call is built exactly like a task call-back and needs no new public surface.
    `now` is injectable purely so tests do not have to wait out a rate-limit window.
    """

    def __init__(
        self,
        settings: Settings,
        sessions: SessionRegistry,
        twilio_out: TwilioOut,
        stream_tokens: StreamTokenStore,
        *,
        now=time.monotonic,
    ) -> None:
        self._settings = settings
        self._sessions = sessions
        self._twilio = twilio_out
        self._stream_tokens = stream_tokens
        self._now = now

        self._pending: dict[int, ApprovalRequest] = {}
        self._waiters: dict[int, asyncio.Future] = {}
        #: request_id -> the timer that escalates it, only while it is still sleeping. Once
        #: it wakes it takes itself out, so settling never cancels a call half-placed.
        self._timers: dict[int, asyncio.Task] = {}
        #: session_id -> (request_id, expires_at). One armed confirmation per call.
        self._armed: dict[str, tuple[int, float]] = {}
        self._dials: deque[float] = deque()
        self._dialled_at: float | None = None
        self._next_id = 1
        self._server: asyncio.AbstractServer | None = None
        self._tasks: set[asyncio.Task] = set()

    # --- lifecycle ---------------------------------------------------------

    @property
    def state_dir(self) -> Path:
        return self._settings.state_dir / STATE_DIR_NAME

    @property
    def socket_path(self) -> Path:
        return self._settings.state_dir / SOCKET_NAME

    @property
    def disabled(self) -> bool:
        """True when the kill switch file is there, checked afresh every single time."""
        return (self.state_dir / KILL_SWITCH_NAME).exists()

    async def start(self) -> bool:
        """Bind the socket and start listening. False when the bridge stays off.

        A socket file left behind by a process that died is unlinked and replaced; one that
        something is *still listening on* is left alone and this broker simply does not run,
        because two brokers answering the same hook would both try to ring the owner.
        """
        if not self._settings.approvals_enabled:
            log.info("the approval bridge is off (APPROVALS_ENABLED)")
            return False
        secure_dir(self.state_dir)
        self._clear_marker()

        path = self.socket_path
        if len(str(path).encode()) > MAX_SOCKET_PATH_BYTES:
            log.error(
                "%s is %d bytes, too long for a unix socket (the limit is about %d); the "
                "approval bridge is off — put STATE_DIR somewhere shorter",
                path,
                len(str(path).encode()),
                MAX_SOCKET_PATH_BYTES,
            )
            return False
        if path.exists():
            if await self._someone_listening(path):
                log.error("another Keryx is already serving %s; the approval bridge is off", path)
                return False
            with contextlib.suppress(OSError):
                path.unlink()
        try:
            self._server = await asyncio.start_unix_server(self._handle, path=str(path))
            os.chmod(path, 0o600)
        except OSError:
            log.exception("could not listen on %s; the approval bridge is off", path)
            self._server = None
            return False
        log.info("approval bridge listening on %s", path)
        self._audit("started", None, escalate_after=self._settings.approval_escalate_seconds)
        return True

    async def stop(self) -> None:
        """Stop listening, release every waiting hook, and take the socket away. Idempotent."""
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        self._timers.clear()
        for request in list(self._pending.values()):
            self._settle(request, Outcome.EXPIRED, None, via="shutdown")
        with contextlib.suppress(OSError):
            self.socket_path.unlink()
        self._clear_marker()

    @staticmethod
    async def _someone_listening(path: Path) -> bool:
        try:
            _, writer = await asyncio.open_unix_connection(str(path))
        except OSError:
            return False
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return True

    # --- the socket --------------------------------------------------------

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One hook invocation: read what it wants, answer it, close."""
        try:
            line = await asyncio.wait_for(reader.readline(), CLIENT_READ_TIMEOUT_S)
            message = json.loads(line or b"{}")
            if not isinstance(message, dict):
                raise ValueError("not an object")
        except (TimeoutError, ValueError, json.JSONDecodeError, OSError):
            log.warning("dropped a malformed approval client")
            await self._reply(writer, {"decision": "none", "reason": "malformed"})
            return

        event = message.get("event") if isinstance(message.get("event"), dict) else {}
        if message.get("op") == "resolve":
            self._resolve_from_event(event)
            await self._reply(writer, {"ok": True})
            return
        if message.get("op") != "raise" or message.get("protocol") != PROTOCOL:
            await self._reply(writer, {"decision": "none", "reason": "unsupported"})
            return
        await self._raise(event, reader, writer)

    async def _reply(self, writer: asyncio.StreamWriter, payload: dict) -> None:
        with contextlib.suppress(Exception):
            writer.write((json.dumps(payload) + "\n").encode())
            await writer.drain()
        with contextlib.suppress(Exception):
            writer.close()

    async def _raise(self, event: dict, reader, writer) -> None:
        """Register a pending prompt and hold the hook until somebody answers or time runs out."""
        if self.disabled:
            await self._reply(writer, {"decision": "none", "reason": "disabled"})
            return
        described = classify(event, self._settings)
        if described is None:
            await self._reply(writer, {"decision": "none", "reason": "ineligible"})
            return

        request = ApprovalRequest(
            id=self._next_id,
            session_id=str(event.get("session_id") or ""),
            cwd=str(event.get("cwd") or ""),
            tool_name=str(event.get("tool_name") or ""),
            raised_at=self._now(),
            **described,
        )
        self._next_id += 1
        self._pending[request.id] = request
        self._touch_marker()
        self._audit("raised", request)

        loop = asyncio.get_running_loop()
        waiter: asyncio.Future = loop.create_future()
        self._waiters[request.id] = waiter
        self._timers[request.id] = self._spawn(
            self._escalate_later(request), name=f"approval-{request.id}"
        )

        # Whichever comes first: an answer, the hook's process going away (EOF), or the end
        # of the window. Two of those three mean the prompt is left exactly as it was.
        eof = asyncio.ensure_future(reader.read(1))
        lifetime = (
            self._settings.approval_escalate_seconds + self._settings.approval_call_window_seconds
        )
        try:
            await asyncio.wait({waiter, eof}, timeout=lifetime, return_when=asyncio.FIRST_COMPLETED)
        finally:
            eof.cancel()
            self._waiters.pop(request.id, None)

        if waiter.done() and not waiter.cancelled():
            verdict = waiter.result()
        else:
            # A completed read means end-of-file — the hook's process is gone, so there is
            # no prompt left to answer. Anything else here is the window simply running out.
            done = eof.done() and not eof.cancelled() and not eof.exception()
            gone = done and eof.result() == b""
            self._settle(request, Outcome.ABANDONED if gone else Outcome.EXPIRED, None)
            verdict = None

        payload = {"decision": "none"} if verdict is None else {"decision": verdict.payload()}
        await self._reply(writer, payload)

    # --- resolution from the other hooks -----------------------------------

    def _resolve_from_event(self, event: dict) -> None:
        """Mark pending prompts resolved because Claude reported them dealt with.

        `PostToolUse` and `PermissionDenied` name a single tool call, so they resolve only
        the request whose tool and input hash match. `Stop` and `SessionEnd` name no tool at
        all, so they clear everything that session had waiting — the safe direction, because
        the cost of clearing one too many is a prompt they are not rung about.
        """
        name = str(event.get("hook_event_name") or "")
        session_id = str(event.get("session_id") or "")
        if name not in RESOLVING_EVENTS or not session_id:
            return
        tool = str(event.get("tool_name") or "")
        tool_input = event.get("tool_input")
        sha = resolution_digest(tool, tool_input) if isinstance(tool_input, dict) else None
        precise = name in PRECISE_EVENTS and bool(tool) and sha is not None

        waiting = [item for item in self._pending.values() if item.session_id == session_id]
        matched = waiting
        if precise:
            same_tool = [item for item in waiting if item.tool_name == tool]
            matched = [item for item in same_tool if item.match_sha == sha]
            if not matched and same_tool:
                # A question tool that reports it ran means the question on that session's
                # screen was answered: the CLI asks them one at a time. The hash is tried
                # first so two asked together still resolve one by one; this catches the CLI
                # reshaping its input again, which is how issue #56 rang them. Anything else
                # stays pending, and the line says a resolution came in and matched nothing.
                fallback = tool in RESOLUTION_FIELDS
                for request in same_tool:
                    self._audit(
                        "resolve_fallback" if fallback else "resolve_unmatched", request, via=name
                    )
                matched = same_tool if fallback else []

        for request in matched:
            self._settle(request, Outcome.RESOLVED_ELSEWHERE, None, via=name)

    # --- escalation --------------------------------------------------------

    async def _escalate_later(self, request: ApprovalRequest) -> None:
        """Wait out the grace period, then tell them — if it is still worth telling them."""
        try:
            await asyncio.sleep(self._settings.approval_escalate_seconds)
        except asyncio.CancelledError:
            return  # settled before the deadline (`_settle`), or shutting down
        self._timers.pop(request.id, None)
        if not request.pending:
            return
        reason = self._blocked()
        if reason is not None:
            self._audit("escalation_skipped", request, reason=reason)
            return
        try:
            await self._escalate(request)
        except Exception:
            log.exception("could not escalate approval request %s", request.id)
            self._audit("escalation_failed", request)

    def _blocked(self) -> str | None:
        """Why they must not be told about this right now, or None."""
        if self.disabled:
            return "the kill switch is on"
        if self._quiet_now():
            return "quiet hours"
        window = self._now() - 3600
        while self._dials and self._dials[0] < window:
            self._dials.popleft()
        if len(self._dials) >= self._settings.approval_max_per_hour:
            return f"already rang {len(self._dials)} times this hour"
        return None

    async def _escalate(self, request: ApprovalRequest) -> None:
        """Announce it into a call already in progress, or place one."""
        waited = self._waited(request)
        line = REQUEST_LINE.format(id=request.id, summary=request.summary, menu=request.menu())
        announced = await announce_to_live_sessions(
            self._sessions,
            ANNOUNCE_TEXT.format(waited=waited, line=line),
            # What is waiting on their screen names their projects and their commands, and
            # only a call that could answer it has any business hearing it.
            needs=TrustLevel.POSSESSION,
        )
        if not request.pending and not announced.heard:
            # Answered while the live calls were being asked. There is nothing to ring about.
            self._audit("escalation_skipped", request, reason="answered before the call")
            return
        if announced.heard:
            # They are already on the phone. A second call about the same thing is the exact
            # duplicate this feature has to avoid, so it goes into the call they are on. Only a
            # call that took it counts: one that has proved nothing refuses it.
            request.escalated_at = self._now()
            request.escalated_via = "announce"
            self._audit("escalated", request, via="announce")
            return

        if self._dialled_at is not None and self._now() - self._dialled_at < CALL_TOKEN_TTL_S:
            # A call about another request is already on its way; it will carry this one too.
            request.escalated_at = self._now()
            request.escalated_via = "riding"
            self._audit("escalated", request, via="riding")
            return

        await self._dial(request, waited)

    async def _dial(self, request: ApprovalRequest, waited: str) -> None:
        host = self._settings.public_host
        number = self._settings.owner_number
        if not (host and number and self._twilio.configured):
            self._audit("escalation_skipped", request, reason="no number, host or Twilio")
            return

        lines = "\n".join(
            REQUEST_LINE.format(id=item.id, summary=item.summary, menu=item.menu())
            for item in self._pending.values()
            if item.pending
        )
        token = self._stream_tokens.issue(
            caller=number,
            # Keryx is dialling `OWNER_NUMBER` itself, so the session that answers opens
            # at `POSSESSION` — which is the level that may answer an approval on the
            # keypad, and this call exists to have one answered (`keryx.trust`).
            extra=outbound_extra(
                number, opening_context=CALL_CONTEXT.format(waited=waited, requests=lines)
            ),
            ttl_s=CALL_TOKEN_TTL_S,
        )
        sid = await self._twilio.place_call(
            number,
            twiml=stream_twiml(host, {"token": token, "caller": number}),
            status_callback=f"https://{host}/twilio/status",
        )
        self._dialled_at = self._now()
        self._dials.append(self._now())
        request.escalated_at = self._now()
        request.escalated_via = "call"
        self._audit("escalated", request, via="call", call_sid=sid)

    def _waited(self, request: ApprovalRequest) -> str:
        minutes = max(1, round((self._now() - request.raised_at) / 60))
        return "a minute" if minutes == 1 else f"{minutes} minutes"

    def _quiet_now(self) -> bool:
        """True inside `APPROVAL_QUIET_HOURS` (`23:00-07:00`); blank or unparseable is never."""
        window = (self._settings.approval_quiet_hours or "").strip()
        if not window:
            return False
        try:
            start_text, end_text = window.split("-", 1)
            start = _minutes(start_text)
            end = _minutes(end_text)
        except (ValueError, IndexError):
            log.warning("APPROVAL_QUIET_HOURS is not `HH:MM-HH:MM`: %r", window)
            return False
        # Naive local time, deliberately: `HH:MM` in a window called "quiet hours" means
        # the clock on the wall next to whoever set it, and this is a single-owner service
        # running on their own machine. The assumption is therefore that the *host's*
        # timezone is theirs — which is true of a laptop and of a server at home, and not
        # true of a VPS in another region. There is no timezone setting because there is
        # no second user to have a different one; if that ever changes, this is the line.
        current = datetime.now().hour * 60 + datetime.now().minute
        if start <= end:
            return start <= current < end
        return current >= start or current < end  # a window that crosses midnight

    # --- what the voice model calls into -----------------------------------

    def pending_requests(self) -> list[dict]:
        """Every prompt still waiting, in the words the model reads out."""
        return [
            {"request_id": request.id, "summary": request.summary, "options": request.menu()}
            for request in self._pending.values()
            if request.pending
        ]

    def arm(self, request_id: object, session_id: str) -> dict:
        """Offer the keypad menu for one request. This does **not** answer anything."""
        request = self._waiting(request_id)
        if request is None:
            return dict(GONE)
        self._armed[session_id] = (request.id, self._now() + ARM_TTL_S)
        self._audit("armed", request, session=session_id)
        offer = {
            "status": "awaiting_keypad",
            "request_id": request.id,
            "kind": str(request.kind),
            "summary": request.summary,
            "options": request.menu(),
        }
        if request.questions > 1:
            offer.update(question=request.question, questions=request.questions)
        return offer

    def _waiting(self, request_id: object) -> ApprovalRequest | None:
        request = self._pending.get(request_id) if isinstance(request_id, int) else None
        return request if request is not None and request.pending else None

    def spoken(
        self,
        request_id: object,
        session_id: str,
        *,
        option: int | None = None,
        other: str = "",
        question: int | None = None,
    ) -> dict:
        """Apply an answer said out loud: an option by its number, or `other` in their words.

        The model and the transcription both sit between them and this, so it can never let
        a tool call run: a verdict that would is refused here, whatever the prompt says.
        `question` is which one it answers, and it has to be right when a prompt asks several.
        """
        request = self._waiting(request_id)
        if request is None:
            return dict(GONE)
        if request.questions > 1 and question != request.question:
            return {
                "status": "wrong_question",
                "message": WRONG_QUESTION.format(
                    id=request.id, number=request.question, total=request.questions
                ),
            }
        if other:
            asked = request.kind is Kind.QUESTION
            template = OTHER_MESSAGE if request.options else OPEN_MESSAGE
            verdict = Verdict(
                "deny", (template if asked else REJECTED_OTHER_MESSAGE).format(answer=other)
            )
            outcome_word = "answered in their own words" if asked else "rejected, and why"
            choice = "other"  # the audit file has no use for their words
        elif option is not None and 1 <= option <= len(request.options):
            choice = request.options[option - 1]
            verdict, outcome_word = _verdict_for(request, option - 1, choice, how="said out loud")
        else:
            return {"error": f"option must be one of the menu's numbers: {request.menu()}"}
        if verdict.behavior != "deny":
            self._audit("spoken_approval_refused", request, session=session_id)
            return {"status": "keypad_only", "message": SPOKEN_NOT_AN_APPROVAL}
        following, outcome_word = self._apply(
            request, session_id, verdict, outcome_word, choice, via="spoken"
        )
        if following is not None:
            return {
                "status": "next_question",
                "question": request.question,
                "message": following,
            }
        return {"status": "answered", "message": SPOKEN_APPLIED.format(outcome=outcome_word)}

    def _apply(
        self,
        request: ApprovalRequest,
        session_id: str,
        verdict: Verdict,
        outcome: str,
        choice: str,
        *,
        via: str,
    ) -> tuple[str | None, str]:
        """Send Claude this answer, or keep it and open the prompt's next question.

        The hook takes one verdict, so several questions go back in one, each beside its
        answer, once the last is in. Until then nothing is sent, and a call that drops leaves
        them all on the screen. Returns the note that hands over the next question, or None
        once it is settled, and what it came to.
        """
        answer = shorten(choice, MAX_OPTION_CHARS)
        if request.questions == 1:
            self._settle(request, Outcome.ANSWERED, verdict, via=via, answer=answer)
            return None, outcome
        self._audit("question_answered", request, via=via, answer=answer)
        request.answers.append(f"{request.summary} {verdict.message}")
        if not request.later:
            every = f"all {len(request.answers)} questions"
            together = Verdict("deny", "\n".join(request.answers))
            self._settle(request, Outcome.ANSWERED, together, via=via, answer=every)
            return None, f"answered, {every}"

        request.summary, request.options = request.later.pop(0)
        # Armed at once, though no key counts yet: on a call without the PIN a digit nobody is
        # waiting for starts a PIN, and the real answer after it would be read as the rest.
        self._disarm(request)
        self._armed[session_id] = (request.id, self._now() + ARM_TTL_S)
        request.keys_from = (
            self._now() + NEXT_QUESTION_LEAD_S + len(request.summary) / SPOKEN_CHARS_PER_S
        )
        following = NEXT_QUESTION.format(
            id=request.id,
            summary=request.summary,
            menu=request.menu(),
            number=request.question,
        )
        return following, outcome

    def _disarm(self, request: ApprovalRequest) -> None:
        """Take back the menu for this request from every call that has it."""
        for session_id, (armed_id, _) in list(self._armed.items()):
            if armed_id == request.id:
                self._armed.pop(session_id, None)

    def armed(self, session_id: str) -> bool:
        """True while this call has a menu read out and is waiting for the key.

        The session asks before routing a digit away from the PIN buffer on a call that
        has not given the PIN (`VoiceSession._keypad_armed`): a call Keryx placed may
        answer an approval, and must still be able to key the PIN in for anything else.
        """
        armed = self._armed.get(session_id)
        return armed is not None and self._now() < armed[1]

    def digit(self, session_id: str, key: str) -> str | None:
        """Apply a keypad digit to whatever this call armed. None means "not for us".

        Anything that is not a digit on the menu leaves the request exactly where it was and
        asks them again — an unrecognised key must never be read as agreement. A key pressed
        before the next question can have been heard is dropped (`keys_from`).
        """
        armed = self._armed.get(session_id)
        if armed is None:
            return None
        request_id, expires_at = armed
        if self._now() >= expires_at:
            self._armed.pop(session_id, None)
            return None
        request = self._pending.get(request_id)
        if request is None or not request.pending:
            self._armed.pop(session_id, None)
            return DIGIT_GONE.format(id=request_id)

        if self._now() < request.keys_from:
            self._audit("keypad_too_soon", request, session=session_id)
            return None
        if key == "0":
            self._armed.pop(session_id, None)
            self._settle(request, Outcome.LEFT, None, via="keypad", answer="left")
            note = DIGIT_LEFT.format(id=request.id)
            return note + DIGIT_LEFT_ANSWERS if request.answers else note
        if key == "#":
            return DIGIT_POUND.format(id=request.id)
        if not (key.isdigit() and 1 <= int(key) <= len(request.options)):
            self._audit("keypad_unrecognised", request, session=session_id)
            return DIGIT_UNKNOWN.format(id=request.id, menu=request.menu())

        choice = request.options[int(key) - 1]
        self._armed.pop(session_id, None)
        verdict, outcome_word = _verdict_for(request, int(key) - 1, choice)
        following, outcome_word = self._apply(
            request, session_id, verdict, outcome_word, choice, via="keypad"
        )
        if following is not None:
            return f"[system] They pressed a key. {following}"
        return DIGIT_APPLIED.format(id=request.id, outcome=outcome_word)

    # --- bookkeeping -------------------------------------------------------

    def _settle(
        self,
        request: ApprovalRequest,
        outcome: Outcome,
        verdict: Verdict | None,
        *,
        via: str | None = None,
        answer: str | None = None,
    ) -> None:
        """End a request exactly once, and release the hook that is waiting on it."""
        if not request.pending:
            self._audit("verdict_discarded", request, via=via, answer=answer)
            return
        request.outcome = outcome
        request.answered_at = self._now()
        request.answer = answer
        self._pending.pop(request.id, None)
        # Still asleep means the deadline has not come: nobody has been told, and now nobody
        # will be. `escalation` on the audit line is how that shows in production.
        timer = self._timers.pop(request.id, None)
        cancelled = timer is not None and not timer.done()
        if cancelled:
            timer.cancel()
        self._disarm(request)
        waiter = self._waiters.get(request.id)
        if waiter is not None and not waiter.done():
            waiter.set_result(verdict)
        self._touch_marker()
        waited = request.answered_at - request.raised_at
        escalation = "cancelled" if cancelled else request.escalated_via
        log.info(
            "approval request %s %s via %s after %.0fs (escalation: %s)",
            request.id,
            outcome,
            via or "-",
            waited,
            escalation or "none",
        )
        self._audit(
            "settled",
            request,
            via=via,
            answer=answer,
            applied=verdict is not None,
            waited_s=round(waited, 1),
            escalation=escalation,
        )

    def _touch_marker(self) -> None:
        """Keep `PENDING` in step with the table, so the `PostToolUse` hook can stat and exit."""
        marker = self.state_dir / MARKER_NAME
        try:
            if self._pending:
                marker.touch()
                secure_file(marker)
            else:
                marker.unlink(missing_ok=True)
        except OSError:
            log.warning("could not update the approvals marker at %s", marker)

    def _clear_marker(self) -> None:
        with contextlib.suppress(OSError):
            (self.state_dir / MARKER_NAME).unlink(missing_ok=True)

    def _audit(self, event: str, request: ApprovalRequest | None, **extra: object) -> None:
        """One line per thing that happened, in a 0600 file nothing here ever rewrites.

        The full tool input is never written: what lands is the bounded spoken summary and
        the SHA-256 of the input, which is enough to recognise the same call again and not
        enough to leak the contents of a file.
        """
        line = {"ts": datetime.now(UTC).isoformat(), "event": event}
        if request is not None:
            line.update(request.audit())
        line.update({key: value for key, value in extra.items() if value is not None})
        path = self.state_dir / AUDIT_NAME
        try:
            secure_dir(self.state_dir)
            existed = path.exists()
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(line, default=str) + "\n")
            if not existed:
                os.chmod(path, 0o600)
        except OSError:
            log.warning("could not write the approvals audit line %s", event)

    def _spawn(self, coro, *, name: str) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def _verdict_for(
    request: ApprovalRequest, index: int, choice: str, *, how: str = "keypad confirmation"
) -> tuple[Verdict, str]:
    """The verdict a chosen option comes to, and the word for it in the spoken note.

    A question is answered by a *denial* carrying the answer: a plain `allow` on a tool that
    needs interaction falls straight through to the on-screen picker, so the answer has to
    ride back as feedback (measured; see the report).
    """
    if request.kind is Kind.QUESTION:
        message = ANSWERED_MESSAGE.format(answer=choice, how=how)
        return Verdict("deny", message), f"answered {shorten(choice, MAX_OPTION_CHARS)}"
    if index == 0:
        return Verdict("allow", APPROVED_MESSAGE), "approved"
    return Verdict("deny", REJECTED_MESSAGE.format(how=how)), "rejected"


def _minutes(text: str) -> int:
    hour, minute = text.strip().split(":", 1)
    return int(hour) * 60 + int(minute)
