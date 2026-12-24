"""`brain save`: file a session summary and update the pages it belongs to."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from .config import Brain, BrainError
from .ingest import fix_links, unique_slug
from .plan import clean_markdown
from .secrets import find_secrets
from .state import State
from .vault import join_page, link, one_line, pages, slugify, split_page, today, transaction

HEADINGS = ("Decisions", "Progress", "Open questions", "Next steps")
EXAMPLE = """\
brain save --title "Chose the battery" --area projects --project "Solar Rover" --agent codex <<'EOF'
One or two sentences of context.

## Decisions
- Use LiFePO4 cells, because they are safer to charge outdoors.

## Progress
- Compared three suppliers.

## Open questions
- Is 20 Ah enough for a full day?

## Next steps
- Order two sample cells.
EOF"""


def check(brain: Brain, data: dict) -> dict:
    title, body = one_line(data.get("title") or "", 120), str(data.get("body") or "").strip()
    if not title or not body:
        raise BrainError("A session needs a --title and a summary on standard input. Example:\n\n" + EXAMPLE)
    if data.get("area") not in brain.areas:
        raise BrainError(f"--area must be one of: {', '.join(brain.areas)}")
    everything = " ".join(map(str, [title, body, data.get("project"), *(data.get("links") or [])]))
    if find_secrets(everything):
        raise BrainError("The summary seems to contain a password or key. Remove it and save again.")
    return {"title": title, "body": body[:40000], "area": data["area"], "project": one_line(data.get("project") or "", 100),
            "agent": one_line(data.get("agent") or "unknown", 40), "links": [str(x) for x in data.get("links") or []][:20]}


def section(body: str, name: str) -> str:
    m = re.search(rf"^##+[ \t]*{name}[ \t]*:?[ \t]*\n(.*?)(?=^##|\Z)", body, re.M | re.S | re.I)
    return m.group(1).strip() if m else ""


def save(brain: Brain, st: State, data: dict) -> str:
    d = check(brain, data)
    with transaction(brain, st, "save", d["title"]) as t:
        known = {s: str(p.relative_to(brain.vault)) for s, p in pages(brain).items()}
        slug = unique_slug(f"{today()} {d['title']}", known)
        known[slug] = f"sessions/{slug}.md"
        project = None
        if d["project"]:
            project = d["project"] if d["project"] in known else slugify(d["project"])
            if project in known and not known[project].startswith("wiki/"):
                project = None
            elif project is not None:
                known.setdefault(project, f"wiki/{d['area']}/{project}.md")
        linked = []
        for name in d["links"]:
            s = name.strip("[] ")
            s = s if s in known else slugify(s)
            if s in known and s not in (slug, project):
                linked.append(s)
        body = fix_links(clean_markdown(d["body"]), known, {})
        me = link(slug, d["title"])
        first = one_line(re.split(r"^##", body, flags=re.M)[0] or section(body, "Decisions") or body, 200)
        summary = one_line(re.sub(r"[#*\[\]]", "", first), 200)
        related = [s for s in [project, *linked] if s]
        text = f"# {d['title']}\n\n{body}"
        if related:
            text += "\n\n## Related\n\n" + "\n".join(f"- {link(s)}" for s in related)
        t.write(known[slug], join_page({
            "type": "session", "area": d["area"], "title": d["title"], "summary": summary, "tags": ["session"],
            "source": f"session with {d['agent']}", "created": today(), "updated": today()}, text))
        if project:
            path = known[project]
            if (brain.vault / path).exists():
                meta, page = split_page(t.read(path))
            else:
                meta = {"type": "project", "area": d["area"], "title": d["project"], "summary": summary, "tags": ["project"],
                        "source": [], "created": today()}
                page = f"# {d['project']}\n"
            sources = meta.get("source") or []
            meta["source"] = [*(sources if isinstance(sources, list) else [sources]), f"[[{slug}]]"]
            meta["updated"] = today()
            page = page.rstrip() + f"\n\n## Update {today()} (from {me})\n"
            for name in HEADINGS:
                if section(body, name):
                    page += f"\n### {name}\n\n{section(body, name)}\n"
            t.write(path, join_page(meta, page))
        for s in linked:
            meta, page = split_page(t.read(known[s]))
            meta["updated"] = today()
            t.write(known[s], join_page(meta, page.rstrip() + f"\n\nDiscussed on {today()} in {me}."))
        t.note = f"\n- Page: {link(slug)}\n- Saved by: {d['agent']}"
    return known[slug]


# Some agents run in a sandbox that may not write to the vault. They leave the summary in a
# waiting folder instead, and the watcher files it.
def leave_for_watcher(brain: Brain, data: dict) -> Path:
    d = check(brain, data)
    path = brain.pending_saves / f"{uuid.uuid4().hex}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), "utf-8")
    tmp.rename(path)
    return path


def file_pending(brain: Brain, st: State) -> int:
    n = 0
    for path in sorted(brain.pending_saves.glob("*.json"), key=lambda p: p.stat().st_mtime):
        try:
            save(brain, st, json.loads(path.read_text("utf-8")))
            path.unlink()
            n += 1
        except (BrainError, ValueError, AttributeError):
            path.rename(brain.state / "failed-saves" / path.name)
    return n
