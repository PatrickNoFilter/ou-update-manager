"""Work out what is actually running on this machine and would be hit by an update."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Iterable

from . import data
from . import util
from .apt_backend import PackageUpdate, file_list


# --------------------------------------------------------------------------- #
# live system snapshot
# --------------------------------------------------------------------------- #

@dataclass
class RunningState:
    pid: int = 0
    comm: str = ""
    kernel: str = ""
    session_type: str = ""
    desktop: str = ""
    distro: str = ""
    distro_unstable: bool = False
    display_manager: str = ""
    systemd: bool = False
    reboot_pending: bool = False
    boot_time: float = 0.0


def _read(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return default


def running_state() -> RunningState:
    st = RunningState()
    st.kernel = util.run_out(["uname", "-r"]).strip()
    st.session_type = os.environ.get("XDG_SESSION_TYPE", "") or "unknown"
    st.desktop = os.environ.get("XDG_CURRENT_DESKTOP", "") or "unknown"
    unstable, pretty = util.distro_is_unstable()
    st.distro_unstable = unstable
    st.distro = pretty
    st.systemd = os.path.isdir("/run/systemd/system")
    st.reboot_pending = os.path.exists("/var/run/reboot-required")
    for dm in ("lightdm", "gdm3", "sddm", "lxdm", "xdm"):
        if os.path.exists(f"/run/{dm}.pid") or _pidof(dm):
            st.display_manager = dm
            break
    return st


def _pidof(name: str) -> list[int]:
    out = util.run_out(["pidof", name])
    return [int(x) for x in out.split() if x.isdigit()]


# --------------------------------------------------------------------------- #
# /proc scanning
# --------------------------------------------------------------------------- #

def _clean_path(path: str) -> str:
    if path.endswith(" (deleted)"):
        path = path[: -len(" (deleted)")]
    return path


def open_objects() -> dict[str, set[tuple[int, str]]]:
    """realpath -> {(pid, comm)} for every mapped file / binary."""
    result: dict[str, set[tuple[int, str]]] = {}
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return result

    for pid_s in pids:
        pid = int(pid_s)
        comm = _read(f"/proc/{pid}/comm")
        if not comm:
            continue
        try:
            with open(f"/proc/{pid}/maps", "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    parts = line.split(None, 5)
                    if len(parts) < 6:
                        continue
                    path = parts[5].strip()
                    if not path.startswith("/"):
                        continue
                    path = _clean_path(path)
                    result.setdefault(path, set()).add((pid, comm))
        except OSError:
            continue
        # also the executable itself (for binaries not mmapped from a lib)
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
            exe = _clean_path(exe)
            if exe.startswith("/"):
                result.setdefault(exe, set()).add((pid, comm))
        except OSError:
            pass
    return result


def process_units() -> dict[int, str]:
    """pid -> systemd unit name (best effort, from cgroups)."""
    units: dict[int, str] = {}
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return units
    for pid_s in pids:
        text = _read(f"/proc/{pid_s}/cgroup")
        if not text:
            continue
        for line in text.splitlines():
            for chunk in line.split("/"):
                chunk = chunk.strip()
                if chunk.endswith(".service") or chunk.endswith(".scope"):
                    units[int(pid_s)] = chunk
                    break
    return units


# --------------------------------------------------------------------------- #
# impact analysis
# --------------------------------------------------------------------------- #

@dataclass
class ImpactReport:
    components: dict[str, dict] = field(default_factory=dict)   # key -> info
    processes: dict[str, list[tuple[int, str, str]]] = field(default_factory=dict)  # pkg -> list
    services: dict[str, list[str]] = field(default_factory=dict)  # pkg -> services
    reboot: bool = False
    session_restart: bool = False
    service_restarts: bool = False
    critical_files: list[str] = field(default_factory=list)


def analyse(plan_packages: Iterable[PackageUpdate], state: RunningState | None = None) -> ImpactReport:
    state = state or running_state()
    report = ImpactReport()
    objects = open_objects()
    units = process_units() if state.systemd else {}

    for pkg in plan_packages:
        files = [f for f in file_list(pkg.name)
                 if f.startswith("/usr/") or f.startswith("/lib") or f.startswith("/bin")
                 or f.startswith("/sbin") or f.startswith("/etc")]

        hits: dict[int, tuple[str, str]] = {}
        for f in files:
            users = objects.get(os.path.realpath(f)) or objects.get(f)
            if not users:
                continue
            for pid, comm in users:
                if pid == os.getpid():
                    continue
                hits.setdefault(pid, (comm, f))
        if hits:
            pkg.used_by = [(pid, comm, path) for pid, (comm, path) in sorted(hits.items())]
            report.processes[pkg.name] = pkg.used_by
            svc = sorted({units[pid] for pid, _ in hits.items() if pid in units})
            if svc:
                report.services[pkg.name] = svc

        comp = pkg.component
        entry = report.components.setdefault(comp, {
            "label": data.component(comp)["label"],
            "breaks": data.component(comp)["breaks"],
            "restart": data.component(comp)["restart"],
            "packages": [],
        })
        entry["packages"].append(pkg.name)

        kind = data.component(comp)["restart"]
        if kind == "reboot":
            report.reboot = True
        elif kind == "session":
            report.session_restart = True
        elif kind == "service":
            report.service_restarts = True

    # ordering: most severe component first
    order = {"reboot": 0, "session": 1, "service": 2, "none": 3}
    report.components = dict(sorted(
        report.components.items(),
        key=lambda kv: (order.get(kv[1]["restart"], 9), kv[0]),
    ))
    return report


def summary_lines(report: ImpactReport) -> list[str]:
    """Short human summary used in the tray tooltip and status bar."""
    lines = []
    if report.reboot:
        lines.append("Reboot required to finish the update")
    elif report.session_restart:
        lines.append("Log out / log in to finish the update")
    elif report.service_restarts:
        lines.append("Some background services will be restarted")
    return lines
