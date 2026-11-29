"""Render the assessment as a readable text report or a styled HTML page."""

from __future__ import annotations

import html
import os
import time

from . import data
from . import util
from .apt_backend import Plan, PackageUpdate
from .impact import ImpactReport, RunningState
from .mitigation import Mitigation
from .risk import verdict


def _counts(plan: Plan) -> dict[str, int]:
    counts = {name: 0 for _, name, _, _ in data.LEVELS}
    for pkg in plan.all_packages:
        counts[pkg.level] = counts.get(pkg.level, 0) + 1
    return counts


def _totals(plan: Plan) -> tuple[int, int]:
    return (sum(p.size_download for p in plan.all_packages),
            sum(p.size_install for p in plan.all_packages))


# --------------------------------------------------------------------------- #
# text
# --------------------------------------------------------------------------- #

def text_report(plan: Plan, report: ImpactReport, mit: Mitigation,
                state: RunningState, overall: int, level: str) -> str:
    counts = _counts(plan)
    dl, inst = _totals(plan)
    out: list[str] = []
    add = out.append

    add("=" * 78)
    add("  OU UPDATE MANAGER - SYSTEM UPDATE ASSESSMENT")
    add("=" * 78)
    add(f"  Generated : {time.strftime('%Y-%m-%d %H:%M')}")
    add(f"  Host      : {os.uname().nodename}")
    add(f"  System    : {state.distro}")
    add(f"  Kernel    : {state.kernel}")
    add(f"  Session   : {state.session_type} / {state.desktop}")
    add("")
    add(f"  VERDICT   : {level}  ({overall}/100)  -  {data.level_meaning(level)}")
    add(f"  Updates   : {len(plan.upgrades)} upgraded, {len(plan.installs)} new, "
        f"{len(plan.removals)} removed")
    add(f"  Download  : {util.human_size(dl)}   Installed size: {util.human_size(inst)}")
    add(f"  Reboot    : {'YES - required to finish' if report.reboot else 'no'}")
    if report.session_restart:
        add("  Session   : log out / log in required")
    add("")
    add("-" * 78)
    add("  RISK BREAKDOWN")
    add("-" * 78)
    for _, name, _c, meaning in data.LEVELS:
        n = counts.get(name, 0)
        if n:
            members = ", ".join(p.name for p in plan.all_packages if p.level == name)
            add(f"  {name:<9} {n:>2}  {meaning}")
            add(f"            {members}")
    if plan.removals:
        add("")
        add("  REMOVED PACKAGES (these disappear from the system)")
        for name, ver in plan.removals:
            add(f"    - {name} {ver}")
    add("")

    if plan.all_packages:
        add("-" * 78)
        add("  PACKAGE BY PACKAGE")
        add("-" * 78)
        for pkg in sorted(plan.all_packages, key=lambda p: (-p.score, p.name)):
            comp = data.component(pkg.component)
            add("")
            add(f"  [{pkg.score:>3} {pkg.level:<8}] {pkg.display_name}")
            if pkg.is_new:
                add(f"        NEW package  {pkg.candidate}   ({pkg.origin})")
            else:
                add(f"        {pkg.installed}  ->  {pkg.candidate}   ({pkg.origin})")
            add(f"        Component : {comp['label']}")
            add(f"        Verdict   : {verdict(pkg)}")
            if pkg.signals:
                add("        Why:")
                for points, text in pkg.signals:
                    sign = f"+{points}" if points > 0 else (str(points) if points < 0 else "note")
                    add(f"          [{sign:>4}] {text}")
            if pkg.used_by:
                names = sorted({c for _, c, _ in pkg.used_by})
                add(f"        In use by : {', '.join(names[:10])}")
            if pkg.conffiles_modified:
                add(f"        Configs   : {', '.join(pkg.conffiles_modified[:5])}")
            advice = mit.per_package.get(pkg.name)
            if advice:
                add("        Advice:")
                for line in advice:
                    add(f"          - {line}")
    else:
        add("  Nothing to install. The system is up to date.")
        add("")

    if report.components:
        add("")
        add("-" * 78)
        add("  WHAT COULD STOP WORKING")
        add("-" * 78)
        for key, info in report.components.items():
            add("")
            add(f"  {info['label']}")
            add(f"    packages : {', '.join(info['packages'][:8])}")
            add(f"    after    : {_restart_text(info['restart'])}")
            for item in info["breaks"]:
                add(f"    - {item}")

    if report.processes:
        add("")
        add("-" * 78)
        add("  PROGRAMS AFFECTED RIGHT NOW")
        add("-" * 78)
        for pkg_name, procs in sorted(report.processes.items()):
            names = sorted({c for _, c, _ in procs})
            add(f"  {pkg_name}: {', '.join(names[:12])}"
                + ("…" if len(names) > 12 else ""))
            if report.services.get(pkg_name):
                add(f"      services: {', '.join(report.services[pkg_name])}")

    add("")
    add("-" * 78)
    add("  BEFORE YOU UPDATE")
    add("-" * 78)
    for i, step in enumerate(mit.checklist, 1):
        flag = "  [!]" if step.critical else ""
        add(f"  {i:>2}. {step.title}{flag}")
        if step.detail:
            for line in _wrap(step.detail, 70):
                add(f"      {line}")
        if step.command:
            add(f"      $ {step.command}")

    add("")
    add("-" * 78)
    add("  IF THE UPDATE BREAKS THE SYSTEM")
    add("-" * 78)
    for step in mit.recovery:
        add("")
        add(f"  {step.title}")
        if step.detail:
            for line in _wrap(step.detail, 70):
                add(f"      {line}")
        if step.command:
            for line in step.command.splitlines():
                add(f"      $ {line}")

    if mit.rollback:
        add("")
        add("-" * 78)
        add("  ROLLBACK")
        add("-" * 78)
        for step in mit.rollback:
            add(f"  {step.title}")
            add(f"      $ {step.command}")
    add("")
    add("=" * 78)
    return "\n".join(out)


