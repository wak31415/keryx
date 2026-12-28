"""What `keryx service install|uninstall` runs: Keryx and its tunnel, kept running.

Two systemd user units on Linux (`keryx.service`, and `cloudflared.service` for the tunnel)
and two launchd agents on macOS (`dev.keryx.agent`, and `dev.keryx.tunnel` running ngrok: a
reserved ngrok domain needs no DNS zone, the right trade on a laptop). Linger keeps the
systemd units running with nobody logged in, so the machine answers after a reboot.

The model servers on this machine have units of their own (`SERVERS`), each `keryx models
serve llm|voice|voice-llm`, which reads the settings and becomes the server. The commands that
start and check a server install its unit by running this module (`python -m
keryx.setup.service --voice`, with `--uninstall` to remove it), so that one that hangs can be
stopped together with everything it started.

Each unit is written from this process's view of the machine, which is why it is written
here and not by hand:

- **its PATH**, so subagents find what a terminal finds (nvm, pixi, conda, cargo,
  ~/.local/bin). A user manager's own is bare: install again after it changes.
- **where Keryx keeps things**, `KERYX_HOME` and the four XDG base directories as resolved
  here, so the service reads exactly the configuration this command did.
- **how Keryx starts**: from a clone, `uv run --project <clone> keryx serve`, so a pull that
  moved the dependencies is synced on restart; otherwise this interpreter's
  `-m keryx serve`, which survives an upgrade and needs nothing on PATH.

Logs go to `STATE_DIR/logs`, where `keryx restart` reads them back. Values are escaped for
where they land: systemd unquotes `"…"` C-style, expands `%` specifiers everywhere and `$`
in an argument; plistlib writes the XML.
"""

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from keryx.config import Settings
from keryx.config.files import HOME_ENV, XDG_HOMES, keryx_home, xdg_home
from keryx.config.settings import SOURCE_ROOT
from keryx.install import Install, how_installed, keryx_command
from keryx.localmodels.servers import port_clash
from keryx.restart.logscan import log_dir
from keryx.restart.service import LAUNCHD_LABEL, SYSTEMD_UNIT
from keryx.units import FLAGS, MAIN_KINDS, NAMES, owner_mismatch

TUNNEL_UNIT = NAMES["systemd"]["tunnel"]
TUNNEL_LABEL = NAMES["launchd"]["tunnel"]
CLOUDFLARED_DOCS = "https://developers.cloudflare.com/cloudflare-one/"
#: How long a unit has to stop before it is killed. Keryx closes each live subagent session
#: in turn (up to 25 s each, `CLOSE_TIMEOUT_S` in tasks/manager.py), and a kill in the middle
#: of one cuts a coding agent off mid-write; a model server or a tunnel holds nothing.
KERYX_STOP_S, STOP_S = 60, 10


class ServiceError(Exception):
    """Why the service could not be installed: `message`, a sentence for a person, and
    `hint`, what a terminal runs to put it right. As a string, both."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message, hint)
        self.message, self.hint = message, hint

    def __str__(self) -> str:
        return f"{self.message}\n{self.hint}" if self.hint else self.message


class ForeignUnits(ServiceError):
    """The units belong to another `KERYX_HOME`; nothing was touched."""


@dataclass(frozen=True)
class Server:
    """A model server's unit: what `keryx models serve` is told, and what it starts after."""

    serves: str
    description: str
    after: tuple[str, ...] = ()


#: By `units.KINDS`. The voice takes its words from the voice LLM: the local agent's model
#: server, or one of its own, whichever is here.
SERVERS = {
    "llm": Server("llm", "Keryx: the local model server (llama.cpp)"),
    "voice": Server("voice", "Keryx: the local voice server (speech-to-speech)",
                    after=("llm", "voice_llm")),
    "voice_llm": Server("voice-llm", "Keryx: the voice LLM's own model server (llama.cpp)"),
}


Run = Callable[..., subprocess.CompletedProcess]
Echo = Callable[[str], None]


# --- escaping -------------------------------------------------------------------------


def systemd_path(value: str | Path) -> str:
    """A value for a setting that takes it unquoted (`WorkingDirectory=`, `append:`)."""
    return str(value).replace("%", "%%")


