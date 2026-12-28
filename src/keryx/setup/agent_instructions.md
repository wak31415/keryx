# Setting up Keryx, for a coding agent

You are setting up Keryx for the person at this keyboard. Everything is a command that
prints JSON or exits with a code; nothing needs a terminal UI. Settings live in
`{home}` (`config.toml`, and `secrets.toml` at 0600). Never read, print or paste a secret.

1. **See what is there.** `keryx config list --json`: every setting, whether it is set,
   where from, whether it is secret. `keryx doctor --json` says what is missing or failing,
   grouped by `section`.
2. **Set what you know.** `keryx config set KEY VALUE [KEY VALUE …]` for plain settings.
   A secret never goes on the command line: `keryx config set OPENAI_API_KEY --from-env VAR`
   (a variable already in your environment) or `… --stdin`. If you do not have a secret,
   ask the person to run `keryx setup`, which asks for it hidden; do not ask them to paste
   it to you.
3. **Sign-ins.** `keryx auth status --json` lists each one; Google and Slack are marked
   `optional` there, since Keryx runs without them, and never make it exit 1. Each
   `keryx auth login` takes its own options and refuses another's. For a coding agent,
   `keryx auth login claude|codex` runs its own login on the terminal. Google is one
   sign-in for Gmail, Calendar, Drive, Docs, Sheets and Slides. It needs an OAuth client
   of the person's own, since Google's terms do not let an open-source app ship one. The
   easiest way is theirs: run at a terminal with no client on file,
   `keryx auth login google` first asks which Google account they will sign in to Keryx
   with (a personal Google account is recommended; a work or school account, such as a
   university's, is the second way, which also needs a personal account to make the
   app), shows only that way's steps and asks
   for the downloaded file or the Client ID, so offer that first. Without a terminal it
   refuses and names the Personal mode page: relay it (the steps, both ways:
   `{google_guide}`). When they give you the path of the file Google
   downloads, pass it once with `--client-file PATH` on the first command below; if they
   copied a Client ID and secret instead, `keryx config set GOOGLE_OAUTH_CLIENT_ID ID`,
   and the secret is theirs to type: `keryx config set GOOGLE_OAUTH_CLIENT_SECRET --stdin`.
   `keryx auth login google --headless` prints a link: relay it; the person approves it
   on any device and gives you the address their browser lands on
   (`http://localhost:1/?…`). That address holds a one-time code, so never put it in a
   command: write it to a file with your file tool, finish with
   `keryx auth login google --callback-url - < THAT_FILE`, and delete the file. If it is
   refused because the account is not the one saved, ask them which they mean and add
   `--account ADDRESS`. If the first command says there is no Google OAuth client, it
   still needs that file.
   For Slack, the app always sends them reports and files, and there are three more
   things Keryx may do there, each theirs to switch on: `requests` (it acts on what they
   type to the app), `read` (it reads their Slack as them when they ask) and `send` (it
   sends messages as them, after a yes). `keryx auth login slack`, run by you with
   nothing connected, prints what each means and saves nothing: read them that and ask
   which they want. Never choose one for them, and never suggest one to save a step:
   with `requests` any message of theirs to the app (and, with `read` as well, one that
   mentions it elsewhere) can start work without the phone PIN, with `read` Keryx reads
   their messages, and with `send` it can post in their name. What they said is `--allow`,
   once for each (`--allow requests --allow read`), or `--allow none` for reports and
   files alone; the same options go on both commands below. `--allow none` is also what
   to use when they give no answer, **but only where Slack is not connected yet**. On a
   workspace that is connected, `--allow` says everything that stays on and whatever it
   leaves out is switched off at once, so `none` there switches everything off: read what
   is on from `keryx auth status --json` (`slack.workspaces[].allow`) and pass exactly
   that, unless they asked you for a change, and never `none` by default. The best way
   is theirs: run with no option at a terminal,
   `keryx auth login slack` shows a box to tick for each and then does everything else,
   so offer that first. `keryx auth login slack --allow …` prints a link and its steps.
   Relay the link and the steps; the
   person creates and installs the Slack app it describes and copies two tokens from one
   place, `OAuth & Permissions > OAuth Tokens`: their own User OAuth Token and, below it,
   the Bot User OAuth Token (the user token is how Slack says which member they are; no
   address is asked for, and Keryx keeps that token only with `read` or `send` switched
   on: with neither it is asked once who they are and not saved, and a workspace that is
   already connected is asked for none). With `requests` there is a third, made before
   installing,
   at `Basic Information > App-Level Tokens > Generate Token and Scopes`. The steps are
   in the order of Slack's console, and the tokens are asked for in the order they are
   copied: app-level, user, bot. Those tokens are not yours to see: they
   run `keryx auth login slack --stdin --allow …` themselves, at a terminal, and it asks
   for each hidden (run with no option there, the same command shows the boxes and the
   steps first and then waits for the tokens; only
   with the tokens already in variables of your environment do you run it, for a first
   connection: `printenv BOT_VAR USER_VAR | keryx auth login slack --stdin --allow
   none`, one token to a line, with `--allow` saying what they chose). It checks them,
   takes the member the user token belongs to as them, sends
   reports to that member, turns `slack_report` on and sends them one test message; ask
   whether it arrived. Switching `read` on also turns on reading Slack on a call
   (`slack_read`), and `send` sending as them (`slack_message`), and each says so: what
   they switched on is their yes to both, with nothing more to install, and
   `keryx plugins remove NAME` turns one off. Running the login again changes what is
   on: whatever `--allow` leaves out is switched off at once, before anything else and
   with or without `--stdin`, so only ever leave something out because they asked. To
   send reports somewhere else afterwards: `keryx plugins install slack_report --set
   channel_id=ID`.
