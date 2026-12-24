"""The pipeline: inbox file -> text -> plan from an agent -> validated changes in the vault."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import agents
from .config import Brain
from .extract import is_media, run_extract
from .plan import build_prompt, schema, validate
from .secrets import find_secrets, fingerprint, redact, risky_name, scan_bytes
from .state import State
from .vault import (Txn, join_page, link, one_line, pages, safe_filename, slugify, split_page, today, transaction)
from .web import CannotFetch, fetch

log = logging.getLogger("brain")
TEMP_NAME = re.compile(r"(^\.|^~\$|~$|\.(part|partial|crdownload|download|tmp|temp|swp|lock|opdownload)$|^\.goutputstream)", re.I)
HIDDEN_OK = re.compile(r"^\.(env|netrc|pgpass)", re.I)  # secrets files must be caught, not ignored


def file_hash(path: Path) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


# ---------- noticing files ----------
def being_written(path: Path) -> bool:
    """True if one of our programs still has the file open for writing (Linux)."""
    try:
        info = path.stat()
        for fd in Path("/proc").glob("[0-9]*/fd/*"):
            try:
                s = os.stat(fd)
                if (s.st_ino, s.st_dev) == (info.st_ino, info.st_dev):
                    flags = (fd.parent.parent / "fdinfo" / fd.name).read_text()
                    if int(re.search(r"flags:\s*(\d+)", flags).group(1), 8) & 3:
                        return True
            except (OSError, AttributeError):
                continue
    except OSError:
        return False
    return False


class Scanner:
    """Finds inbox files whose size and time have stopped changing."""

    def __init__(self, brain: Brain):
        self.brain, self.seen = brain, {}

    def scan(self) -> tuple[list[Path], bool]:
        ready, unsettled, now, current = [], False, time.time(), {}
        for root, dirs, names in os.walk(self.brain.inbox):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                path = Path(root) / name
                if TEMP_NAME.search(name) and not HIDDEN_OK.match(name):
                    continue
                try:
                    if not path.is_symlink() and not path.is_file():
                        continue
                    s = path.lstat()
                except OSError:
                    continue
                sig = (s.st_size, s.st_mtime_ns, s.st_ino)
                old = self.seen.get(path)
                since = old[1] if old and old[0] == sig else now
                current[path] = (sig, since)
                if now - since >= self.brain.cfg["ingest"]["settle_seconds"]:
                    ready.append(path)
                else:
                    unsettled = True
        self.seen = current
        return sorted(ready, key=lambda p: (is_media(p.name), current[p][1])), unsettled  # slow recordings last


def adopt_existing(brain: Brain, st: State) -> None:
    """Learn hashes of originals already in raw/ (new computer, or lost state)."""
    known = {r["raw_path"] for r in st.find() if r["raw_path"]}
    for area in brain.areas:
        for p in (brain.vault / "raw" / area).rglob("*"):
            rel = str(p.relative_to(brain.vault))
            if p.is_file() and p.name != ".gitkeep" and rel not in known:
                st.add(p.name, "", file_hash(p), "done", raw_path=rel)


# ---------- choosing an agent ----------
class NoAgent(Exception):
    def __init__(self, reason, until):
        super().__init__(reason)
        self.until = until


def get_plan(brain: Brain, st: State, name: str, doc: dict) -> tuple[dict, str]:
    cfg, problems, bad = brain.cfg, [], []
    prompt, blind = None, False
    resting = []  # when each failed agent may be tried again
    for agent in cfg["agents"]["order"]:
        if not agents.is_installed(agent, cfg):
            problems.append(f"{agent}: not installed")
            continue
        if agent in agents.TEXT_ONLY and doc.get("images") and len(doc["text"].strip()) < 20:
            problems.append(f"{agent}: cannot look at pictures")
            blind = True
            continue
        cool = st.cooling(agent)
        if cool:
            problems.append(f"{agent}: {cool['reason']}")
            resting.append(cool["until"])
            continue
        if st.calls_today() >= int(cfg["agents"]["daily_call_limit"]):
            midnight = datetime.combine(datetime.now().date() + timedelta(days=1), datetime.min.time())
            raise NoAgent("daily call limit reached; continues tomorrow", midnight.timestamp() + 5)
        prompt = prompt or build_prompt(brain, name, doc, today())
        log.info("asking %s about %s", agent, name)
        try:
            st.count_call()  # counted first, so even a crash cannot hide usage
            answer = agents.ask(agent, prompt, schema(brain.areas), doc.get("images") or [], cfg)
            st.agent_ok(agent)
            plan = validate(answer, brain)
            return plan, agent
        except agents.Unavailable as e:
            if "in time" not in str(e):
                st.count_call(-1)  # refused before doing any work
            st.agent_failed(agent, one_line(str(e), 200))
            problems.append(f"{agent}: {one_line(str(e), 200)}")
            resting.append(st.cooling(agent)["until"])
        except agents.BadAnswer as e:
            bad.append(f"{agent}: {one_line(str(e), 200)}")
    if blind and not bad and not resting:  # waiting would not help: nobody here can see it
        bad.append("no installed agent can look at pictures")
    if bad:
        raise agents.BadAnswer("; ".join(bad))
    raise NoAgent("no agent available (" + "; ".join(problems) + ")", min(resting, default=time.time() + 300))


# ---------- writing pages ----------
def fix_links(text: str, known, aliases: dict[str, str]) -> str:
    """Keep links to real pages; turn links to anything else into plain text."""
    def sub(m):
        target, _, label = m.group(1).partition("|")
        target = target.strip()
        slug = target if target in known else aliases.get(slugify(target), slugify(target))
        return link(slug, label or (target if slug != target else "")) if slug in known else (label or target)
    return re.sub(r"\[\[([^\[\]]+)\]\]", sub, text)


def related_section(slugs, known, titles, me) -> str:
    items = [f"- {link(s, titles.get(s, ''))}" for s in dict.fromkeys(slugs) if s in known and s != me]
    return "\n\n## Related\n\n" + "\n".join(items) if items else ""


def unique_slug(title: str, taken) -> str:
    base = slugify(title)
    if base in ("index", "log", "agents", "profile", "claude", "gemini"):
        base += "-page"
    slug, n = base, 1
    while slug in taken:
        n += 1
        slug = f"{base}-{n}"
    return slug


def add_warning(t: Txn, path: str, mine: str, other: str, other_link: str) -> None:
    meta, body = split_page(t.read(path))
    body += (f"\n\n> [!warning] Contradiction (open, {today()})\n> This page says: {mine}\n"
             f"> {other_link} says: {other}")
    meta["updated"] = today()
    t.write(path, join_page(meta, body))


def apply_plan(t: Txn, plan: dict, raw_paths: list[str], extra: dict) -> str:
    """Write the source page and every planned page. Returns the source page's name."""
    brain = t.brain
    known = {s: str(p.relative_to(brain.vault)) for s, p in pages(brain).items()}
    titles = {}
    source = unique_slug(plan["title"], known)
    known[source] = f"wiki/{plan['area']}/{source}.md"
    titles[source] = plan["title"]
    todo, aliases = [], {}
    for p in plan["pages"]:
        slug = p["title"] if p["title"] in known else slugify(p["title"])
        if slug == source:
            continue
        new = slug not in known
        if new:
            slug = unique_slug(p["title"], known)
            known[slug] = f"wiki/{p['area']}/{slug}.md"
        aliases[slugify(p["title"])] = slug
        if new:
            titles[slug] = p["title"]
        todo.append((p, slug, new))
    for s in known:
        if s not in titles:
            titles[s] = str(split_page(t.read(known[s]))[0].get("title") or s)

    src_link = link(source, plan["title"])
    for p, slug, new in todo:
        content = fix_links(p["content"], known, aliases)
        if new:
            meta = {"type": p["type"], "area": p["area"], "title": p["title"], "summary": p["summary"],
                    "tags": plan["tags"][:4], "source": [f"[[{source}]]"], "created": today(), "updated": today()}
            body = f"# {p['title']}\n\n{p['summary']}\n\n{content}"
            body += related_section(p["related"], known, titles, slug) + f"\n\n## Sources\n\n- {src_link}"
        else:
            meta, body = split_page(t.read(known[slug]))
            body = body.rstrip() + f"\n\n## Update {today()} (from {src_link})\n\n{content}"
            new_related = [s for s in p["related"] if s in known and s != slug and f"[[{s}" not in body]
            if new_related:
                body += "\n\nRelated: " + ", ".join(link(s, titles[s]) for s in new_related)
            sources = meta.get("source") or []
            sources = sources if isinstance(sources, list) else [sources]
            meta["source"] = list(dict.fromkeys([*sources, f"[[{source}]]"]))
            meta["updated"] = today()
        t.write(known[slug], join_page(meta, body))

    meta = {"type": "source", "area": plan["area"], "title": plan["title"], "summary": plan["summary"],
            "tags": plan["tags"], "source": [f"[[{p}]]" for p in raw_paths], "created": today(), "updated": today(), **extra}
    body = f"# {plan['title']}\n\n{plan['summary']}\n\n"
    if extra.get("status") == "pending":
        body += "> [!info] Pending\n> The linked page could not be saved. Open it yourself, then drop a PDF or HTML copy into the inbox.\n\n"
    if extra.get("note"):
        body += f"> [!info] {extra['note']}\n\n"
    body += fix_links(plan["body"], known, aliases)
    if plan["key_points"]:
        body += "\n\n## Key points\n\n" + "\n".join("- " + fix_links(k, known, aliases) for k in plan["key_points"])
    for c in plan["contradictions"]:
        if c["page"] in known and c["page"] != source:
            body += (f"\n\n> [!warning] Contradiction (open, {today()})\n> This page says: {c['source_says']}\n"
                     f"> {link(c['page'], titles[c['page']])} says: {c['page_says']}")
            add_warning(t, known[c["page"]], c["page_says"], c["source_says"], src_link)
    body += related_section([*(s for _, s, _ in todo), *plan["related"], *(c["page"] for c in plan["contradictions"])],
                            known, titles, source)
    body += "\n\n## Source\n\n" + "\n".join(f"- [[{p}|{link_label(p)}]]" for p in raw_paths)
    if extra.get("url"):
        body += "\n" + "\n".join(f"- <{u}>" for u in ([extra["url"]] if isinstance(extra["url"], str) else extra["url"]))
    t.write(known[source], join_page(meta, body))
    return source


