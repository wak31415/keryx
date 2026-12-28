import KeryxKit

/// The app's own words for the settings whose description, as `keryx config list` gives it,
/// is written for a terminal, or longer than a tooltip should be. The CLI's descriptions
/// also make `docs/configuration.md`, so they stay as they are; a row's tooltip says these
/// instead. Keys named here (`OPENAI_API_KEY`) are said by their titles, as any description's
/// are.
enum ConfigDescriptions {
    static let overrides: [String: String] = [
        "AGENT_BACKEND": "The agent a session runs on when you don't name one.",
        "AGENTS_ENABLED": "The agents a session may run on when you name one out loud.",
        "ALLOWED_CALLERS": "Keryx answers calls from these numbers only.",
        "OWNER_NUMBER": "The number Keryx calls first.",
        "BRIEFING_BEFORE_PIN":
            "Results and what the assistant remembers are read out before you give the PIN.",
        "SMS_ENABLED": "Not every Twilio account can send texts.",
        "PUBLIC_HOST": "The address Twilio reaches this Mac at.",
        "TRANSCRIPTION_LANGUAGE": "A two-letter code, such as en or de.",
        "DAILY_TASK_CAP": "How many sessions may start in a day.",
        "TRANSCRIPT_RETENTION_DAYS": "0 keeps everything.",
        "TASK_RETENTION_DAYS": "0 keeps everything.",
        "APPROVAL_QUIET_HOURS": "Keryx doesn't call between these times.",
        "CLAUDE_CODE_OAUTH_TOKEN":
            "Claude on your subscription, for a machine with no browser. Blank uses Claude's own stored sign-in.",
        "CODEX_API_KEY":
            "Codex, paid per token. Keryx signs Codex in with it once, in a folder of its own; "
            + "OPENAI_API_KEY is never used for Codex.",
        "CODEX_ACCESS_TOKEN":
            "Codex on your ChatGPT plan, for a machine with no browser. Blank uses Codex's own stored sign-in.",
        "VOICE_BASE_URL":
            "A voice server of your own that speaks the OpenAI Realtime protocol, as its …/v1 address. Blank is OpenAI.",
        "AGENT_SERVER_MODEL":
            "The model the local agent's llama.cpp server runs: one from Settings › Agents, or a GGUF file's path. "
            + "Blank runs none.",
        "VOICE_MODE":
            "Where a call's voice runs: OpenAI Realtime, the speech pipeline on this Mac, or a Realtime server "
            + "elsewhere. Blank is worked out from VOICE_BASE_URL.",
        "VOICE_PIPELINE":
            "How a call's voice is built: one speech-to-speech model, or three — speech to text, a language model "
            + "and text to speech, as on this Mac. Blank is the only one the voice's mode offers today.",
        "LOCAL_AGENT_BASE_URL":
            "The address of the server the agent's model runs on, such as Ollama, LM Studio, vLLM or llama.cpp.",
        "LOCAL_AGENT_MODEL": "The model sessions run on, by the server's own name for it.",
        "LOCAL_AGENT_API_KEY":
            "The key that server asks for, if it asks for one. Your Anthropic and OpenAI keys are never sent there.",
        "LOCAL_AGENT_API":
            "The API the server speaks. Claude Code runs the model over Anthropic's, Codex over OpenAI's.",
        "VOICE_LLM_MODEL":
            "The language model that writes the replies: on this Mac, one from Settings › Agents or a GGUF file's path; "
            + "on your own server, that server's name for it.",
        "VOICE_SERVER_STT": "The local voice server's speech-to-text model.",
        "VOICE_SERVER_TTS": "The local voice server's text-to-speech model.",
        "VOICE_SERVER_VOICE":
            "The Kokoro voice the local voice server uses. A voice server elsewhere is sent it too, once it is set.",
        "VOICE_SERVER_ARGS":
            "More options for the local voice server, such as a smaller speech model or a speaking speed. "
            + "Never a key: other programs on this Mac can read them.",
        "GOOGLE_CLIENT_SECRETS_FILE":
            "The OAuth client file the Google Cloud console downloads. Blank uses the one saved when you "
            + "connected Google.",
        "USER_GOOGLE_EMAIL": "The Google account you signed in with, filled in when you sign in.",
        "GOOGLE_WORKSPACE_MCP":
            "Lets every agent's sessions use Gmail and Calendar through your Google sign-in.",
        "ISSUE_REPORTING":
            "Whether a bug or a feature request for Keryx, said on a call, may be filed as a GitHub issue by a "
            + "subagent. Only you can turn it on.",
        "APPROVALS_ENABLED": "Keryx calls you when a question from Claude Code has waited on your screen.",
        "APPROVAL_CALL_WINDOW_SECONDS":
            "How long the hook keeps waiting after that. Claude Code's own time limit for the hook must be longer "
            + "than the two together.",
        "APPROVAL_BASH_ALLOW":
            "The only shell commands a keypad digit may ever run, matched word for word; only git push and git "
            + "commit may carry arguments. Widening this list widens exactly what a phone keypad can run.",
        "CLOUDFLARE_TUNNEL": "The Cloudflare tunnel that runs beside Keryx in the background.",
        "SERVICE_MANAGER":
            "What restarts Keryx when it asks to be restarted: auto is launchd or systemd, but only while Keryx "
            + "runs under it; none refuses.",
        "SERVICE_UNIT": "The launchd label or systemd unit Keryx runs as in the background; blank is the one Keryx installs.",
        "REPORT_SECRET": "Signs the report links texted to you; blank makes one and keeps it with Keryx's data.",
        "LOG_LEVEL": "How much Keryx's log says.",
        "PROJECTS_ROOT":
            "Each folder in it is a project you can name on a call.",
        "DEBUG_SKIP_TWILIO_VALIDATION":
            "Skip Twilio's request signatures, for a machine nothing outside can reach. Keryx won't answer the "
            + "phone with it on while PUBLIC_HOST is set.",
        "DEMO_MODE":
            "Every session comes back with a sample answer. Calls are real, but no agent runs.",
    ]

