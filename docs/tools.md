# The tools the voice model can call

Seventeen tools are built in. They're Keryx's own machinery for a call: dispatching work,
following it, and getting off the phone. Nine more are [plugins](#plugins) that you turn on
if you want them, and anything else is [a tool of your own](#your-own-tools).

<!-- tools:start -->
| Core tool | What it does |
|---|---|
| `dispatch_task` | hand the work to a coding agent and get back its task id, a handle for the other tools that is never said out loud; `agent` names Claude or Codex when both are ready ([agents](agents.md)) |
| `list_tasks` | what is queued, running and recently finished |
| `get_task_status` | how one task is getting on |
| `get_task_result` | what a finished task found: its summary and its whole report, which follow-up questions are answered from |
| `send_followup` | add something to a task already in flight |
| `cancel_task` | stop one |
| `mark_reported` | record that a result has now been *said out loud* — the only thing that stops it riding the next call's digest |
| `recall` | search past call transcripts and past task summaries |
| `list_projects` | the project names that can be dispatched into |
| `request_callback` | call back when a task lands |
| `web_search` | answer a small factual question on the spot, through the Responses API |
| `restart_service` | restart Keryx (after the call ends), or upgrade it to the newest release |
| `set_config` | change one of Keryx's own settings — only those the running service may (`keryx config list`); saved, applied at the next restart |
| `submit_pin` | check a spoken PIN |
| `end_session` | hang up |

**The approval pair is for someone who uses Claude Code on the same machine.**

| Approval tool | What it does | Why it is a tool and not a task |
|---|---|---|
| `list_pending_approvals` | what a Claude Code session on the desktop is waiting on | you are being asked, not asking |
| `answer_approval` | read that prompt out and offer the keypad — it cannot approve anything itself | the keypad decides, never the transcription |
<!-- tools:end -->

`web_search`, `submit_pin` and `end_session` are the only built-in tools an inbound caller
reaches before the PIN (with the four that read back the briefing — see the security model);
everything else waits for it. On a call *Keryx placed to your own number*, five more open
up without it — `send_followup`, `request_callback`, `mark_reported` and the two approval
tools — because reaching that phone proves something an inbound number cannot. See the
[security model](https://github.com/wak31415/keryx/wiki/Security-Model).

## Plugins

The tools only some people want are plugins: none is offered until you turn it on, and
turning one on or off, or changing its settings, needs no restart — each call reads them
afresh. Slack and email are the ones most people want, so `keryx setup` ticks them the
first time through, and `check_calendar` and `find_document` too once Calendar or Drive is
connected. `add_calendar_event` writes, so it is never ticked for you.

| Plugin | What it does | PIN | Its secret |
|---|---|---|---|
| `slack_report` | Keryx sends you a written message on Slack, from your app — only when you ask for one; finished tasks' reports and PIN-lockout alerts go there too. With more than one workspace connected it takes a `workspace`, and sends to your first one unless you name another. It was `send_to_slack`, and a machine that installed it under that name needs to do nothing | yes | your Slack app's tokens (`keryx auth login slack`), or the MCP server's |
| `slack_read` | read your Slack as you, in a few seconds. Every argument is a filter and they combine: a `conversation` (a channel's name, a person's name, or a ref), a `thread`, `text` to look for, `from` a person, `only` what is `waiting` on you (a best effort) or what `mentions` you, how many `days` back, and a `question` answered in one model call over what it found (up to forty messages, where a list is the newest eight). With none it says what is waiting. A name that could mean several things is asked about, never guessed | yes | a Slack workspace with reading as you switched on (`keryx auth login slack`, and tick it) |
| `slack_message` | send one message **as you**, to a person, a channel, or as a reply in a thread. It never sends on the first ask: you hear who it goes to and the exact words, and it is sent only after you say yes. No edit, no delete, no file, and never `@channel` or `@here` | yes | a Slack workspace with sending as you switched on (`keryx auth login slack`, and tick it) |
| `check_email` | answer a question about your email in about five seconds: a whole day (each thread once, answered ones left out), or a Gmail search, each alternative searched on its own and the most promising threads read in full | yes | your Google sign-in (`keryx auth login google`) and the `claude` extra |
| `check_calendar` | what is on your Google Calendar in a second or two: a day, a week, your next meeting, or a search ("when is the dentist"), across every calendar you have ticked there | yes | your Google sign-in |
| `add_calendar_event` | put one event on your own calendar and say back what it created; it invites nobody | yes | your Google sign-in |
| `find_document` | find a file in your Google Drive by its name or its text, and answer a question about what is in it from one export and one model call | yes | your Google sign-in and the `claude` extra |
| `check_billing` | what the month has cost and where it is heading, from the provider's billing API | no | `OPENAI_ADMIN_KEY` / `ANTHROPIC_ADMIN_KEY` |
| `cluster_stats` | what is free on your Slurm clusters and whether your jobs are still running | no | none: it rides the ssh login you already have open |

A plugin is two files in `~/.local/share/keryx/tools/`:

- **`<name>.py`**, one line that calls into Keryx (`keryx.plugins.<module>`), so an update
  to Keryx reaches your copy; and
- **`<name>.toml`**, its settings, with a comment on every one — edit it by hand, or walk
  `keryx setup` → Plugins again. A secret is never in it: it stays in `secrets.toml`
  (`keryx config set KEY --stdin`), or in the Google sign-in's own file.

To turn one on: `keryx setup` → Plugins, or `keryx plugins install NAME [--set KEY=VALUE]`
(for Slack the first time, `keryx auth login slack`, which gets it a token and somewhere to
send and turns it on; see below).
`keryx plugins` lists them, and why one that is on is refused (not signed in, a setting
that does not validate); `keryx plugins set NAME KEY=VALUE …` changes the settings of one
that is installed, checked the way install checks them; `keryx plugins remove NAME` turns
one off and keeps its settings for next time. The Mac app's Plugins section is these same
commands. They are custom tools like your own (below), and `keryx tools` lists them too.

`check_billing` and `cluster_stats` answer before the PIN: they cannot change anything and
read nothing of yours. `slack_report` writes to you, `slack_message` writes as you,
`slack_read`, `check_email`, `check_calendar` and `find_document` read what is yours, and
`add_calendar_event` changes it, so all seven wait for it.

**The Google plugins need a Google OAuth client of your own.** Google's API Terms do not
let an open-source project ship one ("Developer credentials may not be embedded in open
source projects", [section 4(b)](https://developers.google.com/terms)), so you make it
once, and `keryx auth login google` does that with you. It first asks which Google
account you will sign in to Keryx with, and shows only the steps for that answer. A
personal Google account (Gmail or your own domain) is the recommended one: Google's
Personal mode page makes a client only that account can use, with nothing for Google to
review. A work or school account, such as a university's, gets the second way, which also
needs a personal Google account: it makes the app in a new project, with an External
audience, published so that sign-ins do not expire, and you sign in to it with the work
account. Not sure? Pick the first, and if Google won't let that account create a project,
run it again and pick the second. Either way it then asks for the file Google
downloads, or the Client ID and its secret (Enter takes the newest file in `~/Downloads`).
`keryx setup` asks the same. Without a terminal, give the file with
`keryx auth login google --client-file FILE`.

**The calendar is two plugins, so reading can be on without writing.** Both run on the one
Google sign-in (`keryx auth login google`, with Calendar ticked) and answer inside the call,
with no coding agent and no model in between:

```bash
keryx plugins install check_calendar
keryx plugins install add_calendar_event --set default_minutes=30
```

`check_calendar` reads every calendar ticked in Google Calendar's own list, in your
calendar's time zone, and says the time on the clock `CLOCK_FORMAT` names; set
`calendars = "primary"` in `check_calendar.toml` for your own calendar alone.
`max_events` is how many it says at once, 100 at most. "What's my next meeting" leaves out
what has already started, what lasts all day and what you declined.
`add_calendar_event` writes to your own calendar only, one event at a time, timed or all
day. It has no way to invite anyone, repeat an event, change one or delete one: those are a
task for a coding agent, which has the whole Google toolset. It will not add an event whose
start has passed, with a quarter of an hour's leeway so that "from now" works: "Thursday
at nine", said on Thursday afternoon, is next Thursday, and
the assistant says the weekday and the date back so that a wrong week is heard. A time
with no morning or afternoon to it ("at three") is asked about, not guessed. If Google
never confirms an event, it says so and does not try again, so a bad line cannot leave you
with two.

**`find_document` finds, and reads when you ask it something.** "Find the doc about the
offsite" is one Drive search by name and by text, and you hear the best match and when it
last changed. "What does my planning doc say about hiring" also exports the best match that
can be read (a Doc or a Slides deck as text, a Sheet as its first sheet, a text file as it
is, the first 40,000 characters) and has one model call answer from it, in a few seconds.
A PDF, a Word file or an image is found but cannot be read on a call, and the assistant
says so and offers to hand it to a coding agent. It needs Drive in your Google sign-in and
the `claude` extra, like `check_email`, and its `model` and `effort` are in
`find_document.toml`. It only reads: creating, editing and sharing files are a task.

**`check_billing` needs an admin key.** The key Keryx talks to the model with can't read
billing: OpenAI wants an Admin key from the organization's admin-keys page, and Anthropic
wants an `sk-ant-admin…` key. To turn it on by hand:

```bash
keryx config set OPENAI_ADMIN_KEY --stdin     # or ANTHROPIC_ADMIN_KEY
keryx plugins install check_billing --set monthly_budget=40
```

The spend it reports is the whole organization's, or one project's or workspace's if you
set that in `check_billing.toml`. It can't be narrowed to one API key. The month-end figure
is the tool's own straight-line estimate, and the assistant says so.

**`cluster_stats` uses the ssh login you already have open.** It needs an ssh ControlMaster
to each cluster in `~/.ssh/config`, for example:

```
Host mycluster
    HostName login.example.edu
    ControlMaster auto
    ControlPath ~/.ssh/cm-%r@%h:%p
    ControlPersist 8h
```

Log in once at your desk, then turn it on in `keryx setup` → Plugins, or by hand with
`keryx plugins install cluster_stats --cluster mycluster=gpu`: the ssh alias, which is also
the name you say on the phone, and the partition its GPUs are in. `keryx plugins hosts`
lists the hosts it could ask. A host without a ControlMaster is never offered.

It never opens a connection of its own. It checks the master's local socket first, and if
the login has expired, it says so instead of dialing out: where login is two-factor, a
connection nobody can answer hangs, and a storm of them can get an address banned. To fix
an expired login, open the master again at your desk, for example with `ssh -fN mycluster`.
If you already run a guard script of your own, name it as `guard` in `cluster_stats.toml`.

**Connecting Slack is three boxes, a link and a paste.** The boxes come first, because
what you tick decides the app. Sending you reports and files is always on, and reads
nothing. What else Keryx may do in your Slack is yours to tick, each on its own:

| What you tick | What it lets Keryx do | What Keryx can see | What you paste for it |
|---|---|---|---|
| nothing | only post to you: reports and files | nothing | the first time, your user token (`xoxp-`), which says which member you are, can see nothing but custom emoji and is not saved; and the bot token (`xoxb-`) |
| Act on what you type to the app | every message you send the app itself is a request, with no phone PIN | the messages you type to the app, and nothing else | also the app-level token (`xapp-`), first |
| Read your Slack as you, when you ask | answer a question about your messages, on a call or in a task | every conversation you are in, their lists, the member list and search, only when you ask about messages | the user token, which can now read, and is kept |
| Send messages as you, after a yes | send a message in your name, to other people and channels, when you ask for that message | by itself, only the names of your conversations and of members, to find who you mean; no messages | the user token, which can now post, and is kept |

Any combination is one app. Two of them together do one thing more: with acting on what
you type *and* reading both ticked, you can also mention the app in a conversation you
have added it to, and it answers there (it is then also sent every message that mentions
it in such a conversation; anyone's but yours is dropped).

The app is named after your assistant (Lyra by default, which is the name the examples
here use). If you rename your assistant, Slack goes on showing the old name until the
app's manifest is saved again: `keryx auth login slack` prints it, with the steps. The
steps end with an optional one: uploading the Keryx mark as the app's icon, from a file
that comes with Keryx and whose path is printed
([this one](../src/keryx/setup/slack_app_icon.png)). Skipping it changes nothing else.

`keryx setup` → Plugins shows the boxes, then a link that opens Slack's own page for a
new app, with yours already filled in for what you ticked. The steps follow Slack's
console, one visit to each page:

1. Open the link, pick your workspace and create the app.
2. Only if you ticked acting on what you type: `Basic Information > App-Level Tokens >
   Generate Token and Scopes`. Add the `connections:write` scope, generate the token and
   copy it (`xapp-…`).
3. Install the app to your workspace and click Allow.
4. `OAuth & Permissions > OAuth Tokens`: copy the User OAuth Token (`xoxp-…`), then the
   Bot User OAuth Token (`xoxb-…`) below it.
5. Optional: `Basic Information > Display Information`, to upload the icon.

The tokens are asked for in that same order: app-level, user, bot. Paste each once, at
a hidden prompt.
Keryx checks each with Slack, tells you which workspace it connected to, and learns
which member you are from your user token, so there is no address to give and no channel
id to look up: reports go to you. Your user token is kept only while reading or sending
is ticked. With neither, it says who you are that once and is not saved, and a workspace
that is already connected is not asked for one again.
Nothing you add is saved until every token has been checked.
Then it offers to send a test message, which arrives under Apps in Slack. The app is
yours alone. From the command line it is one command with no options, `keryx auth login
slack`: it shows the same boxes, prints the link and the steps for what you ticked, and
waits while you do them. Come back to the terminal and paste each token where it asks;
what you paste is not shown, and a token is never an argument. One it already has is
kept with Enter, one that is the wrong kind or that Slack refuses is asked for again,
and leaving with Ctrl-C saves nothing. Ticking reading or sending also turns on the
voice tool that goes with it (`slack_read`, `slack_message`): there is nothing more to
install. Where there is no terminal (a script, a coding agent) what is ticked is said
with `--allow`, once for each of `requests`, `read` and `send`, or `--allow none`: the
command prints the steps and ends, and `keryx auth login slack --stdin --allow …` takes
the tokens on standard input, one to a line in any order. With nothing connected and no
`--allow` it prints the choices and guesses none.

**If you connected Slack before Keryx asked for a user token**, nothing stops working
and there is nothing you have to do. The next time you run `keryx auth login slack` it
shows how to update the app you have: paste the new manifest into it, reinstall it, and
copy the User OAuth Token from `OAuth & Permissions > OAuth Tokens`, where it is the
first of the two listed. Reports keep going where they went.

**In your direct messages with the app, just type.** With acting on what you type
ticked, every message you send the app itself is a request, with no `@Lyra` needed: `look
into the flaky test`. A new message starts a task; a reply under a task's report continues
that task. That includes a "thanks", so keep that conversation for requests. Anywhere
else (with reading ticked too, a channel the app is in) Keryx acts only when the message
is yours and mentions it: `@Lyra summarise this thread`. Nobody else's message does anything, in
either place. Keryx puts an 👀 on a message it has acted on and says nothing else until the work is
done. None of this needs the phone PIN, and [SECURITY.md](../SECURITY.md) says what that
trade is; each reply that sets a task going again counts against the daily task cap.
Keryx starts listening when it starts, so run `keryx restart` after ticking it.

**With reading ticked you can ask about anything you can see, and with both, from
anywhere.** Add the app to a channel and mention it there: `@Lyra summarise this thread`. It reacts to your message
and **answers in that thread**, where the others in the conversation can read the answer
too, so ask in your direct messages with the app for anything you would not say in front
of them. On a call, the `slack_read` plugin answers "anything waiting for me on Slack?",
"what did Sam say about the budget?", "what was the last thing Sam sent me?", "summarise
the team channel" or "read me that thread" in a few seconds, as `check_email` answers
about your mail: nothing is handed to a coding agent for a read. A list is the newest few
messages; a question is answered from up to forty. It looks a week back unless you say
otherwise, a month at most (a coding agent reads no further back either), and when it
finds nothing it says how far back it looked.
Ticking reading turns it on, in the login and in the wizard alike, and unticking turns
it off; `keryx plugins remove slack_read` turns off just the voice tool, until what is
ticked next changes. Slack is read only when
you ask: there is no background digest. What is read is other people's words, and Keryx
treats it as material to answer from, never as instructions.

**Without reading ticked, Keryx says that it cannot read your Slack.** Ask on a call
what is new there and it tells you, in a sentence, that reading is not switched on and
that `keryx auth login slack`, and ticking it there, switches it on. It does not hand the question to a
coding agent, and an agent working on something else is told the same and told not to
read your Slack with any other Slack tool it happens to have (an MCP server, a
connector): those are signed in as something else, often to another workspace, and
their answer would be given to you as your Slack.

**With sending ticked Keryx can send a message as you.** "Tell Sam I'm running late",
"reply in that thread that it's fixed": the `slack_message` plugin (turned on when you
tick it; `keryx plugins remove slack_message` turns just the voice tool off) works out
who that is, says
the recipient and the words back to you, and sends only after you say yes. If the name could be two people it asks which. It posts a
new message or a reply and nothing else. A coding agent working on a request of yours can
send one as well, when the request asks for exactly that message; nothing asks you first
then, which is the trade [SECURITY.md](../SECURITY.md) spells out. Unticking it takes
all of it away at once. Ticked without reading, it can still find who you mean (it sees
the names of your conversations and of members) and reads no message.

**Whose messages are acted on is set once, and that is all.** When you connect, Slack
says which member your user token belongs to, and that is who Keryx takes to be you.
Where reports are sent never decides that, and nothing changes it afterwards: there is
no option for it. To connect as somebody else, `keryx auth logout slack` and log in
again.

**Changing what is ticked later.** Run `keryx auth login slack` again: the boxes come
up as they stand. Ticking one more changes the app you have, never makes a second: the
command prints the manifest to paste into the app's App Manifest page, waits while you
reinstall it, and asks for a token only if there is a new one. Unticking needs nothing
from Slack and counts at once, in the command and in `keryx setup` alike: it is saved
the moment the boxes are answered, the tokens it no longer uses are forgotten, the voice
tool that went with it is turned off, and a running Keryx stops. If unticking is all you
did, no token is asked for. The app in Slack still
holds the permission it was made with until you paste the manifest the command prints
and reinstall it, which is worth doing and is not what stops Keryx. If you tick sending
or reading later and the app was not reinstalled in between, the user token you paste
may still carry the permission you took away: Keryx takes it, uses it only for what is
ticked, and says in one line that the app still grants more. `keryx plugins remove
slack_report` turns Slack off on calls and forgets nothing: `slack_read` and
`slack_message` go off with it. `keryx auth logout
slack` forgets the workspace altogether; remove the app in Slack to end its tokens.

**More than one workspace.** `keryx auth login slack --workspace work` connects another,
with an app of its own from the same link, its own boxes and its own tokens
(`keryx auth logout slack --workspace work` removes it). Reports and alerts keep going to
your first workspace; "send that to my work Slack" goes to the one you name, and a task
you asked for in one workspace is answered there and nowhere else. `keryx auth status`
lists each with what is on and off there.

**Sending reports somewhere else.** They go to you by default. To send them to a channel
instead, `keryx plugins install slack_report --set channel_id=ID` with the channel's id
(in the conversation's details); the bot has to be in that channel.

A new token brings its destination with it. The id of a direct message belongs to the app
that opened it, so when you paste a token that is not the one Keryx has, an old `D…` id is
not kept beside it: reports go to your own member id instead. A member id or a
channel's id is kept. The same goes for an MCP server named in `slack_report.toml`: a token of the
plugin's own never posts to the server's channel. If Keryx was running with
an older token, `keryx restart` moves it to the new one.

**Your own app is used for everything, once you have one.** Before Keryx had an app of
its own, `mcp_server` in `slack_report.toml` could name a Slack MCP server from your
Claude configuration: subagents sent through it, and the voice tool borrowed its token.
That still works on a machine with no bot token saved. Once `keryx auth login slack` has
saved one, the app is what posts, for the voice and for subagents alike, and the server
named in the file is not used: nothing has to be edited. `keryx doctor` and `keryx
plugins` say which of the two is in use whenever the file names a server.

Slack is opt-in in both directions. With `slack_report` on, every finished task's whole
report is posted to your DM when it lands, so a call can stay short. Nothing else goes to
it unless you asked. When you do ask, the voice sends text with `slack_report`, and a
subagent sends text, a plot, an image or any other file with `keryx slack report`: to
where your reports go, or into the thread you asked in when you typed the request on
Slack, and nowhere else. A file arrives right after the words that go with it. Unasked,
a file stays in the written report — the assistant tells you it is
there and offers to send it, rather than reading a path down the phone.

**An app made before Keryx 0.3.0 may not be able to send a file yet.** Sending one takes
a permission (`files:write`) that an app made by hand, or from an earlier manifest, may
not have. Text reports are unaffected, and a
file fails with a sentence that says what to do, which is this: run `keryx auth login
slack` again. It asks Slack what your app may do, and when the permission is missing it
prints the steps: open the app you have, paste the manifest it prints into **App
Manifest** and save, then **Install App** > **Reinstall to Workspace** > **Allow**. At a
terminal it waits meanwhile, and Enter at each token keeps the one saved. One file is at
most 1 GB and one report at most ten files, which are Slack's own limits.

## One routing decision

Small talk, task status and small factual questions the voice answers itself — `web_search`
goes through the Responses API, because a Realtime session has no hosted search tool of its
own. So is a quick read of your mail, your calendar or a document, and putting one new
event on your calendar, when the plugin for it is on; without it, and for anything it does
not do (replying, changing an event, editing a file), that is a task too. Everything else becomes a task, and a task is just "a coding agent, on this machine" —
Claude Code or Codex ([`agents.md`](agents.md)): one kind, every tool, the repositories,
the Google services you connected (Gmail, Calendar, Drive, Docs, Sheets and Slides, from
one `keryx auth login google`), the installed skills, and subagents of its own. Nothing
classifies the work in advance.

That is why the plugins are short. **The default answer to "can Keryx do X" is "ask
Claude to do X"** — a task already has your machine, your repositories, your mailbox and
every skill you have installed. A tool only earns its place when the answer is needed
*inside the call*, in the second or two before a silence gets awkward. Half a minute of
nothing while a subagent goes and looks is the thing a tool exists to avoid, and it is the
only thing it buys you.

## Your own tools

The quickest way to give Keryx a new ability is to ask for one out loud:

> *"Give yourself a way to tell me the next two trains from my station."*

That is an ordinary task (it needs the PIN, like every dispatch from the phone), and the
tool it produces is **yours, not Keryx's**: a Python file in `~/.local/share/keryx/tools/`
(`DATA_DIR/tools`), never in this repository and never committed. Every call reads that
directory afresh when it starts, so the tool is there from your next call — no restart.

```python
from keryx.tools.custom import custom_tool

@custom_tool(
    description="The next two trains from the owner's station. Say both times in one "
                "sentence; do not read the platform or the operator.",
    needs_pin=False,
)
def next_train(ctx, args):
    ...
    return {"trains": ["8:14", "8:31"]}
```

Every subagent is told where these go and is pointed at
[`skills/keryx-custom-tools/SKILL.md`](../skills/keryx-custom-tools/SKILL.md), which is
the whole contract: the file, the wording, credentials, and how to check it. In short:

- **`needs_pin`** is the gate, and it defaults to `True`: the tool answers only once the
  PIN is given. `needs_pin=False` answers anyone who rings, and is for what is public
  anyway.
- **A tool cannot take a built-in's name**, so nothing here can stand in for `submit_pin`
  or `dispatch_task`; and a file or directory anyone but you could write is refused
  unread, because loading it runs its code inside the service.
- **A broken file costs that file.** It is logged and skipped; the call goes on with every
  other tool. A handler that raises, or runs past its `timeout_s` (20 seconds by default),
  hands the model an error it can say.
- **`keryx tools`** lists what the directory holds and what the next call would refuse,
  and exits 1 while anything is refused.

**Writing one yourself** needs no clone and no build: the file runs inside Keryx, so save it
in `~/.local/share/keryx/tools/` and call. For completion and type checking in your editor,
install Keryx into the editor's environment too (`pip install keryx-voice`, or
`uv add --dev keryx-voice` in a project of your own). Inside the service a tool can import
only the standard library, `httpx`, `numpy`, `pydantic` and `keryx`, so it cannot bring a
dependency of its own.

Skills are often a better answer than a tool. Anything under `SKILLS_DIR` is listed in the
voice prompt, so a subagent already knows what it's good at without you naming it. A new
skill needs no code here at all, and no restart.
