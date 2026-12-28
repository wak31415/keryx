"""Prompt templates, loaded from the installed package rather than the source tree.

The markdown files live next to this module and are read with `importlib.resources`, so
they work the same from a wheel, an editable install or a zip. Templates use plain
`str.format` placeholders, which means they must not contain any other curly braces.
"""

import logging
import re
from collections.abc import Sequence
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

from keryx.issues import IssueReporting
from keryx.notify.twilio_out import TwilioOut
from keryx.projects import ProjectBrief, discover_briefs, discover_projects, summaries_dir
from keryx.skills import Skill, discover_skills_in
from keryx.trust import TrustLevel

if TYPE_CHECKING:  # pragma: no cover - typing only
    from keryx.config import Settings

log = logging.getLogger("keryx.prompts")

VOICE_SYSTEM_PROMPT = "voice_system.md"
#: How the voice prompt says a result reaches the owner when nobody is on the line, by
#: whether Keryx can text (`TwilioOut.can_text`): the restart watchdog's alert, and where an
#: answer turns up for somebody who would rather not be called. With texting off, the alert
#: is the watchdog's spoken call and the answer is the digest at the top of the next call.
_DELIVERY = {
    True: {"restart_alert": "a text", "later_route": "a text"},
    False: {"restart_alert": "a call", "later_route": "at the top of the next call"},
}

#: With the zone, because the host's clock is the model's only clock and a server keeping
#: UTC would otherwise have it tell the owner the wrong hour with confidence.
_TIME_FORMATS = {
    "24h": "%A %d %B %Y, %H:%M %Z",
    "12h": "%A %d %B %Y, %-I:%M %p %Z",
}
_OPENING_HEADING = "## Why this session opened"
#: Both of these sections carry their own heading so that an empty one disappears from the
#: prompt entirely, rather than leaving a heading with nothing under it for the model to
#: wonder about.
_PENDING_HEADING = "## What the owner has not heard yet"
_MEMORY_HEADING = (
    "## What you remember\n\n"
    "Written down after earlier calls, because you keep no memory of them yourself. It is "
    "background: use it to understand what the owner means and what they are in the middle of. "
    "Do "
    "not read it out, and do not treat it as today's news — check before you assert "
    "anything from it as still true."
)
#: What a trusted session is told in place of a memory when there is none yet: that it
#: knows nothing about the owner — a model told nothing about whom it is talking to fills
#: the gap with an invented familiarity — and how to spend the call finding out. The
#: absence of `memory.md` is the only marker of a first call, so the section disappears by
#: itself once anything has been written down.
FIRST_CALL_PROMPT = "first_call.md"
_NO_SKILLS = "none installed"
_NO_BRIEFS = "nothing written down yet"
#: What a withheld prompt says in place of anything discovered from their machine.
#: Reached two ways: `BRIEFING_BEFORE_PIN` off, and a machine with no PIN at all, where
#: there is nothing to be held back *until* and so everything is (`Settings.reads_before_pin`).
_WITHHELD = "held back until the PIN"

