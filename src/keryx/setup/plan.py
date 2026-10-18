"""`keryx setup plan`: the steps to a first working phone call, which the Mac app's Setup
Assistant renders one at a time, and `keryx setup mark`, which records one as walked.

It decides nothing of its own. Each step's status is the wizard's (`section_statuses`, over
the same doctor checks `keryx setup` reads), so the app and the terminal cannot disagree
about what is left. Where a step is not one wizard section, it is cut from the same checks:
`pin` is the owner section's PIN check, `owner` the rest of it, and `migrate` the wizard's
`import`, present only while the storage refusal stands. `service` adds one check doctor
does not make, whether the installed unit is running, because a first call needs it up.

The states, for the app's decoder:

- **done**: nothing missing or failed, and nothing it waits for left — or a step the owner
  has walked and chose to leave: an optional one skipped, or `pin` left to the first call
  (the wizard's "Owner and PIN" walked counts, since that is where it asks).
- **failed**: a check failed. Said even before the step's turn, since something configured
  is broken.
- **blocked**: a step in `blocked_by` is not done. It wins over done, needed and optional:
  a voice whose own checks pass is not working while the local server it runs on is not.
- **needed**: a required step with something missing; **optional**: one that is not.

A required step that is `deferrable` — the phone and the service, for a Mac that may never
get a phone — can be left for later (`setup mark`, or the wizard's section walked and left):
it is then `deferred`, and keeps its state and `why`, so `ready` stays false ("Nearly
Ready": everything but that). What waits for it does not wait any longer, so everything but
the phone can still be finished. A deferred step that fails is failed, not deferred, and
one whose checks pass is done.

A required step is held back only by what it needs (`Step`'s two soft flags): every hard
check, and of the soft ones only those the step names — so a warning, like a voice server
over http on the LAN, stays visible in `checks` and holds nothing back, neither the step
nor `ready`. A hard failure no required step looks at (doctor's `security` checks) is
put on `service`, so none is ever beside `ready`. A plan always answers: unreadable
`[setup] walked` is empty, and settings that will not load fail every step (`failed_plan`).

`local` is required while the voice or the default agent runs on it, since the first call
then cannot happen without it; otherwise optional. While `migrate` is present every other
step waits for it, as the wizard does: whatever setup saved would land where the migration
is about to move things.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from keryx.agents.registry import BACKENDS
from keryx.config import Settings
from keryx.config.store import ConfigStore
from keryx.doctor import Check, app_facing, check_title
from keryx.setup.wizard import DONE as WIZARD_DONE
from keryx.setup.wizard import FAILED as WIZARD_FAILED
from keryx.setup.wizard import from_checks, section_statuses

#: The document's version; the Mac app's decoders are written against this one.
SCHEMA = 1

DONE, NEEDED, OPTIONAL, BLOCKED, FAILED = "done", "needed", "optional", "blocked", "failed"
MARKS = {DONE: "✓", NEEDED: "○", FAILED: "✗", BLOCKED: "…", OPTIONAL: "·"}

#: The PIN check's name in `doctor`, which the `pin` step takes from the owner section.
PIN_CHECK = "PIN"
#: The check `service` adds: is the installed unit running?
RUNNING_CHECK = "Keryx running"


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    #: The wizard section whose status and checks this step reads.
    section: str
    required: bool = False
    #: The steps that must be done first.
    after: tuple[str, ...] = ()
    #: Whether a soft check that is merely missing holds the step back. Not for the voice
    #: (an OpenAI key beside a voice of your own buys web search alone), the agents (one
    #: that is not the default only narrows what can be asked for by name), the local
    #: models (a model named for an agent that is not the default), nor the owner (a blank
    #: name is the wizard's "the owner", and calls work; the allowlist is a hard check).
    soft_missing_counts: bool = True
    #: Whether a soft check that failed holds the step back. Most are warnings that leave
    #: calls working (a voice server over http on the LAN); the phone's webhook pointing
    #: elsewhere, a PIN file that is no PIN and a Keryx stopped by its owner are not.
    soft_failed_counts: bool = False
    #: Why it is not done, when the wizard holds it back with no check to say so.
    offer: str = ""
    #: A required step the owner may leave for later (`setup mark`): still not done, so
    #: `ready` stays false, but no longer holding back the steps that wait for it.
    deferrable: bool = False


STEPS: tuple[Step, ...] = (
    Step("migrate", "Migration", "import", required=True),
    Step("voice", "Voice", "voice", required=True, soft_missing_counts=False),
    Step("agents", "Coding agents", "agents", required=True, soft_missing_counts=False),
    Step("owner", "Owner", "owner", required=True, soft_missing_counts=False),
    Step("pin", "PIN", "owner", required=True, soft_failed_counts=True),
    Step("phone", "Phone", "phone", required=True, after=("owner",), soft_failed_counts=True,
         deferrable=True),
    Step("service", "Background service", "service", required=True,
         after=("phone", "voice", "agents"), deferrable=True, soft_failed_counts=True),
    Step("local", "Local models", "local", soft_missing_counts=False,
         offer="Optional: the voice and the coding agent can run on this Mac."),
    Step("google", "Google", "google"),
    Step("plugins", "Plugins", "plugins"),
    Step("issues", "Issue reports", "issues",
         offer="Off until you turn it on: files bug reports and feature requests on GitHub."),
    Step("profile", "About you", "profile"),
    Step("projects", "Project context", "projects",
         offer="Optional: an agent can write a short brief of each of your projects."),
)
STEP_IDS = tuple(step.id for step in STEPS)
_BY_ID = {step.id: step for step in STEPS}


def _service_active(settings: Settings) -> bool:
    """Whether the installed unit is running, asked from outside as `keryx status` asks."""
    from keryx.restart.service import is_active, is_present, resolve_target

    target = resolve_target(settings, from_outside=True, installed=is_present)
    return target is not None and is_active(target)


def build_plan(
    settings: Settings,
    store: ConfigStore,
    checks: list[Check],
    *,
    service_active: Callable[[Settings], bool] = _service_active,
) -> dict[str, Any]:
    """The whole document `keryx setup plan --json` prints, from `keryx doctor`'s checks.

    A required step is decided by the checks that hold it back (`_counts`); an optional one
    by the wizard's own status. A hard check that failed where no required step looks — the
    `security` ones, the data folder, the settings file — is the service's, since Keryx
    cannot run with it: no hard failure is ever beside `ready`.
    """
    walked = _walked_sections(store)
    found = section_statuses(settings, store, checks, walked=walked)
    local = _Local(voice=settings.voice_mode != "openai",
                   agent=BACKENDS[settings.agent_backend].harness is not None)
    wanted = [
        (step, step.required or (step.id == "local" and local.needed))
        for step in STEPS
        if step.id != "migrate" or "import" in found
    ]
    covered = {step.section for step, required in wanted if required}
    orphans = [c for c in checks if c.severity == "hard" and not c.ok and c.section not in covered]
    rows = []
    for step, required in wanted:
        own = _checks(step, checks)
        if step.id == "service":
            if _all_ok(own):
                active = service_active(settings)
                own.append(Check(RUNNING_CHECK, active, "running" if active else
                                 "installed, but not running", section="service",
                                 fix=None if active else "service:install"))
            own += orphans
        counted = [c for c in own if _counts(step, c)] if required else own
        status = from_checks(counted) if required else found[step.section]
        rows.append((step, own, counted, required, status, _walked(step, walked)))
    present = {step.id for step, *_ in rows}
    settled = {
        step.id
        for step, _own, _counted, required, status, was_walked in rows
        if status == WIZARD_DONE
        or (status != WIZARD_FAILED and was_walked and (not required or step.id == "pin"))
    }
    put_off = {
        step.id
        for step, _own, _counted, _required, status, was_walked in rows
        if step.deferrable and was_walked and status != WIZARD_FAILED
    }
    blocked_by = {step.id: _blockers(step, local, present) for step, *_ in rows}
    done: dict[str, bool] = {}

    def is_done(key: str) -> bool:
        # Settled by its own checks, and everything it waits for done or left for later
        # (acyclic).
        if key not in done:
            done[key] = key in settled and all(is_done(b) or b in put_off
                                               for b in blocked_by[key])
        return done[key]

    steps = []
    for step, own, counted, required, status, was_walked in rows:
        blockers = blocked_by[step.id]
        waiting = [_BY_ID[key] for key in STEP_IDS
                   if key in blockers and not is_done(key) and key not in put_off]
        if status == WIZARD_FAILED:
            state, why, fix = FAILED, _why(counted, "failed", step), _fix(counted, "failed")
        elif waiting:
            state, why = BLOCKED, f"Waits for {_and([s.title for s in waiting])}."
            fix = None
        elif is_done(step.id):
            state, why, fix = DONE, None, None
        else:
            state = NEEDED if required else OPTIONAL
            why, fix = _why(counted, "missing", step), _fix(counted, "missing")
        steps.append({
            "id": step.id,
            "title": step.title,
            "required": required,
            "state": state,
            "why": why,
            "blocked_by": blockers,
            "walked": was_walked,
            "deferrable": step.deferrable,
            "deferred": step.id in put_off and state != DONE,
            "fix": fix,
            "checks": [
                {"title": check_title(check.name), "state": check.state,
                 "detail": check.detail, "fix": check.fix}
                for check in own
            ],
        })
    ready = all(step["state"] == DONE for step in steps if step["required"])
    return {"schema": SCHEMA, "ready": ready, "steps": steps}


@dataclass(frozen=True)
class _Local:
    """What runs on this machine's own models: the voice, the default agent, or both."""

    voice: bool
    agent: bool

    @property
    def needed(self) -> bool:
        return self.voice or self.agent


