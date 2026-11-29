"""Knowledge base: which package affects which part of the system, and how
dangerous a change to that part typically is on a running machine.

Everything here is declarative so it can be tuned without touching logic.
"""

from __future__ import annotations

import re
from typing import Optional

# --------------------------------------------------------------------------- #
# Risk levels
# --------------------------------------------------------------------------- #

# (minimum score, name, colour, one-line meaning)
LEVELS = [
    (80, "CRITICAL", "#c01c28", "Can make the system unbootable or unusable"),
    (60, "HIGH",     "#e66100", "Very likely to disturb running services or boot"),
    (40, "MODERATE", "#b58500", "Needs a reboot or restart; may break integrations"),
    (20, "LOW",      "#2ec27e", "Unlikely to cause trouble, small blast radius"),
    (0,  "SAFE",     "#26a269", "Routine change, no reboot, no service impact"),
]


def level_for(score: int) -> tuple[str, str]:
    for minimum, name, colour, _ in LEVELS:
        if score >= minimum:
            return name, colour
    return "SAFE", "#26a269"


def level_meaning(name: str) -> str:
    for _, lname, _, meaning in LEVELS:
        if lname == name:
            return meaning
    return ""


# --------------------------------------------------------------------------- #
# System components
# --------------------------------------------------------------------------- #
# restart: none | session | service | reboot

COMPONENTS: dict[str, dict] = {
    "kernel": {
        "label": "Linux kernel & hardware drivers",
        "restart": "reboot",
        "breaks": [
            "Booting (a bad kernel means no desktop at all)",
            "Wi-Fi, Bluetooth, sound, GPU and touchpad drivers",
            "Any DKMS / out-of-tree module (NVIDIA, VirtualBox, ZFS, some Wi-Fi)",
            "Filesystem and LVM/cryptsetup support",
        ],
    },
    "firmware": {
        "label": "Hardware firmware (linux-firmware)",
        "restart": "reboot",
        "breaks": [
            "Wi-Fi / Bluetooth radios that need a firmware blob",
            "GPU acceleration and display output",
            "Suspend/resume on some laptops",
        ],
    },
    "bootloader": {
        "label": "Boot loader (GRUB / shim)",
        "restart": "reboot",
        "breaks": [
            "The ability to boot at all",
            "Dual-boot entries and Secure Boot chain",
        ],
    },
    "initramfs": {
        "label": "Initramfs / early boot",
        "restart": "reboot",
        "breaks": [
            "Mounting the root filesystem (LUKS, LVM, RAID)",
            "Early keyboard / decryption prompts",
        ],
    },
    "libc": {
        "label": "Core C library & runtime (glibc)",
        "restart": "reboot",
        "breaks": [
            "Literally every program on the system",
            "Dynamic linking, NSS (logins, DNS), locale handling",
        ],
    },
    "init": {
        "label": "Init system & udev (systemd)",
        "restart": "reboot",
        "breaks": [
            "Booting into the desktop, service supervision",
            "Device nodes and hotplug (udev)",
            "Logind sessions, suspend and shutdown",
        ],
    },
    "dbus": {
        "label": "Message bus (D-Bus)",
        "restart": "reboot",
        "breaks": [
            "Desktop services talking to each other",
            "PolicyKit authorisation dialogs",
            "Bluetooth, NetworkManager, notifications",
        ],
    },
    "display": {
        "label": "Display server (Xorg / X11 libraries)",
        "restart": "session",
        "breaks": [
            "The graphical session itself",
            "Input devices, screen resolution, multi-monitor",
        ],
    },
    "gpu": {
        "label": "GPU / OpenGL stack (Mesa, NVIDIA)",
        "restart": "session",
        "breaks": [
            "Hardware acceleration, video playback, games",
            "Compositing and screen tearing behaviour",
        ],
    },
    "audio": {
        "label": "Audio stack (PipeWire / PulseAudio / ALSA)",
        "restart": "service",
        "breaks": [
            "Sound output and microphone input",
            "Per-application volume control",
        ],
    },
    "network": {
        "label": "Networking (NetworkManager, Wi-Fi, DHCP)",
        "restart": "service",
        "breaks": [
            "Internet / LAN connectivity",
            "Wi-Fi authentication and VPNs",
            "DNS resolution",
        ],
    },
    "auth": {
        "label": "Authentication & privilege (PAM, sudo, SSH, polkit)",
        "restart": "service",
        "breaks": [
            "Logging in (console, GUI, SSH)",
            "sudo / administrator actions",
            "Remote access to the machine",
        ],
    },
    "crypto": {
        "label": "TLS / cryptography libraries",
        "restart": "service",
        "breaks": [
            "HTTPS in browsers and package downloads",
            "VPNs, mail, and anything using certificates",
        ],
    },
    "pkgmgr": {
        "label": "Package manager (apt / dpkg)",
        "restart": "none",
        "breaks": [
            "Installing or removing any future package",
            "Recovery itself, because you need apt to repair the system",
        ],
    },
    "python": {
        "label": "Python runtime",
        "restart": "service",
        "breaks": [
            "System tools written in Python (apt helpers, GUI utilities)",
            "Locally installed Python applications",
        ],
    },
    "desktop": {
        "label": "Desktop environment (XFCE / GTK / GLib)",
        "restart": "session",
        "breaks": [
            "Panel, window manager, file manager, settings",
            "Theming and icon rendering",
        ],
    },
    "virtualization": {
        "label": "Virtualisation & containers",
        "restart": "reboot",
        "breaks": [
            "Running VMs and containers",
            "Kernel modules for VirtualBox / KVM",
        ],
    },
    "storage": {
        "label": "Storage, filesystems & encryption",
        "restart": "reboot",
        "breaks": [
            "Mounting disks, LVM, RAID, LUKS unlocking",
            "Filesystem checks at boot",
        ],
    },
    "printing": {
        "label": "Printing (CUPS)",
        "restart": "service",
        "breaks": ["Printing and scanners"],
    },
    "bluetooth": {
        "label": "Bluetooth",
        "restart": "service",
        "breaks": ["Bluetooth devices, audio headsets, input peripherals"],
    },
    "power": {
        "label": "Power management & thermals",
        "restart": "service",
        "breaks": ["Battery life, suspend, fan control on laptops"],
    },
    "firewall": {
        "label": "Firewall / netfilter",
        "restart": "service",
        "breaks": ["Inbound/outbound network rules", "Port forwarding"],
    },
    "apps": {
        "label": "Desktop applications",
        "restart": "session",
        "breaks": ["The individual application only"],
    },
    "generic": {
        "label": "General system libraries",
        "restart": "none",
        "breaks": ["Applications that link against this library"],
    },
}


