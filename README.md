# OU Update Manager

The system update manager for **OU (Orang Utan) Linux**, a Debian-based
desktop distribution. Built and tested on OU OS Akar (Debian 13 "trixie",
XFCE, apt).

It does what Mint's update manager does — *and* tells you how much each
update can hurt the machine that is running right now.

It answers four questions before you click "install":

1. **What is waiting?** Which packages, from which repository, how big.
2. **Is it harmless?** A risk score per package (0–100) and an overall
   verdict for the whole batch.
3. **What exactly can stop working?** The affected subsystem (kernel, GPU,
   PAM, D-Bus …), the running programs that currently use those files, and
   the services that will be restarted.
4. **What do I do if it breaks?** A pre-flight checklist and a recovery
   playbook with copy-paste commands that work from a text console.

---

## Screenshots of the workflow

```
tray icon ──► window ──► Updates tab   : list + per-package risk
                       ├─ Impact tab    : what may stop working
                       └─ Recovery tab  : checklist + fix commands
```

---

## Why a "risk score" at all?

A Debian security update to `libc6` and an update to `thunar` are not the
same event, but every update manager treats them identically. OU Update Manager
scores each package from signals that actually matter on a live system:

| Signal | Example | Effect |
|---|---|---|
| Subsystem baseline | kernel, glibc, bootloader, GPU, PAM, D-Bus, display server | +18 … +62 |
| Package importance | `Essential: yes`, priority `required` / `important` | +6 … +10 |
| **Currently in use** | the `.so` is mapped by 64 running processes | +10 … +14 |
| Version jump | `1:9.9p2 → 1:10.0p1` (major) | +18 |
| Third-party source | a non-Debian repository | +12 |
| Config conflicts | you edited `/etc/ssh/sshd_config` locally | +9 |
| New dependencies | the update pulls in 3 new packages | up to +8 |
| Removals in the batch | anything would be uninstalled | +10 |
| Known failure modes | NVIDIA DKMS, GRUB, sshd lockout | +5 |
| Mitigating factors | security update from the stable archive | −8 |
| Pre-release distro | image reports itself as *alpha* / *beta* | ×1.15 |

Scores map to five bands:

| Score | Level | Meaning |
|---|---|---|
| 0–19 | **SAFE** | Routine, nothing running links against it |
| 20–39 | **LOW** | Only the application itself is affected |
| 40–59 | **MODERATE** | Needs a restart to take effect |
| 60–79 | **HIGH** | Can disturb active services or boot |
| 80–100 | **CRITICAL** | A failure can leave the machine unbootable |

The "currently in use" signal is computed by scanning `/proc/*/maps` for every
process and intersecting it with the file list of each package — that is why
the report can say *"libc6 — in use by 64 running programs"* instead of
guessing.

---

## Features

- **Tray icon** with four states: up to date, updates available, risky, critical.
  Menu: open window, check now, install safe updates, save report, quit.
- **Background checks** every 6 h (configurable) with desktop notifications
  only when something changed.
- **Per-package verdicts** in plain language, plus the exact signals that
  produced the score.
- **Impact analysis**: component → what breaks → whether a reboot, a re-login
  or a service restart is needed; list of affected running processes and
  systemd units.
- **Recovery playbook** generated for *this* upgrade: boot the previous kernel,
  GRUB repair from a live USB, `dpkg --configure -a`, network recovery,
  audio/GPU repair, log locations, and per-package rollback commands.
- **Recovery card** — a printable text file with the commands that work when
  the GUI is gone.
- **Safe apply pipeline**: snapshots `dpkg --get-selections`, backs up `/etc`,
  runs `apt-get` through PolicyKit (`pkexec`) with `--force-confold` (your
  config edits are kept), and auto-runs `dpkg --configure -a` + `apt-get -f
  install` if anything fails. No terminal or manual `sudo` command is needed.
  The window and tray refresh themselves as soon as the upgrade finishes.
  If you prefer a visible terminal, set `"terminal"` in the config and the
  script is opened there instead.
- **Reports**: text, styled HTML, and JSON — for archiving or diffing.
- **No daemon, no root at rest.** It runs as your user and elevates only when
  it actually applies updates.

