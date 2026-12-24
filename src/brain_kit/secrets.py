"""Spot likely passwords, API keys and private keys."""
from __future__ import annotations

import fnmatch
import hashlib
import re

PATTERNS = {
    "private key": r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----",
    "AWS key": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})",
    "API key": r"\bsk-(?:ant-|proj-|or-)?[A-Za-z0-9_-]{24,}",
    "Google API key": r"\bAIza[0-9A-Za-z_-]{35}",
    "Slack token": r"\bxox[abprs]-[0-9A-Za-z-]{10,}",
    "Stripe key": r"\b[sr]k_live_[0-9A-Za-z]{16,}",
    "GitLab token": r"\bglpat-[0-9A-Za-z_-]{20,}",
    "Hugging Face token": r"\bhf_[A-Za-z0-9]{30,}",
    "web token": r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}",
}
ASSIGN = re.compile(
    r"""(?i)(?<![A-Za-z])(?:[a-z0-9]+[_-])*(password|passwd|passcode|pwd|passphrase|api[_ -]?key|secret[_ -]?key|"""
    r"""client[_ -]?secret|access[_ -]?token|auth[_ -]?token|recovery (?:code|phrase)|seed phrase)"""
    r"""["'*`]*[ \t]*(?:[:=]|[ \t]is[ \t])[ \t]*["'*`]*([^\s"'`,;]{6,})"""
)
PLACEHOLDER = re.compile(
    r"(?i)^(?:x{3,}|\*{3,}|\.{3,}|your|my[_-]|example|changeme|placeholder|redacted|none|null|true|false|"
    r"undefined|string|required|optional|process\.|os\.|env|self\.|config|settings|get|input|getpass)"
)
RISKY_NAMES = ["id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".env", ".env.*", "*.pem", "*.key", "*.p12",
               "*.pfx", "*.kdbx", "*.ppk", "*.keystore", "*.jks", ".netrc", ".pgpass", "credentials.json"]
SAFE_NAMES = [".env.example", ".env.sample", ".env.template"]
_COMPILED = {k: re.compile(v) for k, v in PATTERNS.items()}


def fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def find_secrets(text: str, allowed: set[str] = frozenset()) -> list[tuple[str, str]]:
    """Return (kind, value) pairs. `allowed` holds fingerprints the user has cleared."""
    hits = []
    for kind, rx in _COMPILED.items():
        hits += [(kind, m.group(0)) for m in rx.finditer(text)]
    for m in ASSIGN.finditer(text):
        value = m.group(2)
        if PLACEHOLDER.match(value) or any(c in value for c in "()[]{}<>$") or value.startswith(("http", "/")):
            continue
        # "password: required" is prose; a secret usually mixes character types or is long.
        if value.isalpha() and value.islower() and len(value) < 12:
            continue
        hits.append((m.group(1).lower(), value))
    return [(k, v) for k, v in hits if fingerprint(v) not in allowed]


def risky_name(name: str) -> bool:
    low = name.lower()
    return not any(fnmatch.fnmatch(low, p) for p in SAFE_NAMES) and any(fnmatch.fnmatch(low, p) for p in RISKY_NAMES)


def scan_bytes(data: bytes, allowed: set[str] = frozenset()) -> list[tuple[str, str]]:
    if b"\0" in data[:8192]:  # binary: only look for unmistakable markers
        return [("private key", "private key block")] if re.search(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=\s]{100}", data) else []
    return find_secrets(data.decode("utf-8", "replace"), allowed)


def redact(text: str) -> str:
    for _, value in find_secrets(text):
        text = text.replace(value, "[removed: looked like a secret]")
    return text
