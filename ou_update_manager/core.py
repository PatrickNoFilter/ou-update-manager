"""Orchestrates one full check: query apt, score, analyse impact, build advice."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import apt_backend, impact, mitigation, report, risk, util
from . import apply as apply_mod
from .apt_backend import Plan
from .impact import ImpactReport, RunningState
from .mitigation import Mitigation


@dataclass
class CheckResult:
    plan: Plan
    state: RunningState
    impact: ImpactReport
    mitigation: Mitigation
    overall: int = 0
    level: str = "SAFE"
    error: str = ""
    timestamp: float = field(default_factory=time.time)
    demo: bool = False

    @property
    def count(self) -> int:
        return len(self.plan.upgrades) + len(self.plan.installs)

    @property
    def has_updates(self) -> bool:
        return bool(self.plan)

    def text(self) -> str:
        return report.text_report(self.plan, self.impact, self.mitigation,
                                  self.state, self.overall, self.level)

    def html(self) -> str:
        return report.html_report(self.plan, self.impact, self.mitigation,
                                  self.state, self.overall, self.level)

    def summary(self) -> str:
        if self.error:
            return f"Check failed: {self.error}"
        if not self.has_updates:
            return "System is up to date"
        return (f"{self.count} update{'s' if self.count != 1 else ''} available "
                f"- overall risk {self.level} ({self.overall}/100)")


def run_check(deep: bool = False, demo: bool = False, config: dict | None = None,
              refresh: bool | None = None) -> CheckResult:
    config = config or util.load_config()

    # Refresh the APT lists before asking apt what it would upgrade.  Without
    # this the tray keeps comparing against whatever lists were last downloaded
    # by hand, so new updates never appear on their own.
    if refresh is None:
        refresh = bool(config.get("auto_refresh_apt", True))
    if refresh and not demo:
        ok, msg = apply_mod.refresh_package_lists(interactive=False)
        util.log("apt-get update: " + ("ok" if ok else f"skipped/failed: {msg}"))

    state = impact.running_state()

    if demo:
        from . import demo as demo_mod
        plan = demo_mod.demo_plan()
    else:
        plan = apt_backend.simulate_dist_upgrade()

    result = CheckResult(plan=plan, state=state, impact=ImpactReport(),
                         mitigation=Mitigation(), demo=demo)

    if plan.error and not plan.all_packages:
        result.error = plan.error
        result.level = "SAFE"
        return result

    overall, level = risk.assess_plan(plan, state, deep=deep)
    rep = impact.analyse(plan.all_packages, state)
    mit = mitigation.build(plan, rep, state, config)

    result.overall = overall
    result.level = level
    result.impact = rep
    result.mitigation = mit
    return result