def _walked_sections(store: ConfigStore) -> set[str]:
    """`[setup] walked`, or nothing when the file will not read: the plan always answers,
    and doctor's `config.toml` check says what is wrong with it."""
    try:
        return set(store.walked_sections())
    except (OSError, ValueError):
        return set()


def _counts(step: Step, check: Check) -> bool:
    """Whether `check` holds a required step back: every hard one, and the soft ones the
    step says it needs (see `Step`). The rest stay in `checks`, and hold nothing back — as
    does one that could not ask (`Check.unknown`: Twilio not answering is no mismatch)."""
    if check.unknown:
        return False
    if check.ok or check.severity == "hard":
        return True
    return step.soft_missing_counts if check.unset else step.soft_failed_counts


def _checks(step: Step, checks: list[Check]) -> list[Check]:
    own = [check for check in checks if check.section == step.section]
    if step.id == "pin":
        return [check for check in own if check.name == PIN_CHECK]
    if step.id == "owner":
        return [check for check in own if check.name != PIN_CHECK]
    return own


def _all_ok(checks: list[Check]) -> bool:
    return bool(checks) and all(check.ok for check in checks)


def _walked(step: Step, walked: set[str]) -> bool:
    if step.id == "pin":  # the wizard asks it in "Owner and PIN"
        return bool({"pin", "owner"} & walked)
    return _mark_key(step) in walked


