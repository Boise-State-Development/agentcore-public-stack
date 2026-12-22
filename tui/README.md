# aps-tui

The APS terminal client. Streaming AI chat in your shell —
same models, same RBAC, same quotas, and the same cost tracking as the web app.

Built with [Textual](https://textual.textualize.io/). Runs on Windows, macOS,
and Linux.

```
┌─ aps-tui ────────────────────────────────────── https://your-host/api ─┐
│ ▌You                                                                   │
│  explain the difference between a thread and a process                 │
│                                                                        │
│ ▌claude-haiku-4-5                                                      │
│  A **process** owns its own address space; a **thread** shares one...  │
│                                                                        │
├────────────────────────────────────────────────────────────────────────┤
│ ╭──────────────────────────────────────────────────────────────────╮   │
│ │ Ask anything...                                                  │   │
│ ╰──────────────────────────────────────────────────────────────────╯   │
│ Ready  |  claude-haiku-4-5  |  3 turns  |  1,284 in · 412 out          │
└────────────────────────────────────────────────────────────────────────┘
```

## What it does today

There are two paths, and which one you get depends on how you sign in.

**Signed in (`login --sso`) — the agent.** Talks to the session-authenticated
`/chat/stream`, the same endpoint the web app uses:

- The real agent, with **tools** (they appear in the transcript as they run),
  MCP servers, and memory
- **Server-side conversations**, so history survives quitting and is shared with
  the web app — each turn sends only your new message
- Streaming Markdown with syntax-highlighted code
- Extended-thinking output in a separate collapsible pane
- A live context-window gauge
- `Esc` stops a turn *server-side*, so it stops burning tokens
- **Local tools**: the agent can run commands and read or write files on your
  machine. Every call shows you the exact command first — `y` runs it, `n`
  declines, `a` allows that tool for the rest of the session. Turn it off with
  `--no-local-tools`.
- Paused turns are answered here: tool approvals, the agent's clarifying
  questions, OAuth sign-ins
- `/attach <path>` sends a file with your next message; `/continue` extends an
  answer that hit the token limit
- Slash commands (`/help` lists them) and saved conversations with their tool
  calls restored
- RBAC, cost tracking and quota enforcement identical to the web UI

**API key only (`login`) — single-turn chat.** Talks to `/chat/api-converse`, a
direct Bedrock Converse wrapper. Streaming, multi-turn-by-resending, reasoning
and usage all work, but that endpoint has no access to tools, memory, sessions or
assistants, and conversations exist only in the running process.

**What neither does yet:** file upload, a conversation-list screen, a tool
picker, and artifact rendering (a terminal cannot frame an iframe — the agent
reports that an artifact exists and points you at the web app). See
[Roadmap](#roadmap).

## Install

The client is not on PyPI. Each release of this repository attaches the
`aps-tui` wheel to its [GitHub Release](../../releases/latest), and you install
it from there. The wheel is the same for every deployment of the platform:
nothing in it names a host. You point it at yours when you sign in.

### Recommended: uv (all platforms)

Install [uv](https://docs.astral.sh/uv/installation/) once, then copy the
install line from the release page. It has this shape:

```bash
uv tool install https://github.com/<org>/<repo>/releases/download/v<version>/aps_tui-<version>-py3-none-any.whl
aps-tui login --sso --base-url https://<your-deployment>/api
```

To upgrade, type `/update` in chat (see below), or run the install line for the
new release with `--force`. To try it
without installing anything permanently, replace `uv tool install` with
`uvx --from <wheel-url> aps-tui`.

Prefer `pipx`? `pipx install <wheel-url>` works the same way.

A wheel is plain data, not an executable, so no operating system prompts about
unsigned software; the only installer that has to be trusted is uv's own,
which Astral signs.

### Staying up to date

Once a day, at startup, `aps-tui` asks GitHub whether the repository you
installed it from has a newer release, and says so in the transcript. Type
`/update` to check right away; if there is a newer release it installs it with
`uv tool install --force <new wheel URL>` and restarts in the same terminal.
`aps-tui status` shows the same answer.

The repository is read from the URL uv recorded when you installed, so a fork's
users update from the fork. A copy installed some other way (pipx, a source
checkout, a local wheel) is never changed: `/update` prints the command to run
instead, and only knows where to look if `update_repo` is set in the config
file. On Windows, start `aps-tui` again after it updates. Turn the startup check
off with `update_check = false`, or `AGENTCORE_UPDATE_CHECK=0`.

### From a fork without releases

```bash
uv tool install "git+https://github.com/<org>/<repo>@<branch-or-tag>#subdirectory=tui"
```

### From source

```bash
cd tui
uv sync --all-extras --all-groups
uv run aps-tui
```

### Terminal requirements

| OS | Recommended terminal | Notes |
|---|---|---|
| Windows | Windows Terminal, or PowerShell 7+ | The legacy `conhost.exe` console degrades colour and key handling. WSL works fine. |
| macOS | Ghostty, iTerm2, WezTerm, or Terminal.app | `shift+enter` for newline needs Ghostty/iTerm2/WezTerm/Kitty. |
| Linux | Any modern emulator | Headless hosts and containers work as-is: see [Where credentials are stored](#where-credentials-are-stored). |

## First run

Start `aps-tui`. With nothing configured it walks you through setup: the
address of your deployment (checked before you go on; `/api` is added if you
typed the web app's address), then a browser sign-in or an API key. The
result is stored exactly where `aps-tui login` would store it, so the two
are interchangeable, and the client restarts into chat. Esc backs out; the
same setup appears again next launch until a credential exists.

The shell commands below do the same thing without the screen, for scripts.

There are two ways to authenticate. Which one you use depends on what your
deployment has enabled.

### Browser sign-in (recommended)

```bash
aps-tui login --sso --base-url https://your-host/api
```

Prints a short code and a URL, opens your browser if it can, and waits:

```
Signing in to https://your-host/api

  Your code:  Y4GN-WKY3
  Open:       https://your-host/api/auth/cli/verify?user_code=Y4GN-WKY3

Opened your browser. Waiting for you to approve the sign-in...
  9m 41s left to approve...
```

You sign in normally in the browser — SSO and MFA both apply, because it is the
same login page the web app uses. Approve, and the CLI picks up a **real
platform session**. That is what unlocks conversations, the model and tool
catalogues, memory, and the tool-using agent; an API key reaches none of those.

The URL is always printed, even when a browser opens, because launching one
fails silently over SSH and on headless hosts. You can open it on a different
device — a phone, or your laptop while the CLI runs in a container.

Configuration: **just the base URL.** Nothing else to set up.

Two consequences of how this works, both deliberate:

- **The CLI never talks to your identity provider.** It has no client id, no
  client secret, and no redirect URI, because it is not an OAuth client. It asks
  app-api to start a sign-in and then polls for the result, so the credential it
  ends up holding is one app-api minted. Cognito needs no configuration at all.
- **There is no loopback listener,** so nothing needs to bind a port or receive
  a redirect. This is why it works unchanged inside a container, over SSH, and
  in WSL — the cases where a redirect-based flow cannot work, since Cognito
  matches redirect URIs byte-for-byte and does not honour RFC 8252's rule that
  loopback ports be treated as variable.

The session is stored [like every credential](#where-credentials-are-stored) and stays alive as long as you keep
using it — the server slides its expiry on each request, exactly as it does for
a browser tab. When it does lapse, sign in again; there is no refresh token to
rotate.

`logout` ends the session on the server first: it presents the stored session
to `POST /auth/logout`, which deletes it and revokes its Cognito refresh token.
Then it clears the local copy. If the server can't be reached, the local copy
is cleared anyway and the server-side session lapses on its idle timeout or
absolute lifetime. Signing out in the web app does not end the CLI's session,
and `aps-tui logout` does not sign the browser out: each has its own session.

### API key

```bash
aps-tui login --base-url https://your-host/api
```

You will be prompted for the key without echo, so it never lands in your shell
history. Create one in the web app under **Settings → API Keys**; the raw value
is shown exactly once, keys expire after 90 days, and creating a new key revokes
the previous one.

Either way:

```bash
aps-tui
```

Check your setup at any time:

```bash
aps-tui status     # resolved config, credential state, health probe
aps-tui logout     # end the session on the server, then clear stored credentials
```

The base URL is the app-api root. On a CloudFront deployment that usually ends
in `/api` — the same origin the SPA calls.

### Where credentials are stored

In the OS keyring when there is one: macOS Keychain, Windows Credential
Manager, or a Secret Service such as GNOME Keyring or KWallet on a Linux
desktop.

Containers, VMs and SSH-only Linux boxes usually have none. There `aps-tui`
keeps credentials in its own encrypted file instead,
`~/.local/share/aps-tui/credentials.enc`, protected by a passphrase you choose
the first time you sign in. Nothing needs installing. The passphrase is not
stored anywhere, so every launch asks for it once:

```
$ aps-tui login --sso --base-url https://your-host/api
No OS keyring was found on this machine, so aps-tui will keep your
credentials in an encrypted file: /home/you/.local/share/aps-tui/credentials.enc
Choose a passphrase for it. You will be asked for it each time aps-tui starts,
and it is not saved anywhere, so there is no way to recover it.

New passphrase:
Repeat it:
```

If you forget it, delete the file and sign in again. `aps-tui status` shows
which store is in use. To choose one yourself, set `credential_store` in the
config file (or `AGENTCORE_CREDENTIAL_STORE`) to `keyring`, `file`, or the
default `auto`.

## Commands

Everything is a slash command typed into the composer. Type `/` and a menu
lists them; keep typing to filter, `Up`/`Down` to move, `Tab` to complete,
`Enter` to run, `Esc` to close. `/help` prints the same list.

| Command | What it does |
|---|---|
| `/new` | Start a new conversation |
| `/model [name]` | Pick a model, or switch straight to one whose name contains `name` |
| `/tools` | Choose which server tools the agent may use (signed in) |
| `/tools local on\|off` | Switch tools that run on this machine for the session |
| `/conversations [search]` | Browse, open, rename (`r`) or delete saved conversations; Space marks several, Delete removes them |
| `/project [name\|off\|info\|shared]` | Run conversations in a Shared Project: pick one, name one, leave, see its details, or read what teammates shared |
| `/agent [name\|off\|info]` | Talk to one of your agents (own, shared with you, or pinned) |
| `/rename <title>` | Give the open conversation a title of your own |
| `/skills` | Choose which skills the agent may use (off unless switched on) |
| `/<skill> …` | Invoke an enabled skill in a message, e.g. `/xlsx total the NET column` |
| `/mode [name\|off]` | Set the conversation mode (a named system prompt) |
| `/effort [level\|off]` | How hard the model thinks, for models that offer a choice |
| `/attach <path>` | Upload a file and send it with your next message |
| `/artifacts [dir]` | Save an artifact the agent made (HTML, Markdown, SVG…) to disk |
| `/continue` | Let an answer that hit the token limit carry on |
| `/stop` | Stop the turn in flight |
| `/copy [all]` | Copy the last answer, or the whole conversation as Markdown |
| `/clear` | Clear the screen; the conversation continues |
| `/theme [name]` | Switch the colour theme, or list them |
| `/status` | Server, sign-in, model, tools, session id, log file |
| `/update` | Check for a newer release; install it and restart if there is one |
| `/screenshot` | Save an SVG snapshot of the screen |
| `/help` | List the commands |
| `/quit` | Leave |

Start a message with `//` to send a literal slash. There are no function keys
and no command palette: the only keys are the ones every terminal user already
has.

| Key | Action |
|---|---|
| `Enter` | Send, or run the highlighted command |
| `Alt+Enter`, `Shift+Enter`, `Ctrl+O` | Insert a newline |
| `Esc` | Stop the in-flight turn; close the command menu |
| `Up` / `Down`, `Tab` | Move in the command menu; complete |
| `Ctrl+Q` | Quit |

A turn that paused while you were away (you quit at a prompt, the connection
dropped, or a browser tab never answered) is still waiting on the server.
Opening that conversation from `/conversations` shows its prompts again; answer
them and the turn finishes. Esc leaves it paused.

While a turn is paused on a prompt: `y` / `n` approve or decline, `a` allows a
local tool for the session, `1`–`9` pick an answer, `o` types a free-text one,
`s` skips a question, `x` skips them all.

Three aliases exist for "newline" because terminals disagree: `Shift+Enter`
requires the Kitty keyboard protocol, while `Alt+Enter` and `Ctrl+O` work
essentially everywhere. `Ctrl+J` is deliberately unbound — in a terminal it is
LF, which collides with Enter itself.

`Ctrl+Q` collides with Docker's detach sequence, so launch with
`scripts/local-dev/tui.sh` — it remaps detach via `--detach-keys ctrl-@` so
quitting can't detach you from the container instead. Or set it once in
`~/.docker/config.json`:

```json
{ "detachKeys": "ctrl-@" }
```

### Pipe mode

`-p` (or `--print`) runs one turn without opening the app. The answer goes to
stdout as it streams; tool progress, notes and errors go to stderr, so a
redirect captures only the answer.

```bash
aps-tui -p "hi, what can you do?"
cat error.log | aps-tui -p "why is this failing?"   # the prompt, then the piped text
git diff | aps-tui -p "write a commit message" > msg.txt
aps-tui --model <model-id> -p "..."                 # other flags go before -p, or after the prompt
```

Each run starts a new conversation, which then appears in `/conversations`
and the web app. It uses the same credential as the app: signed in, it talks to
the agent with your server tools; with only an API key, it gets the plain
model with no tools.

Pipe mode never waits for a person. It offers the agent no local tools
(`--local-tools` is refused), and when the turn pauses for something only you can
give (approving a server tool, connecting an account, answering a question), it
exits with code 3 and prints the conversation id. Open that conversation from
`/conversations` in the app to answer and finish it. If the credential file is
locked, the passphrase is asked for on the terminal even while stdin is a pipe;
with no terminal at all, use `AGENTCORE_API_KEY`.

| Exit code | Meaning |
|---|---|
| `0` | Answered (a note on stderr says if it hit the token limit) |
| `1` | The turn failed: a server or network error, or a quota block |
| `2` | Nothing was sent: no prompt, a flag that does not apply, or not configured |
| `3` | Paused, waiting for you in the app |
| `130` / `141` | Stopped by Ctrl+C, or stdout closed early (`\| head`). Either way the turn is stopped on the server too |

## Configuration

Settings resolve in this order, highest priority first:

1. CLI flags (`--base-url`, `--model`)
2. Environment variables — `AGENTCORE_BASE_URL`, `AGENTCORE_API_KEY`, `AGENTCORE_MODEL_ID`, `AGENTCORE_CREDENTIAL_STORE`
3. The config file
4. The credential store (API key only)
5. Built-in defaults

Config file location:

| OS | Path |
|---|---|
| Linux | `~/.config/aps-tui/config.toml` |
| macOS | `~/Library/Application Support/aps-tui/config.toml` |
| Windows | `%APPDATA%\aps-tui\config.toml` |

```toml
base_url = "https://your-host/api"
model_id = "us.anthropic.claude-haiku-4-5-20251001-v1:0"

# The model picker (/model) reads this list. `GET /models` is cookie-session
# authenticated, so an API-key client cannot discover the catalogue — set the
# models your deployment actually grants your role.
models = [
    "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
]

system_prompt = "Answer concisely."
temperature = 0.7
max_tokens = 4096
top_p = 0.9
timeout_seconds = 300

# Startup banner. Shown once per installed version, then not again until you
# upgrade. Set to false to never show it; `--banner` replays it on demand.
banner = true

# Where credentials live: "auto" (the OS keyring if there is one, otherwise an
# encrypted file), "keyring" or "file".
credential_store = "auto"

# Look for a newer release at startup (at most once a day). `update_repo`
# names where to look when this copy was not installed from a release URL.
update_check = true
# update_repo = "your-org/agentcore-public-stack"
```

`system_prompt` applies in API-key mode only (`/chat/api-converse`). A signed-in
session (`aps-tui login`) never sends it: the server ignores a client prompt on
`/chat/stream`, so your conversations keep the platform prompt and any
instructions your administrator set on your role.

`api_key` in this file is still honoured, but the client warns on startup because it is plain text on disk. `aps-tui login`
never writes it there.

### Projects

`/project` lists the Shared Projects you own or belong to (Mine, then Shared
with me, with your role and the owner). Choosing one binds *new*
conversations to the project: its instructions, model, tools, skills,
knowledge and memory apply, exactly as in the web app, and the status bar
shows `⌂ <name>`. `/project grants` binds by name without the picker;
`/project off` leaves; `/project info` describes the current one.

A conversation belongs to its project for life — the server refuses to rebind
one that has started — so switching projects mid-conversation starts a new
one. `/new` inside a project starts another conversation in the same project.
`/conversations` badges project conversations with `⌂ <name>`, and opening
one rebinds automatically.

`/project shared` lists the conversations members shared with the project,
newest first, with who shared it and their note. Enter reads one (a read-only
snapshot from when it was shared); Enter again continues it as your own
conversation, a copy in the same project that you can keep talking in.

Managing a project (members, instructions, files, memory, schedules) stays in
the web app; the terminal is for working inside one.

### Agents

`/agent` lists the agents you made, those shared with you, and those you or
your role pinned from the store — the same set the web app's `@` menu offers.
Choosing one sends new conversations to it (its instructions, model, tools and
knowledge apply) and the status bar shows `@ <name>`; `/agent grader` binds by
name, `/agent info` shows its model and conversation starters, `/agent off`
stops. An agent and a project are either/or: choosing one leaves the other.
Opening a conversation you had with an agent rebinds to it. Browsing the store
and building agents stay in the web app.

### Skills and modes

Skills are opt-in, unlike tools: `/skills` lists every skill you can reach
with its `/slug`, and only the ones you switch on go with a turn. The choice
is saved and follows you into the web app. To make the agent use one, name it
in the message — `/xlsx total the NET column`, or `…using /xlsx` mid-sentence —
the same rule as the web composer, so paths like `src/xlsx/` stay prose.
Enabled skills appear at the end of the `/` menu; choosing one completes
`/slug ` for you to finish the sentence. A command always wins over a skill
with the same name. Agents and projects bring their own skills.

`/mode` sets the conversation mode, a named system prompt added to the
agent's instructions (Socratic, Brief, whatever your deployment defines). It
applies from the next turn, shows as `mode: <name>` in the status bar, and is
remembered by the conversation, so reopening it restores the mode.
`/mode off` clears it. Agents and projects ignore modes; their own
instructions govern.

`/effort` is the one sampling knob, as in the web app: some models let you
choose how hard they think (`low`, `medium`, `high`, …; the levels are the
administrator's). `/effort` shows the choice for the current model,
`/effort high` sets it, `/effort off` returns to the default. The choice is
remembered per model for this run and shows as `effort: <level>` in the
status bar. Temperature and the like are governed by the administrator per
model and are not user-tunable here or in the web app.

### Local tools

```toml
local_tools = false   # never offer the agent tools that run on this machine
```

Also `--no-local-tools` for one run, or `AGENTCORE_LOCAL_TOOLS=false`, or
`/tools local off` for the rest of a session. On by default: every call is
shown and approved before it runs, and the output the agent sees is capped
(6 000 characters, 60-second timeout, 64 KB reads).

The agent gets five: `workspace_info`, `run_command`, `read_file`,
`list_directory` and `write_file`. `workspace_info` is how "fix the failing
test" works without you naming a file: it tells the agent the directory you
started in, the git root, branch and upstream, which files have uncommitted
changes, the last three commits, and which project files are present
(`pyproject.toml`, `package.json`, …). Names only, never file contents, and it
runs `git` directly rather than through a shell. Press `a` at its prompt once
and it stops asking for the session.

### Startup banner

The banner runs once per installed version. Which version was last shown is
recorded in a state file, kept separate from the config file so launching the
client never rewrites something you hand-edit:

| OS | Path |
|---|---|
| Linux | `~/.local/state/aps-tui/state.json` |
| macOS | `~/Library/Application Support/aps-tui/state.json` |
| Windows | `%LOCALAPPDATA%\aps-tui\state.json` |

| Control | Effect |
|---|---|
| `--banner` | Replay it now, even if already seen for this version |
| `--no-banner` | Skip it for this run |
| `banner = false` | Never show it |
| `AGENTCORE_BANNER=0` | Same, via the environment |
| `TEXTUAL_ANIMATIONS=none` | Show the static frame, no motion |

Any key or click skips it, and it never blocks startup — the composer is focused
and ready underneath while it plays. If the state file cannot be written (a
read-only home, for instance) the only consequence is that the banner replays.

## Troubleshooting

**"API key was rejected" (401).** Keys expire after 90 days, and creating a new
key revokes the old one. Mint a fresh key and run `aps-tui login` again.

**"Your account is not permitted to use ..." (403).** RBAC is enforced
server-side against your role's model grants. Use `/model` to pick another model,
or ask an administrator to grant your role access.

**"Rate limit or quota exceeded" (429).** The endpoint allows 60 requests per
minute per key. This is also what an exhausted cost quota looks like.

**No keyring on this host.** Nothing to fix: credentials go to an encrypted
file instead (see [Where credentials are stored](#where-credentials-are-stored)).
Without a terminal to type the passphrase into, as in CI, use
`AGENTCORE_API_KEY`, which needs no store.

**"That passphrase does not open the credential file."** Three wrong attempts
end the run. A forgotten passphrase cannot be recovered: delete
`~/.local/share/aps-tui/credentials.enc` and sign in again.

**A long answer looks like it stopped mid-sentence.** Check the log: if
`stream end ... text_chars=N` and `turn rendered chars=N` agree, the text all
arrived and the problem is layout, not the model. The transcript only scrolls
when every widget between it and the text has `height: auto` — Textual
containers default to `height: 1fr`, which makes messages fill the viewport and
clips anything past one screenful. The app logs `CLIPPED` when it detects this.
If instead the log shows `message_stop reason=max_tokens`, the model really did
stop early; raise `max_tokens`.

**`shift+enter` sends instead of inserting a newline.** Your terminal does not
implement the Kitty keyboard protocol. Use `Alt+Enter` or `Ctrl+O`.

## Logging

A full-screen TUI owns stdout, so all diagnostics go to a rotating file
(1 MB × 3 backups).

| OS | Default log path |
|---|---|
| Linux | `~/.local/state/aps-tui/log/aps-tui.log` |
| macOS | `~/Library/Logs/aps-tui/aps-tui.log` |
| Windows | `%LOCALAPPDATA%\aps-tui\Logs\aps-tui.log` |

`aps-tui status` prints the active path. Controls:

```bash
aps-tui --log-level DEBUG          # per-event SSE tracing
aps-tui --log-file /tmp/tui.log    # or AGENTCORE_LOG_FILE
AGENTCORE_LOG_LEVEL=DEBUG aps-tui
```

**Prompts and model output are not logged** unless you opt in with
`AGENTCORE_LOG_CONTENT=1`. Lengths and counts always are. The API key is never
logged at any level.

A healthy turn at INFO looks like this — enough to tell a server problem from a
rendering problem without reproducing anything:

```
INFO aps_tui.app              turn start model=...claude-haiku-4-5... history_turns=0 prompt_chars=86
INFO aps_tui.client.converse  stream start model=... turns=1 prompt_chars=86 max_tokens=4096 url=...
INFO aps_tui.client.converse  message_stop reason=end_turn
INFO aps_tui.client.converse  usage input=24 output=171 cache_read=None cache_write=None
INFO aps_tui.client.converse  stream end model=... elapsed=3.43s text_chars=359 events={'TextDelta': 25, ...}
INFO aps_tui.app              turn rendered chars=359 reasoning=0 viewport_h=17 content_h=29 max_scroll_y=12 scroll_y=12
```

Reading it:

- `text_chars` on `stream end` vs `chars` on `turn rendered` — if these agree, the
  server sent everything and any missing text is a *rendering* problem.
- `message_stop reason=max_tokens` means the model hit the token ceiling; raise
  `max_tokens` in the config file.
- `content_h` > `viewport_h` with `max_scroll_y=0` logs an explicit
  `CLIPPED` error. That combination means message widgets are not sizing to
  their content, so text below the fold is unreachable — see the note in
  `app.tcss` about `height: auto`.

## Running against a local app-api

This is the normal development loop: app-api on your machine, the TUI pointed at
it. Scripts live in `scripts/local-dev/` and all run **inside the dev container**.

One thing to understand first: a local app-api is *not* self-contained. There is
no local-DynamoDB or localstack support, so it reads and writes the real
DynamoDB tables of a deployed environment and calls real Bedrock. "Local" means
the process is local; the data plane is not. You therefore need AWS credentials
and a deployed environment to borrow tables from.

### One-time setup

**1. Credentials in the container.** Use a named volume so the SSO session
survives container recreation and never lands on disk in the repo:

```bash
docker volume create agentcore-aws
docker run -d --name agentcore-dev \
  --memory=4g --memory-swap=4g --cpus=4 --pids-limit=4096 \
  -v "$(pwd)":/workspace -v agentcore-aws:/home/dev/.aws \
  -w /workspace agentcore-devcontainer:latest sleep infinity

docker exec -it agentcore-dev aws configure sso     # or: aws sso login --profile <p>
```

**2. Generate `backend/src/.env`.** The authoritative source for table names is
the deployed task definition — don't hand-write them:

```bash
docker exec agentcore-dev bash -lc '
aws ecs describe-task-definition --task-definition <prefix>-app-api-task \
  --query "taskDefinition.containerDefinitions[0].environment[].[name,value]" \
  --output text | awk -F"\t" "{print \$1 \"=\" \$2}"' > backend/src/.env
```

Then add the local-dev overrides at the top (and remove the deployed
`CORS_ORIGINS`, which is not localhost):

```bash
AWS_PROFILE=<your-sso-profile>
CORS_ORIGINS=http://localhost:4200,http://127.0.0.1:4200,http://localhost:8000,http://127.0.0.1:8000
SKIP_AUTH=true
SKIP_AUTH_USER_ID=<an-existing-user-sub-with-model-grants>
SKIP_AUTH_EMAIL=<that-user-email>
SKIP_AUTH_ROLES=system_admin
```

`backend/src/.env` is gitignored (`backend/src/.gitignore`).

### The loop

```bash
# 1. app-api on 127.0.0.1:8000
docker exec -d agentcore-dev bash -lc 'scripts/local-dev/start-app-api.sh'

# 2. mirror the environment's enabled models into the TUI config
docker exec agentcore-dev bash -lc 'scripts/local-dev/sync-models.sh'

# 3. mint an API key (needs SKIP_AUTH=true; revokes that user's previous key)
docker exec agentcore-dev bash -lc 'scripts/local-dev/mint-api-key.sh'

# 4. chat  (run this ON THE HOST — it wraps docker exec for you)
scripts/local-dev/tui.sh

# non-interactive check
scripts/local-dev/tui.sh status
```

Use `scripts/local-dev/tui.sh` rather than a bare `docker exec -it`. It remaps
Docker's detach key sequence, which otherwise collides with the app's own key
bindings. See [Key bindings](#key-bindings).

### How the key is minted without a browser

`/chat/api-converse` requires a genuine API key — it validates against the
api-keys table and then loads the owner's profile from the users table, failing
closed with 401 if there is no profile row. There is no bypass on that path.

But `POST /auth/api-keys` is a *session* route, and `SKIP_AUTH=true` makes
session dependencies return a fake admin whose identity is `SKIP_AUTH_USER_ID`
(`apis/shared/auth/dependencies.py`). So the local backend mints a real key for
that user, and the TUI then authenticates exactly as it would in production —
same RBAC, same quotas, same cost attribution.

Point `SKIP_AUTH_USER_ID` at an **existing** user who has model grants (a role
carrying `MODEL_GRANT#*`, e.g. `system_admin`). That avoids inventing synthetic
user rows in a shared environment. Check first whether that user already has an
API key, because minting revokes it.

### Security properties of this setup

`SKIP_AUTH=true` turns every session route into an unauthenticated admin
surface, against a *shared* environment's real data. Two guards keep that
contained, and you should not defeat either:

- app-api refuses to boot unless every `CORS_ORIGINS` entry is a localhost URL.
- `scripts/local-dev/start-app-api.sh` binds `127.0.0.1` and refuses a
  non-loopback `APP_API_HOST` while `SKIP_AUTH=true`. Note `main.py` hardcodes
  `0.0.0.0` when run as `python main.py`, so prefer the script — and do not
  publish port 8000 from the container.

Costs and quota consumption land on whichever user `SKIP_AUTH_USER_ID` names.

## Development

All commands run inside the project dev container. Note there is no bare
`python` on that image — everything goes through `uv run`.

```bash
cd tui
uv sync --extra dev

uv run pytest -q                 # 133 tests, no network required
uv run ruff check src tests
uv run black --check src tests
uv run mypy src
```

Tests drive the client through `httpx.MockTransport` and the app through
Textual's `run_test()` pilot, so the suite never opens a socket and needs no
deployed backend. Two tests assert against an exported frame, which also proves
`app.tcss` parses.

For live debugging, Textual's devtools console is useful:

```bash
uvx textual-dev console          # in one pane
uv run textual run --dev aps_tui.app:ChatApp    # in another
```

### Layout

```
tui/
├── pyproject.toml               # deps, pins, console script
└── src/aps_tui/
    ├── cli.py                   # argparse entrypoint: chat, -p, login, logout, status
    ├── config.py                # config file + env + credential-store resolution
    ├── credentials.py           # which credential is held, and what it can reach
    ├── update.py                # newer-release check and the /update install command
    ├── keyring_store.py         # credential access (OS keyring or encrypted file) + app identity
    ├── credential_file.py       # the passphrase-encrypted store for hosts with no keyring
    ├── state.py                 # local bookkeeping the client writes (banner version)
    ├── conversation.py          # domain: Message + ConversationStore
    ├── turn.py                  # one in-flight turn, behind a TurnSink protocol
    ├── pipe.py                  # pipe mode: one turn to stdout through a TurnSink, no app
    ├── usage.py                 # token counts, shared by wire/domain/view
    ├── errors.py                # typed errors, each with an actionable hint
    ├── app.py                   # quit binding, screen stack, startup
    ├── commands.py              # the slash-command registry (popup, /help, dispatch)
    ├── app.tcss                 # stylesheet
    ├── client/
    │   ├── endpoints.py         # every app-api URL
    │   ├── auth.py              # AuthProvider: ApiKeyAuth / BearerAuth / NoAuth
    │   ├── converse.py          # api-converse transport + payload shape
    │   └── events.py            # api-converse SSE dialect + turn accumulator
    ├── screens/
    │   ├── chat.py              # the chat screen (implements TurnSink)
    │   ├── model_picker.py
    │   └── splash.py            # startup banner (art lives in module constants)
    └── widgets/                 # transcript messages, composer, status bar
```

### How it fits together

Four layers, each testable without the one above it:

```
screens/  ── view. Implements TurnSink; owns no conversation state.
turn.py   ── one in-flight turn. Event dispatch is a registry, not a match.
client/   ── transport. endpoints + auth are separate from any one endpoint.
conversation.py, usage.py, credentials.py ── domain. No Textual, no httpx.
```

Rules worth keeping as this grows:

- **State does not live on the App.** `ConversationStore` is App-owned and passed
  to screens, so a conversation list and the chat screen read one conversation
  rather than two copies.
- **A new feature area is a new `Screen`**, sharing the store — not more widgets
  on the App. `app.py` stays at wiring size.
- **A second endpoint is a module in `client/`** pairing its payload shape with
  its event dialect. `events.py` is the api-converse dialect; the agent stream is
  a *sibling* dialect, not an extension of it — it has roughly 35 event types to
  api-converse's 11.
- **Ask `credential_source`, never `api_key`,** to decide what the client can do.
  `Config.can(Capability.SESSIONS)` exists so the UI can disable a feature rather
  than issue a request that is certain to 401.


The version is kept in step with the monorepo `VERSION` file by
`scripts/common/sync-version.sh`.

## Roadmap

Every rich surface on app-api — the tool-using agent (`POST /chat/stream`),
sessions, the tool catalogue, cost dashboards, assistants — is authenticated with
a platform session, not an API key. `login --sso` obtains one, and the chat
interface now uses it:

- ✅ **The real agent**, with tools, MCP servers, and memory. Sign in and chat;
  tool calls appear in the transcript as they run, and the conversation continues
  across turns because history lives on the server rather than in the request.
- ✅ **Conversations shared with the web app** — same session id, same memory.
- Model discovery via `GET /models` instead of a hand-maintained list
- A tool picker, so `enabled_tools` is yours to choose rather than always "all"
- A conversation-list screen, now that `/sessions` is reachable
- Cost and quota dashboards in the terminal
