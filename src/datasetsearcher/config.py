"""config.yaml: everything about this machine (keys, contact, paths, limits,
provider overrides). Searched for in --config, ./config.yaml, then
~/.config/datasetsearcher/config.yaml. Missing file = defaults, no keys.

A key or the contact may be written as a value, or as
    env:NAME     read from an environment variable
    file:PATH    the file's contents (kaggle.json is parsed for its key)
    cmd:COMMAND  the command's output, e.g. cmd:gh auth token
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import yaml

TOP = {"contact_email", "output_dir", "cache_dir", "cache_days", "defaults", "keys", "providers"}
DEFAULTS = {"cap": 1000, "workers": 8, "max_failures": 5}
SEARCH_PATHS = [Path("config.yaml"), Path("~/.config/datasetsearcher/config.yaml").expanduser()]


def resolve(value: str) -> str:
    """The secret a config value points at ('' when it cannot be read)."""
    v = str(value or "").strip()
    try:
        if v.startswith("env:"):
            return os.environ.get(v[4:].strip(), "")
        if v.startswith("file:"):
            p = Path(v[5:].strip()).expanduser()
            if not p.exists():
                return ""
            text = p.read_text().strip()
            if p.suffix == ".json":  # kaggle.json: {"username": ..., "key": ...}
                d = json.loads(text)
                return f"{d.get('username', '')}:{d.get('key', '')}" if "username" in d else d.get("key", "")
            return text
        if v.startswith("cmd:"):
            r = subprocess.run(shlex.split(v[4:]), capture_output=True, text=True, timeout=20)
            return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return v


@dataclass
class Config:
    path: Path | None = None
    raw: dict = field(default_factory=dict)
    _keys: dict = field(default_factory=dict)

    @property
    def contact(self) -> str:
        return resolve(self.raw.get("contact_email", ""))

    @property
    def output_dir(self) -> Path:
        return self._path(self.raw.get("output_dir", "./results"))

    @property
    def cache_dir(self) -> Path:
        return self._path(self.raw.get("cache_dir", "~/.cache/datasetsearcher"))

    @property
    def cache_days(self) -> float:
        return float(self.raw.get("cache_days", 30))

    def default(self, name: str):
        return {**DEFAULTS, **(self.raw.get("defaults") or {})}[name]

    def _path(self, p: str) -> Path:
        p = Path(p).expanduser()
        if not p.is_absolute() and self.path:
            p = self.path.parent / p
        return p

    def key(self, name: str) -> str:
        if name not in self._keys:
            self._keys[name] = resolve((self.raw.get("keys") or {}).get(name, ""))
        return self._keys[name]

    def keys_for(self, cls) -> dict[str, str]:
        return {k: self.key(k) for k in cls.keys}

    def key_source(self, name: str) -> str:
        """How a key is configured, without its value."""
        v = str((self.raw.get("keys") or {}).get(name, "") or "")
        if not v:
            return "not set"
        return v.split(":", 1)[0] + ":" + v.split(":", 1)[1] if v.split(":", 1)[0] in ("env", "file", "cmd") else "value"

    def provider_options(self, name: str) -> dict:
        return dict((self.raw.get("providers") or {}).get(name) or {})

    def enabled(self, name: str) -> bool:
        return self.provider_options(name).get("enabled", True) is not False


def load_config(path: str | Path | None) -> Config:
    if path:
        candidates = [Path(path).expanduser()]
        if not candidates[0].exists():
            raise FileNotFoundError(f"config file not found: {path}")
    else:
        candidates = [p for p in SEARCH_PATHS if p.exists()]
    if not candidates:
        return Config()
    p = candidates[0].resolve()
    raw = yaml.safe_load(p.read_text()) or {}
    unknown = set(raw) - TOP
    if unknown:
        raise ValueError(f"{p}: unknown setting(s) {sorted(unknown)}; known: {sorted(TOP)}")
    unknown = set(raw.get("defaults") or {}) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"{p}: defaults: unknown setting(s) {sorted(unknown)}")
    return Config(p, raw)
