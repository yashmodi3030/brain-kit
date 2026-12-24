"""The `brain` command."""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path

from . import __version__
from .config import Brain, BrainError, config_home, find_brain, remember_vault
from .sessions import EXAMPLE
from .state import State


def say(*a):
    print(*a, flush=True)


def ask_yes(question: str, assume: bool = False) -> bool:
    if assume:
        return True
    if not sys.stdin.isatty():
        say(f"{question}\n  Not asked, because this is not an interactive terminal. Run it yourself, or add --yes if you agree.")
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def cmd_init(a):
    from .vault import init_vault
    brain = Brain(Path(a.path)) if a.path else find_brain(a.vault)
    st = State(brain)
    made = init_vault(brain, st)
    if not a.no_default:
        remember_vault(brain.vault)
    say(f"Brain ready: {brain.vault}")
    say("Created: " + ", ".join(made) if made else "Nothing was missing.")
    say("\nNext:\n  1. Fill in profile.md\n  2. brain connect          (see which agents can be connected)"
        "\n  3. brain connect service  (start the background watcher)\n  4. Drop a file into inbox/")


def cmd_add(a, brain, st):
    from .ingest import file_hash
    from .vault import safe_filename, slugify
    for what in a.items:
        if what.startswith(("http://", "https://")):
            name = slugify(what.split("://", 1)[1])[:60] + ".url"
            target = brain.inbox / name
            tmp = target.with_name("." + name + ".tmp")
            tmp.write_text(f"[InternetShortcut]\nURL={what}\n", "utf-8")
        else:
            src = Path(what).expanduser()
            if not src.is_file():
                raise BrainError(f"Not a file or web link: {what}")
            target = brain.inbox / safe_filename(src.name)
            n = 1
            while target.exists():
                n += 1
                target = brain.inbox / f"{n}-{safe_filename(src.name)}"
            tmp = target.with_name("." + target.name + ".tmp")
            shutil.copyfile(src, tmp)
            if file_hash(src) != file_hash(tmp):
                raise BrainError(f"Copying {src} failed.")
        tmp.replace(target)
        say(f"Added to inbox: {target.name}")
    from .watch import watcher_alive
    if not watcher_alive(brain):
        say("The watcher is not running, so nothing will be filed yet. Start it with: brain connect service")


def cmd_status(a, brain, st):
    from . import agents
    from .backup import backup_age
    from .connect import is_connected, service_state
    from .vault import pages
    from .watch import watcher_alive
    count = lambda s: len(st.find(status=s))  # noqa: E731
    say(f"Brain:    {brain.vault}")
    say(f"Watcher:  {'running' if watcher_alive(brain) else service_state()}")
    say(f"Pages:    {len(pages(brain))}   Filed items: {count('done')}   Duplicates set aside: {count('duplicate')}")
    waiting = [*st.find(status="queued"), *st.find(status="waiting")]
    say(f"Waiting:  {len(waiting)}")
    for i in waiting[:10]:
        mins = max(0, round((i["next_try"] - time.time()) / 60))
        say(f"  - {i['path']}: {i['reason'] or 'about to be read'}" + (f" (next try in about {mins} min)" if i["next_try"] else ""))
    if any(i["next_try"] > time.time() for i in waiting):
        say("  To try again now: brain review retry")
    review = [i for i in st.find(status="review") if (brain.vault / i["raw_path"]).exists()]
    held = [i for i in st.find(status="held") if Path(i["raw_path"]).exists()]
    if review or held:
        say(f"Review:   {len(review)} to decide, {len(held)} held back as possible secrets (run: brain review)")
    for i in st.find(status="skipped"):
        if (brain.inbox / i["path"]).is_symlink():
            say(f"Skipped:  {i['path']}: {i['reason']}")
    for i in st.find(status="done"):
        if i["reason"].startswith("link pending"):
            say(f"Pending:  {i['name']}: {i['reason'][14:]}")
    failed = list((brain.state / "failed-saves").glob("*.json"))
    if failed:
        say(f"Saves:    {len(failed)} session summaries could not be filed; see {brain.state / 'failed-saves'}")
    say(f"Model:    {st.calls_today()} of {brain.cfg['agents']['daily_call_limit']} calls used today")
    for name in agents.adapters(brain.cfg):
        if agents.is_installed(name, brain.cfg):
            cool = st.cooling(name)
            say(f"  - {name}: {'connected' if is_connected(brain, name) else 'not connected'}, "
                f"{'reads new files' if name in brain.cfg['agents']['order'] else 'not used to read new files'}"
                + (f", resting after a problem: {cool['reason']}" if cool else ""))
    for rel, why in st.meta("skipped_files", []):
        if (brain.vault / rel).exists():
            say(f"Not in history or backup: {rel} ({why})")
    say(f"Backup:   {backup_age(brain, st)[0]}")


