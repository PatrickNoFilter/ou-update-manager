"""Thin, dependency-free wrapper around apt / dpkg command line tools."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from . import util
from . import data


@dataclass
class PackageUpdate:
    name: str
    arch: str = ""
    installed: str = ""
    candidate: str = ""
    origin: str = ""            # e.g. "Debian:13-updates" / "Debian-Security:13"
    archive: str = ""           # e.g. "Debian"
    suite: str = ""
    section: str = ""
    priority: str = ""
    essential: bool = False
    description: str = ""
    is_new: bool = False
    is_security: bool = False
    is_third_party: bool = False
    is_held: bool = False
    jump: str = "patch"
    size_download: int = 0
    size_install: int = 0
    deps_added: list[str] = field(default_factory=list)
    conffiles_modified: list[str] = field(default_factory=list)
    component: str = "generic"
    base_risk: int = 0
    # filled in by risk.py / impact.py
    score: int = 0
    level: str = "SAFE"
    signals: list[tuple[int, str]] = field(default_factory=list)
    note: str = ""
    used_by: list[tuple[int, str, str]] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        return f"{self.name}:{self.arch}" if self.arch and self.arch != "all" else self.name

    @property
    def needs_reboot(self) -> bool:
        return data.component(self.component)["restart"] == "reboot"

    @property
    def restart_kind(self) -> str:
        return data.component(self.component)["restart"]


@dataclass
class Plan:
    upgrades: list[PackageUpdate] = field(default_factory=list)
    installs: list[PackageUpdate] = field(default_factory=list)
    removals: list[tuple[str, str]] = field(default_factory=list)
    raw_simulation: str = ""
    error: str = ""

    @property
    def all_packages(self) -> list[PackageUpdate]:
        return self.upgrades + self.installs

    def __bool__(self) -> bool:
        return bool(self.upgrades or self.installs or self.removals)


# --------------------------------------------------------------------------- #
# dpkg metadata
# --------------------------------------------------------------------------- #

def installed_meta() -> dict[str, dict]:
    """Map package name -> installed metadata, one dpkg-query call."""
    fmt = ("${Package}\t${Version}\t${Priority}\t${Essential}\t${Section}\t"
           "${Installed-Size}\t${Status}\n")
    out = util.run_out(["dpkg-query", "-W", "-f=" + fmt])
    meta: dict[str, dict] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        name, version, prio, essential, section, isize, status = parts[:7]
        if "installed" not in status:
            continue
        meta[name] = {
            "version": version,
            "priority": prio,
            "essential": essential == "yes",
            "section": section,
            "installed_size": int(isize or 0),
        }
    return meta


def held_packages() -> set[str]:
    out = util.run_out(["dpkg", "--get-selections"])
    held = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == "hold":
            held.add(parts[0])
    return held


def file_list(package: str) -> list[str]:
    out = util.run_out(["dpkg-query", "-L", package], timeout=30)
    return [p for p in out.splitlines() if p.startswith("/")]


def conffiles(package: str) -> list[tuple[str, str]]:
    """Return [(path, shipped_md5)] for a package's conffiles."""
    out = util.run_out(["dpkg-query", "-W", "-f=${Conffiles}", package], timeout=30)
    result = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("/"):
            continue
        bits = line.rsplit(" ", 1)
        if len(bits) == 2:
            result.append((bits[0], bits[1]))
    return result


def modified_conffiles(package: str, limit: int = 60) -> list[str]:
    """Conffiles the user (or a tool) edited locally; upgrades may conflict."""
    changed = []
    for path, shipped in conffiles(package)[:limit]:
        try:
            with open(path, "rb") as fh:
                actual = hashlib.md5(fh.read()).hexdigest()
        except OSError:
            continue  # deleted config, not a conflict per se
        if shipped and actual != shipped:
            changed.append(path)
    return changed


# --------------------------------------------------------------------------- #
# apt metadata
# --------------------------------------------------------------------------- #

def _parse_show(text: str) -> dict[str, list[dict]]:
    """Parse `apt-cache show` output into {package: [paragraph, ...]}."""
    result: dict[str, list[dict]] = {}
    para: dict[str, str] = {}
    key = None
    for raw in text.splitlines():
        if not raw.strip():
            if para.get("Package"):
                result.setdefault(para["Package"], []).append(para)
            para, key = {}, None
            continue
        if raw[0] in " \t" and key:
            para[key] += " " + raw.strip()
            continue
        if ":" in raw:
            key, val = raw.split(":", 1)
            key = key.strip()
            para[key] = val.strip()
    if para.get("Package"):
        result.setdefault(para["Package"], []).append(para)
    return result


def cache_show(packages: list[str]) -> dict[str, list[dict]]:
    if not packages:
        return {}
    # chunk to stay well below ARG_MAX
    result: dict[str, list[dict]] = {}
    for i in range(0, len(packages), 200):
        chunk = packages[i:i + 200]
        out = util.run_out(["apt-cache", "show"] + chunk, timeout=120)
        for name, paras in _parse_show(out).items():
            result.setdefault(name, []).extend(paras)
    return result


def _parse_dep_list(text: str) -> set[str]:
    names = set()
    for token in re.split(r"[,\s]+", text or ""):
        token = token.strip()
        if not token:
            continue
        name = re.split(r"[(|:\[]", token, 1)[0].strip()
        if name and name not in ("|",):
            names.add(name)
    return names


