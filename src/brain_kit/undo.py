"""Reverse one saved change without disturbing later ones."""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

from .config import Brain, BrainError
from .ingest import write_review_note
from .state import State
from .vault import git, transaction

UNDOABLE = ("ingest", "save")
GENERATED = ("index.md", "log.md")


def history(brain: Brain, limit: int = 200) -> list[dict]:
    out = git(brain.vault, "log", f"-{limit}", "--format=%H%x1f%cs%x1f%s%x1f%B%x1e").stdout
    ops, undone = [], set()
    for rec in out.split("\x1e"):
        parts = rec.strip("\n").split("\x1f")
        if len(parts) < 4:
            continue
        tr = dict(re.findall(r"^(Brain-[A-Za-z]+): (.*)$", parts[3], re.M))
        if tr.get("Brain-Undoes"):
            undone.add(tr["Brain-Undoes"])
        if tr.get("Brain-Op") in UNDOABLE:
            ops.append({"sha": parts[0], "date": parts[1], "title": parts[2], "id": tr["Brain-Id"], "op": tr["Brain-Op"],
                        "item": tr.get("Brain-Item"), "raw": tr.get("Brain-Raw")})
    return [o for o in ops if o["id"] not in undone]


def _blob(brain, spec) -> bytes:
    return git(brain.vault, "show", spec, text=False).stdout


def undo(brain: Brain, st: State, op_id: str | None = None) -> dict:
    ops = history(brain)
    if op_id:
        ops = [o for o in ops if o["id"] == op_id]
    if not ops:
        raise BrainError("Nothing to undo." if not op_id else f"No change with id {op_id} that can be undone.")
    op = ops[0]
    raw = op["raw"]
    out = git(brain.vault, "diff-tree", "-r", "-z", "--no-renames", "--name-status", "--no-commit-id", op["sha"]).stdout
    fields = out.strip("\0").split("\0")
    changes = [(s, p) for s, p in zip(fields[::2], fields[1::2]) if p not in GENERATED]
    with transaction(brain, st, "undo", op["title"]) as t:
        t.trailers.append(f"Brain-Undoes: {op['id']}")
        from_review = any(s == "D" and p.startswith("raw/_review/") for s, p in changes)
        # The original is never lost: it goes back to raw/_review/.
        if raw and (brain.vault / raw).exists():
            item = st.get(int(op["item"])) if op["item"] else None
            if not from_review:
                back = t.free_name("raw/_review", Path(raw).name)
                t.copy_in(brain.vault / raw, back)
                if item:
                    import json
                    write_review_note(t, item["id"], back, "you undid its filing", json.loads(item["plan"] or "null"))
            else:
                back = next(p for s, p in changes if s == "D" and not p.endswith(".note.md"))
            t.delete(raw)
        else:
            item, back = None, None
        for status, path in changes:
            full = brain.vault / path
            if path == raw:
                continue
            if status == "A":
                if not full.exists():
                    continue
                if full.read_bytes() != _blob(brain, f"{op['sha']}:{path}"):
                    raise BrainError(f"{path} was changed after this step, so undoing it would lose that work. "
                                     "Undo the later step first, or edit the page by hand. Nothing was changed.")
                t.delete(path)
            elif status == "D":
                if not full.exists():
                    t.write(path, _blob(brain, f"{op['sha']}^:{path}"))
            else:
                before, after = _blob(brain, f"{op['sha']}^:{path}"), _blob(brain, f"{op['sha']}:{path}")
                now = full.read_bytes() if full.exists() else b""
                t.write(path, before if now == after else _merge(path, now, after, before))
        t.note = f"\nReversed change {op['id']}." + (f" The original is in {back}." if back else "")
    if item:
        st.set(item["id"], status="review", raw_path=back, reason="you undid its filing")
    return {"title": op["title"], "id": op["id"], "back": back, "item": item["id"] if item else None}


def _merge(path, now: bytes, base: bytes, target: bytes) -> bytes:
    """Three-way merge: remove what this step added, keep what came later."""
    with tempfile.TemporaryDirectory() as d:
        names = []
        for n, data in (("now", now), ("base", base), ("target", target)):
            p = Path(d) / n
            p.write_bytes(data)
            names.append(str(p))
        r = subprocess.run(["git", "merge-file", "-p", *names], capture_output=True)
        if r.returncode:
            raise BrainError(f"{path} was changed after this step in the same place. Undo the later step first, "
                             "or edit the page by hand. Nothing was changed.")
        return r.stdout
