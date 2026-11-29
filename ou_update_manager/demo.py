"""Synthetic upgrade plan used for demos, screenshots and self-tests.

It deliberately contains one package from every risk band so the UI and the
scoring engine can be exercised on a system that is already fully updated.
"""

from __future__ import annotations

from .apt_backend import PackageUpdate, Plan
from . import data


_FAKE = [
    # name, arch, old, new, origin, priority, essential, size_mb, jump
    ("linux-image-6.12.119+deb13-amd64", "amd64", "6.12.118-1", "6.12.119-1",
     "Debian-Security:13/stable-security", "optional", False, 95, "patch"),
    ("linux-headers-6.12.119+deb13-amd64", "amd64", "6.12.118-1", "6.12.119-1",
     "Debian-Security:13/stable-security", "optional", False, 60, "patch"),
    ("nvidia-kernel-dkms", "amd64", "550.120-1", "550.127-1",
     "Debian:13/non-free", "optional", False, 210, "minor"),
    ("libc6", "amd64", "2.41-12+deb13u5", "2.41-13+deb13u6",
     "Debian:13-updates", "required", True, 12, "patch"),
    ("systemd", "amd64", "257.13-1~deb13u1", "257.14-1~deb13u1",
     "Debian:13-updates", "important", False, 22, "minor"),
    ("grub-efi-amd64", "amd64", "2.12-9", "2.12-10",
     "Debian:13-updates", "optional", False, 4, "patch"),
    ("openssh-server", "amd64", "1:9.9p2-3", "1:10.0p1-1",
     "Debian:13-updates", "optional", False, 1, "major"),
    ("sudo", "amd64", "1.9.16p2-3", "1.9.17-1",
     "Debian:13-updates", "important", False, 3, "minor"),
    ("xserver-xorg-core", "amd64", "2:21.1.16-1", "2:21.1.18-1",
     "Debian:13-updates", "optional", False, 8, "minor"),
    ("mesa-vulkan-drivers", "amd64", "25.0.7-2", "25.1.5-1",
     "Debian:13-updates", "optional", False, 45, "minor"),
    ("libgtk-3-0t64", "amd64", "3.24.49-3", "3.24.50-1",
     "Debian:13-updates", "optional", False, 6, "patch"),
    ("network-manager", "amd64", "1.52.0-1", "1.52.2-1",
     "Debian:13-updates", "optional", False, 9, "minor"),
    ("pipewire", "amd64", "1.4.2-1", "1.4.7-1",
     "Debian:13-updates", "optional", False, 3, "minor"),
    ("python3.13", "amd64", "3.13.5-1", "3.13.7-1",
     "Debian:13-updates", "optional", False, 25, "minor"),
    ("firefox-esr", "amd64", "128.9.0esr-1", "140.4.0esr-1",
     "Debian-Security:13/stable-security", "optional", False, 78, "major"),
    ("thunar", "amd64", "4.20.2-1", "4.20.4-1",
     "Debian:13-updates", "optional", False, 5, "minor"),
    ("cups", "amd64", "2.4.10-2", "2.4.11-1",
     "Debian:13-updates", "optional", False, 6, "minor"),
    ("libreoffice-core", "amd64", "4:25.2.3-1", "4:25.8.1-1",
     "Debian:13-updates", "optional", False, 320, "minor"),
]

_FAKE_NEW_DEPS = [
    ("libllvm19", "amd64", "1:19.1.7-1", "Debian:13", 35),
    ("libgl1-mesa-dri", "amd64", "25.1.5-1", "Debian:13-updates", 40),
]


def demo_plan() -> Plan:
    plan = Plan(raw_simulation="[demo] synthetic upgrade plan")
    for name, arch, old, new, origin, prio, ess, size_mb, jump in _FAKE:
        pkg = PackageUpdate(
            name=name, arch=arch, installed=old, candidate=new, origin=origin,
            archive=origin.split(":")[0], suite=origin.split(":", 1)[1] if ":" in origin else "",
            priority=prio, essential=ess, is_security="security" in origin.lower(),
            is_third_party=origin.split(":")[0].lower() not in {"debian", "debian-security"},
            jump=jump, size_download=size_mb * 400_000, size_install=size_mb * 1024 * 1024,
            description=f"Demo entry for {name}",
        )
        pkg.component, pkg.base_risk = data.classify(name)
        pkg.note = data.note_for(name) or ""
        plan.upgrades.append(pkg)
    for name, arch, new, origin, size_mb in _FAKE_NEW_DEPS:
        pkg = PackageUpdate(
            name=name, arch=arch, candidate=new, origin=origin, is_new=True,
            archive=origin.split(":")[0], size_install=size_mb * 1024 * 1024,
            description=f"Demo new dependency {name}",
        )
        pkg.component, pkg.base_risk = data.classify(name)
        plan.installs.append(pkg)
    plan.upgrades.sort(key=lambda p: p.name)
    return plan