#: The "How much this call has proved" line, per level. A label, not a sentence: the
#: paragraph under it does the explaining.
_TRUST_LABEL = {
    TrustLevel.NONE: "nothing yet — they rang in, and caller id can be faked",
    TrustLevel.POSSESSION: "you rang them, on their own number",
    TrustLevel.FULL: "everything — the PIN is in, or this is their own microphone",
}
#: What the model may do at this level, and how the call gets to the next one. Two or
#: three lines each: a longer one is a paragraph the model skims past, and the tools say
#: the rest themselves when they refuse.
_TRUST_NOTE = {
    TrustLevel.NONE: (
        "You have everything you need to talk to them: what they have not heard yet, what "
        "you remember, what they are working on, and their tasks. Answer from it. What is "
        "still behind the PIN is everything that *does* something — handing work to "
        "Claude, searching their past calls, sending anything, cancelling, restarting — "
        "and those come back asking for the PIN, so call the tool and let it ask rather "
        "than predicting it."
    ),
    TrustLevel.POSSESSION: (
        "Whoever answered is holding their phone, so you can tell them what landed, answer "
        "Claude's question with send_followup, arrange a call back on this number, and put "
        "a waiting approval to them. An answering machine can be talked at and cannot press "
        "a key, so before you act on something they *said*, ask them to press one key — "
        "once, when a tool asks for it, not as a greeting. Starting new work, reading their "
        "past calls, and restarting still need the PIN."
    ),
    TrustLevel.FULL: (
        "Everything is open to you. Say nothing about the PIN or about being authorized: go "
        "straight to what they asked for."
    ),
}
#: The `NONE` note for a prompt that really was withheld (`BRIEFING_BEFORE_PIN` off). The
#: model must be told what it was actually handed, or it refuses things it can do and
#: apologizes for things it has.
_WITHHELD_TRUST_NOTE = (
    "You can tell them what they have not heard yet, look something up on the web, and "
    "say what a number is. Anything that hands work to Claude, reads something of "
    "theirs, or leaves something behind comes back asking for the PIN — call the tool "
    "and let it ask, rather than predicting it."
)
#: The `NONE`/`POSSESSION` note for a machine that has never had a PIN. It replaces the
#: withheld note rather than joining it: the prompt is withheld for a *different* reason
#: here — there is nothing to be held back until — and the model's first job is to get one
#: keyed in, which it will not do if it is told to wait for a PIN that does not exist.
_ENROL_TRUST_NOTE = (
    "**There is no PIN on this machine yet, and this call can set one.** Until it is set "
    "you have been told nothing of theirs — not what you remember, not their projects, not "
    "what the back office can do — and you can do nothing for them, so setting it is the "
    "call. Ask them to key in the PIN they want, six to eight digits then hash, and you "
    "will be asked to have them key it a second time to confirm. The digits are theirs: "
    "never suggest one, never say one out loud, and never repeat back what you think you "
    "heard — it is keyed, not spoken, and you do not see it. Once it is set you will be "
    "told, and everything of theirs reaches you."
)
#: The paragraph under "The PIN" that only belongs in a withheld prompt, for the same
#: reason: a model told its instructions are incomplete will not say "there is nothing on
#: record" when the section is simply absent.
_WITHHELD_PIN_NOTE = (
    "**Until it is in, you have been told almost nothing of theirs.** What they have not "
    "heard\nyet is the exception and is above, to be led with. Everything else — what you "
    "remember,\ntheir projects, what the back office can do — is missing, and missing is "
    "not empty. Never\ntell them there is nothing on record before the PIN; call the tool "
    "and let it ask. Once the\nPIN is accepted, what was held back reaches your "
    "instructions."
)


def load_prompt(name: str) -> str:
    """Read a packaged prompt template by file name (e.g. `voice_system.md`)."""
    resource = resources.files("keryx.prompts").joinpath(name)
    if not resource.is_file():
        raise FileNotFoundError(f"no such prompt template: {name}")
    return resource.read_text(encoding="utf-8")


class _Defaulting(dict):
    """Format mapping that blanks unknown placeholders instead of raising."""

    def __missing__(self, key: str) -> str:
        log.warning("prompt template has an unknown placeholder: %s", key)
        return ""


def render_prompt(name: str, /, **values: str) -> str:
    """A packaged template rendered with `values`; an unknown placeholder blanks out."""
    return load_prompt(name).format_map(_Defaulting(values))


