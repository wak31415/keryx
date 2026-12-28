"""`keryx auth`: signing in to the coding agents, Google and Slack."""

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from keryx.cli.apps import auth_app
from keryx.cli.common import _configure_readonly, _owner_only, _owner_refusal
from keryx.config.store import ConfigStore
from keryx.integrations.google import parse_services as parse_google_services
from keryx.localmodels import pull
from keryx.setup import auth as auth_flow
from keryx.setup import auth_stream, smoke_stream
from keryx.setup import google as google_setup
from keryx.setup import slack as slack_setup
from keryx.setup.agents import is_headless
from keryx.setup.context import run_command
from keryx.setup.terminal import read_hidden_paste


def _ask_hidden(question: str) -> str:
    """One question at the terminal with the typing hidden; Enter alone is an empty
    answer. Ctrl-C and the end of input are `EOFError`, for the flow that asked."""
    try:
        return typer.prompt(question, hide_input=True, default="", show_default=False)
    except typer.Abort:
        raise EOFError from None


def _ask_line(question: str, default: str | None = None) -> str:
    """One question at the terminal, shown as typed; `default` is what Enter takes. Ctrl-C
    and the end of input are `EOFError`, for the flow that asked, which says what was and
    was not saved rather than click's bare "Aborted"."""
    try:
        if default is None:
            return typer.prompt(question)
        return typer.prompt(question, default=default)
    except typer.Abort:
        raise EOFError from None


def _confirm(question: str, default: bool) -> bool:
    """One yes or no at the terminal. Ctrl-C and the end of input are `EOFError`, for the
    flow that asked."""
    try:
        return typer.confirm(question, default=default)
    except typer.Abort:
        raise EOFError from None


def _ask_boxes(question: str, choices) -> list[str]:
    """One list of boxes to tick at the terminal; the values ticked. Ctrl-C and the end
    of input are `EOFError`, for the flow that asked."""
    from keryx.setup.ui import Aborted, ask_checkbox

    try:
        return ask_checkbox(question, choices)
    except Aborted:
        raise EOFError from None


def _ask_select(question: str, choices, default: str) -> str:
    """One list to pick from at the terminal; Enter takes `default`. Ctrl-C and the end
    of input are `EOFError`, for the flow that asked."""
    from keryx.setup.ui import Aborted, ask_select

    try:
        return ask_select(question, choices, default=default)
    except Aborted:
        raise EOFError from None


