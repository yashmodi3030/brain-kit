"""Health check for the wiki. Reports only; never changes anything."""
from __future__ import annotations

import re
from datetime import date, timedelta

from .vault import pages, split_page

LINK = re.compile(r"\[\[([^\[\]|#]+)(?:#[^\[\]|]*)?(?:\|[^\[\]]*)?\]\]")
NEEDED = ("type", "area", "title", "summary", "tags", "source", "created", "updated")


def lint(brain) -> dict[str, list[str]]:
    found = {k: [] for k in ("Broken links", "Orphan pages (nothing links to them)", "Open contradictions",
                             "Possibly stale claims", "Missing details", "Duplicate page names")}
    known, inbound, seen = pages(brain), {}, {}
    limit = date.today() - timedelta(days=int(brain.cfg["lint"]["stale_after_days"]))
    everything = {p.relative_to(brain.vault).as_posix() for p in brain.vault.rglob("*") if p.is_file() and ".git" not in p.parts}
    stems = {re.sub(r"^.*/|\.md$", "", f) for f in everything}
    for root in ("wiki", "sessions"):
        for path in sorted((brain.vault / root).rglob("*.md")):
            rel = path.relative_to(brain.vault).as_posix()
            if path.stem in seen:
                found["Duplicate page names"].append(f"{rel} and {seen[path.stem]}")
            seen[path.stem] = rel
            raw = path.read_text("utf-8", "replace")
            meta, body = split_page(raw)
            text = re.sub(r"```.*?```|`[^`\n]*`", "", raw, flags=re.S)
            for target in dict.fromkeys(m.strip().rstrip("\\") for m in LINK.findall(text)):
                name = target.removesuffix(".md")
                if name.split("/")[-1] in known and name.split("/")[-1] != path.stem:
                    inbound.setdefault(name.split("/")[-1], set()).add(path.stem)
                if target not in everything and name + ".md" not in everything and name not in stems:
                    found["Broken links"].append(f"{rel}: [[{target}]]")
            n = len(re.findall(r"\[!warning\] Contradiction \(open", body))
            if n:
                found["Open contradictions"].append(f"{rel} ({n})")
            if meta.get("type") != "session":
                try:
                    if date.fromisoformat(str(meta.get("updated"))) < limit:
                        found["Possibly stale claims"].append(f"{rel}: last updated {meta['updated']}")
                except ValueError:
                    pass
            if meta.get("status") == "stale":
                found["Possibly stale claims"].append(f"{rel}: marked stale")
            missing = [k for k in NEEDED if k not in meta]
            if missing:
                found["Missing details"].append(f"{rel}: {', '.join(missing)}")
    for slug, path in known.items():
        if slug not in inbound and path.is_relative_to(brain.vault / "wiki"):
            found["Orphan pages (nothing links to them)"].append(path.relative_to(brain.vault).as_posix())
    return found