#: The paragraph that tells the voice model it has a choice of agent. Only rendered when
#: `dispatch_task` actually offers one: a single-agent install is told nothing about it.
_AGENTS_NOTE = (
    "You can hand work to {names}; {default} takes it unless they name another. When they "
    "do — \"have Codex do it\", \"ask Claude\" — pass agent on the dispatch, and say nothing "
    "more about it. A follow-up goes back to whichever agent ran the task by itself, so "
    "never name an agent for send_followup."
)
#: The paragraph that tells the voice model a bug or a wish about itself can become an
#: issue. Only rendered while issue reports are on (`keryx.issues`). The subagent's own
#: instructions say how; all the voice model decides is that it is work — for a feature
#: request as much as for a bug, which is the half a model left to itself files under
#: small talk — and that nobody wants an offer to file one after every misheard word.
_ISSUES_NOTE = (
    "Something about you yourself is work like any other when they want it passed on to "
    "whoever maintains you, and that goes for two kinds of thing. A bug: something you "
    "got wrong, misheard, cut off or broke. And a feature request: something you cannot do "
    "yet and they wish you could — \"you should be able to…\", \"it'd be nice if you…\", "
    "\"suggest that…\". Dispatch either in their words, saying whether it is a bug report "
    "or a feature request for you, and Claude files it as an issue on your own "
    "repository after a short look. Most wishes are better built than filed, though: "
    "Claude can give you the ability now, as a tool of their own that works from their "
    "next call. \"Give yourself a way to…\" is that, and it is ordinary work, not an "
    "issue; \"file\", \"report\", \"suggest\" or \"feature request\" is an issue. When you "
    "cannot tell which they want, ask once, in one short question — build it for them "
    "now, or pass it on as a suggestion? — and dispatch on the answer. Do not "
    "offer to file anything after every stumble or passing wish; offer once, and only when "
    "they are plainly fed up with something you did or keep asking for something you "
    "cannot do."
)
#: The paragraph that tells the voice model reading Slack is not switched on. Only
#: rendered while Keryx has a Slack app of its own that may not read as the owner
#: (`plugins.slack.reading_off`): then no tool reads Slack on the call and no command
#: does in a task, and a model told nothing dispatches the question anyway, to an agent
#: that answers it from whatever other Slack tool it has. With reading ticked the read
#: tool's own description is all there is, as for every other plugin.
_SLACK_NOTE = (
    "Reading their Slack is not switched on. Keryx's Slack app may send them things, and "
    "may not read their channels or their messages with other people, so nothing can: "
    "not you, and not Claude. When they ask what is new on Slack, what somebody wrote "
    "there, or for a channel or a thread to be summarised, do not dispatch it: say in one "
    "sentence that reading Slack is not switched on, and that signing in to Slack again "
    "at their keyboard, and ticking it there, switches it on. Only if they ask how: the "
    "command is `keryx auth login slack`. Say it once, and do not offer to look some "
    "other way. Sending them something on Slack is not affected."
)
#: A whole word "Claude" that is not "Claude Code" (which is the approval bridge's, and
#: stays Claude's whoever does the dispatched work).
_CLAUDE_WORD = re.compile(r"\bClaude\b(?! Code)")


def _name_the_agent(text: str, spoken: str) -> str:
    """Our own wording with the default agent's name where it says Claude.

    The templates say "Claude" rather than carrying a placeholder on purpose. Prompts are
    re-read on every call, so a merged template is live under whatever build is running,
    and an older build blanks a placeholder it does not know — "hand real work to , which
    runs". Substituting here keeps every build's rendering whole. Only our wording is ever
    passed through: the memory, the briefs and the skills are the owner's text.
    """
    if spoken == "Claude":
        return text
    opening = spoken[:1].upper() + spoken[1:]

    def name(match: re.Match[str]) -> str:
        # "the local model" opens a sentence, a line or a heading capitalized.
        before = text[: match.start()].rstrip(" #*-")
        return opening if not before or before[-1] in ".!?\n" else spoken

    return _CLAUDE_WORD.sub(name, text)


