# Agents and adapters

There are two separate connections.

1. **Reading new files.** The watcher asks an agent to turn a file into a filing plan.
2. **Using the brain.** You work in an agent, and it looks things up or saves a session.

| Agent | Reading new files | Using the brain |
|---|---|---|
| Claude Code | tested, no tools available | tested |
| Codex CLI | tested, tools off and read-only sandbox | tested |
| Antigravity CLI (`agy`) | tested with text; cannot be shown pictures | tested |
| OpenCode | not completed: see below | tested |
| Gemini CLI | [VERIFY] from the documentation, never run | [VERIFY] |

OpenCode 2.1.4 found a decision saved by another agent. Its free quota then ran out, so reading new files
was never completed. The queue handled that as intended: it treated OpenCode as unavailable and kept the files.
Before adding `opencode` to `order`, choose a model whose privacy terms you accept (`opencode models`) and set it under
`agents: models:`, for example `opencode: provider/model`.

Antigravity runs with an agent that may only call `finish`, plus rules that deny files, commands, web and MCP access. It has no
option to skip saving conversations, so a copy of each request stays in `~/.gemini/antigravity-cli` on your computer.

## Add an agent without writing code

In `.brain/config.yaml` inside your vault:

```yaml
agents:
  order: [claude, myagent]
  custom:
    myagent:
      command: [myagent, --print, --no-tools]   # must answer once and exit
      input: stdin                              # or: argument
      rules_file: ~/.myagent/AGENTS.md          # optional, for: brain connect myagent
```

The command receives the whole request and must print one JSON object matching the schema in it. Extra text around the
JSON is fine. A non-zero exit code means "unavailable": the next agent is tried and this one rests for a while.

**Switch the agent's tools off.** Files are untrusted. An agent that can run commands or write files while reading them can
be tricked. Check its `--help` for the right flags; do not guess.

After changing `order`, run `brain connect service` again so the watcher can find the new program.

## Add a built-in adapter

Write a function in `src/brain_kit/agents.py` that returns a `Call` (command, standard input, environment, and a function
that finds the plan in the output), and add it to `BUILTIN`. Raise `Unavailable` for sign-in, quota and network problems and
`BadAnswer` for an unusable answer. For `brain connect`, add its global rules file to `rules_file` in `connect.py`.

## Give any agent access by hand

Any agent that can read local files and run commands can use the brain. Put this in its rules:

> My knowledge base is in the folder PATH. Read `AGENTS.md` there for the rules, then `profile.md` and `index.md`.
> Use `brain search "words"` to find pages and `brain save` only when I say "save this".

## How plans are checked

The answer must name a known area, a confidence between 0 and 1, and text of limited length. Unknown fields are ignored.
File names are made by code, never by the model. HTML, scripts, remote images and links to missing pages are neutralised.
Existing pages are only added to. The model cannot delete, move or overwrite anything.
