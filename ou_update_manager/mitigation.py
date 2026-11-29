"""Advice engine: what to do before updating, and how to get the machine back
if the update goes wrong.  Everything is expressed as concrete commands so the
user can copy/paste them from a text console when the GUI is gone.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from . import data
from . import util
from .apt_backend import Plan, PackageUpdate
from .impact import ImpactReport, RunningState


@dataclass
class Step:
    title: str
    detail: str = ""
    command: str = ""
    critical: bool = False


@dataclass
class Mitigation:
    checklist: list[Step] = field(default_factory=list)
    per_package: dict[str, list[str]] = field(default_factory=dict)
    recovery: list[Step] = field(default_factory=list)
    rollback: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# per component advice
# --------------------------------------------------------------------------- #

COMPONENT_ADVICE: dict[str, list[str]] = {
    "kernel": [
        "Keep the previous kernel installed (do not run `apt autoremove` before rebooting).",
        "If the new kernel does not boot, pick the old one in GRUB > Advanced options.",
        "Check DKMS modules rebuilt: `dkms status`.",
    ],
    "firmware": [
        "Firmware is only loaded at boot: a reboot is required.",
        "If Wi-Fi disappears after reboot, boot the previous kernel or reinstall the old firmware package.",
    ],
    "bootloader": [
        "Make sure /boot has at least 200 MB free before continuing.",
        "Have a Debian live USB ready: a broken GRUB is repaired from a live system.",
        "Do not power off while grub-install runs.",
    ],
    "initramfs": [
        "Regenerate the initramfs only with enough free space in /boot.",
        "If the machine drops to the (initramfs) prompt, boot the previous kernel.",
    ],
    "libc": [
        "Do not interrupt this upgrade and do not power off during it.",
        "Reboot immediately after it completes; a mixed glibc state is unstable.",
        "Everything running will be restarted, so save your work first.",
    ],
    "init": [
        "Reboot after the upgrade to activate the new systemd.",
        "If services fail afterwards: `systemctl --failed` and `journalctl -xb`.",
    ],
    "dbus": [
        "A reboot (or `systemctl restart dbus`) is needed; restarting dbus while logged in "
        "can break the current desktop session, so prefer a reboot.",
    ],
    "display": [
        "Save all work: the graphical session must be restarted.",
        "If X fails to start, switch to a text console with Ctrl+Alt+F3.",
        "Recover with: `sudo dpkg --configure -a` then `startx`.",
    ],
    "gpu": [
        "Keep a text console reachable: Ctrl+Alt+F3.",
        "For NVIDIA: verify the driver version matches the kernel: `nvidia-smi`.",
        "If the screen stays black, boot the previous kernel from GRUB.",
    ],
    "audio": [
        "Restart the audio service afterwards: `systemctl --user restart pipewire` "
        "(or `pulseaudio -k`).",
    ],
    "network": [
        "Note your current connection settings before updating.",
        "If networking is lost: `sudo systemctl restart NetworkManager` or "
        "`sudo dhclient` on the interface.",
    ],
    "auth": [
        "Open a second terminal and run `sudo -i` BEFORE updating, and leave it open.",
        "Test a new login (or SSH session) before closing the old one.",
        "If sudo breaks, use the root shell you kept open to repair the package.",
    ],
    "crypto": [
        "After the update, verify HTTPS works: `curl -I https://deb.debian.org`.",
        "If certificates fail, reinstall ca-certificates: "
        "`sudo apt-get install --reinstall ca-certificates`.",
    ],
    "pkgmgr": [
        "Never interrupt apt/dpkg; a broken dpkg needs manual repair.",
        "If it breaks: `sudo dpkg --configure -a` then `sudo apt-get -f install`.",
    ],
    "python": [
        "System Python tools may need a re-login; restart affected services.",
        "Do not remove the old python3.x until everything works.",
    ],
    "desktop": [
        "Save your work: the panel and window manager restart with the session.",
        "Log out and back in after the update to load the new libraries.",
    ],
    "virtualization": [
        "Shut down running VMs/containers before the upgrade.",
        "After a kernel change, rebuild modules: `sudo /sbin/vboxconfig` or `dkms autoinstall`.",
    ],
    "storage": [
        "Do not update storage/crypto packages while a filesystem operation is running.",
        "Reboot after the upgrade and watch the boot messages for mount errors.",
    ],
    "printing": ["Restart CUPS afterwards: `sudo systemctl restart cups`."],
    "bluetooth": ["Restart bluetooth afterwards: `sudo systemctl restart bluetooth`."],
    "power": ["Reboot to apply power-management changes reliably."],
    "firewall": [
        "Check your rules survive: `sudo ufw status verbose` / `sudo nft list ruleset`.",
    ],
    "apps": ["Close the application before updating it."],
    "generic": [],
}


# --------------------------------------------------------------------------- #
# checklist
# --------------------------------------------------------------------------- #

def _disk_free(path: str = "/") -> tuple[float, float]:
    try:
        st = os.statvfs(path)
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        return free, total
    except OSError:
        return 0, 0


def build(plan: Plan, report: ImpactReport, state: RunningState,
          config: dict | None = None) -> Mitigation:
    config = config or {}
    mit = Mitigation()
    comps = set(report.components)
    download = sum(p.size_download for p in plan.all_packages)
    install = sum(p.size_install for p in plan.all_packages)

    # ---------------- before ---------------------------------------------- #
    free, total = _disk_free("/")
    need = download + install + 500 * 1024 * 1024
    ok = free > need
    mit.checklist.append(Step(
        "Free disk space",
        f"{util.human_size(free)} free of {util.human_size(total)}; "
        f"this upgrade needs about {util.human_size(download)} download + "
        f"{util.human_size(install)} installed.",
        "df -h /",
        critical=not ok,
    ))

    if comps & {"kernel", "initramfs", "bootloader"}:
        bfree, btotal = _disk_free("/boot")
        mit.checklist.append(Step(
            "Check /boot space",
            f"{util.human_size(bfree)} free in /boot. A kernel + initramfs needs ~150 MB. "
            "A full /boot makes kernel installs fail half-way.",
            "df -h /boot",
            critical=bfree < 200 * 1024 * 1024,
        ))

    if config.get("backup_etc", True):
        target = os.path.join(util.BACKUP_DIR, f"etc-{util.stamp()}.tar.gz")
        mit.checklist.append(Step(
            "Back up /etc",
            "Configuration files are the hardest thing to recover. Keep this archive on "
            "another disk or USB stick, not only on this machine.",
            f"sudo tar czf {target} /etc",
            critical=True,
        ))

    mit.checklist.append(Step(
        "Snapshot the package state",
        "Lets you see exactly what changed, and restore the selection later.",
        f"dpkg --get-selections | sudo tee {util.BACKUP_DIR}/dpkg-selections-{util.stamp()}.txt",
    ))

    mit.checklist.append(Step(
        "Know your current kernel",
        f"Running: {state.kernel}. If the new kernel fails, you will select this one "
        "in GRUB > Advanced options for Debian.",
        "uname -r && ls /boot/vmlinuz-*",
    ))

    if comps & {"auth", "pkgmgr", "libc"}:
        mit.checklist.append(Step(
            "Keep a root shell open",
            "Open a terminal and run `sudo -i`, then leave it open in the background. If sudo, "
            "PAM or the package manager breaks, this shell is your only way back in.",
            "sudo -i",
            critical=True,
        ))

    if comps & {"display", "gpu", "desktop"}:
        mit.checklist.append(Step(
            "Learn the text-console shortcut",
            "Ctrl+Alt+F3 switches to a text console even when the desktop is broken. "
            "Ctrl+Alt+F7 (or F1) returns to the graphical session.",
        ))

    if comps & {"kernel", "bootloader"}:
        mit.checklist.append(Step(
            "Have a live USB ready",
            "A Debian live USB lets you chroot in and repair GRUB or the kernel if the "
            "machine stops booting.",
            critical=True,
        ))

    if comps & {"network"} and state.session_type == "unknown":
        mit.checklist.append(Step(
            "Record your network settings",
            "Write down Wi-Fi name/password and whether you use a static IP, so you can "
            "reconnect from a console.",
            "nmcli -t -f NAME,TYPE connection show",
        ))

    if plan.removals:
        mit.checklist.append(Step(
            "Review packages that will be REMOVED",
            "Removals are the most common cause of 'it worked before the update'. "
            "Check the list in the Impact tab before continuing.",
            critical=True,
        ))

    third_party = [p.name for p in plan.all_packages if p.is_third_party]
    if third_party:
        mit.checklist.append(Step(
            "Consider holding third-party packages",
            "These do not come from Debian: " + ", ".join(third_party[:6]) +
            ". You can hold them and update the rest first.",
            "sudo apt-mark hold " + " ".join(third_party[:6]),
        ))

    majors = [p.name for p in plan.all_packages if p.jump == "major"]
    if majors:
        mit.checklist.append(Step(
            "Read release notes for major upgrades",
            "Major version changes may need config migration: " + ", ".join(majors[:6]),
        ))

    if report.processes:
        procs = sorted({comm for lst in report.processes.values() for _, comm, _ in lst})
        mit.checklist.append(Step(
            "Close the programs that use the updated libraries",
            f"{len(procs)} program(s) currently have files from this upgrade mapped in memory: "
            + ", ".join(procs[:10]) + ("…" if len(procs) > 10 else "") +
            ". Closing them avoids half-upgraded states.",
        ))

    if state.distro_unstable:
        mit.checklist.append(Step(
            "Expect alpha-quality breakage",
            f"This system reports itself as '{state.distro}'. Pre-release images ship "
            "packages that upstream has not soaked for long. Budget time to fix things.",
        ))

    mit.checklist.append(Step(
        "Apply the update from a stable moment",
        "Do not start this while the battery is low or while you need the machine for "
        "something urgent. Never power off during the upgrade.",
    ))

    # ---------------- per package ----------------------------------------- #
    for pkg in plan.all_packages:
        advice: list[str] = []
        if pkg.note:
            advice.append(pkg.note)
        advice.extend(COMPONENT_ADVICE.get(pkg.component, []))
        if pkg.conffiles_modified:
            advice.append("Your edited config(s) will be kept if you answer 'keep the local "
                          "version' at the prompt: " + ", ".join(pkg.conffiles_modified[:3]))
        if pkg.used_by:
            names = sorted({c for _, c, _ in pkg.used_by})
            advice.append(f"Running right now: {', '.join(names[:6])}"
                          + ("…" if len(names) > 6 else "") + " — restart them afterwards.")
        if advice:
            mit.per_package[pkg.name] = advice

    # ---------------- if it goes wrong ------------------------------------ #
    mit.recovery = _recovery_steps(plan, report, state)
    mit.rollback = _rollback_steps(plan)
    return mit


def _recovery_steps(plan: Plan, report: ImpactReport, state: RunningState) -> list[Step]:
    comps = set(report.components)
    steps: list[Step] = []

    steps.append(Step(
        "1. Stay calm, do not reinstall",
        "Almost every failed update on Debian is recoverable. The two tools that fix 90% of "
        "problems are `dpkg --configure -a` and `apt-get -f install`.",
    ))

    if comps & {"kernel", "bootloader", "initramfs", "firmware"}:
        steps.append(Step(
            "2a. If the machine does not boot: use the old kernel",
            "At the GRUB menu press Esc to show it, choose 'Advanced options for Debian', and "
            "select the previous kernel (e.g. " + state.kernel + "). The old kernel is still "
            "installed, so the machine comes back exactly as it was.",
        ))
        steps.append(Step(
            "2b. If GRUB itself is broken",
            "Boot a Debian live USB, then chroot into the installed system and reinstall GRUB:",
            "sudo mount /dev/nvme0n1p4 /mnt\n"
            "for d in dev proc sys run; do sudo mount --bind /$d /mnt/$d; done\n"
            "sudo chroot /mnt\n"
            "grub-install /dev/nvme0n1 && update-grub && update-initramfs -u -k all",
        ))

    if comps & {"display", "gpu", "desktop"}:
        steps.append(Step(
            "3. If the desktop does not start",
            "Switch to a text console with Ctrl+Alt+F3 and log in, then repair the graphics stack:",
            "sudo dpkg --configure -a\n"
            "sudo apt-get -f install\n"
            "sudo apt-get install --reinstall xserver-xorg-core mesa-vulkan-drivers\n"
            "sudo systemctl restart lightdm    # or: startx",
        ))
        steps.append(Step(
            "3b. If the screen is black but the system is alive",
            "The GPU driver probably does not match the kernel. From a text console, either "
            "boot the previous kernel, or reinstall the driver for the running kernel:",
            "uname -r\nsudo dkms autoinstall\nsudo apt-get install --reinstall nvidia-kernel-dkms",
        ))

    if comps & {"network"}:
        steps.append(Step(
            "4. If the network is gone",
            "Bring the interface up manually, then fix the package:",
            "ip link\nsudo ip link set enp0s3 up\nsudo dhclient enp0s3\n"
            "sudo systemctl restart NetworkManager",
        ))

    if comps & {"auth"}:
        steps.append(Step(
            "5. If you cannot log in or use sudo",
            "Use the root shell you kept open (or boot into single-user mode: add "
            "`init=/bin/bash` to the kernel line in GRUB), then:",
            "mount -o remount,rw /\nsudo dpkg --configure -a\n"
            "sudo apt-get install --reinstall sudo libpam-runtime openssh-server",
        ))

    if comps & {"audio"}:
        steps.append(Step(
            "6. If sound is gone",
            "Restart the user audio services:",
            "systemctl --user restart pipewire pipewire-pulse wireplumber\n"
            "# or for PulseAudio: pulseaudio -k && pulseaudio --start",
        ))

    steps.append(Step(
        "7. General repair, in this order",
        "Run these in a root shell until they report no errors:",
        "sudo dpkg --configure -a\n"
        "sudo apt-get -f install\n"
        "sudo apt-get update && sudo apt-get dist-upgrade\n"
        "sudo apt-get install --reinstall <the-package-that-broke>",
    ))

    steps.append(Step(
        "8. Read the actual error",
        "The log tells you which package failed and why:",
        "sudo tail -n 100 /var/log/apt/term.log\n"
        "sudo tail -n 100 /var/log/dpkg.log\n"
        "journalctl -xb -p err",
    ))

    steps.append(Step(
        "9. Restore your configuration",
        "If a config file was replaced, restore it from the backup you made before updating:",
        f"sudo tar xzf {util.BACKUP_DIR}/etc-<timestamp>.tar.gz -C /",
    ))

    steps.append(Step(
        "10. Last resort: roll the packages back",
        "Debian keeps the old .deb in /var/cache/apt/archives only if it was downloaded "
        "here. Otherwise the old version may still be in the archive:",
        "ls /var/cache/apt/archives/*.deb\n"
        "sudo apt-get install --allow-downgrades <package>=<old-version>",
    ))
    return steps


def _rollback_steps(plan: Plan) -> list[Step]:
    steps: list[Step] = []
    for pkg in plan.upgrades:
        if not pkg.installed:
            continue
        steps.append(Step(
            f"Roll back {pkg.name}",
            f"Return from {pkg.candidate} to {pkg.installed}.",
            f"sudo apt-get install --allow-downgrades {pkg.name}={pkg.installed}",
        ))
    if plan.removals:
        names = " ".join(n for n, _ in plan.removals)
        steps.append(Step(
            "Reinstall removed packages",
            "These were removed by the upgrade; add them back explicitly.",
            f"sudo apt-get install {names}",
        ))
    return steps


# --------------------------------------------------------------------------- #
# recovery card
# --------------------------------------------------------------------------- #

def recovery_card(plan: Plan, report: ImpactReport, state: RunningState) -> str:
    mit = build(plan, report, state)
    lines = [
        "=" * 74,
        " OU UPDATE MANAGER - RECOVERY CARD",
        f" Generated {time.strftime('%Y-%m-%d %H:%M')}  |  host: {os.uname().nodename}",
        f" System: {state.distro}  |  running kernel: {state.kernel}",
        "=" * 74,
        "",
        "IF THE MACHINE WILL NOT BOOT",
        "  1. At the GRUB menu press Esc.",
        "  2. Choose 'Advanced options for Debian'.",
        f"  3. Boot the previous kernel ({state.kernel}) - it is still installed.",
        "  4. Once booted, run:  sudo dpkg --configure -a && sudo apt-get -f install",
        "",
        "IF THE DESKTOP IS BROKEN",
        "  Ctrl+Alt+F3  ->  text console, log in",
        "  sudo dpkg --configure -a",
        "  sudo systemctl restart lightdm",
        "",
        "IF THE PACKAGE MANAGER IS BROKEN",
        "  sudo dpkg --configure -a",
        "  sudo apt-get -f install",
        "",
        "USEFUL LOGS",
        "  /var/log/apt/term.log    /var/log/apt/history.log    /var/log/dpkg.log",
        "",
        "ROLLBACK COMMANDS",
    ]
    for step in _rollback_steps(plan):
        lines.append(f"  # {step.title}")
        lines.append(f"  {step.command}")
    lines.append("")
    lines.append("=" * 74)
    return "\n".join(lines)