def _agents_note(agents: Sequence[str]) -> str:
    """The choice-of-agent paragraph, or nothing when there is no choice."""
    if len(agents) < 2:
        return ""
    from keryx.agents.registry import BACKENDS  # noqa: PLC0415 - registry imports prompts

    names = [BACKENDS[name].spoken_name if name in BACKENDS else name for name in agents]
    listed = ", ".join(names[:-1]) + f" or {names[-1]}"
    return _AGENTS_NOTE.format(names=listed, default=names[0])


def _slack_note(settings: "Settings") -> str:
    """The reading-is-off paragraph, or nothing: no Slack app, or one that may read."""
    from keryx.plugins.slack import reading_off  # noqa: PLC0415 - plugins import prompts

    return _SLACK_NOTE if reading_off(settings) else ""


def _format_skills(skills: list[Skill]) -> str:
    """The skill catalog as prompt lines, one per skill."""
    if not skills:
        return _NO_SKILLS
    return "\n".join(f"- {skill.name}: {skill.description}" for skill in skills)


def _nest_headings(text: str) -> str:
    """Every markdown heading in `text` pushed one level deeper.

    The memory document is written to be read on its own (`keryx memory`), so its sections
    are `##`. Dropped into the prompt unchanged they would sit at the same level as the
    prompt's own sections, and "Standing facts" would read as an instruction to Keryx
    rather than as part of what it remembers.
    """
    return "\n".join(
        f"#{line}" if line.startswith("#") else line for line in text.splitlines()
    )


def _format_briefs(briefs: list[ProjectBrief]) -> str:
    """Each project's own words about itself, under its name."""
    if not briefs:
        return _NO_BRIEFS
    return "\n\n".join(f"### {brief.name}\n\n{brief.text}" for brief in briefs)


def _trust_note(trust: TrustLevel, *, withheld: bool, enrolling: bool) -> str:
    """What this call may do and how it gets further, matched to what it was handed."""
    if enrolling:
        return _ENROL_TRUST_NOTE
    return _WITHHELD_TRUST_NOTE if withheld else _TRUST_NOTE[trust]