@auth_app.command("login")
def auth_login(
    name: Annotated[
        str,
        typer.Argument(
            help="claude, codex, google, slack or github (gh's own login). gmail and "
            "google-workspace, the two older Google sign-ins, are still accepted for one "
            "release and mean google."
        ),
    ],
    headless: Annotated[
        bool | None,
        typer.Option(
            "--headless/--browser",
            help="Sign in from a machine with no browser: an agent's own headless login, or "
            "for Google a link to open anywhere and an address to paste back (default: "
            "detected).",
        ),
    ] = None,
    client_file: Annotated[
        Path | None,
        typer.Option(
            "--client-file",
            help="google: the OAuth client JSON Google downloaded for you. At a terminal "
            "with no client on file the login asks for it instead.",
        ),
    ] = None,
    callback_url: Annotated[
        str | None,
        typer.Option(
            "--callback-url",
            help="google: finish a sign-in started without a terminal, from the address "
            "the browser landed on. Give `-` and the address on standard input, which keeps "
            "its one-time code off the command line; the address itself is still taken "
            "here for one release.",
        ),
    ] = None,
    account: Annotated[
        str | None,
        typer.Option(
            "--account",
            help="google: the address you mean to sign in as, when it is not the one saved. "
            "A sign-in that comes back as any other account is refused.",
        ),
    ] = None,
    services: Annotated[
        str | None,
        typer.Option(
            "--services",
            help="google: what to connect, comma-separated, from gmail, calendar, drive, "
            "docs, sheets and slides (default: everything the client offers).",
        ),
    ] = None,
    stdin: Annotated[
        bool,
        typer.Option(
            "--stdin",
            help="slack: read the tokens from standard input, one to a line in any order "
            "(xoxb-, xapp-, xoxp-); one already saved need not be given again. For a pipe "
            "or a coding agent: at a terminal the command asks for them without it.",
        ),
    ] = False,
    test: Annotated[
        bool, typer.Option("--test/--no-test", help="slack: send one test message.")
    ] = True,
    allow: Annotated[
        list[str] | None,
        typer.Option(
            "--allow",
            help="slack, with no terminal to tick boxes at: what Keryx may do there "
            "beyond sending you reports and files, once for each: requests (it acts on "
            "what you type to the app), read (it reads Slack as you when you ask), send "
            "(it sends messages as you, after a yes); or none, alone. What is not named "
            "is off. Default: what the workspace has; nothing is guessed for a new one.",
        ),
    ] = None,
    workspace: Annotated[
        str | None,
        typer.Option(
            "--workspace",
            help="slack: a further workspace, by a short name of your own, with its own "
            "app (default: your first workspace).",
        ),
    ] = None,
    client_id: Annotated[
        str | None,
        typer.Option(
            "--client-id",
            help="google, with --json: the Client ID of a client copied by hand, whose "
            "secret is one line on standard input. At a terminal the sign-in asks for both.",
        ),
    ] = None,
    describe: Annotated[
        bool,
        typer.Option(
            "--describe",
            help="google or slack, with --json: what the sign-in asks and what is connected, "
            "as one document. Signs in to nothing and saves nothing.",
        ),
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="JSON lines for the Mac app: the link to open, then how "
                     "it ended. A code or a secret is read as one line on stdin."),
    ] = False,
) -> None:
    """Sign in to one thing: a coding agent, Google, Slack, or GitHub.

    google is one sign-in for Gmail, Calendar, Drive, Docs, Sheets and Slides. With a
    browser on this machine it opens the consent screen and finishes by itself; with
    --headless it prints a link for any device and asks for the address the browser lands on.
    It needs a Google OAuth client of your own, since Google's terms do not let an
    open-source app ship one: with none on file, it opens Google's Personal mode page, which
    makes one in a minute, and asks for the path of the file that page downloads. Without a
    terminal, give that file once with --client-file.

    slack at a terminal is one command with no options: it shows a box to tick for each
    thing Keryx may do there, prints the link that creates your Slack app for exactly
    that and the steps, and waits for you to paste each token it needs, hidden. Run it
    again to tick or untick: unticking counts at once. Tokens are never taken as
    arguments. Without a terminal, --allow says what is ticked, it prints the steps and
    ends, and --stdin takes the tokens on standard input.

    --json is each of these for the Mac app, as one stream with one ending.
    """
    # Each sign-in's own options are refused for any other, never ignored: a flag that did
    # nothing reads as one that was taken. It also means standard input has one claimant,
    # since `--stdin` is Slack's and `--callback-url -` is Google's.
    for_google = name == "google" or name in auth_flow.GOOGLE_ALIASES
    googles = (services, account, client_file, callback_url, client_id)
    misplaced = (
        (name not in auth_flow.LOGINS, f"sign in to one of: {', '.join(auth_flow.LOGINS)}"),
        (name != "slack" and (stdin or not test or allow is not None
                              or workspace is not None),
         "--stdin, --no-test, --allow and --workspace are for slack"),
        (not for_google and any(value is not None for value in googles),
         "--services, --account, --client-file, --client-id and --callback-url are for google"),
        (name in ("slack", "github") and headless is not None,
         "--headless and --browser are for claude, codex and google"),
        (client_id is not None and client_file is not None,
         "give --client-file or --client-id, not both"),
        (not as_json and (describe or client_id is not None),
         "--describe and --client-id go with --json"),
        (describe and not for_google and name != "slack", "--describe is for google and slack"),
        (as_json and (headless is not None or callback_url is not None),
         "--headless, --browser and --callback-url are a terminal's; with --json the app opens "
         "the link and the answer comes back by itself"),
    )
    problem = next((why for wrong, why in misplaced if wrong), None)
    wanted = None
    if problem is None and services is not None:
        try:
            wanted = parse_google_services(services)
        except ValueError as error:
            problem = str(error)

    def options() -> auth_flow.LoginOptions:
        return auth_flow.LoginOptions(
            headless=is_headless() if headless is None else headless,
            client_file=client_file,
            callback_url=callback_url,
            services=wanted,
            account=account,
            # Piped tokens are read whole; at a terminal each is asked for instead.
            tokens=sys.stdin.read() if stdin and not sys.stdin.isatty() else None,
            stdin=stdin,
            test=test,
            workspace=workspace,
            allow=tuple(allow) if allow else None,
        )

    if as_json and not describe:
        raise typer.Exit(_auth_login_stream(name, problem, options, client_id))
    if problem is not None:
        typer.echo(problem, err=True)
        raise typer.Exit(2)
    if describe:
        _describe_sign_in(name, options())
        return
    _owner_only("sign in")
    if callback_url == "-":
        callback_url = sys.stdin.readline().strip()
        if not callback_url:
            typer.echo("--callback-url - reads the address from standard input, and there "
                       "was none", err=True)
            raise typer.Exit(2)
    settings = _configure_readonly()
    try:
        auth_flow.login(
            name,
            settings,
            ConfigStore(),
            options=options(),
            echo=typer.echo,
            run_login=run_command,
            ask=_ask_line if sys.stdin.isatty() else None,
            ask_secret=_ask_hidden if sys.stdin.isatty() else None,
            choose=_ask_boxes if sys.stdin.isatty() else None,
            ask_paste=read_hidden_paste if sys.stdin.isatty() else None,
            confirm=_confirm if sys.stdin.isatty() else None,
            select=_ask_select if sys.stdin.isatty() else None,
            status=_status,
        )
    except auth_flow.AuthError as error:
        if name in auth_flow.GOOGLE_NAMES:
            # One red line that says it did not work, with the reason it ended.
            _status(_FAIL, "\u2717 " + google_setup.not_connected(str(error)))
            raise typer.Exit(1) from None
        _sign_in_failed(name, error)