def systemd_quoted(value: str) -> str:
    """A value for inside `"…"`: a backslash or quote would escape or end it, `%` expand."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def exec_line(argv: list[str]) -> str:
    """An `Exec*=` command line: every word quoted, and `$` escaped in each argument (the
    executable is never expanded)."""
    words = [systemd_quoted(argv[0])]
    words += [systemd_quoted(arg).replace("$", "$$") for arg in argv[1:]]
    return " ".join(f'"{word}"' for word in words)


# --- what the units say ---------------------------------------------------------------


def locations() -> dict[str, str]:
    """`KERYX_HOME` and the XDG base directories, as this process resolves them."""
    return {
        HOME_ENV: str(keryx_home()),
        **{variable: str(xdg_home(kind)) for kind, (variable, _) in XDG_HOMES.items()},
    }


def keryx_argv(kind: Install, which: Callable[[str], str | None]) -> tuple[list[str], Path]:
    """How a unit runs a `keryx` command, and the directory it starts in."""
    if kind is not Install.CLONE:
        return keryx_command(), Path.home()
    uv = which("uv")
    if uv is None:
        raise ServiceError("uv is not on PATH (https://docs.astral.sh/uv/), and this Keryx "
                           "runs from a clone with it")
    return [uv, "run", "--project", str(SOURCE_ROOT), "keryx"], SOURCE_ROOT


def systemd_unit(description: str, argv: list[str], *, environment: dict[str, str],
                 logs: Path, log_name: str, working_dir: Path | None = None,
                 stop_s: int = STOP_S, after: Sequence[str] = ()) -> str:
    lines = [
        "# Written by `keryx service install`: run it again rather than editing this file.",
        "",
        "[Unit]",
        f"Description={description}",
        *([f"After={' '.join(after)}"] if after else []),
        "",
        "[Service]",
        "Type=simple",
        *([f"WorkingDirectory={systemd_path(working_dir)}"] if working_dir else []),
        f"ExecStart={exec_line(argv)}",
        *(f'Environment="{systemd_quoted(f"{name}={value}")}"'
          for name, value in environment.items()),
        # A crash, and the "started before the network was up" case at boot.
        "Restart=always",
        "RestartSec=5",
        f"TimeoutStopSec={stop_s}",
        f"StandardOutput=append:{systemd_path(logs / f'{log_name}.out.log')}",
        f"StandardError=append:{systemd_path(logs / f'{log_name}.err.log')}",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return "\n".join(lines)


def launchd_agent(label: str, argv: list[str], *, environment: dict[str, str], logs: Path,
                  log_name: str, working_dir: Path | None = None,
                  stop_s: int = STOP_S) -> bytes:
    agent = {
        "Label": label,
        "ProgramArguments": argv,
        **({"WorkingDirectory": str(working_dir)} if working_dir else {}),
        "EnvironmentVariables": environment,
        "RunAtLoad": True,
        "KeepAlive": True,
        "ExitTimeOut": stop_s,
        "StandardOutPath": str(logs / f"{log_name}.out.log"),
        "StandardErrorPath": str(logs / f"{log_name}.err.log"),
    }
    return plistlib.dumps(agent, sort_keys=False)


# --- installing -------------------------------------------------------------------------


def systemd_dir() -> Path:
    return xdg_home("config") / "systemd" / "user"


def launchd_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def install(
    settings: Settings,
    *,
    echo: Echo = print,
    run: Run = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    platform: str = sys.platform,
    kind: Install | None = None,
) -> None:
    """Write the units, start them, and say how to look at them. Re-runnable."""
    if not settings.public_host:
        hint = ("a reserved ngrok domain" if platform == "darwin"
                else "the hostname routed to the Cloudflare tunnel")
        raise ServiceError(f"Keryx has no public hostname yet ({hint}).",
                           "Run `keryx setup`, or\n"
                           "  keryx config set PUBLIC_HOST keryx.example.com")
    _require_own(settings, MAIN_KINDS, platform)
    keryx, working_dir = keryx_argv(kind or how_installed(), which)
    argv = [*keryx, "serve"]
    settings.ensure_dirs()
    logs = log_dir(settings.state_dir)
    path = os.environ.get("PATH", "")
    if platform.startswith("linux"):
        _install_systemd(settings, argv, working_dir, logs, path, echo, run, which)
    elif platform == "darwin":
        _install_launchd(settings, argv, working_dir, logs, path, echo, run, which)
    else:
        raise ServiceError(NO_MANAGER)
    echo(f"\nPoint the Twilio number's voice webhook at https://{settings.public_host}"
         "/twilio/voice (HTTP POST)\nand the status callback at "
         f"https://{settings.public_host}/twilio/status.")


NO_MANAGER = "the service runs on Linux (systemd) and macOS (launchd)"


def _require_own(settings: Settings, kinds: Sequence[str], platform: str) -> None:
    """Refuse units another `KERYX_HOME` rendered: their names are the account's, so a
    sandbox or a test installing its own would replace the owner's."""
    if foreign := owner_mismatch(settings, kinds, platform=platform):
        raise ForeignUnits(foreign.message, foreign.detail)