# --------------------------------------------------------------------------- #
# Package classification rules (first match wins, ordered most specific first)
# --------------------------------------------------------------------------- #

RULES: list[tuple[str, str, int]] = [
    # --- kernel & low level boot ------------------------------------------- #
    (r"^linux-(image|modules|headers|kbuild|tools|perf|libc-dev|compiler)", "kernel", 55),
    (r"^linux-image-unsigned", "kernel", 55),
    (r"-dkms$|^nvidia-kernel|^virtualbox-guest", "kernel", 60),
    (r"^(linux-firmware|firmware-|amd64-microcode|intel-microcode)", "firmware", 45),
    (r"^(grub|grub2|grub-|shim|shim-signed|efibootmgr|mokutil)", "bootloader", 52),
    (r"^(initramfs-tools|dracut|klibc|busybox)", "initramfs", 40),
    (r"^(cryptsetup|lvm2|mdadm|e2fsprogs|xfsprogs|btrfs-progs|dosfstools|util-linux|mount|parted|gdisk)", "storage", 34),

    # --- core runtime ------------------------------------------------------ #
    (r"^(libc6|libc-bin|libc-dev-bin|libc6-dev|libcrypt1|libgcc-s\d+|libstdc\+\+6|libgomp1|libatomic1)$", "libc", 58),
    (r"^(systemd|systemd-.*|libsystemd\d*|libudev\d*|udev|libnss-systemd|systemd-sysv)$", "init", 48),
    (r"^(dbus|dbus-.*|libdbus-1-3|dbus-x11|dbus-user-session)$", "dbus", 38),
    (r"^(apt|apt-utils|dpkg|libapt-pkg\d*|libapt-inst\d*|dpkg-dev|apt-listchanges|unattended-upgrades)$", "pkgmgr", 46),
    (r"^(bash|dash|coreutils|grep|sed|gawk|findutils|tar|gzip|xz-utils|zstd|perl-base)$", "generic", 32),

    # --- graphics ---------------------------------------------------------- #
    (r"^(xserver-xorg|xserver-xorg-.*|xorg|x11-.*|libx11.*|libxext\d*|libxrandr\d*|libxi\d*|libxtst\d*|libxfixes\d*)$", "display", 34),
    (r"^(mesa-|libgl\d*|libegl\d*|libgles\d*|libdrm\d*|libvulkan|vulkan-|libglx-mesa)", "gpu", 40),
    (r"^(nvidia-|libnvidia-|fglrx|firmware-amd-graphics|firmware-nvidia)", "gpu", 62),

    # --- desktop ----------------------------------------------------------- #
    (r"^(xfce4|xfce4-.*|xfwm4|xfdesktop4|xfconf|thunar|xfce4-panel|xfce4-session|lightdm|lightdm-.*)$", "desktop", 22),
    (r"^(libgtk-3-0|libgtk-4-1|libgtk.*|gtk-.*|libglib2\.0-0|libgio-2\.0-0|libgobject-2\.0-0|gir1\.2-.*|adwaita-icon-theme|libgdk-pixbuf.*)$", "desktop", 20),
    (r"^(libpango.*|libcairo2|libharfbuzz.*|fontconfig|libfreetype6)$", "desktop", 16),
    (r"^(libayatana-appindicator|libappindicator)", "desktop", 12),

    # --- services ---------------------------------------------------------- #
    (r"^(network-manager|network-manager-.*|libnm\d*|wpasupplicant|wpa-supplicant|iw|wireless-tools|dhcpcd.*|isc-dhcp-client|systemd-resolved|connman.*|modemmanager|libmbim|libqmi)$", "network", 28),
    (r"^(openssh-server|openssh-client|openssh-sftp-server)$", "auth", 36),
    (r"^(sudo|libpam-.*|libpam0g|passwd|login|shadow|polkitd|policykit-1|libpolkit.*|adduser)$", "auth", 38),
    (r"^(openssl|libssl\d*|libssl-dev|ca-certificates|libgnutls.*|gnutls-.*|libgcrypt20|libnettle\d*|libhogweed\d*|libtasn1-6|libp11-kit0)$", "crypto", 34),
    (r"^(python3(\.[0-9]+)?|libpython3(\.[0-9]+)?|python3-.*|python3-minimal)$", "python", 26),
    (r"^(pipewire|pipewire-.*|pulseaudio|pulseaudio-.*|libpulse\d*|alsa-.*|libasound2.*|wireplumber)$", "audio", 24),
    (r"^(bluez|bluez-.*|libbluetooth\d*|blueman)$", "bluetooth", 14),
    (r"^(cups|cups-.*|libcups\d*|printer-driver-.*|system-config-printer.*)$", "printing", 12),
    (r"^(tlp|upower|acpi|acpid|thermald|power-profiles-daemon|libupower.*)$", "power", 14),
    (r"^(ufw|iptables|nftables|firewalld|libnftnl.*|libnetfilter.*)$", "firewall", 18),
    (r"^(qemu-.*|libvirt.*|virtualbox.*|docker.*|containerd|podman|lxc.*|libvirt-daemon.*)$", "virtualization", 30),

    # --- user facing applications ------------------------------------------ #
    (r"^(firefox.*|chromium.*|google-chrome.*|thunderbird.*|libreoffice.*|onlyoffice.*|evolution.*|geary|vlc.*|mpv|ffmpeg|libavcodec.*|gimp.*|inkscape|blender|steam.*|code|code-insiders)$", "apps", 10),
]

