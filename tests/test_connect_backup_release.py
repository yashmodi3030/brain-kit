import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import samples

from brain_kit.vault import git


@pytest.mark.parametrize("agent", ["claude", "codex", "agy", "opencode", "gemini"])
def test_connect_adds_a_block_and_remove_restores_the_file(world, agent):
    from brain_kit.connect import rules_file
    target = rules_file(world.brain, agent)
    target.parent.mkdir(parents=True)
    target.write_text("my rules\nno newline at end")
    extra = {"claude": ("settings.json", '{\n  "model": "x",\n  "permissions": {\n    "allow": [\n      "Bash(ls *)"\n    ]\n  }\n}\n'),
             "codex": ("config.toml", 'model = "x"\n\n[tools]\na = 1\n')}.get(agent)
    if extra:
        (target.parent / extra[0]).write_text(extra[1])
    assert world.cli("connect", agent) == 0          # not a terminal: shows the diff, changes nothing
    assert target.read_text() == "my rules\nno newline at end"
    assert world.cli("connect", agent, "--yes") == 0
    text = target.read_text()
    assert text.startswith("my rules\nno newline at end\n") and str(world.v) in text and "AGENTS.md" in text
    if agent == "claude":
        s = json.loads((target.parent / "settings.json").read_text())
        assert s["model"] == "x" and "Bash(ls *)" in s["permissions"]["allow"] and "Bash(brain save *)" in s["permissions"]["allow"]
    if agent == "agy":
        s = json.loads((Path(os.environ["HOME"]) / ".gemini/antigravity-cli/settings.json").read_text())
        assert "command(brain save)" in s["permissions"]["allow"] and f"read_file({world.v})" in s["permissions"]["allow"]
    if agent == "codex":
        c = tomllib.loads((target.parent / "config.toml").read_text())
        assert c["tools"] == {"a": 1} and c["sandbox_workspace_write"]["writable_roots"] == [str(world.brain.pending_saves)]
    world.cli("connect", agent, "--yes")
    assert target.read_text() == text                # connecting twice changes nothing
    assert list((world.brain.state / "config-backups").rglob(f"{agent}-*"))
    assert world.cli("connect", agent, "--remove", "--yes") == 0
    assert target.read_text().rstrip("\n") == "my rules\nno newline at end"
    if extra:
        assert (target.parent / extra[0]).read_text() == extra[1]


def test_connect_on_a_clean_computer_leaves_nothing_behind(world):
    for agent in ("claude", "codex", "agy", "opencode", "gemini"):
        world.cli("connect", agent, "--yes")
        world.cli("connect", agent, "--remove", "--yes")
    home = Path(os.environ["HOME"])
    assert [p for p in home.rglob("*") if p.is_file() and "brain-kit" not in str(p)] == []


FAKE_GH = """#!{py}
import json, os, sys
a, d = sys.argv[1:], os.path.dirname(os.path.abspath(__file__))
open(d + "/calls", "a").write(json.dumps(a) + "\\n")
vis = open(d + "/visibility").read()
if a[:2] == ["repo", "view"]:
    if vis == "none": sys.exit("GraphQL: Could not resolve to a Repository")
    print(json.dumps(dict(visibility=vis, nameWithOwner=a[2], url="https://github.com/" + a[2])))
elif a[:2] == ["repo", "create"]:
    assert "--private" in a
    open(d + "/visibility", "w").write("PRIVATE")
elif a[0] == "api": print("someone")
"""


@pytest.fixture
def github(world, tmp_path, monkeypatch):
    """A pretend `gh`, and a local folder standing in for github.com."""
    d = tmp_path / "bin"
    d.mkdir()
    (d / "gh").write_text(FAKE_GH.format(py=sys.executable))
    (d / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{d}:{os.environ['PATH']}")
    remote = tmp_path / "remote" / "someone" / "Brain-Backup.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    (Path(os.environ["HOME"]) / ".gitconfig").write_text(f'[url "{tmp_path}/remote/"]\n\tinsteadOf = https://github.com/\n')

    class G:
        def set(self, v): (d / "visibility").write_text(v)
        def calls(self): return (d / "calls").read_text() if (d / "calls").exists() else ""
        def uploaded(self): return subprocess.run(["git", "-C", str(remote), "log", "--oneline", "main"], capture_output=True, text=True).stdout
        def files(self): return subprocess.run(["git", "-C", str(remote), "ls-tree", "-r", "--name-only", "main"], capture_output=True, text=True).stdout
    return G()


def test_backup_only_on_command_and_only_to_private(world, github, monkeypatch, capsys):
    github.set("none")
    world.drop("a.txt")
    world.run()
    world.cli("status")
    assert github.calls() == "" and "never" in capsys.readouterr().out
    assert world.cli("backup") == 1 and "create" not in github.calls()   # creating needs a yes
    github.set("PUBLIC")
    assert world.cli("backup") == 1 and "not private" in capsys.readouterr().err and not github.uploaded()
    github.set("INTERNAL")
    assert world.cli("backup") == 1 and not github.uploaded()
    github.set("none")
    (world.v / "wiki/study/leak.md").write_text(samples.PW)
    assert world.cli("backup", "--create") == 0
    assert "raw/study/a.txt" in github.files() and "leak.md" not in github.files()
    assert "leak.md" in capsys.readouterr().out
    github.set("PUBLIC")                                                  # made public later
    before = github.uploaded()
    world.drop("b.txt", "more")
    world.run()
    assert world.cli("backup") == 1 and github.uploaded() == before
    from brain_kit.backup import backup_age
    import time
    world.st.set_meta("last_backup", time.time() - 31 * 86400)
    assert backup_age(world.brain, world.st)[1]


def test_backup_refuses_secrets_in_history(world, github):
    github.set("PRIVATE")
    p = world.v / "wiki/study/x.md"
    p.write_text(samples.PW)
    git(world.v, "add", "-A")
    git(world.v, "commit", "-qm", "by hand")
    p.unlink()
    assert world.cli("backup") == 1 and not github.uploaded()


def test_release_check(world, tmp_path, monkeypatch, capsys):
    from brain_kit.cli import main
    monkeypatch.setattr("getpass.getuser", lambda: "zorblax")
    repo = tmp_path / "tool"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=x", "-c", "user.email=x@example.invalid", *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    (repo / "a.py").write_text("print('hi')  # /home/you/vault")
    run("add", "-A")
    run("commit", "-qm", "ok")
    assert main(["release-check", str(repo)]) == 1       # no blocklist yet
    block = Path(os.environ["HOME"]) / ".config/brain-kit/blocklist.txt"
    block.parent.mkdir(parents=True, exist_ok=True)
    block.write_text("Secret University\n")
    assert main(["release-check", str(repo)]) == 0
    for bad in ("by zorblax", "at secret university", "see /home/" + "pat/x", "password = " + "Blue-Horse-91"):
        (repo / "b.txt").write_text(bad)
        assert main(["release-check", str(repo)]) == 1, bad
    run("add", "-A")
    run("commit", "-qm", "oops")
    (repo / "b.txt").unlink()
    run("add", "-A")
    run("commit", "-qm", "removed")
    capsys.readouterr()
    assert main(["release-check", str(repo)]) == 1 and "history" in capsys.readouterr().out


def test_service_file_handles_spaces(world):
    from brain_kit.connect import unit_text
    text = unit_text(world.brain)
    assert f'"{world.v}"' in text and "Restart=always" in text and "WantedBy=default.target" in text
