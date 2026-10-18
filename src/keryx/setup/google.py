"""Google, done once: the OAuth client, one sign-in, one token, and a read to prove it works.

Everything Google in Keryx is optional, and two things read the one sign-in:

- **Email answers on a call** (the `check_email` plugin), whose client asks Google for an
  access token narrowed to `gmail.readonly` on every refresh (`integrations.gmail`).
- **Agents that send mail and manage the calendar** (`GOOGLE_WORKSPACE_MCP`), through the
  `workspace-mcp` stdio server, which reads the same file as its own credentials. Signing in
  does not turn it on: that is a choice of its own (`run_section` asks it).

The sign-in is PKCE, in two steps, because the machine Keryx runs on usually has no
browser: `start_signin` makes the consent link, which can be opened on any device;
approving it lands the browser on `http://localhost:1/?…`, which does not load, and
`finish_signin` takes that address, checks its `state` and the scopes granted, and exchanges
its one-time `code` (with the verifier, which never left this machine) for a refresh token.
It asks for every scope `workspace-mcp --tools gmail calendar` requires (`SCOPES`), and
writes the token once, atomically and 0600, where and as that server keeps it:
`DATA_DIR/google/<address>.json`, in google-auth's `Credentials` shape. The address is the
one Google's ID token names; the caller saves it as `USER_GOOGLE_EMAIL`, so the server and
`check_email` pick that file.

The client is `Settings.google_oauth_client()` — the id/secret pair, else the downloaded
JSON — and `install_client_file` is how that JSON gets to
`KERYX_HOME/google_client_secret.json`. Both the wizard's section and the `check_email`
plugin's step (`keryx.setup.plugins`) read their instructions from `guides/google.md`, so
the wiki can link the same steps.
"""

import asyncio
import base64
import hashlib
import json
import logging
import secrets
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from keryx.child_env import redact_known
from keryx.config import GOOGLE_CLIENT_FILE, Settings, parse_google_client, write_private
from keryx.integrations.gmail import TOKEN_URL, HttpGmail, token_for, token_path

if TYPE_CHECKING:  # pragma: no cover - typing only
    from keryx.setup.context import SetupContext

log = logging.getLogger("keryx.setup.google")


class GoogleSetupError(RuntimeError):
    """A sign-in that cannot go on, in one sentence to print."""


def redacted(text: str, settings: Settings, *, secrets: tuple[str, ...] | None = None) -> str:
    """`text` without any credential Keryx knows of (`child_env.redact_known`), the Google
    OAuth client's secret included wherever it came from — the settings or the client file.
    Google's own words pass through here before they are printed or become an error's
    sentence, the owner's own screen included."""
    try:
        client = settings.google_oauth_client()
    except Exception:  # a client file that will not read: nothing more to take out
        client = None
    return redact_known(text, settings, extra=[client[1]] if client else [], secrets=secrets)


NO_CLIENT = (
    "there is no Google OAuth client yet: download one from the Google Cloud console "
    "(Clients → Create client → Desktop app) and pass it with --client-file"
)

#: Who signed in, which `workspace-mcp` asks for on every token (its `BASE_SCOPES`).
IDENTITY_SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
)
#: What `workspace-mcp --tools gmail calendar` requires, exactly as the version pinned in
#: `agents.base.GOOGLE_MCP_ARGS` lists them (`auth/scopes.py`: `GMAIL_SCOPES`,
#: `CALENDAR_SCOPES`). A token missing one is refused by its tools; check them together.
SERVICE_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.labels",
    "https://www.googleapis.com/auth/gmail.settings.basic",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
)
SCOPES = IDENTITY_SCOPES + SERVICE_SCOPES

#: The sign-in's name for every command and message; `gmail` and `google-workspace` are
#: read as it for one release (`setup.auth.ALIASES`).
LOGIN = "google"


def install_client_file(settings: Settings, source: Path) -> Path:
    """Copy a downloaded OAuth client JSON to `KERYX_HOME/google_client_secret.json` (0600).

    Validated first — the `installed` (desktop) or `web` shape — so a wrong file is refused
    here rather than at the first sign-in. Returns where it now is; the caller points
    `GOOGLE_CLIENT_SECRETS_FILE` at it.
    """
    path = source.expanduser()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GoogleSetupError(f"could not read {path}: {exc.strerror or exc}") from None
    try:
        parse_google_client(text)
    except ValueError as exc:
        raise GoogleSetupError(f"{path} is not a Google OAuth client file: {exc}") from None
    return write_private(settings.config_dir / GOOGLE_CLIENT_FILE, text)