def cmd_search(a, brain, _):
    from .search import search
    hits = search(brain, " ".join(a.words), a.limit)
    if a.json:
        say(json.dumps(hits, ensure_ascii=False, indent=2))
        return
    if not hits:
        say("Nothing found. The brain only knows what was added or saved.")
    for h in hits:
        say(f"{h['title']}  ({h['type']}, updated {h['updated']})\n  {h['path']}\n  {h['summary']}\n  > {h['match']}\n")


def cmd_save(a, brain, _):
    from .sessions import leave_for_watcher, save
    from .watch import watcher_alive
    body = Path(a.file).read_text("utf-8") if a.file else ("" if sys.stdin.isatty() else sys.stdin.read())
    data = {"title": a.title, "body": body, "area": a.area, "project": a.project, "agent": a.agent, "links": a.link}
    try:
        say(f"Saved: {save(brain, State(brain), data)}")
    except BrainError as e:
        if "git " not in str(e):
            raise
        problem = e
    except Exception as e:  # typically a read-only sandbox (OSError or sqlite3.OperationalError)
        problem = e
    else:
        return
    try:
        leave_for_watcher(brain, data)
    except OSError:
        raise BrainError(f"Not saved: this program may not write to the brain ({problem}). Allow writing to "
                         f"{brain.pending_saves}, or run the same command in a normal terminal.")
    say("Saved to the waiting folder. " + ("The watcher files it within a few seconds." if watcher_alive(brain) else
                                           "It will be filed when the watcher runs (brain connect service)."))


def cmd_review(a, brain, st):
    from .ingest import accept, allow
    if a.action == "retry":
        st.retry_now()
        say("Waiting items will be tried again now.")
        return
    if a.action in ("accept", "allow"):
        want = "review" if a.action == "accept" else "held"
        item = st.get(a.id) if a.id else None
        if not item or item["status"] != want:
            raise BrainError(f"No item {a.id} is waiting for this. Run: brain review")
        if a.action == "allow":
            if not ask_yes(f"'{item['name']}' {item['reason']}. Treat it as NOT secret? It may then be sent to AI models and backed up.", a.yes):
                return
            allow(brain, st, item)
            say("Released. It is back in the inbox and will be filed.")
            return
        if a.area and a.area not in brain.areas:
            raise BrainError(f"--area must be one of: {', '.join(brain.areas)}")
        if not a.area and not item["plan"]:
            raise BrainError(f"Choose where it belongs with --area ({', '.join(brain.areas)})")
        if not (brain.vault / item["raw_path"]).exists():
            raise BrainError(f"{item['raw_path']} is gone, so it cannot be filed.")
        say(f"Filed as: {accept(brain, st, item, a.area)}")
        return
    items = [i for i in st.find(status="review") if (brain.vault / i["raw_path"]).exists()]
    held = [i for i in st.find(status="held") if Path(i["raw_path"]).exists()]
    if not items and not held:
        say("Nothing to review.")
    for i in items:
        plan = json.loads(i["plan"]) if i["plan"] else None
        say(f"[{i['id']}] {i['name']}\n     why: {i['reason']}")
        say(f"     guess: {plan['title']} -> {plan['area']}" if plan else "     guess: none, so choose an area")
        say(f"     file it: brain review accept {i['id']} --area {plan['area'] if plan else 'AREA'}")
    for i in held:
        say(f"[{i['id']}] {i['name']} (held on this computer only)\n     why: {i['reason']}\n     file: {i['raw_path']}"
            f"\n     if it is NOT secret: brain review allow {i['id']}")