def install_servers(
    settings: Settings,
    kinds: Sequence[str],
    *,
    echo: Echo = print,
    run: Run = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    platform: str = sys.platform,
    kind: Install | None = None,
) -> None:
    """Write the units of the model servers `kinds` (of `SERVERS`) and start each, again when
    it is running: no tunnel and no public hostname, which only the phone needs."""
    names = _names(platform)
    _require_own(settings, kinds, platform)
    # Two servers on one port both fail to bind, and restart for ever.
    if "voice_llm" in kinds and (clash := port_clash(settings)):
        raise ServiceError(clash)
    keryx, working_dir = keryx_argv(kind or how_installed(), which)
    settings.ensure_dirs()
    environment = {"PATH": os.environ.get("PATH", ""), **locations()}
    common = {"working_dir": working_dir, "logs": log_dir(settings.state_dir)}
    if platform == "darwin":
        launchd_dir().mkdir(parents=True, exist_ok=True)
        for each in kinds:
            server = SERVERS[each]
            _load_agent(names[each], launchd_agent(
                names[each], [*keryx, "models", "serve", server.serves], **common,
                environment={"HOME": str(Path.home()), **environment},
                log_name=f"keryx-{server.serves}"), echo, run)
        return
    systemd_dir().mkdir(parents=True, exist_ok=True)
    for each in kinds:
        server = SERVERS[each]
        (systemd_dir() / names[each]).write_text(systemd_unit(
            server.description, [*keryx, "models", "serve", server.serves], **common,
            environment=environment, log_name=f"keryx-{server.serves}",
            after=[names[other] for other in server.after]), encoding="utf-8")
    _checked(run, ["systemctl", "--user", "daemon-reload"])
    for each in kinds:
        _checked(run, ["systemctl", "--user", "enable", names[each]])
        # Not `enable --now`, which leaves one that is running on its old settings.
        _checked(run, ["systemctl", "--user", "restart", names[each]])
        echo(f"started {names[each]} ({systemd_dir() / names[each]})")
    _quiet(run, ["loginctl", "enable-linger", os.environ.get("USER") or Path.home().name])


def _names(platform: str) -> dict[str, str]:
    """Each unit's name under this platform's service manager."""
    if platform == "darwin":
        return NAMES["launchd"]
    if platform.startswith("linux"):
        return NAMES["systemd"]
    raise ServiceError(NO_MANAGER)


def _load_agent(label: str, plist: bytes, echo: Echo, run: Run) -> None:
    """Write one launchd agent and (re)load it."""
    file = launchd_dir() / f"{label}.plist"
    file.write_bytes(plist)
    domain = f"gui/{os.getuid()}"
    # An older version may still be loaded; booting it out first makes this re-runnable. Then
    # enabled: `keryx service stop` disables it, and launchd refuses to load a disabled job.
    _quiet(run, ["launchctl", "bootout", f"{domain}/{label}"])
    _checked(run, ["launchctl", "enable", f"{domain}/{label}"])
    _checked(run, ["launchctl", "bootstrap", domain, str(file)])
    echo(f"loaded {label} ({file})")


def _checked(run: Run, command: list[str]) -> None:
    """Run `command` where its output shows, and stop at its first failure."""
    try:
        code = run(command, check=False).returncode
    except OSError as error:
        raise ServiceError(f"{command[0]}: {error.strerror}") from None
    if code != 0:
        raise ServiceError(f"{' '.join(command)} exited {code}")


def _quiet(run: Run, command: list[str]) -> int:
    """Run `command` for its exit code alone; one that cannot start at all failed."""
    try:
        return run(command, capture_output=True, check=False).returncode
    except OSError:
        return 127


