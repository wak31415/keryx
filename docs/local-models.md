# Local and self-hosted models

Keryx can run the work and the voice on your own hardware: a model on this machine, or on
another one you can reach over your network or a tailnet. Each is an address:

| | Blank (the default) | Your own |
|---|---|---|
| The voice on a call | OpenAI's Realtime API (`OPENAI_API_KEY`) | `VOICE_MODE`: `here`, a pipeline on this machine, or `server`, any server at `VOICE_BASE_URL` that speaks the Realtime protocol |
| The work a call hands off | Claude Code or Codex, on Anthropic's or OpenAI's models | `LOCAL_AGENT_BASE_URL`: the `local` agent, Claude Code or Codex driving your model |

You can have either, both, or neither, and you can mix them: a local voice with Claude doing
the work, or the Realtime voice with tasks on your own GPU.

## The easy way: `keryx setup`

`uv run keryx setup`, then **Local models**. It asks where the agent's model should run and
where the voice should, and then:

- **On this machine**, it shows what the machine holds — an NVIDIA card's memory, a Mac's
  unified memory, the free disk — and offers a short list of open models that call tools
  well, with what fits marked and the best one recommended. It downloads the model from
  Hugging Face (resumable, checked against its SHA-256), or links a copy a Hugging Face tool
  already downloaded. It runs the model under llama.cpp, installing it when it is missing,
  or under Ollama when that is what you have. Then one real task proves it works.
