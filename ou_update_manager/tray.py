"""Tray icon: the always-present face of OU Update Manager.

Uses AyatanaAppIndicator3 when available, otherwise falls back to the classic
Gtk.StatusIcon (works in the XFCE notification area).
"""

from __future__ import annotations

import os

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from . import APP_ID, privileges, util  # noqa: E402
from .core import CheckResult  # noqa: E402

ASSETS = os.path.join(util.APP_DIR, "assets")

try:  # pragma: no cover - depends on the desktop
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator  # type: ignore
    _HAS_INDICATOR = True
except (ValueError, ImportError):  # pragma: no cover
    AppIndicator = None
    _HAS_INDICATOR = False


# Icon *names* (no extension).  The status notifier host resolves them from
# the icon theme path we hand to the indicator; passing an absolute path here
# is not portable (the XFCE systray host silently draws nothing).
# The coloured set is used by desktop notifications.
ICON_FOR_LEVEL = {
    "SAFE": "oum-ok",
    "LOW": "oum-updates",
    "MODERATE": "oum-warn",
    "HIGH": "oum-warn",
    "CRITICAL": "oum-critical",
    "ERROR": "oum-critical",
}

# Tray glyphs are white on a transparent background so the panel background
# shows through and the icon matches the other symbolic panel icons.
TRAY_ICON_FOR_LEVEL = {
    "SAFE": "oum-tray-ok",
    "LOW": "oum-tray-updates",
    "MODERATE": "oum-tray-warn",
    "HIGH": "oum-tray-warn",
    "CRITICAL": "oum-tray-critical",
    "ERROR": "oum-tray-critical",
}
TRAY_ICON_IDLE = "oum-tray-idle"
TRAY_ICON_BUSY = "oum-tray-busy"


def icon_path(name: str) -> str:
    """Absolute path for tools that take a filename (notify-send, StatusIcon)."""
    if not name.endswith(".svg"):
        name += ".svg"
    return os.path.join(ASSETS, name)


