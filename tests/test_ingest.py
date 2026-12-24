import hashlib
import json
import time

import pytest
import samples

from brain_kit.vault import split_page


def test_file_becomes_linked_page(world):
    data = "# Heat\nHeat flows from hot to cold.\n"
    world.drop("heat transfer.md", data)
    world.control(plan={"pages": [{"title": "Fourier's law", "type": "concept", "area": "study", "summary": "Heat flow law",
                                   "content": "See [[Notes on heat transfer]] and [[Made up page]].", "related": []}]})
    world.run()
    raw = world.v / "raw/study/heat transfer.md"
    assert raw.read_text() == data and not list(world.brain.inbox.glob("*.md"))
    meta, body = split_page((world.v / "wiki/study/notes-on-heat-transfer.md").read_text())
    assert set(meta) >= {"type", "area", "tags", "source", "created", "updated"}
    assert "[[raw/study/heat transfer.md|" in body and "[[fourier-s-law|" in body
    concept = (world.v / "wiki/study/fourier-s-law.md").read_text()
    assert "[[notes-on-heat-transfer" in concept and "Made up page" in concept and "[[Made up" not in concept
    assert "[[fourier-s-law|" in (world.v / "index.md").read_text()
    assert "ingest | Notes on heat transfer" in (world.v / "log.md").read_text()
    assert world.cli("lint") == 0