def cmd_undo(a, brain, st):
    from .undo import history, undo
    if a.list:
        for o in history(brain)[:15]:
            say(f"{o['id']}  {o['date']}  {o['title']}")
        return
    r = undo(brain, st, a.id)
    say(f"Undone: {r['title']}")
    if r["back"]:
        say(f"The original is safe in {r['back']}. To file it somewhere else: brain review accept {r['item']} --area AREA")


def cmd_lint(a, brain, _):
    from .lint import lint
    found = lint(brain)
    for title, rows in found.items():
        if rows:
            say(f"{title}: {len(rows)}")
            for r in rows:
                say(f"  - {r}")
    if not any(found.values()):
        say("No problems found.")
        return 0
    return 1


def cmd_connect(a, brain, st):
    from . import agents, connect
    if not a.agent:
        for name in agents.adapters(brain.cfg):
            here = agents.is_installed(name, brain.cfg)
            state = "connected" if connect.is_connected(brain, name) else (f"ready: brain connect {name}" if here else "not installed")
            say(f"{name:10} {state}")
        say(f"{'service':10} {connect.service_state()}")
        return
    if a.agent == "service":
        if a.remove:
            connect.disable_service()
            say("The watcher no longer starts at login.")
            return
        say(f"This creates {connect.unit_path()}:\n\n{connect.unit_text(brain)}")
        if a.dry_run or not ask_yes("Start the watcher now and at every login?", a.yes):
            return
        connect.enable_service(brain)
        time.sleep(1.5)
        say(f"Watcher: {connect.service_state()}")
        return
    if a.agent not in agents.adapters(brain.cfg):
        raise BrainError(f"Unknown agent. Choose from: {', '.join(agents.adapters(brain.cfg))}, service")
    changes = connect.edits(brain, st, a.agent, a.remove)
    if not changes:
        say("Nothing to change.")
        return
    say(connect.show_diff(changes) + "\n")
    if a.agent == "opencode" and not a.remove:
        say("Note: once this file exists, OpenCode reads it instead of ~/.claude/CLAUDE.md.\n")
    if a.dry_run or not ask_yes("Make these changes? (a copy of each file is kept)", a.yes):
        return
    for copy in connect.apply_edits(brain, st, a.agent, changes, a.remove):
        say(f"Copy of the old file: {copy}")
    say("Disconnected." if a.remove else f"Connected {a.agent}. Start a new session to use it.")


def cmd_backup(a, brain, st):
    from .backup import backup
    r = backup(brain, st, lambda name: ask_yes(f"Create the PRIVATE GitHub repository {name}?", a.create))
    say(f"Backed up to {r['url']} (private)")
    for rel, why in r["skipped"]:
        say(f"Skipped: {rel} ({why})")


def cmd_release_check(a):
    from .release import release_check
    bad = release_check(Path(a.path))
    for b in bad:
        say(f"PROBLEM  {b}")
    say(f"\nFAILED: {len(bad)} problems. Do not publish yet." if bad else "PASSED: no secrets, personal paths or private terms found.")
    return 1 if bad else 0


def cmd_doctor(a, brain, st):
    from . import agents, connect
    from .watch import watcher_alive
    ok = True

    def row(good, text, fix=""):
        say(f"{'ok  ' if good else 'FIX ' if good is False else 'info'}  {text}" + (f"\n        {fix}" if fix and not good else ""))
        return good is not False
    ok &= row(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}")
    ok &= row(bool(shutil.which("git")), "git", "Install git")
    ok &= row(brain.inbox.is_dir(), f"vault {brain.vault}", "Run: brain init")
    row(True, f"private state {brain.state}")
    have = [n for n in brain.cfg["agents"]["order"] if agents.is_installed(n, brain.cfg)]
    ok &= row(bool(have), f"agents that read new files: {', '.join(have) or 'none'}", "Install and sign in to one agent from the README")
    for n in agents.adapters(brain.cfg):
        if agents.is_installed(n, brain.cfg):
            row(True if connect.is_connected(brain, n) else None, f"{n} {'connected' if connect.is_connected(brain, n) else 'not connected'}",
                f"Run: brain connect {n}")
    if sys.platform == "linux" and shutil.which("codex"):
        try:
            works = subprocess.run(["codex", "sandbox", "--", "true"], capture_output=True, stdin=subprocess.DEVNULL,
                                   timeout=20).returncode == 0
        except subprocess.TimeoutExpired:
            works = False
        row(True if works else None, "codex sandbox" + ("" if works else " cannot start, so Codex must ask before each command"),
            "See 'Codex cannot run commands' in the README")
    ok &= row(watcher_alive(brain), "background watcher", "Run: brain connect service")
    row(True if shutil.which("tesseract") or find_spec("rapidocr_onnxruntime") else None, "text recognition for scans and images",
        "Optional: reinstall with the [ocr] extra")
    row(True if find_spec("faster_whisper") else None, "speech recognition for recordings",
        "Optional: reinstall with the [audio] extra")
    row(True if shutil.which("gh") else None, "GitHub tool for backups", "Optional: https://cli.github.com")
    row(True, f"blocklist for release-check: {config_home() / 'blocklist.txt'}")
    return 0 if ok else 1