class Tray:
    def __init__(self, app):
        self.app = app
        self.indicator = None
        self.status_icon = None
        self.menu = Gtk.Menu()
        self.items: dict[str, Gtk.MenuItem] = {}
        self._build_menu()
        if _HAS_INDICATOR:
            self._build_indicator()
        else:
            self._build_status_icon()
        self.set_state(None)

    # ------------------------------------------------------------------ #
    def _build_menu(self) -> None:
        self.header = Gtk.MenuItem(label="OU Update Manager")
        self.header.set_sensitive(False)
        self.menu.append(self.header)
        self.menu.append(Gtk.SeparatorMenuItem())

        self.items["open"] = Gtk.MenuItem(label="Open OU Update Manager")
        self.items["open"].connect("activate", lambda *_: self.app.show_window())
        self.menu.append(self.items["open"])

        self.items["check"] = Gtk.MenuItem(label="Check for updates now")
        self.items["check"].connect("activate", lambda *_: self.app.refresh(force=True))
        self.menu.append(self.items["check"])

        self.items["refresh_apt"] = Gtk.MenuItem(label="Refresh package lists (apt-get update)")
        self.items["refresh_apt"].connect("activate", lambda *_: self.app.refresh_package_lists())
        self.menu.append(self.items["refresh_apt"])

        self.items["silent_refresh"] = Gtk.CheckMenuItem(
            label="Refresh package lists silently at startup")
        self.items["silent_refresh"].set_active(privileges.is_installed())
        self._silent_handler = self.items["silent_refresh"].connect(
            "toggled", lambda item: self.app.set_silent_refresh(item.get_active()))
        self.menu.append(self.items["silent_refresh"])

        self.items["safe"] = Gtk.MenuItem(label="Install safe updates")
        self.items["safe"].connect("activate", lambda *_: self.app.apply_safe())
        self.items["safe"].set_sensitive(False)
        self.menu.append(self.items["safe"])

        self.items["report"] = Gtk.MenuItem(label="Save full report…")
        self.items["report"].connect("activate", lambda *_: self.app.export_report())
        self.menu.append(self.items["report"])

        self.menu.append(Gtk.SeparatorMenuItem())
        self.items["quit"] = Gtk.MenuItem(label="Quit")
        self.items["quit"].connect("activate", lambda *_: self.app.quit())
        self.menu.append(self.items["quit"])
        self.menu.show_all()

    def _build_indicator(self) -> None:
        self.indicator = AppIndicator.Indicator.new(
            APP_ID, TRAY_ICON_IDLE, AppIndicator.IndicatorCategory.SYSTEM_SERVICES)
        # Let the host find our icons by name.
        self.indicator.set_icon_theme_path(ASSETS)
        self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.indicator.set_menu(self.menu)
        self.indicator.set_icon_full(TRAY_ICON_IDLE, "OU Update Manager")

    def _build_status_icon(self) -> None:
        self.status_icon = Gtk.StatusIcon()
        self.status_icon.set_from_file(icon_path(TRAY_ICON_IDLE))
        self.status_icon.set_tooltip_text("OU Update Manager")
        self.status_icon.connect("popup-menu",
                                 lambda icon, button, t: self.menu.popup(None, None, None,
                                                                        None, button, t))
        self.status_icon.connect("activate", lambda *_: self.app.show_window())
        self.status_icon.set_visible(True)

    # ------------------------------------------------------------------ #
    def _apply_icon(self, name: str, tooltip: str) -> None:
        if self.indicator:
            self.indicator.set_icon_full(name, tooltip)
            self.indicator.set_title(tooltip)
        if self.status_icon:
            self.status_icon.set_from_file(icon_path(name))
            self.status_icon.set_tooltip_text(tooltip)

    def set_state(self, result: CheckResult | None, busy: bool = False,
                  busy_text: str = "Checking for updates…") -> None:
        if busy:
            self.header.set_label(busy_text)
            self._apply_icon(TRAY_ICON_BUSY,
                             f"OU Update Manager — {busy_text.rstrip('…')}")
            return

        if result is None:
            self.header.set_label("OU Update Manager — not checked yet")
            self._apply_icon(TRAY_ICON_IDLE, "OU Update Manager: not checked yet")
            self.items["safe"].set_sensitive(False)
            return

        if result.error:
            self.header.set_label("OU Update Manager — check failed")
            self._apply_icon(TRAY_ICON_FOR_LEVEL["ERROR"],
                             f"OU Update Manager: {result.error}")
            self.items["safe"].set_sensitive(False)
            return

        if not result.has_updates:
            self.header.set_label("Up to date")
            self._apply_icon(TRAY_ICON_FOR_LEVEL["SAFE"],
                             "OU Update Manager: system is up to date")
            self.items["safe"].set_sensitive(False)
            self.items["safe"].set_label("Install safe updates")
            return

        self.header.set_label(
            f"{result.count} update{'s' if result.count != 1 else ''} — {result.level}")
        tooltip = (f"OU Update Manager: {result.count} updates available\n"
                   f"Overall risk: {result.level} ({result.overall}/100)")
        if result.impact.reboot:
            tooltip += "\nReboot required afterwards"
        self._apply_icon(TRAY_ICON_FOR_LEVEL.get(result.level, "oum-tray-updates"),
                         tooltip)

        safe = self.app.safe_count(result)
        self.items["safe"].set_label(f"Install {safe} safe update{'s' if safe != 1 else ''}"
                                     if safe else "Install safe updates")
        self.items["safe"].set_sensitive(safe > 0)

    def notify(self, title: str, body: str, urgency: str = "normal") -> None:
        try:
            proc = util.run(["notify-send", "-a", "OU Update Manager",
                             "-i", icon_path(ICON_FOR_LEVEL.get("MODERATE")),
                             "-u", urgency, title, body], timeout=10)
            if proc.returncode == 0:
                return
        except Exception:
            pass
        # fall back to GNotification-less silent failure
