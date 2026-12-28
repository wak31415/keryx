"""The Mac app's setup against `keryx setup`: neither may ask, or do, what the other cannot.

`macos/Tests/KeryxKitTests/Fixtures/setup-parity.json` is the one table both sides are held
to, in two halves:

- **Every question has a place on the other side.** `cli` is every question the wizard's
  sections ask, read from their source, and `app` every control the app's setup shows, read
  from its Swift source; `sections` pairs them, one entry for each section of the wizard. A
  question, a control, a section or a setup step added, moved or removed on one side alone
  fails here until the table says where the other side has it — or, in `why`, why it has
  none.
- **The same answers leave the same Keryx.** Each of `runs` is the commands the app sends
  for a set of answers (`SetupParityTests.swift` holds the app to them). Here they run
  through the real CLI on one machine while `keryx setup` is given the same answers on
  another; then the settings, the PIN, Twilio's webhooks and the setup plan must agree.

What a machine downloads and starts for itself is not run here: there both sides call the
same code (`keryx models`, `keryx voice`), which has tests of its own.
"""

import ast
import dataclasses
import json
import re
from pathlib import Path
from typing import get_args

import pytest
from typer.testing import CliRunner

from keryx import phone
from keryx.agents.registry import BACKENDS
from keryx.cli import app
from keryx.config import Settings
from keryx.config.pin import pin_file
from keryx.config.settings import VoiceMode
from keryx.config.store import ConfigStore
from keryx.doctor import run_doctor_checks
from keryx.notify.twilio_out import TwilioNumber
from keryx.setup.context import SetupContext
from keryx.setup.plan import STEP_IDS, build_plan
from keryx.setup.wizard import SECTIONS

from .fakes import DEFAULT, FakeTwilioAdmin, FakeWorld, ScriptedPrompter

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "macos" / "Sources" / "KeryxUI"
TABLE = json.loads(
    (ROOT / "macos/Tests/KeryxKitTests/Fixtures/setup-parity.json").read_text(encoding="utf-8")
)

# --- every question has a place on the other side ----------------------------------------

#: The modules behind `keryx setup`'s sections, and what a question is called there.
MODULES = ("agents", "google", "issues", "local_models", "phone", "plugins", "profile",
           "project_context", "sections")
ASKS = {"select", "checkbox", "text", "secret", "confirm"}

#: The app's setup: its wizard, and the sheets the wizard opens.
SCREENS = ("Setup", "SignIn", "PIN/PinSheet.swift", "Phone/TwilioAccountSheet.swift",
           "Phone/TunnelSetup.swift", "Phone/PointHereSheet.swift",
           "Configuration/SecretSheet.swift")
CONTROL = re.compile(r"\b(TextField|SecureField|Picker|Toggle|RadioRows|OptionMenu)\(\s*([^,\n]*)")
VIEW = re.compile(r"^(?:\w+ )*(?:struct|enum|class) (\w+)", re.M)


def cli_questions() -> dict[str, list[str]]:
    """`module.function` → the kinds of question it asks, for every function that asks one."""
    found: dict[str, list[str]] = {}
    for module in MODULES:
        source = ROOT / "src/keryx/setup" / f"{module}.py"
        for function in ast.parse(source.read_text(encoding="utf-8")).body:
            asked = sorted(
                call.func.attr for call in ast.walk(function)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr in ASKS and ast.unparse(call.func.value).endswith("ui")
            )
            if asked:
                found[f"{module}.{function.name}"] = asked
    return found


def app_controls() -> dict[str, list[str]]:
    """View → the kinds of control it shows, for every view of the app's setup with one. A
    control drawn in two states of one screen, under the same label, is one question."""
    found: dict[str, set[tuple[str, str]]] = {}
    for screen in SCREENS:
        path = APP / screen
        for file in sorted(path.rglob("*.swift")) if path.is_dir() else [path]:
            source = re.sub(r"//.*", "", file.read_text(encoding="utf-8"))
            views = [(match.start(), match[1]) for match in VIEW.finditer(source)]
            for control in CONTROL.finditer(source):
                view = [name for start, name in views if start < control.start()][-1]
                found.setdefault(view, set()).add((control[1], control[2]))
    return {view: sorted(kind for kind, _ in controls) for view, controls in found.items()}