def _mark_key(step: Step) -> str:
    """What `[setup] walked` calls the step: the wizard's section where it is one."""
    return "pin" if step.id == "pin" else step.section


def _blockers(step: Step, local: _Local, present: set[str]) -> list[str]:
    after = list(step.after)
    if (step.id == "voice" and local.voice) or (step.id == "agents" and local.agent):
        after.append("local")
    if step.id != "migrate" and "migrate" in present:
        after.insert(0, "migrate")
    return after


def _fix(own: list[Check], state: str) -> str | None:
    """The app's action for the check `_why` names — the first in `state` — or None."""
    return next((check.fix for check in own if check.state == state), None)


def _why(own: list[Check], state: str, step: Step) -> str:
    """One sentence for the app: the first check in `state`, by its title, and what is
    wrong with it in a few words — or the step's own offer. Never a command: what to run is
    the app's to offer, and doctor's whole sentence stays in `checks[].detail`."""
    for check in own:
        if check.state == state:
            return f"{check_title(check.name)}: {_phrase(check)}."
    return step.offer or f"{step.title} is not set up yet."


#: Details whose first clause is too long for a sentence beside a title, by their start.
PHRASES = (("calls go to ", "points elsewhere"), ("call status goes to ", "points elsewhere"))
#: The phrase for a check whose detail is nothing but terminal advice.
GENERIC = {"missing": "not set up", "failed": "not working"}