def link_label(path: str) -> str:
    return re.sub(r"[\[\]|]", "", Path(path).name)


# ---------- one item, start to finish ----------
class Ingestor:
    def __init__(self, brain: Brain, st: State):
        self.brain, self.st = brain, st

    def cache(self, item) -> Path:
        return self.brain.state / "cache" / item["sha"][:24]

    def finish(self, item, src: Path, keep_cache: bool = False) -> None:
        """Remove the inbox copy (its verified twin is filed) and tidy up."""
        src.unlink(missing_ok=True)
        folder = src.parent
        while folder != self.brain.inbox and folder.is_relative_to(self.brain.inbox):
            try:
                folder.rmdir()
            except OSError:
                break
            folder = folder.parent
        if not keep_cache:
            shutil.rmtree(self.cache(item), ignore_errors=True)

    def handle(self, path: Path) -> str:
        """Process one inbox file. Returns its new status."""
        st, brain = self.st, self.brain
        rel = str(path.relative_to(brain.inbox))
        if path.is_symlink():
            if not st.find(path=rel, status="skipped"):
                st.add(path.name, rel, "", "skipped", reason="shortcut to another place; add the real file instead")
            return "skipped"
        item = next((i for i in st.find(path=rel) if i["status"] in ("queued", "waiting")), None)
        if item and item["next_try"] > time.time():
            return "waiting"
        sha = file_hash(path)
        if item and item["sha"] != sha:
            st.set(item["id"], status="replaced", reason="file changed while waiting")
            item = None
        item = item or st.add(path.name, rel, sha)
        try:
            return self._handle(item, path, sha)
        except NoAgent as e:
            tries = item["attempts"] + 1
            wait = max(e.until, time.time() + min(30 * 2 ** min(tries, 10), 7200))
            st.set(item["id"], status="waiting", attempts=tries, next_try=wait, reason=str(e))
            log.info("waiting: %s (%s)", path.name, e)
            return "waiting"
        except agents.BadAnswer as e:
            tries = item["attempts"] + 1
            if tries >= 3:
                return self.park(item, path, f"the agents gave no usable answer ({e})")
            st.set(item["id"], status="waiting", attempts=tries, next_try=time.time() + 20 * tries, reason=str(e))
            return "waiting"
        except Exception as e:  # one bad item must never stop the queue
            log.exception("problem with %s", path.name)
            tries = item["attempts"] + 1
            st.set(item["id"], status="waiting", attempts=tries, next_try=time.time() + min(30 * 2**tries, 6 * 3600),
                   reason=f"unexpected problem: {one_line(str(e), 200)}")
            return "waiting"

    def _handle(self, item, path: Path, sha: str) -> str:
        st, brain, cfg = self.st, self.brain, self.brain.cfg["ingest"]
        for twin in st.find(sha=sha):
            if twin["id"] != item["id"] and twin["raw_path"] and twin["status"] in ("done", "review", "held"):
                kept = Path(twin["raw_path"]) if twin["status"] == "held" else brain.vault / twin["raw_path"]
                if kept.exists():
                    dest = brain.state / "duplicates" / f"{item['id']}-{safe_filename(path.name)}"
                    shutil.move(path, dest)
                    self.finish(item, path)
                    st.set(item["id"], status="duplicate", raw_path=str(dest), reason=f"same content as {twin['raw_path']}")
                    return "duplicate"
        allowed = st.allowed()
        if risky_name(path.name) and "name:" + path.name not in allowed:
            return self.hold(item, path, "the file name suggests passwords or keys")
        size = path.stat().st_size
        if size > float(cfg["max_file_mb"]) * 1024 * 1024:
            return self.park(item, path, f"very large file ({size // 1024 // 1024} MB)")

        doc = self.understand(item, path)
        hits = [] if size > 20 * 1024 * 1024 else scan_bytes(path.read_bytes(), allowed)
        hits += find_secrets(doc.get("text", ""), allowed)
        if hits:
            return self.hold(item, path, f"may contain a {hits[0][0]}")
        if doc.get("problem"):
            return self.park(item, path, doc["problem"])
        plan, agent = get_plan(brain, st, path.name, doc)
        if plan["confidence"] < float(cfg["confidence_threshold"]):
            return self.park(item, path, f"not sure about the area ({plan['confidence']:.0%}): {plan['reason']}", plan)
        self.file(item, path, plan, agent)
        return "done"

    def understand(self, item, path: Path) -> dict:
        """Extract text once and remember it, so retries are cheap."""
        folder = self.cache(item)
        saved = folder / "doc.json"
        if saved.exists():
            return json.loads(saved.read_text())
        shutil.rmtree(folder, ignore_errors=True)
        doc = run_extract(path, path.name, folder)
        if doc.get("urls") and self.brain.cfg["ingest"]["fetch_links"]:
            self.follow_links(doc, folder)
        saved.write_text(json.dumps(doc))
        return doc

    def follow_links(self, doc: dict, folder: Path) -> None:
        doc["snapshots"], failed = [], []
        for n, url in enumerate(doc["urls"]):
            try:
                page = fetch(url)
                if "pdf" in page:
                    pdf = folder / f"link{n}.pdf"
                    pdf.write_bytes(page["pdf"])
                    text = run_extract(pdf, pdf.name, folder / f"link{n}").get("text", "")
                    doc["snapshots"].append({"url": url, "file": str(pdf)})
                else:
                    text = page["text"]
                    snap = folder / f"link{n}.md"
                    snap.write_text(join_page({"url": url, "saved": today()}, redact(text)), "utf-8")
                    doc["snapshots"].append({"url": url, "file": str(snap)})
                doc["text"] += f"\n\n# Saved copy of {url}\n\n{redact(text)}"
            except CannotFetch as e:
                failed.append(f"{url} ({e})")
                doc["text"] += f"\n\n(The page {url} could not be opened: {e})"
        if failed:
            doc["meta"]["not_saved"] = failed
            if doc["kind"] == "link" and not doc["snapshots"]:
                doc["pending"] = "; ".join(failed)

    # where items end up
    def file(self, item, path: Path, plan: dict, agent: str) -> str:
        brain, st = self.brain, self.st
        doc_file = self.cache(item) / "doc.json"
        doc = json.loads(doc_file.read_text()) if doc_file.exists() else {}
        with transaction(brain, st, "ingest", plan["title"]) as t:
            raw = [self.store(t, path, f"raw/{plan['area']}", item["name"], item["sha"])]
            for snap in doc.get("snapshots", []):
                src = Path(snap["file"])
                if src.exists():
                    dest = t.free_name(f"raw/{plan['area']}", f"{slugify(plan['title'])}-{today()}{src.suffix}")
                    t.copy_in(src, dest)
                    raw.append(dest)
            extra = {}
            if doc.get("urls"):
                extra["url"] = doc["urls"][0] if len(doc["urls"]) == 1 else doc["urls"]
            if doc.get("pending"):
                extra["status"] = "pending"
            notes = [doc.get("meta", {}).get(k) for k in ("note", "warning")]
            if len(doc.get("text", "")) > int(brain.cfg["ingest"]["max_text_chars"]):
                notes.append("Long document: the middle part was not read by the model")
            if any(notes):
                extra["note"] = one_line("; ".join(filter(None, notes)), 300)
            page = apply_plan(t, plan, raw, extra)
            t.note = f"\n- Page: {link(page)}\n- Original: {raw[0]}\n- Understood by: {agent}"
            t.trailers += [f"Brain-Item: {item['id']}", f"Brain-Raw: {raw[0]}"]
            if path.is_relative_to(brain.review_dir):  # accepted from review: clear it from there
                t.delete(path.relative_to(brain.vault))
                t.delete(str(path.relative_to(brain.vault)) + ".note.md")
        st.set(item["id"], status="done", raw_path=raw[0], plan=plan, op_id=t.id,
               reason=("link pending: " + doc["pending"]) if doc.get("pending") else "")
        self.finish(item, path)
        log.info("filed %s -> %s", item["name"], page)
        return page

    def store(self, t: Txn, src: Path, folder: str, name: str, sha: str) -> str:
        dest = t.free_name(folder, name)
        if file_hash(t.copy_in(src, dest)) != sha:
            raise OSError("the filed copy does not match the original")
        return dest

    def park(self, item, path: Path, reason: str, plan: dict | None = None) -> str:
        """Put an item in raw/_review/ with a small note explaining why."""
        with transaction(self.brain, self.st, "review", item["name"]) as t:
            raw = self.store(t, path, "raw/_review", item["name"], item["sha"])
            write_review_note(t, item["id"], raw, reason, plan)
        self.st.set(item["id"], status="review", raw_path=raw, reason=reason, plan=plan, op_id=t.id)
        self.finish(item, path, keep_cache=plan is not None)  # link copies are needed if it is accepted later
        log.info("needs review: %s (%s)", item["name"], reason)
        return "review"

    def hold(self, item, path: Path, reason: str) -> str:
        """Possible secret: keep it outside the vault, away from models and backups."""
        dest = self.brain.held / f"{item['id']}-{safe_filename(path.name)}"
        shutil.copy2(path, dest)
        os.chmod(dest, 0o600)
        if file_hash(dest) != item["sha"]:
            raise OSError("could not copy the file safely")
        self.st.set(item["id"], status="held", raw_path=str(dest), reason=reason)
        self.finish(item, path)
        log.warning("held back: item %s (%s)", item["id"], reason)
        return "held"