4. **Plugins, if they want them.** `keryx plugins --json` lists the optional voice tools —
   Slack, reading Slack and sending Slack messages as them (each turned on by the Slack
   login when they switch it on there; never install either for them), email, reading the
   calendar, adding to it, documents, billing, cluster stats —
   each on or off, and why one is refused.
   `keryx plugins install NAME [--set KEY=VALUE …]` turns one on (`cluster_stats` takes
   `--cluster HOST=PARTITION`, for a host `keryx plugins hosts --json` shows with a
   ControlMaster); its secret is never a `--set`, but `keryx config set KEY --stdin`,
   `keryx auth login google`, or for Slack `keryx auth login slack`, which turns the
   plugin on as well. `keryx auth logout google` ends the Google sign-in, and is theirs
   to ask for.
   Filing bug reports and feature requests about Keryx as GitHub issues is not yours to
   turn on: it is theirs, in `keryx setup` (Issue reports), and you never set
   `ISSUE_REPORTING` or `ISSUE_REPO`.
5. **Models of their own, if they want them.** `keryx models list --json` shows this
   machine's GPU and memory and which downloadable models fit, one marked recommended;
   `keryx models pull NAME` downloads it (or links a copy already on disk). Then
   `keryx models use NAME` saves what `keryx setup` would (the model server and the local
   agent, offered as `local`; `--default-agent` if they want it doing unnamed work too), and
   `keryx models start` installs its server and checks it answers. `keryx voice use here`
   does the same for a voice on this machine. A server elsewhere is just its address in
   `LOCAL_AGENT_BASE_URL` or `VOICE_BASE_URL`, its key by `--stdin`.
6. **About them, with their permission.** Ask before you read their folders. If they agree,
   draft one summary per project into `{projects}/<name>.md` — written to be heard, at
   most {max_brief} characters each and {max_total} in all, and nothing from `.env` files,
   keys or credential stores. A repository's own `.keryx-brief.md` wins over yours.
   Then a few standing facts, one per line: `keryx memory seed --file - --json`.
7. **Check.** `keryx doctor --json`; exit 0 means nothing stops Keryx from starting.
8. **Hand over** what only the person can do, by saying: "run `keryx setup`". It walks
   only what is left — browser sign-ins, choosing the phone PIN (never set it yourself),
   and approving the Twilio webhook.

Exit codes: 0 done, 1 refused or failing (the message says why), 2 a wrong command line.