def _phrase(check: Check) -> str:
    """A check's detail as a short state phrase: its first clause, before the em dash that
    leads into terminal advice, without asides in brackets, and only the last of the
    `where; what` parts doctor joins. Anything still holding shell text is the generic
    phrase for its state."""
    text = check.detail.split(" — ", 1)[0]
    text = re.sub(r"\s*\([^)]*\)", "", text).split("; ")[-1].strip().rstrip(".")
    for start, phrase in PHRASES:
        if text.startswith(start):
            return phrase
    if not text or not app_facing(text):
        return GENERIC.get(check.state, "not working")
    return text


def _and(titles: list[str]) -> str:
    return titles[0] if len(titles) == 1 else f"{', '.join(titles[:-1])} and {titles[-1]}"


class StepRefused(ValueError):
    """`setup mark` of a step that is not one, or one that walking cannot settle."""


def mark_step(store: ConfigStore, step_id: str) -> dict[str, Any]:
    """Record `step_id` as walked: an optional step skipped, the PIN left to the first call,
    or a deferrable step (the phone, the service) left for later — `deferred` says which.
    Raises StepRefused for a step that is not one, or a required one other than these,
    which only its checks can settle."""
    step = _BY_ID.get(step_id)
    if step is None:
        raise StepRefused(
            f"there is no setup step called {step_id}; the steps: {', '.join(STEP_IDS)}"
        )
    if step.required and step.id != "pin" and not step.deferrable:
        raise StepRefused(f"{step.title} is required; finish it in the app")
    store.mark_walked(_mark_key(step))
    return {"id": step.id, "walked": True, "deferred": step.deferrable}


def failed_plan(problem: str) -> dict[str, Any]:
    """The document when there are no settings to plan from: every step failed, with the
    one reason (`problem`, the same summary `keryx status` gives, which quotes no value)."""
    why = f"Settings: {_phrase(Check('settings', False, problem))}."
    steps = [
        {
            "id": step.id,
            "title": step.title,
            "required": step.required,
            "state": FAILED,
            "why": why,
            "blocked_by": [],
            "walked": False,
            "deferrable": step.deferrable,
            "deferred": False,
            "fix": None,
            "checks": [{"title": "Settings", "state": "failed", "detail": problem,
                        "fix": None}],
        }
        for step in STEPS
        if step.id != "migrate"  # not knowable without the settings
    ]
    return {"schema": SCHEMA, "ready": False, "steps": steps}


def format_plan(plan: dict[str, Any]) -> list[str]:
    """`keryx setup plan` without `--json`: a headline, then the steps as a checklist."""
    left = [step for step in plan["steps"] if step["required"] and step["state"] != DONE]
    if plan["ready"]:
        headline = "Ready for a first call."
    elif left and all(step["deferred"] for step in left):
        headline = f"Nearly ready: {_and([step['title'] for step in left])} is left for later."
    else:
        headline = (f"Not ready: {len(left)} required step{'s' * (len(left) != 1)} left "
                    "before the first call.")
    lines = [headline]
    for step in plan["steps"]:
        title = step["title"] + ("" if step["required"] else " (optional)")
        if step["deferred"]:
            title += " (set up later)"
        why = f" — {step['why']}" if step["why"] else ""
        lines.append(f"{MARKS[step['state']]}  {title}{why}")
    return lines