@pytest.mark.parametrize("name,make,expect", [
    ("a.txt", lambda: b"plain words", "plain words"),
    ("a.csv", lambda: b"part,cost\ngear,3", "gear,3"),
    ("a.json", lambda: b'{"torque": 12}', "torque"),
    ("a.html", lambda: b"<html><title>T</title><script>evil()</script><p>Visible words</p></html>", "Visible words"),
    ("a.py", lambda: b"def spin(): return 1", "def spin"),
    ("a.pdf", samples.pdf, "Bernoulli"),
    ("a.docx", samples.docx, "Wing span | 1.2 m"),
    ("a.pptx", samples.pptx, "Mention the price"),
    ("a.xlsx", samples.xlsx, "Bearing | 4.5"),
    ("a.zip", lambda: samples.zipped({"notes/plan.txt": "launch in May"}), "launch in May"),
    ("latin.txt", lambda: "café crème".encode("cp1252"), "café"),
    ("song.mp3", lambda: b"ID3" + b"\0" * 200, "Recording named song.mp3"),
])
def test_formats_reach_the_model_and_keep_their_hash(world, name, make, expect):
    data = make()
    world.drop(name, data)
    world.run()
    assert expect in world.prompts()
    item = world.item(name)
    assert item["status"] == "done", item["reason"]
    assert hashlib.sha256((world.v / item["raw_path"]).read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("name,make,why", [
    ("empty.txt", lambda: b"", "empty"),
    ("bad.pdf", lambda: b"%PDF-1.4 broken", "damaged"),
    ("bad.docx", lambda: b"PK\x03\x04broken", "damaged"),
    ("bad.png", lambda: b"\x89PNG broken", "damaged"),
    ("locked.pdf", samples.locked_pdf, "password"),
    ("locked.zip", samples.locked_zip, "password"),
    ("locked.docx", lambda: bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 600, "password"),
    ("mystery.xyz", lambda: b"\0\1\2\3" * 50, "unknown"),
])
def test_unreadable_files_are_kept_and_do_not_block(world, name, make, why):
    data = make()
    world.drop(name, data)
    world.drop("zz good.txt")
    world.run()
    item = world.item(name)
    assert item["status"] == "review" and why in item["reason"]
    assert (world.v / item["raw_path"]).read_bytes() == data
    assert why in (world.v / (item["raw_path"] + ".note.md")).read_text()
    assert world.item("zz good.txt")["status"] == "done"
    assert world.cli("review", "accept", str(item["id"]), "--area", "personal") == 0
    assert (world.v / "raw/personal" / name).read_bytes() == data
    assert not list((world.v / "raw/_review").glob("*.note.md"))


def test_very_large_file(world):
    cfg = world.brain.config_path
    cfg.write_text(cfg.read_text().replace("max_file_mb: 200", "max_file_mb: 1"))
    world.drop("big.txt", b"x" * 1_100_000)
    world.run()
    assert "very large" in world.item("big.txt")["reason"] and not world.prompts()


def test_duplicate_is_set_aside(world):
    world.drop("one.txt", "same words here")
    world.run()
    before = world.tree()
    world.drop("sub/two.txt", "same words here")
    world.run()
    item = world.item("two.txt")
    assert item["status"] == "duplicate" and world.tree() == before
    from pathlib import Path
    assert Path(item["raw_path"]).read_text() == "same words here"
    assert not (world.brain.inbox / "sub").exists()


def test_temporary_files_and_shortcuts_are_left_alone(world, tmp_path):
    secret = tmp_path / "outside.txt"
    secret.write_text("outside")
    for n in ("a.part", "b.crdownload", "~$c.docx", ".hidden.tmp"):
        world.drop(n)
    (world.brain.inbox / "link.txt").symlink_to(secret)
    world.run()
    assert not world.prompts() and secret.read_text() == "outside"
    assert (world.brain.inbox / "a.part").exists()


def test_waits_until_copy_is_finished(world):
    from brain_kit.ingest import Scanner, being_written
    world.brain.cfg["ingest"]["settle_seconds"] = 0.4
    scan = Scanner(world.brain)
    p = world.brain.inbox / "slow.txt"
    with open(p, "w") as fh:
        for _ in range(3):
            fh.write("part ")
            fh.flush()
            assert scan.scan() == ([], True)
            time.sleep(0.2)
        assert being_written(p)
    assert not being_written(p)
    time.sleep(0.5)
    assert scan.scan()[0] == [p]


def test_queue_survives_outage_and_restart(world):
    world.control(fail="usage limit reached")
    world.drop("later.txt", "file me later")
    world.run()
    item = world.item("later.txt")
    assert item["status"] == "waiting" and "usage limit" in item["reason"] and item["next_try"] > time.time()
    first_wait = item["next_try"] - time.time()
    assert 50 < first_wait < 70 and world.st.calls_today() == 0  # failures do not use up the daily limit
    world.st.db.execute("UPDATE items SET next_try=0")
    world.st.db.execute("UPDATE cooldown SET until=0")
    world.run()
    assert world.item("later.txt")["next_try"] - time.time() > first_wait * 1.5
    # "restart": everything is loaded again from disk, and the agent is back
    from brain_kit.config import Brain
    from brain_kit.state import State
    world.control()
    world.st.close()
    world.brain = Brain(world.v)
    world.st = State(world.brain)
    world.run()
    assert world.item("later.txt")["status"] == "waiting"  # not due yet
    world.cli("review", "retry")
    world.run()
    assert world.item("later.txt")["status"] == "done"


def test_next_agent_is_tried_and_daily_limit_holds(world):
    cfg = world.brain.config_path
    cfg.write_text(cfg.read_text().replace("order: [fake]", "order: [broken, fake]").replace(
        "custom: {", "custom: {broken: {command: ['false']}, ").replace("daily_call_limit: 50", "daily_call_limit: 1"))
    world.drop("a.txt", "first")
    world.run()
    assert world.item("a.txt")["status"] == "done"
    world.drop("b.txt", "second")
    world.run()
    assert "daily call limit" in world.item("b.txt")["reason"]


@pytest.mark.parametrize("raw", ["no json here", '{"area": "nowhere"}', '{"area": "study", "confidence": 7}', "[]"])
def test_bad_answers_never_write_and_end_in_review(world, raw):
    world.control(raw=raw)
    world.drop("a.txt")
    before = world.tree()
    world.run()
    assert world.tree() == before
    for _ in range(3):
        world.st.retry_now()
        world.run()
    assert world.item("a.txt")["status"] == "review"


def test_low_confidence_review_and_accept_elsewhere(world):
    world.control(plan={"confidence": 0.3, "reason": "could be anything"})
    world.drop("vague.txt")
    world.run()
    item = world.item("vague.txt")
    assert item["status"] == "review" and "could be anything" in item["reason"]
    calls = world.st.calls_today()
    assert world.cli("review", "accept", str(item["id"]), "--area", "startup") == 0
    assert (world.v / "raw/startup/vague.txt").exists() and (world.v / "wiki/startup/notes-on-vague.md").exists()
    assert world.st.calls_today() == calls


def test_updates_append_and_contradictions_are_flagged(world):
    world.drop("a.txt", "Launch is in May")
    world.run()
    page = world.v / "wiki/study/notes-on-a.md"
    old = split_page(page.read_text())[1]
    world.control(plan={"related": ["notes-on-a"],
                        "pages": [{"title": "notes-on-a", "type": "concept", "area": "study", "summary": "s", "content": "More detail.", "related": []}],
                        "contradictions": [{"page": "notes-on-a", "page_says": "May", "source_says": "June"}]})
    world.drop("b.txt", "Launch is in June")
    world.run()
    new = page.read_text()
    assert old.strip() in new and "More detail." in new and "Contradiction (open" in new and "says: June" in new
    assert "Contradiction (open" in (world.v / "wiki/study/notes-on-b.md").read_text()
    assert world.cli("lint") == 1


def test_large_file_is_filed_but_not_committed(world, monkeypatch):
    from brain_kit import vault
    monkeypatch.setattr(vault, "GITHUB_LIMIT", 1000)
    world.drop("movie notes.txt", "word " * 400)
    world.run()
    assert (world.v / "raw/study/movie notes.txt").exists()
    assert "raw/study/movie notes.txt" not in vault.git(world.v, "ls-files").stdout
    assert ["raw/study/movie notes.txt", "too large for GitHub"] in world.st.meta("skipped_files")
    assert world.cli("undo") == 0
    assert (world.v / "raw/_review/movie notes.txt").exists()


def test_state_loss_still_detects_duplicates(world):
    world.drop("one.txt", "same words here")
    world.run()
    world.st.db.execute("DELETE FROM items")
    world.drop("two.txt", "same words here")
    world.run()
    assert world.item("two.txt")["status"] == "duplicate"


def test_new_area_from_settings(world):
    cfg = world.brain.config_path
    cfg.write_text(cfg.read_text().replace("areas:\n", "areas:\n  garden: Plants\n"))
    assert world.cli("init") == 0 and (world.v / "wiki/garden").is_dir()
    world.control(plan={"area": "garden"})
    world.drop("moss.txt")
    world.run()
    assert (world.v / "wiki/garden/notes-on-moss.md").exists()


def test_plan_is_stored_as_json(world):
    world.drop("a.txt")
    world.run()
    assert json.loads(world.item("a.txt")["plan"])["area"] == "study"


def test_text_only_agents_are_not_given_bare_pictures(world, monkeypatch):
    from brain_kit import agents
    monkeypatch.setattr(agents, "TEXT_ONLY", {"fake"})

    def no_text(path, name, work, timeout=0):
        work.mkdir(parents=True, exist_ok=True)
        return {"kind": "image", "text": "", "meta": {}, "images": ["x.jpg"]}
    monkeypatch.setattr("brain_kit.ingest.run_extract", no_text)
    world.drop("photo.png", b"picture")
    for _ in range(3):
        world.run()
        world.st.retry_now()
    assert world.item("photo.png")["status"] == "review" and not world.prompts()


def test_status_ignores_review_files_deleted_by_hand(world, capsys):
    world.drop("empty.txt", b"")
    world.run()
    world.cli("status")
    assert "1 to decide" in capsys.readouterr().out
    (world.v / world.item("empty.txt")["raw_path"]).unlink()
    world.cli("status")
    assert "to decide" not in capsys.readouterr().out
