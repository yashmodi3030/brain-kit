"""Small full-text search over the wiki (BM25, no index file to maintain)."""
from __future__ import annotations

import math
import re
from collections import Counter

from .vault import one_line, pages, split_page

WORD = re.compile(r"\w+")
STOP = set("a an and are as at be by for from has have i in is it its my of on or our that the this to was we were what "
           "when where which who will with you your how did do does".split())


def words(text: str) -> list[str]:
    out = []
    for w in WORD.findall(text.lower()):
        if w not in STOP and len(w) > 1:
            out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def rank(brain, query: str, limit: int = 10) -> list[tuple[str, float]]:
    docs = {}
    files = pages(brain) | ({"profile": brain.vault / "profile.md"} if (brain.vault / "profile.md").exists() else {})
    for slug, path in files.items():
        meta, body = split_page(path.read_text("utf-8", "replace"))
        head = f"{slug} {meta.get('title', '')} {' '.join(map(str, meta.get('tags') or []))} {meta.get('summary', '')} "
        docs[slug] = Counter(words(head * 3 + body))
    if not docs:
        return []
    terms = set(words(query))
    avg = sum(sum(d.values()) for d in docs.values()) / len(docs) or 1
    df = {t: sum(t in d for d in docs.values()) for t in terms}
    scores = []
    for slug, d in docs.items():
        size, score = sum(d.values()), 0.0
        for t in terms:
            if d[t]:
                idf = math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * d[t] * 2.2 / (d[t] + 1.2 * (0.25 + 0.75 * size / avg))
        if score > 0:
            scores.append((slug, score))
    return sorted(scores, key=lambda x: -x[1])[:limit] if limit else scores


def search(brain, query: str, limit: int = 8) -> list[dict]:
    files, out, terms = pages(brain) | {"profile": brain.vault / "profile.md"}, [], set(words(query))
    for slug, _ in rank(brain, query, limit):
        meta, body = split_page(files[slug].read_text("utf-8", "replace"))
        lines = [x for x in body.splitlines() if x.strip() and not x.startswith("#")]
        best = max(lines, key=lambda x: len(terms & set(words(x))), default="")
        out.append({"page": slug, "path": str(files[slug]), "title": meta.get("title", slug), "type": meta.get("type", "note"),
                    "updated": str(meta.get("updated", "?")), "summary": meta.get("summary", ""), "match": one_line(best, 300)})
    return out
