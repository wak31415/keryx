"""The HTTP/websocket face of Keryx: Twilio's webhooks and the media socket.

One inbound call touches three of these routes:

1. `POST /twilio/voice` — Twilio's webhook. The request must carry a valid
   `X-Twilio-Signature` and come `From` an allowed caller, and a phone line
   (`MAX_PHONE_SESSIONS`) has to be free; then it mints a one-time stream token and
   answers with TwiML that opens a media stream back to us.
2. `WS /twilio/media` — the audio socket. It has no signature of its own, so the token
   from step 1 (single-use, 60 s, and only valid for the call it was minted for) is what
   authorizes it, and the line is counted again; a `VoiceSession` runs on top.
3. `POST /twilio/status` — call-progress callbacks, logged and acknowledged. One that says
   the call is over also ends that call's session, if the media socket has not: a stream
   can break without a `stop`, and its socket then outlives the call by many seconds.

`GET /reports/{id}?t=…` is the fourth public route: the link the Notifier texts, guarded
by the HMAC token in `t` rather than by a signature.

The ngrok tunnel makes these the only publicly reachable surface of the machine,
so every handler here validates before it does anything else, and the
route bodies stay thin enough to read in one go — the checks live in helpers below.
"""

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from starlette.datastructures import FormData
from starlette.responses import PlainTextResponse
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import VoiceResponse

from keryx.app import AppState
from keryx.config import Settings
from keryx.logging_util import mask_number
from keryx.notify.reports import verify_report_token
from keryx.notify.twilio_out import stream_twiml
from keryx.session import VoiceSession
from keryx.stream_tokens import DIALLED_NUMBER, TokenInfo, confers_possession
from keryx.transports.twilio_ws import TransportError, TwilioTransport

log = logging.getLogger("keryx.server")

PRIVATE_NUMBER_MESSAGE = "Sorry, this number is private."
#: What an allowed caller hears when every phone line (`MAX_PHONE_SESSIONS`) is taken.
LINE_BUSY_MESSAGE = "Sorry, this line is busy. Please try again in a few minutes."
# Websocket close code for a policy violation (an unknown or expired stream token).
POLICY_VIOLATION = 1008
# Websocket close code for "try again later": a valid stream past the line limit.
TRY_AGAIN_LATER = 1013
REPORT_MEDIA_TYPE = "text/markdown; charset=utf-8"
#: The `CallStatus` values Twilio ends a call with; every other one is progress.
CALL_OVER_STATUSES = frozenset({"completed", "busy", "failed", "no-answer", "canceled"})


@dataclass
class PhoneLines:
    """Phone sessions let in and not yet over, against `MAX_PHONE_SESSIONS`.

    Counted here rather than read off `SessionRegistry`, which lists a session only once its
    provider has connected and drops it while its goodbye is still playing — the two gaps a
    burst of calls would slip through.
    """

    limit: int
    open: int = 0

    def full(self, *, pending: int = 0) -> bool:
        """True when `pending` more sessions (answered, not yet streaming) would not fit."""
        return self.open + pending >= self.limit