- **A local voice** is Hugging Face's [speech-to-speech](https://github.com/huggingface/speech-to-speech):
  voice activity detection, speech-to-text, a language model for the words, and Kokoro for
  the voice. Setup first asks where the words come from — a small model of the voice's own
  where one fits beside the agent's, or the agent's model (see [The voice's
  words](#the-voices-words)) — and brings that up. Then it installs the voice, lets you
  pick one (Jarvis gets a British one), starts it, and makes it the voice only once it has
  answered.
- **A server elsewhere** is its address and an optional key, checked before it is kept.

The servers on this machine run as user services of their own, bound to `127.0.0.1`:
`keryx-llm` and `keryx-voice` under systemd (`dev.keryx.llm` and `dev.keryx.voice` under
launchd), installed by `keryx models start` and `keryx voice use here`, and a third,
`keryx-voice-llm` (`dev.keryx.voice-llm`, `--voice-llm`), when the voice has a model of its
own. Each runs `keryx models serve llm|voice|voice-llm`, which reads your settings, so a
change is a `keryx config set` and a restart of the unit.

The voice's words come from its voice LLM, `VOICE_LLM` — see [The voice's
words](#the-voices-words).

From the command line:

```bash
uv run keryx models list            # what fits this machine, the recommended one marked, the voices
uv run keryx models pull qwen3-coder-30b-a3b
uv run keryx models use qwen3-coder-30b-a3b   # --default-agent to have it do unnamed work too
uv run keryx models start            # llama.cpp if missing, the model server's unit, a check
uv run keryx restart                 # Keryx reads the new settings when it starts
uv run keryx auth status --smoke     # one real task on each enabled agent
uv run keryx auth smoke local        # the same task on one agent, told as it runs

uv run keryx voice                   # where the voice is, and the voice server on this machine
uv run keryx voice use here          # --voice bm_george; installs, starts and waits for it
uv run keryx voice use server http://gpu-box:8765 --key-stdin   # a new key, on stdin
uv run keryx voice use openai        # back to OpenAI's Realtime API

uv run keryx voice llm here qwen3.5-4b       # the voice's own model, on its own server here
uv run keryx voice llm remote https://api.openai.com/v1 --model gpt-5-mini  # or a box of yours
uv run keryx voice llm shared                # the local agent's model again
uv run keryx models start --voice-llm        # start the voice LLM's server for its model
```

`keryx voice use here` is the wizard's local voice, step for step (the same code): it needs
its voice LLM first, answering, for the words — the local agent's model unless `VOICE_LLM`
says otherwise — and a clone of Keryx, for the unit's installer. Each `voice use` saves
`VOICE_MODE`; `here` also saves the loopback `VOICE_BASE_URL`, for one release, so a Keryx
rolled back still finds its voice. The first time a voice is set up here, with `VOICE_LLM`
never chosen, Keryx chooses it: a small model of the voice's own (`qwen3.5-9b`, else
`qwen3.5-4b`) when the agent's model, it and the speech models' 3 GB fit in what this
machine gives models, brought up before the voice; otherwise the local agent's (`shared`).
A `VOICE_LLM` anyone has set is never changed, and an install whose voice is already here
keeps `shared`.

`keryx voice llm here MODEL` downloads the model when it is not on disk, installs llama.cpp
when it is missing, installs the voice LLM's unit on a port of its own, waits for it and
checks that it serves the model — and only then saves `VOICE_LLM=here`, so the voice keeps
its words until the new ones answer; a server that does not come up has its unit removed,
and the model and port it was given are put back. `keryx voice llm remote URL --model M`
saves a server elsewhere once it lists the model, asked with its key (`--key-stdin`
replaces it, `--clear-key` forgets it) or, on OpenAI's own address, `OPENAI_API_KEY`.
`remote` and `shared` remove the voice LLM's own unit, which would otherwise hold its model in
memory. A voice that works before a switch works after it, whether the switch succeeded or
not: a voice server running here is restarted onto the new words and seen to answer before
the old voice LLM is let go, and is put back on the old words when it does not; a failed
switch from one model of the voice's own to another starts the old one again first. Any
key a server echoes back is redacted from what is said. While a call is live on the voice
server here, neither `keryx voice llm` nor `keryx voice use here` restarts it: each refuses
(exit 1) before touching anything, so run it again once the line is clear.
`keryx voice use server` saves a server only once it has opened a Realtime session, unless
`--keep-anyway`. The key already saved is kept and asked with, unless `--key-stdin` replaces
it or `--clear-key` forgets it. Either way Keryx takes the new voice up when it restarts.

`keryx models use` saves exactly what `keryx setup` would for the same model — the model
server's model and port (a free one, the first time), the local agent's address and model,
and `local` among `AGENTS_ENABLED` — and refuses a model that is not downloaded yet.
`keryx models start` then does what the wizard does next, through the same code: it installs
llama.cpp when the machine has none (with Homebrew on a Mac that has it, else its pinned
release build), installs the model server's unit, waits for the model to load, and checks
that the server names the chosen model. A server that does not come up, answers with
another model, or is cancelled while it loads has its unit removed rather than left
restarting; its log is `keryx-llm.err.log`. `--runtime ollama` pulls Ollama's own copy of the
chosen model and points the local agent at it instead, and removes the llama.cpp server's
unit if one is installed (the wizard does the same). `keryx models stop` removes the unit, and `keryx service`
shows Keryx's, its tunnel's and both servers' units, installed and running.

For a program driving these: `keryx models list --json` adds `servers` (the model server,
the voice server and the local agent: whether each unit is installed, and whether a server
on this machine answers — a server elsewhere is never asked), and the recommendations, so
nothing else has to work out what fits: `recommended` (the agent's model for this machine as
it is set up, or null), `voice_llm_recommended` (the voice's own model: the one already chosen, else, the first time
a voice is set up here, exactly what `keryx voice use here` would bring up now — or null for
none of its own), `voice_llm_separate` (whether it has one), `recommended_with_local_voice`
(the agent's model that fits beside that one and the speech models, so the two always fit
together), and on each model `fits_with_voice_llm` (whether, as the agent's model, it leaves
room for that voice model — or, with none, for any the rule would pick) and
`fits_as_voice_llm` (whether, as the voice's own model instead, it fits beside the agent's
real model here and the speech models — the same sum `voice_llm_recommended` is picked by,
so the two can never disagree). `keryx models pull NAME --json`
prints JSON lines: `{"event": "progress", "done": …, "total": …}`, then exactly one of
`done` (with its `path`), `adopted` (`path` and `from`), `error` (`message`) or `cancelled` —
a refusal before the download included. A SIGTERM or SIGINT cancels it with exit 130, and
the partial download stays, so the next pull resumes it. `keryx models use NAME --json`
prints `{"saved": …, "llama_server": …, "restart_needed": true}`. `keryx models start --json`
prints `{"event": "step", "step": …, "message": …}` before each of `runtime`, `unit`, `start`
and `check`, `{"event": "progress", "step": "runtime", "done": …, "total": …}` while
llama.cpp downloads (`total` null when the server does not say), then exactly one of `done`
(`url`, `served_model`), `error` (`message`) or `cancelled`: exit 0, 1, 2 for a refusal
before anything is tried (no model chosen and downloaded), 130 for a SIGTERM.
`keryx service --json` is `{"manager", "units": {"agent", "tunnel", "llm", "voice"}}`, each
`{"installed", "active"}`; `keryx service install --json`, `keryx service uninstall [--llm]
[--voice] --json` and `keryx models stop --json` print `{"ok": true, "message": …}`. `keryx
service install --llm` or `--voice` is refused with exit 2 and `{"ok": false, "message": …}`:
the model servers' units are installed by `keryx models start` and `keryx voice use here`,
which start the server, check it answers, and remove the unit again when it does not.

`keryx voice --json` is `mode` (`openai`, `here` or `server`), `base_url`, `realtime_model`,
`voice`, `assistant`, `openai_key_set`, `here` (speech-to-speech on this machine: `installed`,
`program`, `voice`, `port`, `unit_installed`, `reachable` — asked on loopback only — and
`words_model`, the voice LLM's), `needs` (`local_agent_model` while the voice LLM is shared
and there is no local model, `voice_llm` while one of its own or elsewhere names none),
`server.reachable` (asked only while a server elsewhere is the voice), `llm` (`source`,
`model`, `url`, `reachable` — its own server whether it serves its model, one elsewhere only
while the voice is here, else null — and `unit_installed`) and `pipelines` (what each mode
offers `VOICE_PIPELINE`: `openai` and `server` `["speech-to-speech"]`, `here`
`["three-model"]`). `keryx voice llm shared|here|remote … --json` and `keryx models start
--voice-llm --json` print JSON lines as `models start --json` does (with the steps
`restore` and `voice` when a switch starts the old voice LLM again or restarts the voice
server); `voice llm`'s `done` is `source`, `model`, `url`, `voice_restarted` and
`voice_restart_needed` (a voice here with no server running), and `models start
--voice-llm`'s is
`url` and `served_model`. `keryx voice use openai
--json` prints `{"saved": …, "restart_needed": true}`, and `voice use server URL --json` adds
`problem` and `warnings` — with a problem and no `--keep-anyway` it saves nothing, says
`"saved": null`, and exits 1. A key is shown as `(set)`, never itself. `keryx voice use here
--json` prints JSON lines: `{"event": "step", "step": …, "message": …}` before each slow step
(`install`, `configure`, `unit`, `start`; a warning is a step line too), then exactly one of
`done` (with its `base_url`), `error` (`message`) or `cancelled`. It exits 2 for a refusal
before anything is tried (no local model, no installer), 1 for what
stopped it — the message names the server's log when it did not come up — and 130 for a
SIGTERM, which leaves a half-done install for the next run.

## The speech models

`VOICE_SERVER_STT` is what hears you and `VOICE_SERVER_TTS` what speaks; `keryx voice
download` fetches both, and `keryx voice use here` starts the voice on them.

| | Value | What it is |
|---|---|---|
| Hears | `parakeet-tdt` (default) | NVIDIA's Parakeet TDT 0.6B v3, 25 European languages |
| | `parakeet-ultra` | Moondream's retrained Parakeet v3, on a Mac only: its makers report fewer errors, and it is half the download. The MLX conversion is a third party's (`selcukkubur/parakeet-ultra-mlx`) |
| | `whisper` | Distil-Whisper large-v3, English |
| Speaks | `kokoro` (default) | Kokoro 82M; `VOICE_SERVER_VOICE` picks the voice, and its first letter the accent (`af_` American, `bm_` British) |
| | `phonon` | Gradium's Phonon 31M: runs on the CPU and speaks while it is still working the sentence out. English, one voice |
| | `qwen3` | Qwen3-TTS 1.7B: larger, more expressive, slower |

Measured on an M2 Pro on 2026-12-28 with speech-to-speech 1.1.0, on two sentences of made
speech put through a phone line's 8 kHz µ-law: Parakeet TDT needed about 80 ms a sentence
once warm; the first sound came after 340 to 590 ms from Kokoro and 10 to 31 ms from Phonon.
Parakeet Ultra was not run there. None of this was a real call.

Keryx sets up speech-to-speech 1.1.0. One installed at 1.0.0 keeps working, with every
American Kokoro voice read in a British accent, until `keryx voice use here` replaces it.

## The voice's words

A voice here is a pipeline, and its middle is a language model: `VOICE_LLM` says which.

| `VOICE_LLM` | The words come from | Settings |
|---|---|---|
| `shared` (the default) | the local agent's model, as before this was a setting | the local agent's |
| `here` | a model of the voice's own, on a second llama.cpp server here: `keryx-voice-llm` (`dev.keryx.voice-llm`), running `keryx models serve voice-llm` | `VOICE_LLM_MODEL` (a name from `keryx models list`, or a GGUF's path), `VOICE_LLM_SERVER_PORT` (8091) |
| `remote` | a server elsewhere that speaks the Responses API — a box of yours, or the cloud | `VOICE_LLM_BASE_URL`, `VOICE_LLM_MODEL`, `VOICE_LLM_API_KEY` |