def write_review_note(t: Txn, item_id: int, raw: str, reason: str, plan: dict | None) -> None:
    guess = f"\nBest guess: **{plan['title']}** in area **{plan['area']}**\n" if plan else ""
    area = plan["area"] if plan else "AREA"
    meta = {"type": "review", "title": f"Review {Path(raw).name}", "item": item_id, "created": today()}
    t.write(raw + ".note.md", join_page(meta, (
        f"# Needs your decision\n\nFile: [[{raw}]]\n\nWhy it is here: {reason}\n{guess}\n"
        f"To file it, run:\n\n```\nbrain review accept {item_id} --area {area}\n```")))


# ---------- decisions by the user ----------
def stub_plan(item, area: str) -> dict:
    return {"area": area, "confidence": 1.0, "reason": "", "title": Path(item["name"]).stem or item["name"],
            "summary": f"File kept without reading its contents: {item['reason']}", "tags": ["unread"], "body": "",
            "key_points": [], "related": [], "pages": [], "contradictions": []}


def accept(brain: Brain, st: State, item, area: str | None) -> str:
    plan = json.loads(item["plan"]) if item["plan"] else stub_plan(item, area or "")
    old, area = plan["area"], area or plan["area"]
    plan["area"] = area
    for p in plan["pages"]:
        p["area"] = area if p["area"] == old else p["area"]
    raw = item["raw_path"]
    ing = Ingestor(brain, st)
    ing.understand(item, brain.vault / raw)  # after an undo this saves linked pages again; no model is used
    return ing.file(item, brain.vault / raw, plan, "you (reviewed)")


def allow(brain: Brain, st: State, item) -> None:
    """The user says a held file is not secret: clear those exact values and queue it again."""
    held = Path(item["raw_path"])
    doc = run_extract(held, item["name"], brain.state / "cache" / f"allow-{item['id']}")
    values = scan_bytes(held.read_bytes()) + find_secrets(doc.get("text", ""))
    cleared = st.allowed() | {fingerprint(v) for _, v in values} | {"name:" + item["name"]}
    st.set_meta("allowed_secrets", sorted(cleared))
    shutil.rmtree(brain.state / "cache" / f"allow-{item['id']}", ignore_errors=True)
    dest, n = brain.inbox / item["name"], 1
    while dest.exists():
        n += 1
        dest = brain.inbox / f"{n}-{item['name']}"
    st.set(item["id"], status="released", raw_path=None)
    shutil.move(held, dest)