def _split_origin(origin: str) -> tuple[str, str]:
    """'Debian-Security:13/stable-security' -> ('Debian-Security', '13/stable-security')."""
    if ":" in origin:
        archive, suite = origin.split(":", 1)
        return archive, suite
    return origin, ""


DEBIAN_ARCHIVES = {
    "debian", "debian-security", "debian-backports", "debian-ports",
    "ubuntu", "ubuntu-security", "ubuntu-updates", "ubuntu-backports",
}


# --------------------------------------------------------------------------- #
# simulation
# --------------------------------------------------------------------------- #

_INST_RE = re.compile(r"^Inst (\S+) (?:\[([^\]]*)\] )?\(([^ ]+) (\S+) \[([^\]]+)\]\)")
_REMV_RE = re.compile(r"^Remv (\S+) \[([^\]]*)\]")


def simulate_dist_upgrade() -> Plan:
    """Dry-run a full upgrade and parse the resulting action list."""
    proc = util.run(
        ["apt-get", "-s", "-q",
         "-o", "Debug::NoLocking=1",
         "-o", "APT::Get::Show-User-Simulation-Note=false",
         "dist-upgrade"],
        timeout=180,
    )
    plan = Plan(raw_simulation=proc.stdout + proc.stderr)
    if proc.returncode != 0:
        plan.error = (proc.stderr or proc.stdout).strip().splitlines()[-1] if proc.stdout or proc.stderr else "apt-get simulation failed"
        return plan

    staged: list[tuple[str, str, str, str, str, bool]] = []  # name, arch, old, new, origin, is_new
    for line in proc.stdout.splitlines():
        m = _INST_RE.match(line)
        if m:
            name_arch, old, new, origin, arch = m.groups()
            name, _, arch2 = name_arch.partition(":")
            staged.append((name, arch2 or arch or "", old or "", new, origin, old is None))
            continue
        m = _REMV_RE.match(line)
        if m:
            name_arch, old = m.groups()
            name = name_arch.split(":")[0]
            plan.removals.append((name, old))

    names = sorted({s[0] for s in staged})
    meta = installed_meta()
    shows = cache_show(names)
    held = held_packages()
    unstable, distro_name = util.distro_is_unstable()

    for name, arch, old, new, origin, is_new in staged:
        pkg = PackageUpdate(name=name, arch=arch, installed=old, candidate=new,
                            origin=origin, is_new=is_new)
        pkg.archive, pkg.suite = _split_origin(origin)
        pkg.is_security = "security" in origin.lower()
        pkg.is_third_party = pkg.archive.lower() not in DEBIAN_ARCHIVES
        pkg.is_held = name in held

        info = meta.get(name, {})
        pkg.section = info.get("section", "")
        pkg.priority = info.get("priority", "")
        pkg.essential = bool(info.get("essential"))
        pkg.size_install = int(info.get("installed_size", 0)) * 1024

        paragraphs = shows.get(name, [])
        chosen = None
        for para in paragraphs:
            if para.get("Version") == new:
                chosen = para
                break
        if chosen is None and paragraphs:
            chosen = paragraphs[0]
        if chosen:
            pkg.section = chosen.get("Section", pkg.section)
            pkg.priority = chosen.get("Priority", pkg.priority)
            try:
                pkg.size_download = int(chosen.get("Size", "0"))
            except ValueError:
                pkg.size_download = 0
            try:
                pkg.size_install = int(chosen.get("Installed-Size", "0")) * 1024 or pkg.size_install
            except ValueError:
                pass
            pkg.description = chosen.get("Description", "").strip()
            if not is_new:
                installed_deps = set()
                # compare dependency lists of old vs new version
                for para in paragraphs:
                    if para.get("Version") == old:
                        installed_deps = _parse_dep_list(para.get("Depends", "")) | \
                                         _parse_dep_list(para.get("Pre-Depends", ""))
                        break
                new_deps = _parse_dep_list(chosen.get("Depends", "")) | \
                           _parse_dep_list(chosen.get("Pre-Depends", ""))
                pkg.deps_added = sorted(new_deps - installed_deps)

        pkg.component, pkg.base_risk = data.classify(name)
        pkg.note = data.note_for(name) or ""
        pkg.jump = util.version_jump(old, new) if old else "new"

        if is_new:
            plan.installs.append(pkg)
        else:
            plan.upgrades.append(pkg)

    plan.upgrades.sort(key=lambda p: p.name)
    plan.installs.sort(key=lambda p: p.name)
    return plan


def last_apt_history(limit: int = 3) -> list[str]:
    """Return the last few apt transactions (for the rollback view)."""
    path = "/var/log/apt/history.log"
    entries: list[str] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return entries
    blocks = [b for b in text.split("\n\n") if b.strip()]
    for block in blocks[-limit:]:
        entries.append(block.strip())
    return entries


def reboot_required_flag() -> bool:
    return os.path.exists("/var/run/reboot-required")


def kernel_running() -> str:
    return util.run_out(["uname", "-r"]).strip()


def kernel_installed_latest() -> str:
    proc = util.run(["dpkg-query", "-W", "-f=${Package} ${Version}\n", "linux-image-amd64"])
    return proc.stdout.strip()