# --- the sign-in ----------------------------------------------------------------------------

AUTH_URL = "https://accounts.google.com/o/oauth2/auth"
#: Where Google sends the browser afterwards. Nothing listens there: the code is read out
#: of the address bar instead, so this works from a phone while Keryx runs headless.
REDIRECT_URI = "http://localhost:1"
PENDING_FILE = "gmail_signin.json"
GMAIL_PROFILE = "profile"


def _pending_path(settings: Settings) -> Path:
    return settings.data_dir / PENDING_FILE


def _client(settings: Settings) -> tuple[str, str]:
    client = settings.google_oauth_client()
    if client is None:
        raise GoogleSetupError(NO_CLIENT)
    return client


def start_signin(settings: Settings) -> str:
    """The consent URL; the verifier and state wait in `DATA_DIR/gmail_signin.json` (0600)."""
    client_id, _ = _client(settings)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    state = secrets.token_urlsafe(24)
    write_private(
        _pending_path(settings), json.dumps({"state": state, "code_verifier": verifier})
    )
    return f"{AUTH_URL}?" + urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "scope": " ".join(SCOPES),
            "state": state,
            "code_challenge": challenge.decode().rstrip("="),
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
        }
    )


def finish_signin(
    settings: Settings,
    redirected_to: str,
    *,
    post: Callable[..., Any] | None = None,
) -> tuple[Path, str]:
    """Exchange the code in `redirected_to` for a refresh token, saved at 0600 where
    workspace-mcp keeps it; the file and the address that signed in.

    `post` is `httpx.post`, looked up when called so that nothing bound at import time can
    reach the network from a test that patched it.
    """
    post = post or httpx.post
    pending_path = _pending_path(settings)
    try:
        pending = json.loads(pending_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GoogleSetupError(
            f"no sign-in in progress: run `keryx auth login {LOGIN}` first"
        ) from exc
    query = parse_qs(urlparse(redirected_to.strip()).query)
    if query.get("error"):
        raise GoogleSetupError(f"Google said: {query['error'][0]}")
    if query.get("state", [""])[0] != pending["state"]:
        raise GoogleSetupError(
            "that address belongs to a different sign-in; start again with "
            f"`keryx auth login {LOGIN}`"
        )
    code = query.get("code", [""])[0]
    if not code:
        raise GoogleSetupError("that address has no code in it; copy the whole address bar")
    granted = set(query.get("scope", [" ".join(SCOPES)])[0].split())
    if not granted.issuperset(SERVICE_SCOPES):
        raise GoogleSetupError(
            "Gmail and Calendar access was not all granted; tick every box and try again"
        )

    client_id, client_secret = _client(settings)
    response = post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
            "code_verifier": pending["code_verifier"],
        },
        timeout=30,
    )
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code != 200 or "refresh_token" not in body:
        raise GoogleSetupError(
            f"Google refused the code ({body.get('error', response.status_code)}); "
            f"start again with `keryx auth login {LOGIN}`"
        )
    address = _signed_in_as(body)
    # workspace-mcp's own shape (its `LocalDirectoryCredentialStore`); no access token, so
    # whichever reads it first refreshes, each for the scopes it wants.
    path = write_private(
        token_for(settings, address),
        json.dumps(
            {
                "token": None,
                "refresh_token": body["refresh_token"],
                "token_uri": TOKEN_URL,
                "client_id": client_id,
                "client_secret": client_secret,
                "scopes": list(SCOPES),
                "expiry": None,
            }
        ),
    )
    pending_path.unlink(missing_ok=True)
    return path, address


def _signed_in_as(body: dict) -> str:
    """The address in the ID token Google's token endpoint handed back over TLS, which
    OpenID Connect lets a client trust without checking its signature (Core 3.1.3.7)."""
    try:
        payload = str(body["id_token"]).split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        address = str(claims["email"]).strip()
    except (KeyError, IndexError, ValueError, TypeError):
        address = ""
    if "@" not in address:
        raise GoogleSetupError(
            f"Google did not say which account signed in; start again with "
            f"`keryx auth login {LOGIN}`"
        )
    return address