@pytest.mark.parametrize(
    ("side", "found"), [("cli", cli_questions()), ("app", app_controls())], ids=["cli", "app"]
)
def test_every_question_is_in_the_table_and_paired(side, found):
    assert found == TABLE[side], (
        f"setup asks something different on the {side} side: give the other side the same, "
        "then say so in setup-parity.json"
    )
    paired = {name for section in TABLE["sections"].values() for name in section[side]}
    assert paired >= set(found), "a question in no section"
    declared = "\n".join(path.read_text(encoding="utf-8") for path in APP.rglob("*.swift"))
    for name in paired - set(found):  # a screen outside setup, or one with buttons alone
        assert side == "app" and re.search(rf"\b(?:struct|enum) {name}\b", declared), name


def test_every_section_and_step_of_the_wizard_is_in_the_app():
    sections = TABLE["sections"]
    assert list(sections) == [section.key for section in SECTIONS]
    assert sorted(step for one in sections.values() for step in one["steps"]) == sorted(STEP_IDS)
    for key, one in sections.items():
        assert one.get("why") or (one["cli"] and one["app"]), f"{key} is asked on one side only"

    flow = (APP / "Setup/Wizard/WizardFlow.swift").read_text(encoding="utf-8")
    frames = re.search(r"func steps\(of frame.*?\n    }\n", flow, re.S)
    last = (APP / "Setup/Wizard/FinishFrame.swift").read_text(encoding="utf-8")
    assert frames
    # Checking, on the wizard's last frame, has a row of its own for these two.
    offered = {"local", "service", *re.findall(r'"(\w+)"', frames[0]),
               *re.findall(r'step: "(\w+)"', last)}
    assert offered == set(STEP_IDS)


def _cases(enum: str) -> set[str]:
    source = (APP / "Setup/Wizard/WizardFlow.swift").read_text(encoding="utf-8")
    declared = re.search(rf"enum {enum}\b[^{{]*{{\s*case ([^\n]*)", source)
    assert declared, enum
    return {case.strip() for case in declared[1].split(",")}


def test_the_voice_and_the_agents_can_be_the_same_ones():
    voices = {"openai": "openai", "thisMac": "here", "elsewhere": "server"}
    agents = {"claude": "claude", "codex": "codex", "thisMac": "local", "elsewhere": "local"}

    assert _cases("VoicePlace") == set(voices) and set(voices.values()) == set(get_args(VoiceMode))
    assert _cases("WorkPlace") == set(agents) and set(agents.values()) == set(BACKENDS)


# --- the same answers leave the same Keryx ----------------------------------------------

NUMBER = "+15550001111"

#: What `keryx setup` is told for each run: the sections walked, with their answers.
ANSWERS: dict[str, dict[str, list[tuple]]] = {
    "about you": {"owner": [
        ("assistant be called", "other"), ("Its name", "Vega"), ("call you", "Ada"),
        ("mobile numbers", "+447700900123, +15550100200"), ("Set the PIN", "now"),
        ("New PIN", "482915"), ("same PIN again", "482915"),
    ]},
    "the PIN left to the first call": {"owner": [
        ("assistant be called", DEFAULT), ("call you", "Ada"), ("mobile numbers", NUMBER),
        ("Set the PIN", "call"),
    ]},
    "OpenAI's voice and Codex": {
        "voice": [("How should calls be voiced", "openai"), ("OpenAI API key", "sk-test")],
        "agents": [("Which agents", ["claude", "codex"]), ("Which one does the work", "codex")],
    },
    "a voice and a model on servers elsewhere": {
        "local": [
            ("local agent's model run", "elsewhere"), ("the voice on a call", "elsewhere"),
            ("server's address", "http://gpu-box:11434"), ("Its key", ""),
            ("Which of its models", "gpt-oss-20b"), ("Which API", "openai-responses"),
            ("do the work when you do not name", True),
            ("voice server's address", "http://gpu-box:8765"), ("Its key", ""),
        ],
    },
    "about you, then the phone": {
        "owner": [
            ("assistant be called", DEFAULT), ("call you", ""), ("mobile numbers", NUMBER),
            ("Set the PIN", "now"), ("New PIN", "482915"), ("same PIN again", "482915"),
        ],
        "phone": [
            ("Set up phone calls", "setup"), ("Account SID", "AC" + "0" * 32),
            ("Auth token", "tok"), ("Which number", NUMBER),
            ("Public hostname", "ada.ngrok-free.dev"), ("Point", True),
            ("send you texts", DEFAULT),
        ],
    },
    "the phone left for later": {"phone": [("Set up phone calls", "skip")]},
}