def _restart_text(kind: str) -> str:
    return {
        "reboot": "REBOOT required",
        "session": "log out / log in required",
        "service": "services restart during the upgrade",
        "none": "no restart needed",
    }.get(kind, kind)


def _wrap(text: str, width: int) -> list[str]:
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines


# --------------------------------------------------------------------------- #
# html
# --------------------------------------------------------------------------- #

_CSS = """
:root { color-scheme: light dark; }
body { font-family: "Cantarell","Noto Sans",system-ui,sans-serif; margin: 0;
       background:#f6f5f4; color:#1d1d1d; }
header { background:#241f31; color:#fff; padding:22px 32px; }
header h1 { margin:0; font-size:22px; letter-spacing:.3px; }
header .sub { opacity:.75; font-size:13px; margin-top:6px; }
.wrap { max-width: 1080px; margin: 0 auto; padding: 24px 32px 64px; }
.badge { display:inline-block; padding:6px 14px; border-radius:999px; color:#fff;
         font-weight:700; font-size:15px; letter-spacing:.4px; }
.stats { display:flex; gap:14px; flex-wrap:wrap; margin:18px 0 8px; }
.card { background:#fff; border:1px solid #deddda; border-radius:10px;
        padding:14px 16px; min-width:150px; }
.card .k { font-size:11px; text-transform:uppercase; letter-spacing:.08em; color:#77767b; }
.card .v { font-size:20px; font-weight:700; margin-top:4px; }
h2 { font-size:16px; margin:34px 0 10px; padding-bottom:6px; border-bottom:2px solid #deddda; }
table { width:100%; border-collapse:collapse; background:#fff; border-radius:10px;
        overflow:hidden; border:1px solid #deddda; }
th { text-align:left; font-size:11px; text-transform:uppercase; letter-spacing:.07em;
     color:#77767b; padding:10px 12px; background:#f6f5f4; border-bottom:1px solid #deddda; }
td { padding:10px 12px; border-bottom:1px solid #efeeec; font-size:13.5px; vertical-align:top; }
tr:last-child td { border-bottom:none; }
td.mono, .mono { font-family:"JetBrains Mono","DejaVu Sans Mono",monospace; font-size:12.5px; }
.pkg { font-weight:600; }
.risk { display:inline-block; padding:2px 9px; border-radius:999px; color:#fff;
        font-size:11px; font-weight:700; letter-spacing:.04em; }
.detail { background:#fff; border:1px solid #deddda; border-radius:10px; padding:16px 18px;
          margin-bottom:12px; }
.detail h3 { margin:0 0 6px; font-size:14.5px; }
.why { margin:8px 0 0; padding-left:0; list-style:none; }
.why li { font-size:13px; padding:3px 0; color:#3d3846; }
.pts { display:inline-block; min-width:38px; color:#77767b; font-family:monospace; }
ul.plain { padding-left:20px; font-size:13.5px; }
ul.plain li { margin:4px 0; }
pre { background:#241f31; color:#f0eeec; padding:12px 14px; border-radius:8px;
      overflow-x:auto; font-size:12.5px; margin:8px 0; }
.step { background:#fff; border:1px solid #deddda; border-left:4px solid #3584e4;
        border-radius:8px; padding:12px 16px; margin-bottom:10px; }
.step.crit { border-left-color:#c01c28; }
.step h4 { margin:0 0 6px; font-size:14px; }
.step p { margin:4px 0; font-size:13px; color:#3d3846; }
footer { text-align:center; color:#77767b; font-size:12px; margin-top:40px; }
@media (prefers-color-scheme: dark) {
  body { background:#1d1d1d; color:#f0eeec; }
  .card, table, .detail, .step { background:#242424; border-color:#3a3a3a; }
  th { background:#2a2a2a; }
  td { border-color:#333; }
  .why li, .step p { color:#c0bfbc; }
}
"""


