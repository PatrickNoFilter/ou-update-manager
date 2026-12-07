"""Follow the GTK theme for the app's own surfaces.

The window paints one flat background - black while the GTK theme is dark,
white while it is light - so the app never mixes a custom theme palette with
leftover Adwaita shades.  Controls (buttons, entries, selections) keep their
native theme styling.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

DARK_BG, DARK_FG, DARK_BAR = "#000000", "#f6f5f4", "#121212"
LIGHT_BG, LIGHT_FG, LIGHT_BAR = "#ffffff", "#1d1d1d", "#f2f2f2"

_provider: Gtk.CssProvider | None = None
_widget: Gtk.Widget | None = None


def _theme_is_dark() -> bool:
    """True when the GTK theme in effect is a dark one."""
    if _widget is not None:
        try:
            found, colour = _widget.get_style_context().lookup_color("theme_bg_color")
        except Exception:  # noqa: BLE001 - widget already destroyed
            found = False
        if found:
            luminance = (0.2126 * colour.red + 0.7152 * colour.green
                         + 0.0722 * colour.blue)
            return luminance < 0.5
    settings = Gtk.Settings.get_default()
    return bool(settings and settings.get_property("gtk-application-prefer-dark-theme"))


def _css() -> bytes:
    if _theme_is_dark():
        bg, fg, bar = DARK_BG, DARK_FG, DARK_BAR
    else:
        bg, fg, bar = LIGHT_BG, LIGHT_FG, LIGHT_BAR
    return f"""
.oum-window {{ background-color: {bg}; color: {fg}; }}
.oum-window .background {{ background-color: {bg}; color: {fg}; }}
.oum-window headerbar, .oum-window .titlebar {{
    background-image: none; background-color: {bg}; color: {fg};
    border-color: transparent; box-shadow: none;
}}
.oum-window notebook, .oum-window notebook > header,
.oum-window notebook > header > tabs, .oum-window notebook > stack {{
    background-color: {bg}; color: {fg};
}}
.oum-window notebook > header tab {{ background-color: transparent; color: {fg}; }}
.oum-window treeview.view, .oum-window treeview.view header button {{
    background-color: {bg}; color: {fg};
}}
.oum-window scrolledwindow, .oum-window scrolledwindow viewport,
.oum-window paned, .oum-window textview, .oum-window textview text {{
    background-color: {bg}; color: {fg};
}}
.oum-window .summary-bar {{ background-color: {bar}; }}
""".encode()


def _refresh(*_args) -> None:
    if _provider is not None:
        _provider.load_from_data(_css())


def decorate(widget: Gtk.Widget) -> Gtk.Widget:
    """Give *widget* (a window or dialog) the flat, theme-following background."""
    global _provider, _widget
    widget.get_style_context().add_class("oum-window")
    if _provider is None:
        _provider = Gtk.CssProvider()
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, _provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.connect("notify::gtk-theme-name", _refresh)
            settings.connect("notify::gtk-application-prefer-dark-theme", _refresh)
    _widget = widget
    _refresh()
    return widget