A model of its own means a call never queues behind a task's generation, and the voice's
prompt stays warm in its server's cache instead of being pushed out by the agents' long
ones. It does not make the GPU any bigger: on one GPU a running task still slows a call. A
voice LLM in the cloud keeps the audio here and sends only the text. Its key reaches the
voice server in its environment, never on its command line, and `OPENAI_API_KEY` only when
the address is OpenAI's own. `VOICE_MODE` and `VOICE_LLM` are protected settings: they
decide where the call's audio and its words go.

**Memory.** Everything on this machine has to fit together in what it gives a model (a
card's video memory, or about three quarters of a Mac's), and one sum says whether it does:
the agent's model, plus the voice's own model while `VOICE_LLM` is `here`, plus 3 GB for the
speech models while the voice is here. A model's figure includes its context's cache, and
the voice's model keeps its whole context. For example, with the voice here:

| Agent's model | Voice's words | Together | The smallest that holds it |
|---|---|---:|---|
| Qwen3-Coder 30B-A3B (25 GB) | shared | 28 GB | a 48 GB Mac, an RTX 5090 |
| Qwen3-Coder 30B-A3B | Qwen3.5 4B (6 GB) | 34 GB | a 48 GB Mac |
| Qwen3-Coder 30B-A3B | Qwen3.5 9B (9 GB) | 37 GB | a 64 GB Mac |
| Qwen3-Coder 30B-A3B | gpt-oss 20B (16 GB) | 44 GB | a 64 GB Mac |
| Qwen3-Coder 30B-A3B | the same model, on its own server | 53 GB | a 96 GB Mac |
| gpt-oss 20B (16 GB) | Qwen3.5 4B | 25 GB | a 36 GB Mac, an RTX 5090 |
| gpt-oss 120B (70 GB) | Qwen3.5 4B | 79 GB | a 128 GB Mac |
| any | `remote` | the agent's + 3 GB | as without a voice LLM |

