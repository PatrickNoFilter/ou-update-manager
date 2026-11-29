#!/usr/bin/env python3
"""Dependency-free sanity tests: python3 tests/test_update_guard.py"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ou_update_manager import core, data, demo, mitigation, report, risk, util  # noqa: E402

FAILS = []


def check(condition, message):
    if condition:
        print(f"  ok   {message}")
    else:
        print(f"  FAIL {message}")
        FAILS.append(message)


def test_versions():
    print("version comparison")
    check(util.version_jump("1.9.9p2-3", "1.10.0p1-1") == "minor", "9.9 -> 10.0 is minor")
    check(util.version_jump("128.9.0esr-1", "140.4.0esr-1") == "major", "128 -> 140 is major")
    check(util.version_jump("6.12.118-1", "6.12.119-1") == "patch", "kernel patch bump")
    check(util.version_jump("1:1.0-1", "2:1.0-1") == "epoch", "epoch bump detected")
    check(util.upstream_version("2:21.1.16-1") == "21.1.16", "epoch+revision stripped")


def test_classification():
    print("package classification")
    cases = {
        "linux-image-6.12.119+deb13-amd64": "kernel",
        "nvidia-kernel-dkms": "kernel",
        "libc6": "libc",
        "systemd": "init",
        "grub-efi-amd64": "bootloader",
        "xserver-xorg-core": "display",
        "openssh-server": "auth",
        "firefox-esr": "apps",
        "libreoffice-core": "apps",
        "thunar": "desktop",
        "apt": "pkgmgr",
    }
    for pkg, expected in cases.items():
        got, _base = data.classify(pkg)
        check(got == expected, f"{pkg} -> {expected} (got {got})")


def test_scoring():
    print("risk scoring")
    result = core.run_check(deep=False, demo=True)
    by_name = {p.name: p for p in result.plan.all_packages}

    check(by_name["libc6"].score >= 80, "libc6 is CRITICAL")
    check(by_name["libc6"].level == "CRITICAL", "libc6 level is CRITICAL")
    check(by_name["thunar"].score < 60, "thunar is below HIGH")
    check(by_name["nvidia-kernel-dkms"].restart_kind == "reboot",
          "nvidia-kernel-dkms requires reboot")
    check(by_name["firefox-esr"].component == "apps", "firefox-esr treated as an app")
    check(0 <= result.overall <= 100, "overall score in range")
    check(result.impact.reboot is True, "reboot flagged for the batch")
    check("Core C library" in result.impact.components["libc"]["label"],
          "impact groups libc6 under the C library")
    check(all(p.signals for p in result.plan.all_packages), "every package explains its score")


def test_reports():
    print("reports")
    result = core.run_check(deep=False, demo=True)
    text = result.text()
    for needle in ("OU UPDATE MANAGER", "RISK BREAKDOWN", "WHAT COULD STOP WORKING",
                   "BEFORE YOU UPDATE", "IF THE UPDATE BREAKS THE SYSTEM", "ROLLBACK"):
        check(needle in text, f"text report contains {needle!r}")

    html = result.html()
    check(html.startswith("<!doctype html>"), "html report has a doctype")
    check("<script" not in html.lower(), "html report contains no scripts")
    check("CRITICAL" in html, "html report shows the critical band")

    card = mitigation.recovery_card(result.plan, result.impact, result.state)
    check("RECOVERY CARD" in card, "recovery card has a title")
    check("Advanced options" in card, "recovery card explains the GRUB fallback")
    check("dpkg --configure -a" in card, "recovery card includes dpkg repair")


def test_empty_plan():
    print("empty plan")
    result = core.run_check(deep=False, demo=False)
    if result.error:
        print(f"  skip (apt unavailable: {result.error})")
        return
    if result.has_updates:
        print(f"  skip (this machine has {result.count} real updates pending)")
        return
    check(result.level == "SAFE", "empty plan is SAFE")
    check("up to date" in result.text().lower(), "empty report says up to date")


def main():
    test_versions()
    test_classification()
    test_scoring()
    test_reports()
    test_empty_plan()
    print()
    if FAILS:
        print(f"{len(FAILS)} FAILED")
        return 1
    print("all tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