def _badge(level: str) -> str:
    _name, colour = data.level_for(
        next((m for m, n, _c, _ in data.LEVELS if n == level), 0)
    )
    return f'<span class="risk" style="background:{colour}">{level}</span>'


def html_report(plan: Plan, report: ImpactReport, mit: Mitigation,
                state: RunningState, overall: int, level: str) -> str:
    counts = _counts(plan)
    dl, inst = _totals(plan)
    esc = html.escape
    _n, colour = data.level_for(overall)

    parts: list[str] = []
    a = parts.append
    a("<!doctype html><html><head><meta charset='utf-8'>")
    a(f"<title>OU Update Manager - {esc(level)}</title><style>{_CSS}</style></head><body>")
    a("<header><h1>OU Update Manager &mdash; system update assessment</h1>")
    a(f"<div class='sub'>{esc(state.distro)} &nbsp;|&nbsp; kernel {esc(state.kernel)} "
      f"&nbsp;|&nbsp; {time.strftime('%Y-%m-%d %H:%M')} &nbsp;|&nbsp; {esc(os.uname().nodename)}</div>")
    a("</header><div class='wrap'>")

    a(f"<div class='badge' style='background:{colour}'>{esc(level)} &nbsp; {overall}/100</div>")
    a(f"<p style='margin:10px 0 0;color:#5e5c64'>{esc(data.level_meaning(level))}</p>")

    a("<div class='stats'>")
    for k, v in [
        ("upgraded", len(plan.upgrades)),
        ("new packages", len(plan.installs)),
        ("removed", len(plan.removals)),
        ("download", util.human_size(dl)),
        ("installed size", util.human_size(inst)),
        ("reboot", "required" if report.reboot else "no"),
    ]:
        a(f"<div class='card'><div class='k'>{k}</div><div class='v'>{esc(str(v))}</div></div>")
    a("</div>")

    # risk breakdown
    a("<h2>Risk breakdown</h2><table><tr><th>Level</th><th>Count</th>"
      "<th>Meaning</th><th>Packages</th></tr>")
    for _m, name, _c, meaning in data.LEVELS:
        n = counts.get(name, 0)
        if not n:
            continue
        members = ", ".join(esc(p.name) for p in plan.all_packages if p.level == name)
        a(f"<tr><td>{_badge(name)}</td><td>{n}</td><td>{esc(meaning)}</td>"
          f"<td class='mono'>{members}</td></tr>")
    a("</table>")

    if plan.removals:
        a("<h2>Packages that will be removed</h2><table><tr><th>Package</th><th>Version</th></tr>")
        for name, ver in plan.removals:
            a(f"<tr><td class='pkg'>{esc(name)}</td><td class='mono'>{esc(ver)}</td></tr>")
        a("</table>")

    # package detail
    if plan.all_packages:
        a("<h2>Package by package</h2>")
        for pkg in sorted(plan.all_packages, key=lambda p: (-p.score, p.name)):
            comp = data.component(pkg.component)
            a("<div class='detail'>")
            a(f"<h3>{_badge(pkg.level)} &nbsp; {esc(pkg.display_name)} "
              f"<span style='font-weight:400;color:#77767b'>&nbsp;{esc(comp['label'])}</span></h3>")
            if pkg.is_new:
                a(f"<div class='mono'>NEW &nbsp;{esc(pkg.candidate)} &nbsp;"
                  f"<span style='color:#77767b'>{esc(pkg.origin)}</span></div>")
            else:
                a(f"<div class='mono'>{esc(pkg.installed)} &rarr; {esc(pkg.candidate)} &nbsp;"
                  f"<span style='color:#77767b'>{esc(pkg.origin)}</span></div>")
            a(f"<p style='font-size:13px;color:#3d3846;margin:8px 0 0'>"
              f"{esc(verdict(pkg))}</p>")
            if pkg.signals:
                a("<ul class='why'>")
                for points, text in pkg.signals:
                    sign = f"+{points}" if points > 0 else (str(points) if points < 0 else "note")
                    a(f"<li><span class='pts'>{sign}</span>{esc(text)}</li>")
                a("</ul>")
            if pkg.used_by:
                names = sorted({c for _, c, _ in pkg.used_by})
                a(f"<p style='font-size:12.5px;color:#77767b;margin:6px 0 0'>"
                  f"In use by: {esc(', '.join(names[:12]))}</p>")
            if pkg.conffiles_modified:
                a(f"<p style='font-size:12.5px;color:#77767b;margin:4px 0 0'>"
                  f"Modified configs: <span class='mono'>{esc(', '.join(pkg.conffiles_modified[:5]))}</span></p>")
            advice = mit.per_package.get(pkg.name)
            if advice:
                a("<ul class='plain'>")
                for line in advice:
                    a(f"<li>{esc(line)}</li>")
                a("</ul>")
            a("</div>")

    # impact
    if report.components:
        a("<h2>What could stop working</h2><table><tr><th>Component</th>"
          "<th>After the update</th><th>Failure modes</th></tr>")
        for key, info in report.components.items():
            breaks = "".join(f"<li>{esc(b)}</li>" for b in info["breaks"])
            a(f"<tr><td class='pkg'>{esc(info['label'])}<br>"
              f"<span class='mono' style='font-weight:400;color:#77767b'>"
              f"{esc(', '.join(info['packages'][:6]))}</span></td>"
              f"<td>{esc(_restart_text(info['restart']))}</td>"
              f"<td><ul class='plain'>{breaks}</ul></td></tr>")
        a("</table>")

    if report.processes:
        a("<h2>Programs affected right now</h2><table><tr><th>Package</th>"
          "<th>Running programs</th><th>Services</th></tr>")
        for pkg_name, procs in sorted(report.processes.items()):
            names = sorted({c for _, c, _ in procs})
            svc = ", ".join(report.services.get(pkg_name, [])) or "&mdash;"
            a(f"<tr><td class='pkg'>{esc(pkg_name)}</td>"
              f"<td>{esc(', '.join(names[:14]))}</td><td class='mono'>{esc(svc)}</td></tr>")
        a("</table>")

    # checklist
    a("<h2>Before you update</h2>")
    for i, step in enumerate(mit.checklist, 1):
        cls = "step crit" if step.critical else "step"
        a(f"<div class='{cls}'><h4>{i}. {esc(step.title)}"
          f"{' <span style=\"color:#c01c28\">(important)</span>' if step.critical else ''}</h4>")
        if step.detail:
            a(f"<p>{esc(step.detail)}</p>")
        if step.command:
            a(f"<pre>{esc(step.command)}</pre>")
        a("</div>")

    # recovery
    a("<h2>If the update breaks the system</h2>")
    for step in mit.recovery:
        a(f"<div class='step crit'><h4>{esc(step.title)}</h4>")
        if step.detail:
            a(f"<p>{esc(step.detail)}</p>")
        if step.command:
            a(f"<pre>{esc(step.command)}</pre>")
        a("</div>")

    if mit.rollback:
        a("<h2>Rollback commands</h2><table><tr><th>Package</th><th>Command</th></tr>")
        for step in mit.rollback:
            a(f"<tr><td class='pkg'>{esc(step.title)}</td>"
              f"<td class='mono'>{esc(step.command)}</td></tr>")
        a("</table>")

    a(f"<footer>Generated by OU Update Manager &middot; {time.strftime('%Y-%m-%d %H:%M:%S')}"
      f" &middot; this report contains no secrets</footer>")
    a("</div></body></html>")
    return "\n".join(parts)


def save(report_text: str, extension: str = "txt", directory: str | None = None,
         prefix: str = "update-report") -> str:
    directory = directory or util.REPORT_DIR
    util.ensure_dir(directory)
    path = os.path.join(directory, f"{prefix}-{util.stamp()}.{extension}")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(report_text)
    return path
