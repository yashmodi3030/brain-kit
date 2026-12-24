"""Where things live, and the user's settings."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from pathlib import Path

import yaml


class BrainError(Exception):
    """A problem we can explain to the user in one plain sentence."""


DEFAULTS = {
    "areas": {
        "projects": "Things being built or worked on",
        "personal": "Life admin, health, money, people, plans",
        "hackathons": "Hackathon briefs, ideas, submissions, results",
        "study": "Courses, notes, papers, exams, learning",
        "startup": "Startup ideas, markets, customers, strategy",
    },
    "agents": {
        "order": ["claude", "codex", "gemini"],
        "models": {"claude": "sonnet"},
        "timeout_seconds": 240,
        "daily_call_limit": 50,
        "custom": {},
    },
    "ingest": {
        "confidence_threshold": 0.65,
        "settle_seconds": 3,
        "max_file_mb": 200,
        "max_text_chars": 60000,
        "fetch_links": True,
    },
    "backup": {"repo": "Brain-Backup", "remind_after_days": 30},
    "lint": {"stale_after_days": 180},
}

CONFIG_TEXT = """\
# brain-kit settings for this vault. Save the file and the watcher picks it up.

# One folder per area is created in raw/ and wiki/. Use lowercase names
# without spaces. After adding one, run: brain init
areas:
{areas}
agents:
  # Tried from left to right when a file needs to be understood.
  # Also available: agy, opencode (read the privacy note in the README first).
  order: [claude, codex, gemini]
  models:            # optional; leave an agent out to use its own default
    claude: sonnet
  timeout_seconds: 240
  daily_call_limit: 50
  custom: {{}}         # see docs/ADAPTERS.md

ingest:
  confidence_threshold: 0.65   # below this, items go to raw/_review/
  settle_seconds: 3
  max_file_mb: 200
  max_text_chars: 60000        # how much of a long document the model sees
  fetch_links: true

backup:
  repo: Brain-Backup
  remind_after_days: 30

lint:
  stale_after_days: 180
"""

AREA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "brain-kit"


def state_home() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "brain-kit"


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if key != "areas" and isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif value is not None:
            out[key] = value
    return out


def default_config_text() -> str:
    areas = "".join(f"  {k}: {v}\n" for k, v in DEFAULTS["areas"].items())
    return CONFIG_TEXT.format(areas=areas)


class Brain:
    """One vault, its settings and its private state folder."""

    def __init__(self, vault: Path):
        self.vault = Path(vault).expanduser().resolve()
        self.config_path = self.vault / ".brain" / "config.yaml"
        digest = hashlib.sha256(str(self.vault).encode()).hexdigest()[:10]
        # State lives outside the vault so it is never synced, committed or read by agents.
        self.state = state_home() / digest
        self.cfg = self._load()

    def _load(self) -> dict:
        data = {}
        if self.config_path.exists():
            try:
                data = yaml.safe_load(self.config_path.read_text("utf-8")) or {}
            except yaml.YAMLError as e:
                raise BrainError(f"{self.config_path} is not valid YAML: {e}") from e
        cfg = _merge(DEFAULTS, data)
        if isinstance(cfg["areas"], list):
            cfg["areas"] = {a: "" for a in cfg["areas"]}
        for area in cfg["areas"]:
            if not AREA_RE.match(str(area)):
                raise BrainError(f"Area name '{area}' must be lowercase letters, digits or dashes.")
        return cfg

    def reload(self) -> None:
        self.cfg = self._load()

    @property
    def areas(self) -> dict:
        return self.cfg["areas"]

    @property
    def inbox(self) -> Path:
        return self.vault / "inbox"

    @property
    def review_dir(self) -> Path:
        return self.vault / "raw" / "_review"

    @property
    def held(self) -> Path:
        return self.state / "held"

    @property
    def pending_saves(self) -> Path:
        return self.state / "pending-saves"


def remember_vault(vault: Path) -> None:
    config_home().mkdir(parents=True, exist_ok=True)
    (config_home() / "config.json").write_text(json.dumps({"vault": str(vault)}, indent=2))


def find_brain(explicit: str | None = None) -> Brain:
    path = explicit or os.environ.get("BRAIN_VAULT")
    if not path:
        pointer = config_home() / "config.json"
        if pointer.exists():
            path = json.loads(pointer.read_text())["vault"]
    if not path:
        raise BrainError("No brain yet. Create one with: brain init \"/path/to/your vault\"")
    brain = Brain(Path(path))
    if not brain.config_path.exists():
        raise BrainError(f"No brain found at {brain.vault}. Run: brain init \"{brain.vault}\"")
    return brain