---

## Install

```bash
./install.sh
```

That copies everything to `~/.local/share/ou-update-manager`, links
`~/.local/bin/ou-update-manager`, installs the menu entry and the tray autostart
entry. Make sure `~/.local/bin` is in your `PATH`.

Requirements (already present on a normal Debian/XFCE desktop):

```
python3, python3-gi, gir1.2-gtk-3.0,
gir1.2-ayatanaappindicator3-0.1   (tray icon)
libnotify-bin                    (notifications)
pkexec                           (only for refreshing package lists)
```

`Gtk.StatusIcon` is used automatically if AyatanaAppIndicator is missing.

## Run

```bash
ou-update-manager              # open the window (tray stays)
ou-update-manager --tray       # tray only, no window (used by autostart)
ou-update-manager --report     # full text report in the terminal
ou-update-manager --json       # machine readable, for scripts
ou-update-manager --summary    # one line + top 5 risky packages
ou-update-manager --html out.html
ou-update-manager --demo       # synthetic upgrade plan, for trying it out
ou-update-manager --refresh    # run apt-get update first (pkexec password prompt)
```

On a fully updated machine `--report` prints
`Nothing to install. The system is up to date.`
Use `--demo` to see a populated report without changing anything.

## Configuration

`~/.config/ou-update-manager/config.json` (created on first run with defaults):

```json
{
  "check_interval_minutes": 360,
  "check_on_start": true,
  "notify": true,
  "notify_only_when_changed": true,
  "keep_local_config": true,
  "backup_etc": true,
  "auto_refresh_apt": true,
  "safe_only_threshold": 39,
  "terminal": ""
}
```

- `auto_refresh_apt` — run `apt-get update` before every check so new updates
  appear without clicking anything. The background refresh is silent when a
  scoped sudoers rule exists:

  ```
  # /etc/sudoers.d/ou-update-manager
  %sudo ALL=(root) NOPASSWD: /usr/bin/apt-get update
  ```

  Without that rule the automatic refresh is skipped and the app uses the
  package lists already on disk. The tray menu's *Refresh package lists
  silently at startup* checkbox installs or removes this rule for you
  (pkexec asks for the password once, in the system dialog). The app never
  stores your password. Never put it in `.bashrc` or an environment variable.
- `safe_only_threshold` — the highest score that "Install safe updates" will
  accept. Default 39 = SAFE + LOW only.
- `keep_local_config` — pass `--force-confold` to dpkg so your edited config
  files are never silently replaced.
- `backup_etc` — tar `/etc` into `~/.local/state/ou-update-manager/backups/` before
  every apply.
- `terminal` — override the terminal emulator command, e.g. `"alacritty -e"`.

## Where things are written

```
~/.local/state/ou-update-manager/
├── reports/     update-report-<ts>.txt|.html, recovery-card-<ts>.txt
├── backups/     etc-<ts>.tar.gz, dpkg-selections-<ts>.txt
├── logs/        activity.log, apply-<ts>.log
└── apply-<ts>.sh  the privileged script that was executed
```

---

## Design notes

- **No `python3-apt` dependency.** The backend parses
  `apt-get -s dist-upgrade`, `apt-cache show` and `dpkg-query`, so it works on
  minimal images where python3-apt is absent. Three subprocess calls per check.
- **Risk rules live in `ou_update_manager/data.py`** as an ordered table of regexes
  and a component catalogue. Tune them without touching logic.
- **Everything is heuristic.** The score estimates blast radius, not
  probability. A SAFE update can still break your machine; a CRITICAL one
  usually goes fine. The value is in knowing *where to look* when it doesn't.
- **Nothing is applied automatically.** There is no unattended upgrade path
  by design.

## Limitations

- Debian/apt only (no dnf/pacman yet).
- The "in use by" scan covers processes visible to your user; root-only
  processes are included only if `/proc` is readable (normally it is).
- DKMS rebuild success cannot be predicted — only flagged.
- Phased/held updates are reported but not filtered.

## License

MIT. Use at your own risk; the recovery playbook is advice, not a warranty.
