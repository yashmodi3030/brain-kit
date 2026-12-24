import json
import os

import pytest
import samples


def test_undo_restores_everything(world):
    world.drop("first.txt", "first")
    world.run()
    before = world.tree()
    world.control(plan={"related": ["notes-on-first"], "pages": [
        {"title": "notes-on-first", "type": "concept", "area": "study", "summary": "s", "content": "extra", "related": []},
        {"title": "Brand new", "type": "person", "area": "personal", "summary": "s", "content": "new", "related": []}]})
    world.drop("second.txt", "second")
    world.run()
    assert world.tree() != before
    log = (world.v / "log.md").read_text()
    assert world.cli("undo") == 0
    now = world.tree()
    assert {k: v for k, v in now.items() if not k.startswith("raw/_review/")} == {k: v for k, v in before.items() if not k.startswith("raw/_review/")}
    assert now["raw/_review/second.txt"] == b"second"
    assert (world.v / "log.md").read_text().startswith(log)  # history is only added to
    # the classic "wrong area" fix
    assert world.cli("review", "accept", str(world.item("second.txt")["id"]), "--area", "hackathons") == 0
    assert (world.v / "raw/hackathons/second.txt").exists()
    # and the accepted item can itself be undone
    assert world.cli("undo") == 0
    assert (world.v / "raw/_review/second.txt").exists() and not (world.v / "raw/hackathons/second.txt").exists()


def test_undo_an_older_step_keeps_newer_work(world):
    for n in ("a", "b"):
        world.drop(f"{n}.txt", n * 5)
        world.run()
    from brain_kit.undo import history
    world.cli("undo", history(world.brain)[1]["id"])
    index = (world.v / "index.md").read_text()
    assert "notes-on-b" in index and "notes-on-a" not in index


def test_undo_refuses_to_lose_later_edits(world, capsys):
    world.drop("a.txt")
    world.run()
    page = world.v / "wiki/study/notes-on-a.md"
    page.write_text(page.read_text() + "\nmy own words\n")
    assert world.cli("undo") == 1
    assert "my own words" in page.read_text() and "changed after" in capsys.readouterr().err


def save(world, monkeypatch, body, *args):
    import io
    import sys
    monkeypatch.setattr(sys, "stdin", io.StringIO(body))
    return world.cli("save", "--area", "projects", *args)


BODY = "We compared cells.\n\n## Decisions\n- Use LiFePO4 because it is safer\n\n## Next steps\n- Order samples\n"


def test_save_updates_project_and_is_searchable(world, monkeypatch, capsys):
    assert save(world, monkeypatch, BODY, "--title", "Battery choice", "--project", "Solar Rover", "--agent", "codex") == 0
    page = (world.v / "wiki/projects/solar-rover.md").read_text()
    assert "LiFePO4" in page and "Order samples" in page
    session = next((world.v / "sessions").glob("*battery-choice.md")).read_text()
    assert "[[solar-rover]]" in session and "codex" in session
    capsys.readouterr()
    assert world.cli("search", "which", "battery", "cells", "--json") == 0
    assert "LiFePO4" in json.dumps(json.loads(capsys.readouterr().out))
    assert world.cli("lint") == 0
    assert world.cli("undo") == 0 and not (world.v / "wiki/projects/solar-rover.md").exists()


def test_save_refuses_secrets_and_empty(world, monkeypatch):
    assert save(world, monkeypatch, samples.PW, "--title", "x") == 1
    assert save(world, monkeypatch, "", "--title", "x") == 1
    assert not list((world.v / "sessions").glob("*.md"))


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_save_from_a_sandbox_goes_through_the_watcher(world, monkeypatch, capsys):
    git_dir = world.v / ".git"
    lock = world.brain.state / "state.db"
    git_dir.chmod(0o500)
    lock.chmod(0o400)
    try:
        assert save(world, monkeypatch, BODY, "--title", "From sandbox") == 0
    finally:
        git_dir.chmod(0o700)
        lock.chmod(0o600)
    assert "waiting folder" in capsys.readouterr().out
    world.run()
    assert len(list((world.v / "sessions").glob("*from-sandbox.md"))) == 1
