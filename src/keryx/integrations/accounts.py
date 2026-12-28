"""The accounts Keryx connects to, as `keryx integrations` and the Mac app's Integrations
section show them: one card each, connected or not.

Not a client, unlike the rest of this package: it reads what already says whether each is
connected and connects nothing. Google is its one sign-in's token (`google.read_token`),
Slack the workspaces Keryx has an app of its own in (`plugins.slack.on_file`), a key is
whether the settings hold it (never its value), and GitHub is `ISSUE_REPORTING` plus
`issues.gh_status` — asked only while reports are on, as `doctor` asks it, so the page costs
what `keryx auth status` does without `--smoke`. `accounts` is who each sign-in is as, and
what was granted there: Google's services, or what is ticked for a Slack workspace.

Connecting and disconnecting are the commands that exist already (`config set KEY --stdin`,
`config unset`, `auth login`, `auth logout`); `secrets`, `settings` and `signin` say which a
card uses. `why` is what is wrong with one that is set up in part, for a card with those
buttons on it — a sentence, never a command — and None for one nobody has connected.
`used_by` is read from the plugins' own `needs`, so the two sections cannot disagree.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from keryx import issues, plugins
from keryx.config import Settings, field_for, field_title
from keryx.integrations import google

if TYPE_CHECKING:  # pragma: no cover - typing only
    from keryx.plugins.slack import SlackWorkspace

GhProbe = Callable[[], "issues.GhStatus"]
State = tuple[bool, str | None]


@dataclass(frozen=True)
class Integration:
    """One account: what the app calls it, and what its card edits."""

    id: str
    title: str
    #: How a sentence names it: "Connect {called} in Integrations first."
    called: str
    description: str
    #: Secrets kept in `secrets.toml`, set with `keryx config set KEY --stdin`.
    secrets: tuple[str, ...] = ()
    #: Plain settings the card edits, which `config unset` clears to disconnect.
    settings: tuple[str, ...] = ()
    #: The sign-in that connects it: an `auth login` name, or `gh` (its own login).
    signin: str | None = None
    #: Whether it signs in through Google's OAuth client.
    google_client: bool = False


INTEGRATIONS: dict[str, Integration] = {
    one.id: one
    for one in (
        Integration(
            "google", "Google", "Google",
            "Gmail, Calendar and Drive, for answers on a call and for agents' tasks.",
            settings=("GOOGLE_WORKSPACE_MCP", "USER_GOOGLE_EMAIL"), signin="google",
            google_client=True,
        ),
        Integration(
            "slack", "Slack", "Slack",
            "Sends you reports and files. It can also read and send messages as you, if you "
            "allow it.",
            signin="slack",
        ),
        Integration(
            "github", "GitHub", "GitHub",
            "Files the bugs and ideas you mention on a call as GitHub issues, where anyone can "
            "read them.",
            settings=("ISSUE_REPORTING", "ISSUE_REPO"), signin="gh",
        ),
        Integration(
            "openai-admin", "OpenAI admin key", "the OpenAI admin key",
            "An OpenAI admin key. Billing uses it to read your OpenAI spending.",
            secrets=("OPENAI_ADMIN_KEY",),
        ),
        Integration(
            "anthropic-admin", "Anthropic admin key", "the Anthropic admin key",
            "An Anthropic admin key. Billing uses it to read what the agents cost.",
            secrets=("ANTHROPIC_ADMIN_KEY",),
        ),
    )
}


def _is_set(settings: Settings, key: str) -> bool:
    name = field_for(key)
    assert name is not None, key
    return bool(getattr(settings, name))


def _google(settings: Settings, gh: GhProbe, spec: Integration) -> State:
    from keryx.integrations.gmail import legacy_token_path

    token = google.read_token(settings)
    if token is not None and token.connected:
        return True, None
    if token is not None:
        return False, "Signed in, but nothing was allowed. Sign in again."
    if legacy_token_path(settings).is_file():
        return False, "Only email is connected. Sign in again to add Calendar and Drive."
    if google.mcp_server(settings) is not None:
        return False, "Only agents are connected. Sign in again to use it on a call."
    return False, None


def _slack_workspaces(settings: Settings) -> "list[SlackWorkspace]":
    """The workspaces Keryx has an app of its own in, whether or not a plugin uses it."""
    from keryx.integrations.slack import BOT
    from keryx.plugins.slack import DEFAULT, TOOL, on_file

    values = plugins.read_config(settings, TOOL)
    found = [on_file(settings, name, values) for name in (DEFAULT, *values["workspaces"])]
    return [each for each in found if each.token(BOT)]


def _slack(settings: Settings, gh: GhProbe, spec: Integration) -> State:
    try:
        found = _slack_workspaces(settings)
    except plugins.PluginConfigError:
        return False, "Its settings file does not load; see Diagnostics."
    if not found:
        return False, None
    lacking = next((each for each in found if each.missing), None)
    if lacking is None:
        return True, None
    return True, f"{lacking.label} still needs {' and '.join(lacking.missing)}. Sign in again."


def _secrets(settings: Settings, gh: GhProbe, spec: Integration) -> State:
    return all(_is_set(settings, key) for key in spec.secrets), None


def _can_report(settings: Settings) -> bool:
    """Whether there is a source tree to look in, and the skill that files a report."""
    checkout = settings.checkout
    return checkout is not None and (checkout / issues.SKILL).is_file()


def _github(settings: Settings, gh: GhProbe, spec: Integration) -> State:
    if not _can_report(settings):
        return False, "Bug reports need a copy of Keryx's source code on this machine."
    if not settings.issue_reporting:
        return False, None
    status = gh()
    if not status.installed:
        return False, "The GitHub command-line tool is not installed."
    if not status.signed_in:
        return False, "Not signed in to GitHub."
    return True, None


_STATES: dict[str, Callable[[Settings, GhProbe, Integration], State]] = {
    "google": _google,
    "slack": _slack,
    "github": _github,
    "openai-admin": _secrets,
    "anthropic-admin": _secrets,
}


def _state(settings: Settings, name: str, gh_status: GhProbe | None) -> State:
    probe = gh_status if gh_status is not None else issues.gh_status
    return _STATES[name](settings, probe, INTEGRATIONS[name])


def _signed_in_as(settings: Settings, name: str) -> list[dict[str, Any]]:
    """Each account or workspace the sign-in `name` is connected to, and what it may do."""
    if name == "google":
        token = google.read_token(settings)
        if token is None:
            return []
        return [_account(token.email, token.email, [
            (key, service.label, key in token.connected)
            for key, service in google.SERVICES.items()])]
    if name == "slack":
        from keryx.setup.slack import app_of, choices

        try:
            found = _slack_workspaces(settings)
        except plugins.PluginConfigError:
            return []
        app = app_of(settings)
        return [_account(each.name, each.label, [
            (box.value, box.label, box.checked) for box in choices(app, each.allowed)])
            for each in found]
    return []


def _account(name: str, title: str, grants: list[tuple[str, str, bool]]) -> dict[str, Any]:
    return {"name": name, "title": title, "grants": [
        {"id": key, "title": label, "granted": granted} for key, label, granted in grants]}


def used_by(name: str) -> list[str]:
    """The plugins that read the account `name`, in `PLUGINS` order."""
    return [one.name for one in plugins.PLUGINS.values() if name in one.needs]


def integrations(
    settings: Settings, *, gh_status: GhProbe | None = None, only: Iterable[str] | None = None
) -> list[dict[str, Any]]:
    """Every account (or those in `only`), as the app's cards read them."""
    names = list(INTEGRATIONS) if only is None else list(only)
    rows = []
    for name in names:
        spec = INTEGRATIONS[name]
        connected, why = _state(settings, name, gh_status)
        rows.append({
            "id": spec.id,
            "title": spec.title,
            "description": spec.description,
            "connected": connected,
            "why": why,
            "secrets": [
                {"key": key, "title": field_title(field_for(key) or key),
                 "set": _is_set(settings, key)}
                for key in spec.secrets
            ],
            "settings": list(spec.settings),
            # No sign-in would connect GitHub with no source to look in.
            "signin": spec.signin if name != "github" or _can_report(settings) else None,
            "accounts": _signed_in_as(settings, name),
            "used_by": used_by(name),
            # So the app knows to ask for the client without reading `why`.
            "client_saved": google_client_saved(settings) if spec.google_client else None,
        })
    return rows


def google_client_saved(settings: Settings) -> bool:
    """Whether a Google sign-in has a client to use: the one on file, or one given last
    time that no sign-in has worked with yet."""
    from keryx.setup.google import staged_client

    return google.resolve_client(settings) is not None or staged_client(settings) is not None


def connected(
    settings: Settings, names: Iterable[str], *, gh_status: GhProbe | None = None
) -> dict[str, bool]:
    """Whether each of `names` is connected; nothing else is looked at."""
    return {name: _state(settings, name, gh_status)[0] for name in names}