_COMPILED = [(re.compile(pattern), comp, base) for pattern, comp, base in RULES]

# Packages with a well known, specific failure mode.
PACKAGE_NOTES: dict[str, str] = {
    "nvidia-driver": "Proprietary NVIDIA driver must match the running kernel. If the kernel "
                     "updates without a matching driver, you can end up at a black screen or a "
                     "low-resolution console. Install the matching kernel first, then reboot once.",
    "nvidia-kernel-dkms": "DKMS module is rebuilt against the new kernel headers. If the build "
                          "fails, X will not start until you boot the previous kernel and rebuild.",
    "virtualbox": "VirtualBox kernel modules are rebuilt per kernel. Keep the old kernel "
                  "installed until you confirm `modprobe vboxdrv` works.",
    "zfsutils-linux": "ZFS is tightly coupled to the kernel ABI. A kernel update without a "
                      "matching ZFS build can make your pools unimportable.",
    "broadcom-sta-dkms": "Broadcom `wl` driver is out-of-tree and rebuilds per kernel; a failed "
                         "build leaves you without Wi-Fi.",
    "libc6": "Everything on the system depends on glibc. Never interrupt this upgrade and reboot "
             "immediately afterwards. A half-installed libc6 makes the machine unbootable.",
    "grub-pc": "A failed GRUB write can make the system unbootable. Verify there is free space "
               "in /boot before starting.",
    "grub-efi-amd64": "A failed GRUB write can make the system unbootable. Keep a live USB "
                       "handy and confirm Secure Boot state afterwards.",
    "systemd": "systemd updates require a reboot to take full effect. Services restarted by the "
               "upgrade may briefly drop (network, logind).",
    "openssh-server": "Keep your current SSH session open until you verify a new login works. "
                      "A broken sshd config can lock you out of a remote machine.",
    "sudo": "If sudo is broken you lose administrator access. Keep a root shell open in another "
            "terminal until the upgrade finishes.",
    "apt": "If apt itself breaks mid-upgrade you may need `dpkg --configure -a` and "
           "`apt-get -f install` from a root shell.",
    "dpkg": "If dpkg breaks, recovery requires manual work. Do not power off during this upgrade.",
    "xserver-xorg-core": "Restarting X will close every graphical application. Save your work "
                         "before applying.",
    "linux-image-amd64": "New kernels install side by side with the old one. If the new kernel "
                         "does not boot, choose the previous kernel under GRUB > Advanced options.",
}


def classify(package: str) -> tuple[str, int]:
    """Return (component_key, base_risk_score) for a package name."""
    for regex, comp, base in _COMPILED:
        if regex.search(package):
            return comp, base
    return "generic", 6


def note_for(package: str) -> Optional[str]:
    if package in PACKAGE_NOTES:
        return PACKAGE_NOTES[package]
    for key, note in PACKAGE_NOTES.items():
        if package.startswith(key + "-") or package.startswith(key + ":"):
            return note
    return None


def component(key: str) -> dict:
    return COMPONENTS.get(key, COMPONENTS["generic"])
