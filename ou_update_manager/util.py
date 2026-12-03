"""Shared helpers: subprocess wrappers, version maths, paths, formatting."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Optional, Sequence

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STATE_DIR = os.path.expanduser("~/.local/state/ou-update-manager")
REPORT_DIR = os.path.join(STATE_DIR, "reports")
BACKUP_DIR = os.path.join(STATE_DIR, "backups")
LOG_DIR = os.path.join(STATE_DIR, "logs")
CONFIG_DIR = os.path.expanduser("~/.config/ou-update-manager")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
CACHE_FILE = os.path.join(STATE_DIR, "last-check.json")

DEFAULT_CONFIG = {
    "check_interval_minutes": 360,
    "check_on_start": True,
    "notify": True,
    "notify_only_when_changed": True,
    "keep_local_config": True,       # pass --force-confold to dpkg
    "backup_etc": True,              # tar /etc before applying
    "auto_refresh_apt": True,        # run apt-get update before checking
    "safe_only_threshold": 39,       # "install safe updates" installs <= this score
    "terminal": "",                  # override terminal command
}


# --------------------------------------------------------------------------- #
# process helpers
# --------------------------------------------------------------------------- #

def which(name: str) -> Optional[str]:
    return shutil.which(name)


def run(cmd: Sequence[str], timeout: int = 180, check: bool = False,
        env: Optional[dict] = None) -> subprocess.CompletedProcess:
    """Run a command capturing text output. Never raises unless check=True."""
    full_env = dict(os.environ)
    full_env.setdefault("LC_ALL", "C.UTF-8")
    full_env.setdefault("LANG", "C.UTF-8")
    if env:
        full_env.update(env)
    try:
        proc = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=full_env,
            check=False,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: timed out")
    if check and proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed ({proc.returncode}): {proc.stderr}")
    return proc


def run_out(cmd: Sequence[str], timeout: int = 180) -> str:
    return run(cmd, timeout=timeout).stdout


# --------------------------------------------------------------------------- #
# version maths
# --------------------------------------------------------------------------- #

def strip_epoch(version: str) -> tuple[int, str]:
    if ":" in version:
        epoch, rest = version.split(":", 1)
        try:
            return int(epoch), rest
        except ValueError:
            return 0, version
    return 0, version


def upstream_version(version: str) -> str:
    """Drop the epoch and the Debian revision -> upstream version."""
    _, rest = strip_epoch(version)
    # revision is everything after the last '-' (unless it starts with a letter
    # that is part of the upstream version, e.g. 1.0~rc1-1 -> 1.0~rc1)
    if "-" in rest:
        rest = rest.rsplit("-", 1)[0]
    return rest


def _numeric_parts(text: str) -> list[int]:
    parts = []
    for chunk in re.split(r"[.~+_-]", text):
        m = re.match(r"^(\d+)", chunk)
        if m:
            parts.append(int(m.group(1)))
    return parts


def version_jump(old: str, new: str) -> str:
    """Classify a version change: epoch / major / minor / patch / unknown."""
    old_epoch, _ = strip_epoch(old)
    new_epoch, _ = strip_epoch(new)
    if old_epoch != new_epoch:
        return "epoch"
    o = _numeric_parts(upstream_version(old))
    n = _numeric_parts(upstream_version(new))
    if not o or not n:
        return "patch"
    if o[0] != n[0]:
        return "major"
    if len(o) > 1 and len(n) > 1 and o[1] != n[1]:
        return "minor"
    return "patch"


def dpkg_compare(a: str, b: str) -> int:
    """Return -1/0/1 using dpkg's own comparison. 0 on failure."""
    if not a or not b:
        return 0
    if run(["dpkg", "--compare-versions", a, "lt", b]).returncode == 0:
        return -1
    if run(["dpkg", "--compare-versions", a, "gt", b]).returncode == 0:
        return 1
    return 0


# --------------------------------------------------------------------------- #
# formatting / misc
# --------------------------------------------------------------------------- #

def human_size(num: float) -> str:
    if num is None:
        return "-"
    for unit in ("B", "kB", "MB", "GB"):
        if abs(num) < 1000 or unit == "GB":
            if unit == "B":
                return f"{int(num)} {unit}"
            return f"{num:.1f} {unit}"
        num /= 1000.0
    return f"{num:.1f} GB"


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            cfg.update(json.load(fh))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    ensure_dir(CONFIG_DIR)
    with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, sort_keys=True)


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def read_os_release() -> dict:
    data = {}
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if "=" in line:
                    key, val = line.split("=", 1)
                    data[key] = val.strip().strip('"')
    except OSError:
        pass
    return data


def distro_is_unstable() -> tuple[bool, str]:
    """Detect alpha/beta/rolling images where breakage is more likely."""
    info = read_os_release()
    haystack = " ".join(
        str(info.get(k, "")) for k in ("NAME", "VERSION", "PRETTY_NAME", "VERSION_CODENAME")
    ).lower()
    for word in ("alpha", "beta", "rc1", "snapshot", "unstable", "sid", "testing"):
        if word in haystack:
            return True, info.get("PRETTY_NAME", "unknown")
    return False, info.get("PRETTY_NAME", "unknown")


def log(message: str) -> None:
    """Append a line to the activity log (best effort)."""
    try:
        ensure_dir(LOG_DIR)
        with open(os.path.join(LOG_DIR, "activity.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


def eprint(*args) -> None:
    print(*args, file=sys.stderr)