**Who chooses.** The first time a voice is set up here, the owner's rule gives the voice a
model of its own when one fits: Qwen3.5 9B, else Qwen3.5 4B, beside the agent's model and the
speech models — else the agent's model. An agent's model here whose size Keryx cannot tell
(a GGUF of your own) keeps the voice on it. The rule is judged beside the agent's model that
runs here now — beside nothing when the work runs elsewhere, so an RTX 5090 with Claude doing
the work gives the voice the 9B. `keryx voice use here` applies it only while `VOICE_LLM` was
never set and the voice is not here yet. `keryx setup` asks it as a question of its own: on
a first set-up the rule's choice is the default, and otherwise the words the voice already
has — the agent's model included — are offered to keep and are the default; the agent's
model is always on offer, and when there is nothing to choose it says so. After that it is
yours: `keryx voice llm here|shared|remote`, above. `keryx models list --json` tells a program
exactly what `voice use here` would bring up, and the agent's model that fits beside it.

`keryx doctor` checks each voice for its own settings: a voice here whose words have no model
(the local agent's, while they are shared; or, `remote`, no address) fails, and so do the voice's own model missing from the disk and,
with `keryx doctor`'s network checks, its server not answering with its model — the Mac app's
fix for those brings the voice's own model up again.

## What an address is

The way every OpenAI-compatible client describes a server: the `…/v1` root, an optional
key, and the server's own name for the model. A bare host gets `/v1` added
(`http://gpu-box:11434` is `http://gpu-box:11434/v1`); any other path is kept as given.

A key is sent as `Authorization: Bearer …`, the convention vLLM, llama.cpp, SGLang, TGI,
LocalAI and LM Studio all follow. A server that checks none — Ollama has none — is sent a
placeholder, because the SDKs refuse an empty key.

## The local agent

`AGENT_BACKEND=local` (or "have the local model do it" on a call, once `AGENTS_ENABLED`
lists it) runs a task on your model, inside one of the two harnesses Keryx already drives:

| `LOCAL_AGENT_API` | Driven by | Your server must serve |
|---|---|---|
| `anthropic-messages` (default) | Claude Code | `/v1/messages` |
| `openai-responses` | Codex | `/v1/responses` |

| Server | Messages API | Responses API | Example address |
|---|:---:|:---:|---|
| llama.cpp (`llama-server --jinja`) | ✅ | ✅ | `http://127.0.0.1:8080` |
| Ollama | ✅ 0.14 and later | ✅ 0.13.3 and later | `http://127.0.0.1:11434` |
| LM Studio | ✅ 0.4.1 and later | | `http://127.0.0.1:1234` |
| vLLM | 🟡 fragile | ✅ | `http://gpu-box:8000` |

On another machine it is the same, with that machine's address: `http://gpu-box:11434`,
`http://100.101.102.103:8000` on a tailnet, or `https://llm.example.com` behind a proxy that
checks a key (`LOCAL_AGENT_API_KEY`, set with `keryx config set … --stdin`).

What changes for a local task:

- **Your Anthropic and OpenAI credentials never reach it.** Claude Code is given the
  server's address and its key in place of yours, with both of yours blanked and every model
  family it might ask for set to your model. Codex is given the server as a model provider
  of the task's own, in a Codex home of Keryx's (`~/.local/share/keryx/codex-local`), so your
  ChatGPT login is never involved.
- **No dollar figure and no dollar cap.** The Claude SDK prices every token at Anthropic's
  rates, a local model's included, so the cost is dropped. The turn cap and the wall-clock
  cap still apply.
- **How well it goes is the model's.** The agents' system prompts are large (about 18,000
  tokens before any work), and a small model may not follow the `SPOKEN_SUMMARY:` line or
  call tools reliably. `keryx setup`'s smoke test is the quick check.
- **Gmail and Calendar** need the Google sign-in and `GOOGLE_WORKSPACE_MCP`, as for Codex: the
  claude.ai connectors belong to the Anthropic account.

The memory update runs on the default agent, so with `AGENT_BACKEND=local` it stays on your
machine too. The `check_email` plugin's summary still runs on the Claude CLI.

## The local voice

`VOICE_BASE_URL` points Keryx's one Realtime client at another server. The protocol is the
same; two things differ, and Keryx handles both:

- **Audio.** speech-to-speech reads every input as 16-bit PCM, so a phone call — µ-law at
  8 kHz — is converted to PCM at 24 kHz on the way in and back on the way out.
- **Notes to the model.** It treats a system message as a replacement for the whole system
  prompt, so an announcement ("task 4 is done") goes in as a note marked as not the caller's
  words.

And three you will notice:

- **Interruptions land late.** Its turn detection (Silero and Smart Turn) decides a turn has
  begun about a second or two after you start talking, so the assistant stops a little later
  than on the Realtime API. After an interruption the conversation keeps the whole sentence it
  was saying, not just the part you heard.
- **The voice is the server's.** OpenAI's voice names mean nothing there, so none is sent
  to the pipeline here, which speaks `VOICE_SERVER_VOICE` (`keryx models list` shows
  Kokoro's). A server elsewhere is sent `VOICE_SERVER_VOICE` when you set it; until then it
  is still sent `OPENAI_VOICE`, for one release, and `keryx doctor` says to set
  `VOICE_SERVER_VOICE` instead.
- **No web search** unless `OPENAI_API_KEY` is still set: the assistant's `web_search` tool
  is OpenAI's Responses API.

On one GPU the voice and the agent share its memory: setup keeps 3 GB free for the voice's
speech models, and a model of the voice's own as well, when it picks the agent's (see
[The voice's words](#the-voices-words)). The voice server holds two calls at once, so a
reconnect does not find its only slot still taken.

The keypad PIN, approvals and call-backs are Twilio's and Keryx's, and work the same. A
spoken PIN is heard by your speech-to-text.

## Security

- **Both addresses are protected settings**: neither the voice model's `set_config` nor a
  subagent can change them. A voice address pointed elsewhere would carry every call — the
  spoken PIN included — to whoever is there.
- **The voice server hears everything.** Off this machine, use a tailnet or `https`: plain
  `http://` across your network carries the call audio unencrypted, and `keryx doctor` warns
  about it. speech-to-speech checks no key, so keep it on `127.0.0.1` (setup does) or behind
  Tailscale or a proxy that checks one.
- **A public address with no key is warned about, not refused** — it may be behind a firewall
  Keryx cannot see.

See [SECURITY.md](../SECURITY.md).

## What has been tested

| Model | Server | Agent: Claude Code | Agent: Codex | Voice |
|---|---|:---:|:---:|:---:|
| Qwen3-Coder 30B-A3B (Q4_K_M) | llama.cpp, RTX 5090 | ✅ | ✅ | ✅ speech-to-speech 1.0.0, Whisper and Kokoro |

The other models `keryx models list` offers are current open models that call tools, with
verified files; they have not run Keryx end to end yet. If one works well, or badly, an issue
saying so is welcome.

## Settings

| Setting | |
|---|---|
| `VOICE_MODE` | where the voice is: `openai`, `here` or `server`; blank is worked out from `VOICE_BASE_URL`, as before it was a setting |
| `VOICE_BASE_URL`, `VOICE_API_KEY` | a voice server elsewhere (`server`) |
| `LOCAL_AGENT_BASE_URL`, `LOCAL_AGENT_API_KEY`, `LOCAL_AGENT_MODEL`, `LOCAL_AGENT_API` | the `local` agent's server, key, model and harness |
| `AGENT_SERVER_MODEL`, `AGENT_SERVER_PORT` | the model `keryx-llm` serves here, and its port |
| `VOICE_SERVER_PORT`, `VOICE_SERVER_STT`, `VOICE_SERVER_TTS`, `VOICE_SERVER_VOICE`, `VOICE_SERVER_ARGS` | the voice server `keryx-voice` runs here |
| `VOICE_LLM`, `VOICE_LLM_MODEL`, `VOICE_LLM_SERVER_PORT`, `VOICE_LLM_BASE_URL`, `VOICE_LLM_API_KEY` | where the voice server's words come from; `keryx-voice-llm` serves the model here |

All of them are in [configuration.md](configuration.md), under "Local and self-hosted models".