@pytest.fixture
def machine(monkeypatch, tmp_path, every_agent_installed):
    """Two Macs alike — both agents and ngrok signed in, a Twilio account with one number —
    and `on(name)` to work on one of them."""
    for name in ("claude", "codex"):
        spec = BACKENDS[name]
        monkeypatch.setitem(BACKENDS, name, dataclasses.replace(
            spec, auth=dataclasses.replace(spec.auth, stored_login=lambda: True)))
    monkeypatch.setattr("shutil.which", {"ngrok": "/opt/homebrew/bin/ngrok"}.get)
    monkeypatch.setattr("keryx.doctor.PLATFORM", "darwin")
    monkeypatch.setattr("keryx.phone.ngrok_signed_in", lambda: True)
    monkeypatch.setattr("keryx.setup.phone.sys.platform", "darwin")
    monkeypatch.setattr("keryx.realtime.openai.realtime_problem", lambda endpoint: None)

    def on(name: str) -> FakeTwilioAdmin:
        home = tmp_path / name
        monkeypatch.setenv("KERYX_HOME", str(home / "config"))
        for directory in ("DATA", "STATE", "CACHE"):
            monkeypatch.setenv(f"{directory}_DIR", str(home / directory.lower()))
        monkeypatch.setenv("PROJECTS_ROOT", str(home / "projects"))
        account = FakeTwilioAdmin([TwilioNumber("PN1", NUMBER, None, None)])
        monkeypatch.setattr(phone, "rest_admin", lambda sid, token: account)
        return account

    return on


def left_by(account: FakeTwilioAdmin) -> dict:
    """What a setup left on this machine, but for where the machine keeps its files."""
    settings = Settings()
    kept = {key: value for key, value in settings.model_dump().items()
            if not isinstance(value, Path) and key != "agents_enabled"}
    pin = pin_file(settings.config_dir)
    plan = build_plan(settings, ConfigStore(), run_doctor_checks(settings, store=ConfigStore()),
                      service_active=lambda _: False)
    return {
        "settings": kept | {"agents": set(settings.enabled_agents)},
        "PIN": pin.read_text().strip() if pin.exists() else None,
        "webhooks": account.updates,
        "plan": {step["id"]: (step["state"], step["deferred"]) for step in plan["steps"]},
    }


@pytest.mark.parametrize("run", ANSWERS)
def test_the_same_answers_leave_the_same_keryx(run, machine):
    by_section = {section.key: section for section in SECTIONS}
    account = machine("terminal")
    world = FakeWorld(twilio_admin=account)
    for key, answers in ANSWERS[run].items():
        ctx = SetupContext(ui=ScriptedPrompter(answers), store=ConfigStore(), load=Settings,
                           probes=world.probes(), review=False)
        by_section[key].run(ctx)
        assert ctx.ui.done(), ctx.ui.answers
        ctx.store.mark_walked(key)
    terminal = left_by(account)

    account = machine("mac")
    for command in TABLE["runs"][run]:
        said = CliRunner().invoke(app, command["argv"], input=command.get("stdin"))
        assert said.exit_code == 0, (command["argv"], said.output)

    mac = left_by(account)
    for part in terminal:
        assert mac[part] == terminal[part]


def test_the_app_is_held_to_every_run():
    assert set(TABLE["runs"]) == set(ANSWERS)
