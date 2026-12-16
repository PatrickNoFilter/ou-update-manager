"""Manage the scoped sudoers rule that makes the startup apt refresh silent.

OU Update Manager never stores a sudo password.  What makes the automatic
``apt-get update`` at login work without a prompt is one narrowly scoped
sudoers drop-in::

    # /etc/sudoers.d/ou-update-manager
    <user> ALL=(root) NOPASSWD: /usr/bin/apt-get update

It is installed (and removed) through ``pkexec``, so the password is typed in
the system's PolicyKit dialog and never reaches the app or its config.
"""

from __future__ import annotations

import os
import pwd
import tempfile

from . import util

RULE_PATH = "/etc/sudoers.d/ou-update-manager"
APT_GET = "/usr/bin/apt-get"
RULE_COMMENT = "# Let OU Update Manager refresh package lists without a password prompt."


def current_user() -> str:
    return (os.environ.get("USER") or os.environ.get("LOGNAME")
            or pwd.getpwuid(os.getuid()).pw_name)


def rule_text(user: str | None = None) -> str:
    return (f"{RULE_COMMENT}\n"
            f"{user or current_user()} ALL=(root) NOPASSWD: {APT_GET} update\n")


def is_installed() -> bool:
    """True when ``apt-get update`` may run without a password right now."""
    proc = util.run(["sudo", "-n", "-l", APT_GET, "update"], timeout=20)
    return proc.returncode == 0


def _visudo() -> str | None:
    path = util.which("visudo")
    if path:
        return path
    for candidate in ("/usr/sbin/visudo", "/usr/local/sbin/visudo"):
        if os.path.exists(candidate):
            return candidate
    return None


def _validate(path: str) -> tuple[bool, str]:
    visudo = _visudo()
    if not visudo:
        return False, "visudo not found (install sudo)"
    proc = util.run([visudo, "-c", "-f", path], timeout=30)
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


def install(interactive: bool = True) -> tuple[bool, str]:
    """Install the sudoers drop-in; the password is typed in the pkexec dialog."""
    if is_installed():
        return True, "silent refresh is already enabled"
    if not util.which("pkexec"):
        return False, "pkexec is not available, install polkit"
    if not interactive:
        return False, "a password is required to install the sudoers rule"

    fd, tmp = tempfile.mkstemp(prefix="ou-sudoers-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(rule_text())
        ok, msg = _validate(tmp)
        if not ok:
            return False, f"sudoers rule failed validation: {msg}"
        proc = util.run(["pkexec", util.which("install") or "install",
                         "-m", "0440", "-o", "root", "-g", "root", tmp, RULE_PATH],
                        timeout=300)
    finally:
        os.unlink(tmp)

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return False, detail or "authorisation was cancelled"
    if not is_installed():
        return False, "rule installed, but sudo still asks for a password"
    return True, "silent refresh enabled"


def remove(interactive: bool = True) -> tuple[bool, str]:
    """Remove the sudoers drop-in through pkexec."""
    if not os.path.exists(RULE_PATH):
        return True, "silent refresh is already disabled"
    if not util.which("pkexec"):
        return False, "pkexec is not available, install polkit"
    if not interactive:
        return False, "a password is required to remove the sudoers rule"
    proc = util.run(["pkexec", util.which("rm") or "rm", "-f", RULE_PATH], timeout=300)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return False, detail or "authorisation was cancelled"
    return True, "silent refresh disabled"