def _auth_login_stream(
    name: str, problem: str | None, options: Callable[[], auth_flow.LoginOptions],
    client_id: str | None,
) -> int:
    """`auth login NAME --json`: one ending on every path, the refusals included."""
    events = auth_stream.LoginEvents(typer.echo)

    def run() -> int:
        if problem is not None:
            events.error(problem)
            return 2
        if refusal := _owner_refusal("sign in"):
            events.error(refusal)
            return 1
        settings = _configure_readonly(refuse=events.error)
        return auth_stream.stream(name, settings, ConfigStore(), events, options=options(),
                                  client_id=client_id, lines=auth_stream.StdinLines(sys.stdin))

    with pull.terminate_as_interrupt():
        return events.guard(run)


def _describe_sign_in(name: str, options: auth_flow.LoginOptions) -> None:
    """`auth login google|slack --describe --json`: one document, read and never saved."""
    settings = _configure_readonly()
    try:
        document = (auth_stream.describe_slack(settings, options) if name == "slack"
                    else auth_stream.describe_google(settings))
    except slack_setup.SlackSetupError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from None
    typer.echo(json.dumps(document, indent=2))


def _sign_in_failed(name: str, error: Exception) -> None:
    """How every sign-in but Google's ends when it does not work, as it always has: one
    the owner left is not called a failure."""
    said = str(error)
    # A sentence gets its stop; one that ends on a path on a line of its own does not.
    stop = "" if said.endswith(".") or "\n" in said else "."
    if isinstance(error, auth_flow.AuthStopped):
        typer.echo(said[0].upper() + said[1:] + stop, err=True)
    else:
        typer.echo(f"{name[0].upper()}{name[1:]} sign-in failed: {said}{stop}", err=True)
    raise typer.Exit(1) from None


#: The kind of a line that says a sign-in did not work: red, on standard error.
_FAIL = "fail"
#: How each kind of status line is styled, on a terminal that takes colour.
_STYLES = {"ok": {"fg": "green", "bold": True}, "warn": {"fg": "yellow"},
           _FAIL: {"fg": "red", "bold": True}}


def _status(kind: str, line: str) -> None:
    """A line that says how a sign-in ended, in colour only where colour is wanted: a
    terminal, and no `NO_COLOR` (https://no-color.org: set and not empty). Elsewhere it
    is the same words, with its mark, and no escape codes."""
    err = kind == _FAIL
    stream = sys.stderr if err else sys.stdout
    color = stream.isatty() and not os.environ.get("NO_COLOR")
    typer.secho(line, err=err, color=color, **_STYLES.get(kind, {}))