def render_voice_prompt(
    settings: "Settings",
    *,
    channel: str,
    caller: str | None,
    trust: TrustLevel = TrustLevel.FULL,
    projects: list[str] | None = None,
    skills: list[Skill] | None = None,
    briefs: list[ProjectBrief] | None = None,
    opening_context: str | None = None,
    pending: str | None = None,
    memory: str | None = None,
    can_text: bool | None = None,
    agents: Sequence[str] = (),
) -> str:
    """Render the voice system prompt for one session.

    `projects` defaults to every project the `TaskManager` can resolve — the configured
    ones plus the subdirectories of `projects_root` — so the model offers names that
    actually dispatch. `skills` defaults to the skills installed for every enabled coding
    agent, so it can recognise work the back office is good at without being told they exist.
    `briefs` defaults to the `.keryx-brief.md` of every project that wrote one.
    `opening_context` is the reason the session was opened (a task summary on a call-back,
    say) and is dropped from the prompt when there is none. `pending` and `memory` come
    from a `Briefing` (see `keryx.continuity.briefing`) and are dropped the same way: a
    first call on a fresh machine renders neither section, rather than an empty heading.
    The optional tools (the plugins, and the owner's own) say everything about themselves
    in their descriptions, so nothing here depends on which the session has. The one
    thing said about a tool that is *not* there is that reading Slack is switched off
    (`_SLACK_NOTE`), because nothing else could say it. `can_text`
    defaults to `TwilioOut.can_text`, and decides whether the prompt may promise a text.
    A `FULL` session with no memory is told it knows nothing about the owner yet.
    `agents` is what `dispatch_task` offers, the default first; with more than one, the
    prompt says there is a choice. Where our own wording says Claude, it says the default
    agent's name instead (`_name_the_agent`).

    `trust` is what this call has proved (`keryx.trust`), and since 2026-09-19 it decides
    this only together with `BRIEFING_BEFORE_PIN`. On (the default), a call below `FULL`
    is handed the same standing context as any other: the PIN is the line between reading
    and acting, not between private and not. Off, the prompt carries no map of the owner's
    world — the project names, their briefs and the skill catalog say `_WITHHELD` instead
    of being discovered at all, `memory` is dropped whatever was passed, and the two notes
    that tell the model so are swapped in, because a model told it has what it has not is
    a model that apologizes for things it is holding. `pending` is never withheld here;
    whether a call below `FULL` has any is the session's decision, not this one. The
    session re-renders once the PIN is in.

    The first-call introduction is the one thing `FULL` still buys outright: possession
    says whose phone answered, not that an interview is wanted.
    """
    withheld = trust is not TrustLevel.FULL and not settings.reads_before_pin
    # The one state in which the keypad sets a PIN instead of giving one. It implies
    # `withheld` (there is no PIN, so `reads_before_pin` is false) and it replaces the two
    # notes that would otherwise tell the model to wait for a PIN nobody has set.
    enrolling = trust is not TrustLevel.FULL and settings.pin_enrolment_open
    if withheld:
        project_names = skill_lines = brief_blocks = _WITHHELD
        memory = None
    else:
        known = discover_projects(settings)
        names = list(known) if projects is None else projects
        catalog = discover_skills_in(_skill_dirs(settings)) if skills is None else skills
        written = (
            discover_briefs(known, summaries=summaries_dir(settings)) if briefs is None else briefs
        )
        project_names = ", ".join(names) if names else "none configured"
        skill_lines = _format_skills(catalog)
        brief_blocks = _format_briefs(written)
    spoken = _spoken_name(settings.agent_backend)
    texting = TwilioOut(settings).can_text if can_text is None else can_text
    if memory:
        remembered = f"{_MEMORY_HEADING}\n\n{_nest_headings(memory)}"
    elif trust is TrustLevel.FULL:
        remembered = _name_the_agent(load_prompt(FIRST_CALL_PROMPT), spoken).format_map(
            _Defaulting(owner=settings.owner_label, assistant=settings.assistant_name)
        )
    else:
        remembered = ""
    template = _name_the_agent(load_prompt(VOICE_SYSTEM_PROMPT), spoken)
    values = dict(
        assistant=settings.assistant_name,
        owner=settings.owner_label,
        now=datetime.now().astimezone().strftime(_TIME_FORMATS[settings.clock_format]),
        channel=channel,
        caller=caller or "unknown",
        trust=_TRUST_LABEL[trust],
        trust_note=_name_the_agent(
            _trust_note(trust, withheld=withheld, enrolling=enrolling), spoken
        ),
        withheld_note="" if enrolling or not withheld else _WITHHELD_PIN_NOTE,
        projects=project_names,
        skills=skill_lines,
        project_briefs=brief_blocks,
        opening_context=f"{_OPENING_HEADING}\n\n{opening_context}" if opening_context else "",
        pending_tasks=f"{_PENDING_HEADING}\n\n{pending}" if pending else "",
        memory=remembered,
        agents=_agents_note(agents),
        issues=_name_the_agent(_ISSUES_NOTE, spoken)
        if IssueReporting.from_settings(settings) is not None
        else "",
        # Which optional tools a call has is theirs to say; what no tool and no task can
        # do is said here, and is a fact about the owner's setup, withheld with the rest.
        slack="" if withheld else _name_the_agent(_slack_note(settings), spoken),
        **_DELIVERY[texting],
    )
    return template.format_map(_Defaulting(values))


def _spoken_name(agent: str) -> str:
    """What the voice model calls `agent` out loud."""
    from keryx.agents.registry import BACKENDS  # noqa: PLC0415 - registry imports prompts

    return BACKENDS[agent].spoken_name if agent in BACKENDS else agent


def _skill_dirs(settings: "Settings") -> list[Path]:
    """Every enabled agent's skills directory."""
    from keryx.agents.registry import skill_dirs  # noqa: PLC0415 - registry imports prompts

    return skill_dirs(settings)
