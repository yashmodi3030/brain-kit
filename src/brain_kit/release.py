"""`brain release-check`: make sure the public tool contains nothing private."""
from __future__ import annotations

import getpass
import re
import socket
import subprocess
from pathlib import Path

from .config import BrainError, config_home
from .secrets import find_secrets, scan_bytes

HOME_PATH = re.compile(r"(?:/home|/Users|[A-Z]:\\Users)[/\\](?!(?:you|user|username|name|USER|example|runner)\b|<|\$|\{)[A-Za-z0-9._-]+")
VAULT_FILES = re.compile(r"(?:^|/)(?:profile\.md|index\.md|log\.md|\.obsidian/|inbox/|raw/|sessions/|wiki/|\.brain/)")
COMMON = {"user", "root", "admin", "ubuntu", "home", "localhost", "main", "test"}


def _git(repo, *args, text=True, data=None):
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=false", *args], capture_output=True, text=text, input=data)
    if r.returncode:
        raise BrainError(f"{repo} is not a usable git repository.")
    return r.stdout


def private_terms() -> list[str]:
    path = config_home() / "blocklist.txt"
    if not path.exists():
        raise BrainError(f"Create your private blocklist first: {path}\nOne word or phrase per line (your name, email, "
                         "username, school, project names). It stays on this computer.")
    terms = [x.strip() for x in path.read_text("utf-8").splitlines() if x.strip() and not x.startswith("#")]
    auto = [getpass.getuser(), socket.gethostname()]
    for key in ("user.name", "user.email"):
        auto.append(subprocess.run(["git", "config", "--global", key], capture_output=True, text=True).stdout.strip())
    return sorted({t for t in terms} | {t for t in auto if len(t) >= 4 and t.lower() not in COMMON})


def release_check(repo: Path) -> list[str]:
    """Return every problem found; an empty list means safe to publish."""
    repo = Path(_git(repo, "rev-parse", "--show-toplevel").strip())
    terms = private_terms()
    rx = re.compile("|".join(rf"(?<!\w){re.escape(t)}(?!\w)" for t in terms), re.I) if terms else None
    bad: list[str] = []

    def check_text(where: str, text: str):
        if rx and rx.search(text):
            bad.append(f"{where}: contains a private term")
        if HOME_PATH.search(text):
            bad.append(f"{where}: contains a personal path")
        if find_secrets(text):
            bad.append(f"{where}: may contain a secret")

    def check_file(where: str, name: str, data: bytes):
        if VAULT_FILES.search(name) and "templates/" not in name:
            bad.append(f"{where}: looks like a vault file")
        if b"\0" in data[:8192]:
            if scan_bytes(data) or (rx and rx.search(data.decode("latin-1"))) or HOME_PATH.search(data.decode("latin-1")):
                bad.append(f"{where}: binary file contains private data")
        else:
            check_text(where, data.decode("utf-8", "replace"))

    files = [f for f in _git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0") if f]
    for name in files:
        path = repo / name
        if path.is_file():
            check_text(f"file name {name}", name)
            check_file(name, name, path.read_bytes())
    if subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", "HEAD"], capture_output=True).returncode:
        return sorted(set(bad))  # no commits yet
    names = dict(x.partition(" ")[::2] for x in _git(repo, "rev-list", "--objects", "--all").splitlines())
    for line in _git(repo, "cat-file", "--batch-check=%(objectname) %(objecttype)", data="\n".join(names)).splitlines():
        sha, kind = line.split()
        if kind == "blob":
            check_file(f"history {sha[:8]} {names[sha]}", names[sha], _git(repo, "cat-file", "blob", sha, text=False))
    for rec in _git(repo, "log", "--all", "--format=%h%x1f%an %ae %cn %ce%x1f%B%x1e").split("\x1e"):
        parts = rec.strip().split("\x1f")
        if len(parts) == 3:
            check_text(f"commit {parts[0]} author", parts[1])
            check_text(f"commit {parts[0]} message", parts[2])
    return sorted(set(bad))
