"""The tools about the call itself: the approval bridge, the PIN, Keryx's own settings, and
hanging up.

`answer_approval` is the one to read carefully, and what matters is what it *cannot* do.
It cannot approve anything. It puts the menu in the model's mouth, and it passes on what
they said out loud: the answer to a question, or a "no" to a tool call. `ApprovalBroker.digit`
is the only thing in Keryx that can approve one, and an unrecognised key re-asks rather than
agreeing. Only the keypad approves, never the transcription — a television in the background
cannot press a key.

`submit_pin` hands whatever the caller said straight to the session, which is the only
thing that ever compares a PIN; the digits are neither logged nor kept here. What it adds
on the way back is only wording: the session answers `authorized` / `invalid` /
`incomplete` / `locked` / `not_configured`, and each of those gets the one sentence the
model should spend on it. A PIN used to cost four spoken turns on a real call and carry one
fact; the messages say what not to say as firmly as what to say.
"""

import asyncio

from keryx.approvals.broker import ApprovalBroker
from keryx.approvals.models import Kind
from keryx.config import Settings
from keryx.config.permissions import SERVICE, writable_keys
from keryx.config.store import ConfigError, ConfigStore
from keryx.tools.builtin_common import (
    APPROVAL_KEYPAD_MESSAGE,
    APPROVAL_NONE_MESSAGE,
    APPROVAL_PHONE_ONLY_MESSAGE,
    APPROVAL_POUND_FIRST_MESSAGE,
    APPROVAL_POUND_MESSAGE,
    APPROVAL_QUESTION_MESSAGE,
    APPROVAL_SEVERAL_MESSAGE,
    CONFIG_REFUSED_MESSAGE,
    CONFIG_SET_MESSAGE,
    ENDING_MESSAGE,
    PIN_ENROL_MESSAGE,
    PIN_INCOMPLETE_MESSAGE,
    PIN_INVALID_MESSAGE,
    PIN_LOCKED_MESSAGE,
    PIN_NOT_CONFIGURED_MESSAGE,
    PIN_OK_MESSAGE,
    _small_int,
    _text,
    pin_gate,
    possession_gate,
)
from keryx.tools.registry import ToolContext, ToolRegistry

#: Whether an answer *said* on a call Keryx placed waits for one keypress first. The owner's
#: voicemail can pick that call up and talk, and it cannot press a key (`possession_gate`).
SPOKEN_ANSWER_NEEDS_KEYPRESS = True

#: The sentence to hand back for each `VoiceSession.submit_pin` status. Wording only: the
#: statuses themselves, and the lockout behind `locked`, are the session's business.
PIN_MESSAGES = {
    "authorized": PIN_OK_MESSAGE,
    "invalid": PIN_INVALID_MESSAGE,
    "incomplete": PIN_INCOMPLETE_MESSAGE,
    "locked": PIN_LOCKED_MESSAGE,
    "not_configured": PIN_NOT_CONFIGURED_MESSAGE,
}