def cmd_watch(a, brain, _):
    from .watch import watch
    watch(brain, once=a.once)


def build_parser():
    p = argparse.ArgumentParser(prog="brain", description="Your shared second brain.")
    p.add_argument("--vault", help="use this vault instead of the default one")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, fn, text, **kw):
        s = sub.add_parser(name, help=text, description=text, **kw)
        s.set_defaults(fn=fn)
        return s
    s = add("init", cmd_init, "create a brain, or add folders for new areas")
    s.add_argument("path", nargs="?")
    s.add_argument("--no-default", action="store_true", help="do not make this the default vault")
    s = add("add", cmd_add, "copy files or web links into the inbox")
    s.add_argument("items", nargs="+")
    add("status", cmd_status, "show what is filed, waiting and needing attention")
    s = add("search", cmd_search, "find pages")
    s.add_argument("words", nargs="+")
    s.add_argument("--limit", type=int, default=8)
    s.add_argument("--json", action="store_true")
    s = add("save", cmd_save, "save a session summary (read from standard input)",
            formatter_class=argparse.RawDescriptionHelpFormatter, epilog="example:\n\n" + EXAMPLE)
    s.add_argument("--title", required=True)
    s.add_argument("--area", required=True)
    s.add_argument("--project", help="project page to create or update")
    s.add_argument("--agent", help="which agent is saving")
    s.add_argument("--link", action="append", default=[], help="another page this touches (repeatable)")
    s.add_argument("--file", help="read the summary from a file")
    s = add("review", cmd_review, "decide about uncertain or held items")
    s.add_argument("action", nargs="?", choices=["list", "accept", "allow", "retry"], default="list")
    s.add_argument("id", nargs="?", type=int)
    s.add_argument("--area")
    s.add_argument("--yes", action="store_true")
    s = add("undo", cmd_undo, "reverse the last filed item or saved session")
    s.add_argument("id", nargs="?")
    s.add_argument("--list", action="store_true", help="show what can be undone")
    add("lint", cmd_lint, "check the wiki for problems")
    s = add("connect", cmd_connect, "connect an agent, or 'service' for the background watcher")
    s.add_argument("agent", nargs="?")
    s.add_argument("--remove", action="store_true")
    s.add_argument("--dry-run", action="store_true", help="only show the changes")
    s.add_argument("--yes", action="store_true", help="do not ask")
    s = add("backup", cmd_backup, "upload the vault to your private GitHub repository")
    s.add_argument("--create", action="store_true", help="agree to create the private repository")
    s = add("release-check", cmd_release_check, "scan a tool repository for private data before publishing")
    s.add_argument("path", nargs="?", default=".")
    add("doctor", cmd_doctor, "check the installation")
    s = add("watch", cmd_watch, "run the watcher in this terminal")
    s.add_argument("--once", action="store_true", help="file what is there now, then stop")
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.cmd == "watch" else logging.WARNING, format="%(message)s")
    try:
        if a.fn in (cmd_init, cmd_release_check):
            return a.fn(a) or 0
        brain = find_brain(a.vault)
        # search and save must also work inside read-only sandboxes
        st = None if a.fn in (cmd_search, cmd_save, cmd_lint, cmd_watch) else State(brain)
        return a.fn(a, brain, st) or 0
    except BrainError as e:
        print(f"brain: {e}", file=sys.stderr)
        return 1
    except BrokenPipeError:  # output was cut short, for example by "| head"
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