@auth_app.command("logout")
def auth_logout(
    name: Annotated[str, typer.Argument(help="google or slack.")],
    workspace: Annotated[
        str | None,
        typer.Option(
            "--workspace",
            help="slack: the further workspace to disconnect, by the name you gave it "
            "(default: your first workspace).",
        ),
    ] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print {name, signed_in, message, url} and nothing "
                           "else; `url` is where you end what Keryx could not, or null.")
    ] = False,
) -> None:
    """Sign out of Google, or disconnect a Slack workspace.

    google: revokes Keryx's access at Google and deletes the sign-in here. The token, its
    copy for the agents' tools, and anything an older sign-in left are all removed, whether
    or not Google answers. `keryx auth login google` signs in again.

    slack: forgets that workspace's tokens and settings. Nothing is revoked, because the
    app is your own: remove it in Slack to end its tokens. `keryx auth login slack`
    and unticking a box is the smaller step, which stops only that.
    """
    if name not in auth_flow.LOGOUTS:
        typer.echo(f"sign out of one of: {', '.join(auth_flow.LOGOUTS)}", err=True)
        raise typer.Exit(2)
    if workspace is not None and name != "slack":
        typer.echo("--workspace is for slack", err=True)
        raise typer.Exit(2)
    _owner_only("sign out")
    settings = _configure_readonly()
    try:
        if as_json:
            message, url = auth_flow.sign_out(name, settings, ConfigStore(), workspace=workspace)
            typer.echo(json.dumps({"name": name, "signed_in": False, "message": message,
                                   "url": url}, indent=2))
        else:
            auth_flow.logout(name, settings, echo=typer.echo, store=ConfigStore(),
                             workspace=workspace)
    except auth_flow.AuthError as error:
        typer.echo(f"{name} sign-out failed: {error}", err=True)
        raise typer.Exit(1) from None


@auth_app.command("status")
def auth_status_command(
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON and nothing else.")] = False,
    smoke: Annotated[
        bool, typer.Option("--smoke", help="Also run one real task on each enabled agent.")
    ] = False,
) -> None:
    """Every sign-in Keryx needs, and whether it is done. Exit 1 if one has failed.

    Google and Slack are listed too and never fail it: Keryx runs without either.
    """
    settings = _configure_readonly()
    report = auth_flow.status(settings, ConfigStore(), smoke=smoke)
    if as_json:
        typer.echo(json.dumps(report, indent=2))
    else:
        report = {name: entry for name, entry in report.items() if "alias_of" not in entry}
        width = max(map(len, report))
        for name, entry in report.items():
            # An agent nobody chose is not a sign-in that is missing. The JSON keeps the
            # state (and says `enabled`), so a script reading it sees no new value.
            state = "off" if entry.get("enabled") is False else entry["state"]
            typer.echo(f"{name:<{width}}  {state:<8}  {entry['detail']}")
            for line in auth_flow.slack_lines(entry):
                typer.echo(f"{'':<{width}}  {'':<8}  {line}")
    # A sign-in Keryx runs without (`optional`) is reported and never fails the command.
    if any(e["state"] == "failed" and not e.get("optional") for e in report.values()):
        raise typer.Exit(1)


@auth_app.command("smoke")
def auth_smoke(
    name: Annotated[str, typer.Argument(help="claude, codex or local.")],
    as_json: Annotated[bool, typer.Option("--json", help="JSON lines for the Mac app: each "
                                          "step, then how it ended.")] = False,
) -> None:
    """One real task on one coding agent — the smoke test `auth status --smoke` runs on
    each — told as it runs. Exit 0 when it said it is ready, 1 when it did not (or could not
    be asked: not installed, not signed in), 2 for no such agent, 130 when stopped."""
    if as_json:
        events: smoke_stream.SmokeEvents = smoke_stream.SmokeEvents(typer.echo)
    else:
        events = smoke_stream.SmokeText(typer.echo, lambda line: typer.echo(line, err=True))

    def run() -> int:
        settings = _configure_readonly(refuse=events.error)
        return smoke_stream.stream(settings, name, events)

    with pull.terminate_as_interrupt():
        raise typer.Exit(events.guard(run))