    /// What an empty text field shows, where an example says it better than "Not set".
    static let prompts: [String: String] = [
        "TRANSCRIPTION_LANGUAGE": "Automatic",
        "ALLOWED_CALLERS": "+15551234567",
        "PUBLIC_HOST": "yourname.ngrok.app",
        "APPROVAL_QUIET_HOURS": "22:00-07:00",
    ]

    /// What `row` does, for its tooltip: the app's own words when it has them, else the CLI's.
    static func text(_ row: ConfigRow) -> String {
        overrides[row.key] ?? row.description
    }

    /// The app's own titles, where the CLI's says a word the owner never reads ("service",
    /// "task", "voice LLM") or more than it needs to. The CLI's titles also make
    /// `docs/configuration.md`, so they stay as they are.
    static let titles: [String: String] = [
        "SERVICE_MANAGER": "Background process manager",
        "SERVICE_UNIT": "Background process label",
        "TRANSCRIPTION_LANGUAGE": "Language",
        "VOICE_LLM": "Language model",
        "VOICE_LLM_MODEL": "Language model name",
        "VOICE_LLM_BASE_URL": "Language model server URL",
        "VOICE_LLM_API_KEY": "Language model API key",
        "VOICE_LLM_SERVER_PORT": "Language model server port",
        "AGENTS_ENABLED": "Agents you can ask for",
        "LOCAL_AGENT_BASE_URL": "Server address",
        "LOCAL_AGENT_API_KEY": "Server API key",
        "LOCAL_AGENT_MODEL": "Server model",
        "LOCAL_AGENT_API": "Server API",
        "SUBAGENT_TIMEOUT_S": "Time limit per session (seconds)",
        "SUBAGENT_MAX_TURNS": "Turns per session",
        "SUBAGENT_MAX_BUDGET_USD": "Budget per session (USD)",
        "OWNER_NUMBER": "Call me on",
        "BRIEFING_BEFORE_PIN": "Share updates before the PIN",
        "SMS_ENABLED": "Text messages",
        "PUBLIC_HOST": "Public address",
        "APPROVALS_ENABLED": "Call me when Claude Code is waiting",
        "MAX_CONCURRENT_TASKS": "Sessions at once",
        "DAILY_TASK_CAP": "Sessions per day",
        "TRANSCRIPT_RETENTION_DAYS": "Keep transcripts (days)",
        "TASK_RETENTION_DAYS": "Keep sessions (days)",
        "ISSUE_REPORTING": "Bug reports",
        "ISSUE_REPO": "Bug report repository",
    ]

    /// The same, for a group's title (System › Advanced's section).
    static let groupTitles: [String: String] = [
        "service": "Background process, storage and logging",
        "approvals": "Approvals",
    ]
}

extension ConfigRow {
    /// What the setting is called on screen: the app's own title (`ConfigDescriptions.titles`)
    /// when it has one, else the CLI's, else the key.
    package var shownTitle: String { ConfigDescriptions.titles[key] ?? displayTitle }

    /// The section the setting is shown in, as `shownTitle` is said.
    package var shownGroupTitle: String { ConfigDescriptions.groupTitles[group] ?? displayGroupTitle }
}