def create_app(state: AppState) -> FastAPI:
    """Build the FastAPI app around one `AppState`."""
    # `cloudflared` publishes the whole of this port, so anything FastAPI serves by
    # default is served to the internet. The interactive docs were already off;
    # `openapi_url=None` takes the schema they read from with them, which is the half
    # that actually enumerates every route, its parameters and its shapes to a stranger.
    app = FastAPI(title="Keryx", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.keryx = state  # so later routes (and tests) can reach the shared wiring
    settings = state.settings
    lines = PhoneLines(settings.max_phone_sessions)

    @app.post("/twilio/voice")
    async def twilio_voice(request: Request) -> Response:
        """Answer an inbound call with TwiML that opens the media stream."""
        form = await request.form()
        if not verify_twilio_request(request, form, settings):
            raise HTTPException(status_code=403, detail="invalid Twilio signature")

        caller = str(form.get("From") or "")
        if caller not in settings.allowed_callers:
            log.warning(
                "refused a call from %s: not in ALLOWED_CALLERS", mask_number(caller)
            )
            return _twiml(_private_number_twiml())
        # Every outstanding token is a session a moment away — this webhook's own earlier
        # answers, and any call-back already dialling out — so they count against the lines.
        if lines.full(pending=len(state.stream_tokens)):
            log.warning(
                "refused a call from %s: all %d phone lines are in use",
                mask_number(caller),
                lines.limit,
            )
            return _twiml(_say_and_hang_up(LINE_BUSY_MESSAGE))

        token = state.stream_tokens.issue(
            caller=caller, extra={"call_sid": str(form.get("CallSid") or "")}
        )
        host = settings.public_host or external_host(request)
        log.info("answering a call from %s; streaming to %s", mask_number(caller), host)
        return _twiml(stream_twiml(host, {"token": token, "caller": caller}))

    @app.post("/twilio/status")
    async def twilio_status(request: Request) -> Response:
        """Log a call-progress callback, and end the session of a call that is over.

        Nearly always that is old news: the stream's `stop` came first and the session
        has ended. When the stream broke instead, this is the only word that nobody is
        listening, and until the socket closes the session would go on being told results
        (`VoiceSession.call_ended`). Behind the signature like everything else here, so
        only Twilio can say a call is over.

        It is also where Twilio says who picked up a call Keryx placed (`AnsweredBy`,
        asked for in `TwilioOut.place_call`). Only a machine is acted on: no verdict, or one
        that never comes, is a person.
        """
        form = await request.form()
        if not verify_twilio_request(request, form, settings):
            raise HTTPException(status_code=403, detail="invalid Twilio signature")

        call_sid = str(form.get("CallSid") or "")
        status = form.get("CallStatus")
        answered_by = str(form.get("AnsweredBy") or "")
        log.info("call %s is now %s", call_sid, status or f"answered by {answered_by}")
        if status in CALL_OVER_STATUSES:
            session = state.sessions.for_call(call_sid)
            if session is not None:
                session.call_ended(str(status))
        elif answered_by.startswith(("machine", "fax")):
            state.sessions.machine_answered(call_sid)
        return Response(status_code=204)

    @app.websocket("/twilio/media")
    async def twilio_media(websocket: WebSocket) -> None:
        """Run one voice session over a Twilio media stream."""
        await websocket.accept()
        transport = TwilioTransport(websocket)
        try:
            await _run_media_session(state, transport, lines)
        except TransportError as error:
            log.warning("a media stream never started: %s", error)
        except Exception:
            log.exception("the media stream failed")
        finally:
            await transport.hangup()

    @app.get("/reports/{task_id}")
    async def report(task_id: int, t: str = "") -> Response:
        """Serve one task report to whoever holds its token.

        The token is checked *before* the task is looked up, so a wrong token tells the
        holder nothing about which task ids exist.
        """
        if not t or not verify_report_token(task_id, t, settings.report_secret_value()):
            log.warning("refused a report request for task %s: bad token", task_id)
            raise HTTPException(status_code=403, detail="invalid report token")

        content = await _read_report(state, task_id)
        if content is None:
            raise HTTPException(status_code=404, detail="no such report")
        return PlainTextResponse(content, media_type=REPORT_MEDIA_TYPE)

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "live_sessions": len(state.sessions.live())}

    return app


async def _run_media_session(
    state: AppState, transport: TwilioTransport, lines: PhoneLines
) -> None:
    """Redeem the stream token, take a line, then run the session until the call ends."""
    info = await transport.start()
    token_info = state.stream_tokens.redeem(info.custom_parameters.get("token", ""))
    if token_info is None:
        log.warning("closing media stream %s: unknown or expired token", info.stream_sid)
        await transport.hangup(POLICY_VIOLATION)
        return

    expected_call = token_info.extra.get("call_sid")
    if expected_call and expected_call != info.call_sid:
        # The token was minted for a different call: someone replayed a `<Parameter>`.
        log.warning("closing media stream %s: the token belongs to another call", info.stream_sid)
        await transport.hangup(POLICY_VIOLATION)
        return

    if lines.full():
        # A call-back's stream never passed the webhook's count, so this is the check that
        # holds: past it, no realtime session is opened at all.
        log.warning(
            "closing media stream %s: all %d phone lines are in use", info.stream_sid, lines.limit
        )
        await transport.hangup(TRY_AGAIN_LATER)
        return

    # The caller from the token was signature-validated at `/twilio/voice`; the one in
    # `customParameters` merely came back over an unauthenticated socket.
    transport.caller = token_info.caller
    lines.open += 1
    try:
        await _open_session(state, transport, token_info)
    finally:
        lines.open -= 1


