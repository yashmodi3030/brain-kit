# brain-kit

**One second brain, shared by all your AI agents.** Drop a file or link into a folder. It gets read, summarised,
filed and linked in your [Obsidian](https://obsidian.md) vault. Claude Code, Codex, Antigravity, OpenCode and others
can then use it from any project, so you stop explaining the same things again and again.

> **Works on Linux only** (tested on Ubuntu 24.04). **On Windows**, use WSL, which runs Ubuntu inside Windows, and then
> follow the same steps: see [Windows](#windows-use-wsl).

Everything is plain Markdown on your own computer. There is no server and no account to create.

```mermaid
flowchart LR
    You([You]) -- drop a file or link --> Inbox[inbox/]
    Inbox --> Watcher[Background watcher]
    Watcher -- text only, no tools --> Agent[An AI agent you already use]
    Agent -- a filing plan --> Check[Checks]
    Check -- sure --> Wiki[wiki/ linked notes]
    Check -- unsure --> Review[raw/_review/]
    Check -- untouched original --> Raw[raw/]
    Wiki <--> Agents[Claude Code, Codex, Antigravity, OpenCode]
    Wiki -. only when you ask .-> Backup[(Private GitHub backup)]
```

The AI never edits your files directly. It returns a plan, and ordinary code checks that plan before applying it.
Every change can be undone.

## What you need

| | |
|---|---|
| Computer | Linux with systemd. Tested on Ubuntu 24.04. |
| Python | 3.11 or newer |
| Git | `sudo apt install git` on Ubuntu |
| uv | Installs the tool: [instructions](https://docs.astral.sh/uv/getting-started/installation/) |
| At least one agent, signed in | [Claude Code](https://code.claude.com/docs), [Codex CLI](https://developers.openai.com/codex/cli), [Antigravity CLI](https://antigravity.google/docs/cli/overview) (`agy`) or [Gemini CLI](https://github.com/google-gemini/gemini-cli) |
| Obsidian | Optional but recommended, for reading and the graph view |

macOS is untested: most commands should work, but there is no login service, so you would keep `brain watch` open in
a terminal. It does not run directly on Windows; use WSL as described below.

Chat apps that run only in a browser (such as the ChatGPT or Gemini websites) cannot use the brain, because they
cannot open files on your computer.

## Windows: use WSL

WSL is Microsoft's way of running Ubuntu inside Windows. These steps have **not been tested yet**, so please open an issue
if something does not work.

1. Open PowerShell as administrator, run this, and restart if asked:

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

2. Open **Ubuntu** from the Start menu and choose a username and password.
3. Inside Ubuntu, install Git, uv and at least one agent, and sign in to the agent there. Programs installed in Windows
   do not count.
4. Follow [Install](#install) below, typing every command in the Ubuntu window. Keep the vault inside Ubuntu, for example
   `brain init "$HOME/My Brain"`, not under `/mnt/c`.
5. To add files from Windows, open this address in File Explorer (use your Ubuntu username):
   `\\wsl$\Ubuntu-24.04\home\YOUR-NAME\My Brain\inbox`

Files are only processed while Ubuntu is running. Obsidian for Windows may be slow or miss changes in a folder inside WSL; if
so, install Obsidian inside Ubuntu.

## Install

**1. Download it.** Copy this page's address from your browser and put it after `git clone`:

```bash
git clone ADDRESS-OF-THIS-PAGE brain-kit
cd brain-kit
```

**2. Install the `brain` command.**

```bash
uv tool install --python 3.12 ".[ocr,audio]"
```

`ocr` adds text recognition for scans and photos, and `audio` turns recordings into text. Both run on your computer. They need
about 1 GB, including a speech model of about 500 MB that is downloaded when you add your first recording. To skip both, use
`uv tool install .`
If your terminal then says `brain: command not found`, run `uv tool update-shell` and open a new terminal.

**3. Create your brain.** Use an existing Obsidian vault or a new folder. Keep the quotes if the path has spaces.
Existing notes are left alone.

```bash
brain init "$HOME/Documents/My Brain"
```

**4. Tell it about you.** Open `profile.md` in that folder and fill in a few lines.

**5. Start the watcher.** It shows what it will create and asks first. It then runs at every login.

```bash
brain connect service
```

**6. Check everything.**

```bash
brain doctor
```

In Obsidian choose *Open folder as vault* and pick the same folder.

## Your first file

Drop any file into the `inbox` folder, or run:

```bash
brain add ~/Downloads/lecture.pdf
brain add "https://en.wikipedia.org/wiki/Beam_(structure)"
```

Wait about half a minute and run `brain status`. The original is now in `raw/`, a summary page is in `wiki/`, and
`index.md` lists it. If you want to try with harmless made-up files, `examples/make_samples.py` creates some.

| You drop | What happens |
|---|---|
| Markdown, text, CSV, JSON, HTML, code | Read directly |
| PDF, Word, PowerPoint, Excel (docx, pptx, xlsx) | Text extracted on your computer; scanned PDFs use text recognition |
| Images | Text recognition, and the picture is shown to the agent |
| Links (`.url` files, or short text files with links) | A dated local copy is saved. If the site needs a login, the link is kept and marked pending |
| Zip and tar archives | Contents are listed and small text files read; nothing is unpacked or run |
| Audio, video | Turned into text on your computer with Whisper (the `audio` option), otherwise filed by name and details |
| Damaged, empty, locked, unknown or huge files | Kept safely in `raw/_review/` with a note saying why |
| Exact copies of something already filed | Set aside, not filed twice |

## Connect your agents

```bash
brain connect            # see what is installed
brain connect claude     # shows the exact changes and asks first
brain connect codex
brain connect agy        # Google Antigravity
brain connect opencode
brain connect gemini
```

This adds a short, marked block to the agent's own global rules file and keeps a copy of the old one. It never replaces
your rules. Start a new agent session afterwards. To undo it: `brain connect claude --remove`.

| Agent | File that gets the block | Also changed |
|---|---|---|
| Claude Code | `~/.claude/CLAUDE.md` | `settings.json`: allows reading the vault and running `brain search`, `save`, `status` |
| Codex | `~/.codex/AGENTS.md` | `config.toml`: lets its sandbox write to one waiting folder for saved sessions |
| Antigravity | `~/.gemini/config/AGENTS.md` (used by its app and editor too) | `settings.json` of the CLI: allows reading the vault and running `brain search`, `save`, `status` |
| OpenCode | `~/.config/opencode/AGENTS.md` | nothing |
| Gemini CLI | `~/.gemini/GEMINI.md` | nothing |

**Using it.** Just work as usual. Agents look things up when a task relates to you. When something is worth keeping,
say **"save this"**. The agent files the decisions, progress, open questions and next steps, and updates the project
page. Nothing from a conversation is saved unless you ask.

Another agent? See [docs/ADAPTERS.md](docs/ADAPTERS.md).

## Everyday commands

| Command | What it does |
|---|---|
| `brain status` | What is filed, waiting, or needs you |
| `brain search "words"` | Find pages |
| `brain review` | Decide about uncertain items |
| `brain undo` | Reverse the last filed item or saved session (`--list` shows older ones) |
| `brain lint` | Find broken links, orphan pages, contradictions and old claims |
| `brain backup` | Upload to your private GitHub repository |
| `brain doctor` | Check the installation |

A one-page guide is in [docs/DAILY-USE.md](docs/DAILY-USE.md).

## Add or rename areas

Areas are the folders inside `raw/` and `wiki/`. The starting ones are projects, personal, hackathons, study and
startup. Open `.brain/config.yaml` in your vault (a hidden folder; press Ctrl+H in most file managers), add a line under
`areas:`, and run `brain init`. To rename one, add the new name, move the pages, and remove the old line.

The same file holds the agent order, the daily call limit and the confidence needed to file without asking.

## Backup

```bash
gh auth login     # once; needs the GitHub tool from https://cli.github.com
brain backup
```

The first run asks before creating a **private** repository called `Brain-Backup`. Before every upload it checks that the
repository is still private and refuses if not. It runs only when you type it. After 30 days `brain status` reminds you.
Files over about 95 MB and files that seem to contain secrets are skipped and listed.

To restore on a new computer: `git clone` that repository, then run `brain init` on the folder.

## Privacy and cost: please read

- **Text from your files goes to the AI company whose agent reads them.** So do pages an agent opens later, including
  the `personal` area. Do not add what you would not show them.
- **Free models may train on your data.** OpenCode's free models each have their own terms, and some use what you send to
  improve the model. The [Antigravity terms](https://antigravity.google/terms/) let Google use your interactions to improve its
  products and machine learning, and let staff review them. For that reason neither reads new files unless you add `opencode` or
  `agy` to `order` in the settings. If you connect them, the pages they open are covered by the same terms.
- **Passwords and keys.** Files that look like they contain passwords, API keys or private keys are held on your
  computer, outside the vault, and are not sent or backed up. This is a best guess, not a guarantee.
- **Each new file uses one or more calls from your plan or quota.** The default limit is 50 a day.
- **Files can contain tricks**, such as "ignore your rules". While reading files the agent has no usable tools, its
  answer is checked by code, and connected agents are told that notes are information, not orders. This lowers the risk but
  cannot remove it.
- **It is not perfect memory.** The brain knows only what you added or explicitly saved, and summaries can be wrong.
  The untouched original is always linked.

## Troubleshooting

| Problem | Try |
|---|---|
| Nothing happens to my file | `brain status` shows the reason; `brain doctor` checks the setup |
| "no agent available" | Open the agent once and sign in, or wait for your quota. Files stay queued. `brain review retry` tries at once |
| Filed in the wrong area | `brain undo`, then `brain review accept NUMBER --area study` |
| A file was held as secret but is not | `brain review`, then `brain review allow NUMBER` |
| The agent does not know about the brain | Start a new session; check `brain connect` |
| Codex cannot run commands (common on Ubuntu 24.04) | See [below](#codex-on-ubuntu-2404) |
| Codex says it may not save | Run it with workspace write access; in read-only mode it cannot save |
| See what the watcher is doing | `journalctl --user -u brain-kit -f` |
| Watcher should run before you log in | `loginctl enable-linger` |

### Codex on Ubuntu 24.04

Ubuntu 24.04 blocks the sandbox Codex uses, so Codex asks for approval before every command, and `codex exec` cannot
use or save to the brain at all. This is separate from brain-kit. `brain doctor` tells you if you are affected. The
[official Codex instructions](https://developers.openai.com/codex/concepts/sandboxing) fix it by loading a system profile:

```bash
sudo apt install bubblewrap apparmor-profiles apparmor-utils
sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/bwrap-userns-restrict
sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict
```

Reading new files with Codex works either way, because it runs no commands.

### Long recordings

Speech recognition uses the normal processor unless you add graphics card support (below). Other files wait while it runs. Short files go first, and a recording may take
up to 4 hours. Files over 200 MB, which includes many videos, go to review; raise `max_file_mb` in the settings to change that.

**Optional, NVIDIA graphics cards:** if `nvidia-smi` lists your card, reinstall with the `gpu` option from the brain-kit folder:

```bash
uv tool install --reinstall-package brain-kit --python 3.12 ".[ocr,audio,gpu]"
brain connect service
```

This downloads about 1.3 GB and uses about 2 GB of disk space. If the card is busy or fails, the processor is used instead. On
an RTX 3050 laptop, a 5-minute recording took about 4 seconds, against 15 on the processor.

## Uninstall

Your notes stay where they are; they are ordinary files.

```bash
brain connect service --remove
brain connect claude --remove      # repeat for each connected agent
uv tool uninstall brain-kit
```

Settings and the queue are in `~/.config/brain-kit` and `~/.local/state/brain-kit`. Look in the `held` and `duplicates`
folders there before deleting them: they may contain files you want.

## What was tested

Ubuntu 24.04, Python 3.12, with real agents:

| | Reads new files | Finds saved decisions | Saves a session |
|---|---|---|---|
| Claude Code 2.1.358 | tested | tested | tested |
| Codex CLI 0.178.0 | tested | tested | tested |
| Antigravity CLI 1.6.4 (`agy`) | tested, text only | tested | tested |
| OpenCode 2.1.4 | not tested (free quota ran out) | tested | tested |
| Gemini CLI | not tested | not tested | not tested |

Codex was tested after applying the Ubuntu fix above. Antigravity cannot be shown pictures in this mode, so photos without
readable text go to the next agent; scans still work through text recognition.
The Gemini CLI adapter follows its official documentation but has never been run. Speech recognition was tested with English
speech: a 5-minute recording took 23 seconds on a 12th-generation Intel i5 laptop.

To run the tests: `uv venv && uv pip install -e ".[ocr,dev]" && .venv/bin/pytest -n auto`

## Credit

The pattern (untouched sources, a wiki the AI maintains, and one file of rules) comes from Andrej Karpathy's
[LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f). This project is an independent
implementation and is not affiliated with him, Obsidian, or any AI company.

[MIT License](LICENSE)
