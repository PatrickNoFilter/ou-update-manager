#!/usr/bin/env python3
"""Dependency-free sanity tests: python3 tests/test_update_guard.py"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ou_update_manager import apply, apt_backend, core, data, demo, mitigation, report, risk, util  # noqa: E402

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


def test_apply_script():
    print("apply pipeline")
    script = apply.build_script(["bash"], {}, status_path="/tmp/ou-test.status")
    check("apt-get install -y --no-install-recommends bash" in script,
          "generated install command")
    check("--force-confold" in script, "keeps local config files")
    check('echo "$rc" > "$STATUS"' in script, "records the exit status for the GUI")
    check('STATE="$HOME' not in script, "state path does not depend on sudo's HOME")
    check("chown -R \"$OWNER\"" in script, "hands state files back to the user")

    full = apply.build_script([], {}, all_upgrade=True, status_path="/tmp/ou-test.status")
    check("apt-get dist-upgrade -y" in full, "generated full-upgrade command")

def test_apt_simulation_parsing():
    print("apt simulation parsing")
    m = apt_backend._INST_RE.match("Inst curl [8.0.1-1] (8.0.2-1 Debian:12.5 [amd64])")
    check(m is not None and m.group(1) == "curl" and m.group(4) == "Debian:12.5", "single-word origin")
    m = apt_backend._INST_RE.match("Inst ou-desktop [0.1.1] (0.1.2 OU Linux apps:stable [amd64])")
    check(m is not None, "spaced origin still matches")
    check(m is not None and m.group(1) == "ou-desktop" and m.group(3) == "0.1.2"
          and m.group(4) == "OU Linux apps:stable" and m.group(5) == "amd64", "spaced origin fields")
    m = apt_backend._INST_RE.match("Inst newpkg (1.0 OU Linux apps:stable [amd64])")
    check(m is not None and m.group(2) is None and m.group(3) == "1.0", "new package without old version")


def test_empty_plan():
    print("empty plan")
    result = core.run_check(deep=False, demo=False, refresh=False)
    if result.error:
        print(f"  skip (apt unavailable: {result.error})")
        return
    if result.has_updates:
        print(f"  skip (this machine has {result.count} real updates pending)")
        return
    check(result.level == "SAFE", "empty plan is SAFE")
    check("up to date" in result.text().lower(), "empty report says up to date")


def test_privileges():
    print("silent refresh sudoers rule")
    import subprocess
    from unittest import mock
    from ou_update_manager import privileges

    rule = privileges.rule_text("alice")
    check("alice ALL=(root) NOPASSWD: /usr/bin/apt-get update" in rule,
          "rule is scoped to apt-get update")
    check("NOPASSWD: ALL" not in rule, "no blanket NOPASSWD")

    state = {"installed": False}

    def fake_run(cmd, timeout=0, **kw):
        if cmd and cmd[0].endswith("pkexec"):
            state["installed"] = True
            check(cmd[1:5] == ["/usr/bin/install", "-m", "0440", "-o"], "installed 0440 as root")
            check(cmd[-1] == privileges.RULE_PATH, "writes the drop-in path")
        return subprocess.CompletedProcess(cmd, 0)

    with mock.patch.object(privileges, "is_installed", side_effect=lambda: state["installed"]), \
         mock.patch.object(privileges.util, "which", side_effect=lambda n: f"/usr/bin/{n}"), \
         mock.patch.object(privileges, "_validate", return_value=(True, "")), \
         mock.patch.object(privileges.util, "run", side_effect=fake_run):
        ok, _msg = privileges.install(interactive=False)
        check(not ok, "non-interactive install refuses without a password")
        ok, _msg = privileges.install(interactive=True)
        check(ok, "interactive install succeeds through pkexec")


def main():
    test_versions()
    test_classification()
    test_scoring()
    test_reports()
    test_apply_script()
    test_apt_simulation_parsing()
    test_privileges()
    test_empty_plan()
    print()
    if FAILS:
        print(f"{len(FAILS)} FAILED")
        return 1
    print("all tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