async def gmail_address(settings: Settings) -> str:
    """The signed-in account's address, from one read-only call: proof the token works."""
    path = token_path(settings)
    if path is None:
        raise GoogleSetupError("not signed in to Google")
    try:
        profile = await HttpGmail(path).get(GMAIL_PROFILE)
    except Exception as exc:
        raise GoogleSetupError(f"Gmail would not answer: {exc}") from None
    return str(profile.get("emailAddress") or "")


# --- the wizard section -------------------------------------------------------------------

GUIDE = "google.md"


def guide() -> str:
    """The numbered Google Cloud steps, shared with the wiki (`setup/guides/google.md`)."""
    return resources.files("keryx.setup.guides").joinpath(GUIDE).read_text(encoding="utf-8")


def run_section(ctx: "SetupContext") -> None:
    """The one Google sign-in, then whether agents get the Google server.

    Email answers on a call are the `check_email` plugin, in the Plugins section, which
    reuses `_ensure_client` and `sign_in` from here.
    """
    from keryx.setup.ui import Choice

    ui, settings = ctx.ui, ctx.settings
    ui.note("One Google sign-in: Email answers on a call read Gmail with it, and agents can "
            "send mail and manage your calendar with it.")
    if token_path(settings) is not None and not ctx.review:
        ui.success("Google: signed in")
    else:
        if ui.select(
            "Sign in to Google?",
            [Choice("skip", "Skip for now"), Choice("setup", "Sign in")],
            default="setup" if _without_google(settings) else "skip",
        ) == "skip":
            ui.note("Left for later: `keryx setup --all` comes back to it.")
            return
        if not _ensure_client(ctx):
            return
        sign_in(ctx)
        if token_path(ctx.settings) is None:
            return
    _offer_agents(ctx)


def _without_google(settings: Settings) -> list[str]:
    from keryx.agents.registry import without_google

    return without_google(settings)


def _offer_agents(ctx: "SetupContext") -> None:
    """`GOOGLE_WORKSPACE_MCP`, asked on its own: signing in is not asking for the server."""
    ui, settings = ctx.ui, ctx.settings
    if "claude" in settings.enabled_agents:
        ui.note("Claude's own claude.ai Gmail and Calendar connectors already reach its agents.")
    on = ui.confirm(
        "Give every agent Gmail and Calendar through the workspace-mcp server?",
        default=settings.google_workspace_mcp or bool(_without_google(settings)),
    )
    if on != settings.google_workspace_mcp:
        ctx.save({"GOOGLE_WORKSPACE_MCP": on})


def _ensure_client(ctx: "SetupContext") -> bool:
    """The one-time Google Cloud client: skipped when one is configured already."""
    ui = ctx.ui
    if ctx.settings.google_oauth_client() is not None:
        ui.success("Google Cloud client: already configured")
        return True
    ui.markdown(guide())
    while True:
        raw = ui.text("Path to the downloaded client JSON (blank to stop here)")
        if not raw:
            return False
        try:
            path = install_client_file(ctx.settings, Path(raw.strip().strip("'\"")))
        except GoogleSetupError as exc:
            ui.error(redacted(str(exc), ctx.settings))
            continue
        ui.success(f"client saved to {path}")
        return ctx.save({"GOOGLE_CLIENT_SECRETS_FILE": str(path)})


def sign_in(ctx: "SetupContext") -> None:
    """The link, the address the browser landed on, the token, and a read to prove it."""
    ui = ctx.ui
    url = start_signin(ctx.settings)
    ui.panel(
        "Google — open this on any device",
        f"{url}\n\nApprove Gmail and Calendar. The page you land on will not load: copy its "
        "whole address and paste it below.",
    )
    while True:
        answer = ui.text("The address you landed on (blank to skip)")
        if not answer:
            return
        try:
            _, address = finish_signin(ctx.settings, answer, post=ctx.probes.http_post)
            break
        except GoogleSetupError as exc:
            ui.error(redacted(str(exc), ctx.settings))
    if address != ctx.settings.user_google_email and not ctx.save({"USER_GOOGLE_EMAIL": address}):
        return
    try:
        with ui.spinner("Reading your Gmail profile…"):
            asyncio.run(ctx.probes.gmail_address(ctx.settings))
    except GoogleSetupError as exc:
        ui.error(redacted(str(exc), ctx.settings))
        return
    ui.success(f"Google: signed in as {address}")