async def _open_session(
    state: AppState, transport: TwilioTransport, token_info: TokenInfo
) -> None:
    """One phone `VoiceSession`, unauthorized until the PIN, run until the call ends.

    Unless Keryx dialled it. A token that says Keryx placed this call, to one of the
    owner's own numbers, opens the session at `POSSESSION` (`keryx.trust`): reaching that
    phone is a fact about who answered, where an inbound `From` is only a claim. The token
    is the only thing that may say so — never the form fields — and the PIN is still what
    takes the call the rest of the way.
    """
    possession = confers_possession(token_info, state.settings.owner_numbers)
    if possession:
        log.info(
            "a call Keryx placed to %s opens at possession",
            mask_number(token_info.extra.get(DIALLED_NUMBER)),
        )
    session = VoiceSession(
        transport,
        state.provider_factory(),
        state.settings,
        state.registry,
        state.bus,
        authorized=False,  # the phone channel earns authorization with the PIN
        possession=possession,
        opening_context=token_info.extra.get("opening_context"),
        opening_task_id=token_info.extra.get("task_id"),
        # From the stream's own `start` frame: a call Keryx placed has no sid when its
        # token is minted. It names the session a status callback is about, nothing more.
        call_sid=transport.call_sid,
        registry=state.sessions,
        briefer=state.briefer,
        # Post-PIN keypad digits: how an approval is confirmed, and the only route by
        # which one ever can be (`keryx.approvals`).
        keypad=state.approvals,
        # One count of wrong PINs for every call, so hanging up buys no fresh guesses.
        pin_guard=state.pin_guard,
    )
    await session.run()


async def _read_report(state: AppState, task_id: int) -> str | None:
    """The markdown of `task_id`'s report, or None if there is no readable file."""
    task = await state.manager.get(task_id) if state.manager is not None else None
    if task is None or not task.report_path:
        return None
    try:
        return await asyncio.to_thread(Path(task.report_path).read_text, encoding="utf-8")
    except OSError:
        log.warning("the report of task %s is not readable at %s", task_id, task.report_path)
        return None


# --- request authentication -------------------------------------------------


def verify_twilio_request(request: Request, form: FormData, settings: Settings) -> bool:
    """True if `request` really came from Twilio.

    The signature is computed over the URL Twilio actually called, which is not the URL
    that reaches us: ngrok terminates TLS and forwards to localhost, so the public scheme
    and host come from `x-forwarded-proto` / `x-forwarded-host` when present.

    Validation is skipped only when `DEBUG_SKIP_TWILIO_VALIDATION` is set — loudly, every
    time, and `keryx serve` will not start with it behind a `PUBLIC_HOST` at all
    (`Settings.phone_refusal`). Without an auth token there is nothing to verify, so every
    request is refused instead.
    """
    if settings.debug_skip_twilio_validation:
        log.warning(
            "skipping Twilio signature validation on %s (DEBUG_SKIP_TWILIO_VALIDATION)",
            request.url.path,
        )
        return True
    if not settings.twilio_auth_token:
        log.warning("refusing %s: TWILIO_AUTH_TOKEN is not configured", request.url.path)
        return False

    signature = request.headers.get("X-Twilio-Signature", "")
    valid = RequestValidator(settings.twilio_auth_token).validate(
        twilio_request_url(request), dict(form), signature
    )
    if not valid:
        log.warning("refusing %s: the Twilio signature did not match", request.url.path)
    return valid


def twilio_request_url(request: Request) -> str:
    """The public URL Twilio signed, rebuilt from the proxy headers."""
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    url = f"{scheme}://{external_host(request)}{request.url.path}"
    return f"{url}?{request.url.query}" if request.url.query else url


def external_host(request: Request) -> str:
    """The host the outside world used, preferring what the tunnel forwarded."""
    return (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
    )


# --- TwiML ------------------------------------------------------------------


def _private_number_twiml() -> VoiceResponse:
    return _say_and_hang_up(PRIVATE_NUMBER_MESSAGE)


def _say_and_hang_up(text: str) -> VoiceResponse:
    response = VoiceResponse()
    response.say(text)
    response.hangup()
    return response


def _twiml(response: VoiceResponse | str) -> Response:
    """TwiML always goes back with a 200 — Twilio ignores the body of anything else."""
    return Response(content=str(response), media_type="text/xml")