def _install_systemd(settings, argv, working_dir, logs, path, echo, run, which) -> None:
    tunnel = settings.cloudflare_tunnel or "keryx"
    cloudflared = which("cloudflared")
    if cloudflared is None:
        raise ServiceError(f"cloudflared is not on PATH ({CLOUDFLARED_DOCS})")
    if _quiet(run, [cloudflared, "tunnel", "info", tunnel]):
        raise ServiceError(
            f'There is no Cloudflare tunnel named "{tunnel}" on this machine.',
            "Create it once (opens a browser):\n\n"
            f"  cloudflared tunnel login\n  cloudflared tunnel create {tunnel}\n"
            f"  cloudflared tunnel route dns {tunnel} {settings.public_host}\n\n"
            "To use a different name: keryx config set CLOUDFLARE_TUNNEL <name>"
        )
    units = {
        SYSTEMD_UNIT: systemd_unit(
            "Keryx voice agent (phone channel)", argv, working_dir=working_dir,
            environment={"PATH": path, **locations()}, logs=logs, log_name="keryx",
            stop_s=KERYX_STOP_S),
        TUNNEL_UNIT: systemd_unit(
            "Cloudflare tunnel for Keryx",
            [cloudflared, "tunnel", "--no-autoupdate", "--protocol", "http2", "run",
             "--url", f"http://localhost:{settings.port}", tunnel],
            environment={"PATH": path}, logs=logs, log_name="cloudflared"),
    }
    directory = systemd_dir()
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in units.items():
        (directory / name).write_text(text, encoding="utf-8")
    _checked(run, ["systemctl", "--user", "daemon-reload"])
    for name in units:
        _checked(run, ["systemctl", "--user", "enable", "--now", name])
        echo(f"started {name} ({directory / name})")
    # Without linger, the user manager stops at logout and takes both units with it.
    user = os.environ.get("USER") or Path.home().name
    if _quiet(run, ["loginctl", "enable-linger", user]):
        echo(f"could not enable linger: run  sudo loginctl enable-linger {user}")
    echo(f"\nKeryx is running under systemd.\n\n"
         f"  status:  systemctl --user status keryx cloudflared\n"
         f"  logs:    tail -f {logs}/keryx.err.log {logs}/keryx.log\n"
         f"  stop:    keryx service uninstall")


def _install_launchd(settings, argv, working_dir, logs, path, echo, run, which) -> None:
    ngrok = which("ngrok")
    if ngrok is None:
        raise ServiceError("ngrok is not on PATH (brew install ngrok)")
    home = {"PATH": path, "HOME": str(Path.home())}
    agents = {
        LAUNCHD_LABEL: launchd_agent(
            LAUNCHD_LABEL, argv, working_dir=working_dir, environment={**home, **locations()},
            logs=logs, log_name="keryx", stop_s=KERYX_STOP_S),
        TUNNEL_LABEL: launchd_agent(
            TUNNEL_LABEL,
            [ngrok, "http", f"--domain={settings.public_host}", str(settings.port)],
            environment=home, logs=logs, log_name="ngrok"),
    }
    launchd_dir().mkdir(parents=True, exist_ok=True)
    for label, plist in agents.items():
        _load_agent(label, plist, echo, run)
    echo(f"\nKeryx is running under launchd.\n\n"
         f"  status:  launchctl print gui/{os.getuid()}/{LAUNCHD_LABEL} | head -20\n"
         f"  logs:    tail -f {logs}/keryx.err.log {logs}/keryx.log\n"
         f"  stop:    keryx service uninstall")


def uninstall(kinds: Sequence[str] = MAIN_KINDS, *, settings: Settings | None = None,
              echo: Echo = print, run: Run = subprocess.run,
              platform: str = sys.platform) -> None:
    """Stop the units and delete them. Leaves the logs and everything Keryx keeps.

    Everything that would start one again goes before the first is stopped: a stop can wait
    (`KERYX_STOP_S`), and an uninstall cut short there — a quit, a shutdown — must leave
    nothing that starts at the next login. A second run finishes what it began."""
    names = _names(platform)
    _require_own(settings or Settings(), kinds, platform)
    units = [names[kind] for kind in kinds]
    if platform == "darwin":
        for label in units:
            plist = launchd_dir() / f"{label}.plist"
            if plist.is_file():
                plist.unlink()
                echo(f"removed {label}")
        for label in units:
            _quiet(run, ["launchctl", "bootout", f"gui/{os.getuid()}/{label}"])
        return
    for name in units:
        _quiet(run, ["systemctl", "--user", "disable", name])
    for name in units:
        _quiet(run, ["systemctl", "--user", "stop", name])
        (systemd_dir() / name).unlink(missing_ok=True)
        echo(f"removed {name}")
    _quiet(run, ["systemctl", "--user", "daemon-reload"])


def main(argv: Sequence[str] | None = None) -> int:
    """Install or remove the units named by `argv` (Keryx and its tunnel by default); the
    exit code. The hint goes first, so what failed is the last line of stderr."""
    parser = argparse.ArgumentParser(prog="keryx.setup.service", allow_abbrev=False)
    for flag in (*FLAGS, "--uninstall"):
        parser.add_argument(flag, action="store_true")
    chosen = vars(parser.parse_args(argv))
    kinds = [kind for kind in FLAGS.values() if chosen[kind]]
    try:
        if chosen["uninstall"]:
            uninstall(kinds or MAIN_KINDS)
        elif kinds:
            install_servers(Settings(), kinds)
        else:
            install(Settings())
    except ServiceError as error:
        for line in (error.hint, error.message):
            if line:
                print(line, file=sys.stderr)
        return 2 if isinstance(error, ForeignUnits) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
