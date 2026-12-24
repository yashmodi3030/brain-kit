"""Adapters: how to ask each agent CLI for a plan, with every tool switched off.

Each adapter returns the command, stdin and extra environment, plus a function that
finds the JSON plan in the output. See docs/ADAPTERS.md to add your own.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


class Unavailable(Exception):
    """The agent is missing, signed out, out of quota, offline or timed out: try another."""


class BadAnswer(Exception):
    """The agent answered, but not with a usable plan."""


@dataclass
class Call:
    cmd: list[str]
    stdin: str = ""
    env: dict = field(default_factory=dict)
    read: object = None  # function(stdout, returncode) -> dict


def find_json(text: str) -> dict:
    """The first complete JSON object in free text."""
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text or ""):
        try:
            value, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise BadAnswer("no JSON object in the answer")


# ---------- built-in adapters ----------
def claude(prompt, schema, images, model, work) -> Call:
    content = [{"type": "text", "text": prompt}]
    for img in images:
        data = base64.b64encode(Path(img).read_bytes()).decode()
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    # --safe-mode: no hooks, plugins, skills or CLAUDE.md. --tools "": no tools at all.
    cmd = ["claude", "-p", "--safe-mode", "--strict-mcp-config", "--tools", "", "--disable-slash-commands",
           "--no-session-persistence", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
           "--json-schema", json.dumps(schema)]
    if model:
        cmd += ["--model", model]

    def read(out, code):
        result = None
        for line in out.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                result = event
        if not result:
            raise Unavailable(out.strip()[-300:] or f"stopped with code {code}")
        if isinstance(result.get("structured_output"), dict):
            return result["structured_output"]
        if result.get("is_error"):
            raise Unavailable(str(result.get("result") or result.get("subtype"))[:300])
        return find_json(str(result.get("result")))

    msg = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
    return Call(cmd, msg, {}, read)


CODEX_OFF = ["shell_tool", "unified_exec", "code_mode_host", "view_image", "apps", "plugins", "remote_plugin",
             "multi_agent", "browser_use", "computer_use", "image_generation", "hooks", "goals"]


def codex(prompt, schema, images, model, work) -> Call:
    (work / "schema.json").write_text(json.dumps(schema))
    answer = work / "answer.json"
    cmd = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
           "--sandbox", "read-only", "-c", 'web_search="disabled"', "--color", "never"]
    for feature in CODEX_OFF:
        cmd += ["--disable", feature]
    cmd += ["--output-schema", str(work / "schema.json"), "--output-last-message", str(answer)]
    if model:
        cmd += ["--model", model]
    for img in images:
        cmd += ["--image", str(img)]
    cmd.append("-")

    def read(out, code):
        if code or not answer.exists():
            errors = [x for x in out.splitlines() if "error" in x.lower()]
            raise Unavailable((errors or [out.strip()[-300:] or f"stopped with code {code}"])[-1][:300])
        return find_json(answer.read_text("utf-8"))
    return Call(cmd, prompt, {}, read)


def gemini(prompt, schema, images, model, work) -> Call:
    # [VERIFY] Written from the official docs; not yet run against a real Gemini CLI. Text only.
    (work / "deny.toml").write_text('[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 999\n')
    (work / "settings.json").write_text(json.dumps({"adminPolicyPaths": [str(work / "deny.toml")]}))
    cmd = ["gemini", "--output-format", "json", "-p", "Answer the request given on standard input."]
    if model:
        cmd += ["--model", model]

    def read(out, code):
        try:
            data = find_json(out)
        except BadAnswer:
            raise Unavailable(out.strip()[-300:] or f"stopped with code {code}")
        if code or data.get("error"):
            raise Unavailable(str(data.get("error"))[:300])
        return find_json(str(data.get("response")))
    return Call(cmd, prompt, {"GEMINI_CLI_SYSTEM_SETTINGS_PATH": str(work / "settings.json")}, read)


def opencode(prompt, schema, images, model, work) -> Call:
    if len(prompt.encode()) > 120_000:  # one command-line argument may not exceed 128 KB on Linux
        raise BadAnswer("document too long for opencode")
    cmd = ["opencode", "run", "--standalone", "--format", "json"]
    if model:
        cmd += ["--model", model]
    for img in images:
        cmd += ["--file", str(img)]
    cmd.append(prompt)
    deny = {"permissions": [{"action": "*", "resource": "*", "effect": "deny"}]}

    def read(out, code):
        text = []
        for line in out.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "error":
                err = event.get("error") or {}
                raise Unavailable(str(err.get("message") or err)[:300])
            part = event.get("part")
            if event.get("type") == "text" and isinstance(part, dict):
                text.append(str(part.get("text", "")))
        if code or not text:
            raise Unavailable(out.strip()[-300:] or f"stopped with code {code}")
        return find_json("".join(text))
    return Call(cmd, "", {"OPENCODE_CONFIG_CONTENT": json.dumps(deny)}, read)


AGY_AGENT = """---
name: brain-librarian
description: Returns a filing plan
tools: [finish]
---
Answer the request directly. You have no other tools.
"""


def agy(prompt, schema, images, model, work) -> Call:
    """Google Antigravity CLI. Text only: its headless mode does not accept pictures."""
    # Two locks: an agent that may only call "finish", and rules that deny everything else.
    folder = work.parent / "empty"  # the folder the agent runs in
    (folder / ".agents" / "agents").mkdir(parents=True)
    (folder / ".agents" / "agents" / "brain-librarian.md").write_text(AGY_AGENT)
    deny = [f"{a}(*)" for a in ("read_file", "write_file", "command", "read_url", "execute_url", "download_url", "mcp")]
    settings = {"trustedWorkspaces": [str(folder)], "permissions": {"deny": deny}}
    (work / "schema.json").write_text(json.dumps(schema))
    cmd = ["agy", "--input-format", "stream-json", "--output-format", "stream-json", "--agent", "brain-librarian",
           "--no-server", "--disable-slash-commands", "--settings", json.dumps(settings),
           "--json-schema", str(work / "schema.json")]
    if model:
        cmd += ["--model", model]

    def read(out, code):
        result = None
        for line in out.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("event") == "result":
                result = event.get("result") or {}
        if result is None or code or result.get("error") or result.get("status") != "SUCCESS":
            raise Unavailable(str((result or {}).get("error") or out.strip()[-300:] or f"stopped with code {code}")[:300])
        if isinstance(result.get("structured_output"), dict):
            return result["structured_output"]
        return find_json(str(result.get("response")))
    return Call(cmd, json.dumps({"event": "user", "message": {"content": prompt}}) + "\n", {}, read)


BUILTIN = {"claude": claude, "codex": codex, "agy": agy, "gemini": gemini, "opencode": opencode}
TEXT_ONLY = {"agy", "gemini"}  # cannot be shown pictures


def custom(spec: dict):
    """An adapter made from settings: {command: [...], input: stdin|argument}."""
    def adapter(prompt, schema, images, model, work) -> Call:
        cmd = [str(c) for c in spec["command"]]
        as_arg = spec.get("input", "stdin") == "argument"

        def read(out, code):
            if code:
                raise Unavailable(out.strip()[-300:] or f"stopped with code {code}")
            return find_json(out)
        return Call(cmd + [prompt] if as_arg else cmd, "" if as_arg else prompt, {}, read)
    return adapter


def adapters(cfg: dict) -> dict:
    out = dict(BUILTIN)
    for name, spec in (cfg["agents"].get("custom") or {}).items():
        out[name] = custom(spec)
    return out


def program(name: str, cfg: dict) -> str:
    spec = (cfg["agents"].get("custom") or {}).get(name)
    return str(spec["command"][0]) if spec else name


def is_installed(name: str, cfg: dict) -> bool:
    return name in adapters(cfg) and shutil.which(program(name, cfg)) is not None


def ask(name: str, prompt: str, schema: dict, images: list[str], cfg: dict) -> dict:
    """Run one agent in an empty folder and return its (unchecked) plan."""
    if not is_installed(name, cfg):
        raise Unavailable("not installed")
    with tempfile.TemporaryDirectory(prefix="brain-ask-") as tmp:
        work, empty = Path(tmp) / "work", Path(tmp) / "empty"
        work.mkdir()
        empty.mkdir()
        call = adapters(cfg)[name](prompt, schema, images, cfg["agents"]["models"].get(name), work)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BRAIN_", "CLAUDECODE", "CLAUDE_CODE_"))}
        p = subprocess.Popen(call.cmd, cwd=empty, env=env | call.env, text=True, encoding="utf-8", errors="replace",
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
        try:
            out, err = p.communicate(call.stdin, timeout=cfg["agents"]["timeout_seconds"])
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.communicate()
            raise Unavailable("no answer in time")
        return call.read(out if out.strip() else err, p.returncode)
