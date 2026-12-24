import json
import os
import sys
from pathlib import Path

import pytest

FAKE = r'''
import json, os, re, sys
ctl = os.path.join(os.path.dirname(os.path.abspath(__file__)), "control.json")
c = json.load(open(ctl))
prompt = sys.stdin.read()
open(ctl + ".prompts", "a").write(prompt + "\n@@@@\n")
if c.get("fail"):
    print(c["fail"]); sys.exit(1)
if c.get("raw") is not None:
    print(c["raw"]); sys.exit(0)
name = re.search(r"^File name: (.*)$", prompt, re.M).group(1)
plan = {"area": "study", "confidence": 0.9, "reason": "fits", "title": "Notes on " + os.path.splitext(name)[0],
        "summary": "A summary of " + name, "tags": ["test"], "body": "## About\n\nBody text.", "key_points": ["One fact"],
        "related": [], "pages": [], "contradictions": []}
plan.update(c.get("plan", {}))
plan.update(c.get("by_name", {}).get(name, {}))
print("Here is the plan:\n" + json.dumps(plan))
'''


class World:
    def __init__(self, root: Path):
        from brain_kit.config import Brain
        from brain_kit.state import State
        from brain_kit.vault import init_vault
        self.root = root
        (root / "fake.py").write_text(FAKE)
        self.control()
        self.brain = Brain(root / "My Vault")
        self.st = State(self.brain)
        init_vault(self.brain, self.st)
        cfg = self.brain.config_path
        text = cfg.read_text().replace("order: [claude, codex, gemini]", "order: [fake]").replace(
            "custom: {}", "custom: {fake: {command: [%s, %s]}}" % (json.dumps(sys.executable), json.dumps(str(root / "fake.py"))))
        cfg.write_text(text.replace("settle_seconds: 3", "settle_seconds: 0"))
        self.brain.reload()

    @property
    def v(self):
        return self.brain.vault

    def control(self, **kw):
        (self.root / "control.json").write_text(json.dumps(kw))

    def prompts(self):
        p = self.root / "control.json.prompts"
        return p.read_text() if p.exists() else ""

    def drop(self, name, data=b"some text to file\n"):
        p = self.brain.inbox / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)
        return p

    def run(self):
        from brain_kit.watch import watch
        watch(self.brain, once=True)

    def item(self, name):
        return [i for i in self.st.find(name=name)][-1]

    def cli(self, *args):
        from brain_kit.cli import main
        return main(["--vault", str(self.v), *args])

    def tree(self, skip=("log.md",)):
        out = {}
        for p in self.v.rglob("*"):
            rel = p.relative_to(self.v)
            if p.is_file() and rel.parts[0] != ".git" and str(rel) not in skip:
                out[str(rel)] = p.read_bytes()
        return out


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for k in list(os.environ):
        if k.startswith(("BRAIN_", "XDG_CONFIG", "XDG_STATE", "CODEX_HOME", "CLAUDE_CONFIG")):
            monkeypatch.delenv(k)
    monkeypatch.setenv("HOME", str(home))
    return World(tmp_path)
