"""The scoring engine: how much can this update hurt the running system?"""

from __future__ import annotations

import os
from typing import Iterable, Optional

from . import data
from . import util
from .apt_backend import PackageUpdate, Plan, file_list


def assess(pkg: PackageUpdate, used_by: Optional[list] = None,
           unstable: bool = False, removals: int = 0) -> PackageUpdate:
    """Fill pkg.score / pkg.level / pkg.signals in place and return it."""
    comp = data.component(pkg.component)
    score = float(pkg.base_risk)
    signals: list[tuple[int, str]] = []

    signals.append((pkg.base_risk,
                    f"{comp['label']}: baseline risk for changes in this subsystem"))

    # --- package importance ------------------------------------------------ #
    if pkg.essential:
        score += 10
        signals.append((10, "Essential package - the system cannot run without it"))
    elif pkg.priority == "required":
        score += 9
        signals.append((9, "Priority 'required' - part of the minimal system"))
    elif pkg.priority == "important":
        score += 6
        signals.append((6, "Priority 'important' - expected on every system"))
    elif pkg.priority == "standard":
        score += 2

    # --- live usage -------------------------------------------------------- #
    used = used_by if used_by is not None else pkg.used_by
    if used:
        procs = sorted({comm for _, comm, _ in used})
        bonus = 14 if len(procs) > 1 else 10
        score += bonus
        sample = ", ".join(procs[:4]) + ("…" if len(procs) > 4 else "")
        signals.append((bonus, f"Currently in use by {len(procs)} running program(s): {sample}"))

    # --- version change ---------------------------------------------------- #
    if pkg.jump == "major":
        score += 18
        signals.append((18, f"Major version jump {pkg.installed} -> {pkg.candidate} "
                            "(ABI / behaviour changes are likely)"))
    elif pkg.jump == "epoch":
        score += 12
        signals.append((12, "Version epoch bump - packaging scheme changed"))
    elif pkg.jump == "minor":
        score += 7
        signals.append((7, f"Minor version change {pkg.installed} -> {pkg.candidate}"))

    # --- source trust ------------------------------------------------------ #
    if pkg.is_third_party:
        score += 12
        signals.append((12, f"Comes from a non-Debian source ({pkg.origin or pkg.archive}) - "
                            "less testing against this system"))

    # --- config conflicts -------------------------------------------------- #
    if pkg.conffiles_modified:
        score += 9
        shown = ", ".join(pkg.conffiles_modified[:2])
        more = "…" if len(pkg.conffiles_modified) > 2 else ""
        signals.append((9, f"Locally modified config file(s) will conflict: {shown}{more}"))

    # --- dependency churn -------------------------------------------------- #
    if pkg.deps_added:
        bonus = min(8, 2 * len(pkg.deps_added))
        score += bonus
        signals.append((bonus, f"Pulls in {len(pkg.deps_added)} new dependency(ies): "
                               + ", ".join(pkg.deps_added[:5])))

    # --- size -------------------------------------------------------------- #
    if pkg.size_install >= 150 * 1024 * 1024:
        score += 4
        signals.append((4, f"Large package ({util.human_size(pkg.size_install)} installed) - "
                           "longer window where an interruption hurts"))

    # --- known pitfalls ---------------------------------------------------- #
    if pkg.note:
        score += 5
        signals.append((5, "Known failure mode documented for this package"))

    # --- mitigations that lower the score ---------------------------------- #
    if pkg.is_security:
        score -= 8
        signals.append((-8, "Security update - usually well tested upstream"))
    if pkg.is_held:
        signals.append((0, "Package is marked 'hold' - it will be skipped unless unheld"))

    # --- distro factor ----------------------------------------------------- #
    if unstable:
        score = score * 1.15
        signals.append((0, "This image is an alpha/pre-release build: upstream testing is thinner"))

    # --- batch context ----------------------------------------------------- #
    if removals:
        score += 10
        signals.append((10, f"{removals} package(s) would be REMOVED by this upgrade"))

    pkg.score = int(max(0, min(100, round(score))))
    pkg.level, _colour = data.level_for(pkg.score)
    pkg.signals = sorted(signals, key=lambda s: -abs(s[0]))
    return pkg


def assess_plan(plan: Plan, state=None, deep: bool = False) -> tuple[int, str]:
    """Score every package in the plan, return (overall_score, overall_level)."""
    from . import impact as impact_mod

    unstable = state.distro_unstable if state else util.distro_is_unstable()[0]
    used_map: dict[str, list] = {}

    if plan.all_packages:
        objects = impact_mod.open_objects()
        for pkg in plan.all_packages:
            hits = {}
            for f in file_list(pkg.name):
                if not (f.startswith("/usr/") or f.startswith("/lib") or f.startswith("/bin")
                        or f.startswith("/sbin")):
                    continue
                for pid, comm in objects.get(f) or objects.get(os.path.realpath(f)) or ():
                    if pid != os.getpid():
                        hits[pid] = comm
            if hits:
                used_map[pkg.name] = [(pid, comm, "") for pid, comm in sorted(hits.items())]

    if deep:
        from .apt_backend import modified_conffiles
        for pkg in plan.all_packages:
            pkg.conffiles_modified = modified_conffiles(pkg.name)

    for pkg in plan.all_packages:
        assess(pkg, used_by=used_map.get(pkg.name, []), unstable=unstable,
               removals=len(plan.removals))

    if not plan.all_packages:
        return 0, "SAFE"

    scores = [p.score for p in plan.all_packages]
    overall = max(scores)
    high = sum(1 for s in scores if s >= 60)
    if high >= 3:
        overall = min(100, overall + 5)
    if plan.removals and overall < 50:
        overall = 50
    level, _ = data.level_for(overall)
    return overall, level


def verdict(pkg: PackageUpdate) -> str:
    """One plain sentence: is this harmless for the running system?"""
    kind = pkg.restart_kind
    if pkg.level == "SAFE":
        base = "Harmless. Nothing running on this system links against it."
    elif pkg.level == "LOW":
        base = "Low risk. Only the application itself is affected."
    elif pkg.level == "MODERATE":
        base = "Mostly safe, but it needs a restart to take effect."
    elif pkg.level == "HIGH":
        base = "Risky while the system is running: it can disturb active services."
    else:
        base = "Critical. A failure here can leave the machine unbootable."

    if pkg.used_by:
        base += f" {len({c for _, c, _ in pkg.used_by})} running program(s) use it right now."
    if kind == "reboot":
        base += " Reboot required afterwards."
    elif kind == "session":
        base += " Log out and back in afterwards."
    elif kind == "service":
        base += " Affected services restart during the upgrade."
    return base