def register_session_tools(
    registry: ToolRegistry,
    *,
    settings: Settings,
    approvals: ApprovalBroker | None = None,
    store: ConfigStore | None = None,
) -> None:
    """Register the approval tools (only with a broker), `set_config`, `submit_pin` and
    `end_session`."""
    # --- submit_pin / end_session ------------------------------------------

    # --- approvals ---------------------------------------------------------

    async def list_pending_approvals(ctx: ToolContext, arguments: dict) -> dict:
        assert approvals is not None  # only registered when there is one
        # What their screen is waiting on names their projects and their commands, so a
        # call that has proved nothing does not hear it. A call Keryx placed does: it is
        # usually the call the broker placed *about* one.
        if (refusal := possession_gate(ctx, settings, keypress=False)) is not None:
            return refusal
        waiting = approvals.pending_requests()
        if not waiting:
            return {"status": "none", "message": APPROVAL_NONE_MESSAGE}
        return {"status": "waiting", "requests": waiting}

    async def answer_approval(ctx: ToolContext, arguments: dict) -> dict:
        """Offer the menu for one pending prompt, or pass on what they said to it.

        Two gates before the menu is even read out. Possession, because a call Keryx
        placed to the owner's own number is the call this feature exists to make, and
        `approvals/policy.py`'s allowlist is already the "routine and reversible" filter
        on what a keypad may ever run — the denylist still wins over it, and `--disable`
        wins over everything. And the phone, because the keypad is where the answer has
        to come from. The menu needs no keypress ack: the answer to it *is* a keypress.
        What they *say* does need one, and it can never approve (`ApprovalBroker.spoken`).
        """
        assert approvals is not None  # only registered when there is one
        refusal = possession_gate(ctx, settings, keypress=False)
        if refusal is not None:
            return refusal
        if ctx.channel != "phone":
            return {"status": "phone_only", "message": APPROVAL_PHONE_ONLY_MESSAGE}
        request_id = _small_int(arguments.get("request_id"))
        if request_id is None:
            return {"error": "request_id must be a request number, for example 1"}
        unproven = possession_gate(ctx, settings, keypress=SPOKEN_ANSWER_NEEDS_KEYPRESS)
        other = _text(arguments, "other")
        if other or arguments.get("option") is not None:
            if unproven is not None:
                return {**unproven, "message": APPROVAL_POUND_FIRST_MESSAGE}
            option = _small_int(arguments.get("option"))
            if option is None and not other:
                return {"error": "option must be a number from the menu, for example 1"}
            return approvals.spoken(
                request_id,
                ctx.session.session_id,
                option=option,
                other=other,
                question=_small_int(arguments.get("question")),
            )
        answer = approvals.arm(request_id, ctx.session.session_id)
        if answer.get("status") == "awaiting_keypad":
            question = answer.pop("kind", None) == Kind.QUESTION
            answer["message"] = APPROVAL_QUESTION_MESSAGE if question else APPROVAL_KEYPAD_MESSAGE
            if "questions" in answer:
                answer["message"] += APPROVAL_SEVERAL_MESSAGE.format(**answer)
            if unproven is not None:
                answer["message"] += APPROVAL_POUND_MESSAGE
        return answer

    if approvals is not None:
        registry.register(
            "list_pending_approvals",
            "The prompts Claude Code is waiting on, on the owner's screen. Call it when they ask "
            "what is waiting, or when a call opened because something was.",
            {"type": "object", "properties": {}},
            list_pending_approvals,
        )
        registry.register(
            "answer_approval",
            "Answer one prompt Claude Code is waiting on. Call it first with the request "
            "number alone: it answers nothing, and hands you back the menu to read out and "
            "how they may answer. If they then answer out loud, call it again with what they "
            "said, as option or other. It can never approve a command or an edit: only their "
            "keypress does. Never tell them it is done until the machine says so, and never "
            "choose for them. Needs a phone call, and the PIN unless you rang them.",
            {
                "type": "object",
                "properties": {
                    "request_id": {
                        "type": "integer",
                        "description": "The request number, from the call's opening "
                        "context or list_pending_approvals.",
                    },
                    "option": {
                        "type": "integer",
                        "description": "The menu number of the option they said out loud. "
                        "Only once they have said it.",
                    },
                    "other": {
                        "type": "string",
                        "description": "What they said instead, in their own words, when it is "
                        "none of the options or adds something to one. Complete enough to "
                        "act on by itself.",
                    },
                    "question": {
                        "type": "integer",
                        "description": "Which question that answers, when the request asks "
                        "several: the number you were given with it. Leave it out otherwise.",
                    },
                },
                "required": ["request_id"],
            },
            answer_approval,
        )

    # --- set_config --------------------------------------------------------

    config = store or ConfigStore()
    # Read once, at registration: what the model is told it may change is what the owner had
    # allowed when this process started. A later `keryx config lock` still wins at write
    # time, because the store checks again.
    writable = writable_keys(config.overrides())

    async def set_config(ctx: ToolContext, arguments: dict) -> dict:
        if (refusal := pin_gate(ctx, settings)) is not None:
            return refusal
        key = str(arguments.get("key") or "").strip().upper()
        value = str(arguments.get("value") or "").strip()
        try:
            await asyncio.to_thread(
                config.set, {key: value or None}, actor=SERVICE, settings=settings
            )
        except ConfigError as error:
            return {"status": "refused", "message": CONFIG_REFUSED_MESSAGE.format(why=error)}
        return {"status": "set", "key": key, "message": CONFIG_SET_MESSAGE}

    registry.register(
        "set_config",
        "Change one of your own settings when they ask — the voice, how long you wait "
        "before answering, which model does the work. Only these can be changed: "
        f"{', '.join(writable) or 'none'}. A blank value puts one back to its default. "
        "It is saved, not applied: it takes effect after a restart, which you say in one "
        "sentence. Needs the PIN.",
        {
            "type": "object",
            "properties": {
                "key": {"type": "string", "enum": writable or [""]},
                "value": {"type": "string", "description": "The new value, as text."},
            },
            "required": ["key", "value"],
        },
        set_config,
    )

    # --- submit_pin --------------------------------------------------------

    async def submit_pin(ctx: ToolContext, arguments: dict) -> dict:
        """Hand a spoken PIN to the session; only it ever sees the digits.

        The answer comes back as the session wrote it, plus the sentence for that status.
        A `message` the session already set wins, so nothing here can talk over it.
        """
        result = await ctx.session.submit_pin(str(arguments.get("pin") or ""))
        status = str(result.get("status"))
        message = PIN_MESSAGES.get(status)
        if status == "not_configured" and settings.pin_enrolment_open:
            # Not "there is nothing to check" but "there is nothing *yet*": the keypad can
            # set one on this call, and a spoken PIN is the one thing that cannot.
            message = PIN_ENROL_MESSAGE
        if message is not None:
            result.setdefault("message", message)
        return result

    registry.register(
        "submit_pin",
        "Check the PIN the caller just said, to unlock dispatching work on the phone. "
        "Pass the digits you heard, in order, and nothing else; spaces, dashes or digit words "
        "between them are fine. Never say them back out loud, and do not announce that you "
        "are checking — it answers at once. The answer is authorized, invalid (with the "
        "attempts left), incomplete (not a whole PIN, no attempt used) or locked; when it is "
        "authorized, say nothing about the PIN and carry straight on with their request.",
        {
            "type": "object",
            "properties": {
                "pin": {"type": "string", "description": "The digits the caller said, in order."},
            },
            "required": ["pin"],
        },
        submit_pin,
    )

    async def end_session(ctx: ToolContext, arguments: dict) -> dict:
        ctx.session.request_end("user")
        return {"status": "ending", "message": ENDING_MESSAGE}

    registry.register(
        "end_session",
        "Hang up. Say your goodbye first and call this straight afterwards, once the user "
        "has said goodbye or has nothing more to ask: nothing you say after this call is "
        "heard. Never call it while a question is still open.",
        {"type": "object", "properties": {}, "required": []},
        end_session,
        # Silent: the goodbye came before the call, and a turn generated over this answer
        # is a second goodbye racing a hangup that is already under way.
        silent=True,
    )
