"""`brain backup`: push the vault to a PRIVATE GitHub repository, only when asked."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time

from .config import Brain, BrainError
from .secrets import scan_bytes
from .state import State
from .vault import GITHUB_LIMIT, commit, git, vault_lock


def gh(*args, check=True):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=90)
    if check and r.returncode:
        raise BrainError(f"GitHub command failed: {r.stderr.strip()[:300]}")
    return r


def repo_info(owner: str, name: str) -> dict | None:
    r = gh("repo", "view", f"{owner}/{name}", "--json", "visibility,nameWithOwner,url", check=False)
    if r.returncode:
        if "Could not resolve" in r.stderr or "not found" in r.stderr.lower():
            return None
        raise BrainError(f"Could not check the repository, so nothing was uploaded: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout)


def require_private(owner: str, name: str) -> dict:
    info = repo_info(owner, name)
    if not info:
        raise BrainError(f"Repository {owner}/{name} was not found. Nothing was uploaded.")
    if info.get("visibility") != "PRIVATE":
        raise BrainError(f"STOPPED: {owner}/{name} is {str(info.get('visibility')).lower()}, not private. Nothing was uploaded.")
    if info["nameWithOwner"].lower() != f"{owner}/{name}".lower():
        raise BrainError(f"STOPPED: {owner}/{name} now points to {info['nameWithOwner']}. Nothing was uploaded.")
    return info


def unsafe_history(brain: Brain, st: State, since: str | None) -> list[str]:
    """Secrets or oversized files inside commits that would be uploaded."""
    args = ["rev-list", "--objects", "HEAD"] + ([f"^{since}"] if since else [])
    names = dict(line.partition(" ")[::2] for line in git(brain.vault, *args).stdout.splitlines())
    checked = git(brain.vault, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)", data="\n".join(names)).stdout
    allowed, bad = st.allowed(), []
    for line in checked.splitlines():
        sha, kind, size = line.split()
        if kind != "blob":
            continue
        if int(size) > GITHUB_LIMIT:
            bad.append(f"{names[sha]}: too large for GitHub")
        elif int(size) <= 20 * 1024 * 1024:
            hits = scan_bytes(git(brain.vault, "cat-file", "blob", sha, text=False).stdout, allowed)
            if hits:
                bad.append(f"{names[sha]}: may contain a {hits[0][0]}")
    return bad


def backup(brain: Brain, st: State, confirm_create) -> dict:
    """`confirm_create(full_name)` must return True before a repository is created."""
    if not shutil.which("gh"):
        raise BrainError("Backup needs the GitHub command line tool. Install it from https://cli.github.com, then run: gh auth login")
    if gh("auth", "status", check=False).returncode:
        raise BrainError("You are not signed in to GitHub. Run: gh auth login")
    name = brain.cfg["backup"]["repo"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", str(name)):
        raise BrainError("backup.repo in the settings must be a plain repository name.")
    owner = gh("api", "user", "--jq", ".login").stdout.strip()
    if repo_info(owner, name) is None:
        if not confirm_create(f"{owner}/{name}"):
            raise BrainError("No repository was created and nothing was uploaded.")
        gh("repo", "create", f"{owner}/{name}", "--private", "--description", "Private backup of my notes")
    require_private(owner, name)
    with vault_lock(brain):
        skipped = commit(brain, st, "Edits made outside brain-kit\n\nBrain-Op: manual\n")
        url = f"https://github.com/{owner}/{name}.git"
        auth = ["-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]
        head = git(brain.vault, *auth, "ls-remote", url, "refs/heads/main").stdout.split()
        remote = head[0] if head else None
        if remote and git(brain.vault, "merge-base", "--is-ancestor", remote, "HEAD", check=False).returncode:
            raise BrainError("The backup contains changes this vault does not have (another computer?). Nothing was uploaded.")
        bad = unsafe_history(brain, st, remote)
        if bad:
            raise BrainError("STOPPED: older versions of these files are not safe to upload:\n  " + "\n  ".join(bad[:20]))
        info = require_private(owner, name)  # checked again immediately before the upload
        git(brain.vault, *auth, "push", "--no-verify", url, "HEAD:refs/heads/main")
    st.set_meta("last_backup", time.time())
    return {"url": info["url"], "skipped": skipped}


def backup_age(brain: Brain, st: State) -> tuple[str, bool]:
    last = st.meta("last_backup")
    if not last:
        return "never (run: brain backup)", True
    days = int((time.time() - last) / 86400)
    late = days > int(brain.cfg["backup"]["remind_after_days"])
    return ("today" if days == 0 else f"{days} days ago") + (" - time for a new one: brain backup" if late else ""), late
