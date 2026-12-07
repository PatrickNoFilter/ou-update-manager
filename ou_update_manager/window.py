"""GTK3 front end: the window behind the tray icon."""

from __future__ import annotations

import os
import subprocess

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from . import data, report, theme, util  # noqa: E402
from .core import CheckResult  # noqa: E402
from .apply_dialog import launch_apply_dialog, refresh_package_lists_gui  # noqa: E402

COL_SCORE, COL_LEVEL, COL_PKG, COL_VERSION, COL_COMPONENT, COL_RESTART, COL_INUSE = range(7)

LEVEL_COLOUR = {name: colour for _m, name, colour, _ in data.LEVELS}

CSS = b"""
.summary-bar { padding: 10px 16px; background: alpha(@theme_fg_color, 0.05); }
.pill { padding: 5px 16px; border-radius: 999px; color: #ffffff; font-weight: bold; }
.pill-SAFE { background: #26a269; }
.pill-LOW { background: #2ec27e; }
.pill-MODERATE { background: #b58500; }
.pill-HIGH { background: #e66100; }
.pill-CRITICAL { background: #c01c28; }
.dim { opacity: 0.7; }
.title-2 { font-size: 1.15em; font-weight: bold; }
.action-bar { padding: 6px 8px; }
textview.mono, .mono { font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; }
"""


class UpdateWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="OU Update Manager")
        self.app = app
        self.result: CheckResult | None = None
        self._pkg_by_name: dict[str, object] = {}

        self.set_default_size(1120, 760)
        self.set_icon_name("software-update-available")
        theme.decorate(self)

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self._build_header()
        self._build_body()

    # ------------------------------------------------------------------ #
    # construction
    # ------------------------------------------------------------------ #
    def _build_header(self) -> None:
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.props.title = "OU Update Manager"
        hb.props.subtitle = "update risk assessment"
        self.set_titlebar(hb)

        self.refresh_btn = Gtk.Button(label="Refresh Update")
        self.refresh_btn.set_image(Gtk.Image.new_from_icon_name(
            "view-refresh-symbolic", Gtk.IconSize.BUTTON))
        self.refresh_btn.set_always_show_image(True)
        self.refresh_btn.set_tooltip_text("Check for updates again")
        self.refresh_btn.connect("clicked", lambda *_: self.app.refresh(force=True))
        hb.pack_start(self.refresh_btn)

        self.refresh_apt_btn = Gtk.Button(label="Refresh Package Lists")
        self.refresh_apt_btn.set_image(Gtk.Image.new_from_icon_name(
            "system-software-update-symbolic", Gtk.IconSize.BUTTON))
        self.refresh_apt_btn.set_always_show_image(True)
        self.refresh_apt_btn.set_tooltip_text("Refresh package lists (apt-get update)")
        self.refresh_apt_btn.connect("clicked", lambda *_: self.app.refresh_package_lists())
        hb.pack_start(self.refresh_apt_btn)

        self.export_btn = Gtk.Button()
        self.export_btn.set_image(Gtk.Image.new_from_icon_name(
            "document-save-symbolic", Gtk.IconSize.BUTTON))
        self.export_btn.set_tooltip_text("Save the full report (HTML + text)")
        self.export_btn.connect("clicked", lambda *_: self.app.export_report())
        hb.pack_end(self.export_btn)

        self.spinner = Gtk.Spinner()
        hb.pack_end(self.spinner)

    def _build_body(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        # ---- summary bar ------------------------------------------------ #
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        bar.get_style_context().add_class("summary-bar")

        self.pill = Gtk.Label(label="CHECKING")
        self.pill.get_style_context().add_class("pill")
        self.pill.get_style_context().add_class("pill-SAFE")
        bar.pack_start(self.pill, False, False, 0)

        self.summary_label = Gtk.Label(label="Looking for updates…")
        self.summary_label.set_xalign(0.0)
        bar.pack_start(self.summary_label, False, False, 0)

        self.reboot_label = Gtk.Label(label="")
        self.reboot_label.get_style_context().add_class("dim")
        self.reboot_label.set_xalign(1.0)
        bar.pack_end(self.reboot_label, False, False, 0)
        root.pack_start(bar, False, False, 0)

        # ---- notebook --------------------------------------------------- #
        self.notebook = Gtk.Notebook()
        root.pack_start(self.notebook, True, True, 0)
        self.notebook.append_page(self._build_updates_page(), Gtk.Label(label="Updates"))
        self.notebook.append_page(self._build_text_page("impact"), Gtk.Label(label="Impact"))
        self.notebook.append_page(self._build_recovery_page(), Gtk.Label(label="Recovery"))

        # ---- status ------------------------------------------------------ #
        self.status = Gtk.Label(label="Ready")
        self.status.set_xalign(0.0)
        self.status.set_margin_start(12)
        self.status.set_margin_end(12)
        self.status.set_margin_top(4)
        self.status.set_margin_bottom(6)
        self.status.get_style_context().add_class("dim")
        root.pack_start(self.status, False, False, 0)

    def _build_updates_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        actions.get_style_context().add_class("action-bar")

        self.btn_safe = Gtk.Button(label="Install safe updates")
        self.btn_safe.set_tooltip_text("Install only the updates rated LOW risk or better")
        self.btn_safe.connect("clicked", lambda *_: self.app.apply_safe())
        actions.pack_start(self.btn_safe, False, False, 0)

        self.btn_selected = Gtk.Button(label="Install selected")
        self.btn_selected.connect("clicked", lambda *_: self.app.apply_selected())
        actions.pack_start(self.btn_selected, False, False, 0)

        self.btn_all = Gtk.Button(label="Install everything")
        self.btn_all.get_style_context().add_class("destructive-action")
        self.btn_all.connect("clicked", lambda *_: self.app.apply_all())
        actions.pack_end(self.btn_all, False, False, 0)
        box.pack_start(actions, False, False, 0)

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.set_position(330)

        # tree
        self.store = Gtk.ListStore(int, str, str, str, str, str, str)
        tree = Gtk.TreeView(model=self.store)
        tree.set_headers_visible(True)
        tree.set_enable_search(True)
        tree.set_search_column(COL_PKG)
        self.tree = tree

        col = Gtk.TreeViewColumn("Risk")
        col.set_sort_column_id(COL_SCORE)
        cell = Gtk.CellRendererText()
        cell.set_property("xalign", 0.5)
        col.pack_start(cell, True)
        col.set_cell_data_func(cell, self._risk_cell)
        col.set_min_width(96)
        tree.append_column(col)

        col = Gtk.TreeViewColumn("Package", Gtk.CellRendererText(), text=COL_PKG)
        col.set_sort_column_id(COL_PKG)
        col.set_resizable(True)
        col.set_min_width(190)
        tree.append_column(col)

        col = Gtk.TreeViewColumn("Version", Gtk.CellRendererText(), text=COL_VERSION)
        col.set_resizable(True)
        col.set_min_width(230)
        tree.append_column(col)

        col = Gtk.TreeViewColumn("Affects", Gtk.CellRendererText(), text=COL_COMPONENT)
        col.set_resizable(True)
        col.set_min_width(170)
        tree.append_column(col)

        col = Gtk.TreeViewColumn("After", Gtk.CellRendererText(), text=COL_RESTART)
        col.set_min_width(80)
        tree.append_column(col)

        col = Gtk.TreeViewColumn("In use", Gtk.CellRendererText(), text=COL_INUSE)
        col.set_min_width(70)
        tree.append_column(col)

        sel = tree.get_selection()
        sel.connect("changed", self._on_selection)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(tree)
        paned.pack1(scroller, True, False)

        # detail
        detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.detail_view = Gtk.TextView()
        self.detail_view.set_editable(False)
        self.detail_view.set_cursor_visible(False)
        self.detail_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.detail_view.set_left_margin(14)
        self.detail_view.set_right_margin(14)
        self.detail_view.set_top_margin(10)
        self.detail_view.set_bottom_margin(10)
        self.detail_view.override_font(Pango.FontDescription("Monospace 10"))
        buf = self.detail_view.get_buffer()
        buf.create_tag("h1", weight=Pango.Weight.BOLD, size=13 * Pango.SCALE)
        buf.create_tag("h2", weight=Pango.Weight.BOLD, size=11 * Pango.SCALE)
        buf.create_tag("dim", foreground="#77767b")
        buf.create_tag("cmd", family="monospace", foreground="#1c71d8")
        for name, colour in LEVEL_COLOUR.items():
            buf.create_tag(f"risk-{name}", weight=Pango.Weight.BOLD, foreground=colour)

        dscroll = Gtk.ScrolledWindow()
        dscroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        dscroll.add(self.detail_view)
        detail_box.pack_start(dscroll, True, True, 0)
        paned.pack2(detail_box, True, False)

        box.pack_start(paned, True, True, 0)
        return box

    def _build_text_page(self, which: str) -> Gtk.Widget:
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_left_margin(16)
        view.set_right_margin(16)
        view.set_top_margin(12)
        view.set_bottom_margin(12)
        view.override_font(Pango.FontDescription("Monospace 10"))
        buf = view.get_buffer()
        buf.create_tag("h1", weight=Pango.Weight.BOLD, size=13 * Pango.SCALE)
        buf.create_tag("h2", weight=Pango.Weight.BOLD, size=11 * Pango.SCALE)
        buf.create_tag("dim", foreground="#77767b")
        buf.create_tag("crit", foreground="#c01c28", weight=Pango.Weight.BOLD)
        buf.create_tag("warn", foreground="#e66100", weight=Pango.Weight.BOLD)
        for name, colour in LEVEL_COLOUR.items():
            buf.create_tag(f"risk-{name}", weight=Pango.Weight.BOLD, foreground=colour)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(view)
        setattr(self, f"{which}_view", view)
        setattr(self, f"{which}_buf", buf)
        return scroller

    def _build_recovery_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.get_style_context().add_class("action-bar")
        btn = Gtk.Button(label="Save recovery card")
        btn.set_tooltip_text("Write a printable list of commands to fix the system from a console")
        btn.connect("clicked", lambda *_: self.app.save_recovery_card())
        bar.pack_start(btn, False, False, 0)
        btn2 = Gtk.Button(label="Open report folder")
        btn2.connect("clicked", lambda *_: self._open_folder(util.REPORT_DIR))
        bar.pack_start(btn2, False, False, 0)
        box.pack_start(bar, False, False, 0)

        scroller = self._build_text_page("recovery")
        box.pack_start(scroller, True, True, 0)
        return box

    # ------------------------------------------------------------------ #
    # rendering
    # ------------------------------------------------------------------ #
    def _risk_cell(self, _col, cell, model, it, _data) -> None:
        level = model.get_value(it, COL_LEVEL)
        cell.set_property("text", level)
        cell.set_property("background", LEVEL_COLOUR.get(level, "#77767b"))
        cell.set_property("foreground", "#ffffff")
        cell.set_property("weight", Pango.Weight.BOLD)

    def set_loading(self, loading: bool, message: str = "") -> None:
        self.refresh_btn.set_sensitive(not loading)
        self.export_btn.set_sensitive(not loading)
        if loading:
            self.spinner.start()
            self.summary_label.set_text(message or "Checking for updates…")
            self.pill.set_text("…")
            self._set_actions_enabled(False)
        else:
            self.spinner.stop()
        self.status.set_text(message if loading else self.status.get_text())

    def set_applying(self, applying: bool) -> None:
        """Lock the update actions while an upgrade is running."""
        self.refresh_btn.set_sensitive(not applying)
        self.export_btn.set_sensitive(not applying)
        self.btn_selected.set_sensitive(not applying)
        self.btn_all.set_sensitive(not applying)
        self.btn_safe.set_sensitive(not applying and self._safe_count() > 0)
        if applying:
            self.spinner.start()
            self.summary_label.set_text("Applying updates…")
            self.pill.set_text("…")

    def show_result(self, result: CheckResult) -> None:
        self.result = result
        self._pkg_by_name = {p.name: p for p in result.plan.all_packages}

        if result.error:
            self.pill.set_text("ERROR")
            self._set_pill_class("CRITICAL")
            self.summary_label.set_text(result.error)
            self.reboot_label.set_text("")
            self.status.set_text("Check failed - see the Impact tab")
            self._set_actions_enabled(False)
            self._fill_impact("Update check failed:\n\n" + result.error)
            return

        if not result.has_updates:
            self.pill.set_text("SAFE")
            self._set_pill_class("SAFE")
            self.summary_label.set_text("System is up to date")
            self.reboot_label.set_text("")
            self.status.set_text("Nothing to install")
            self._set_actions_enabled(False)
            self.btn_safe.set_label("Install safe updates")
            self.store.clear()
            self._fill_impact("There are no pending updates.\n\n"
                              "OU Update Manager will keep checking in the background.")
            self._set_detail_plain("No updates available.\n\n"
                                   "The system matches the repositories configured in "
                                   "/etc/apt/sources.list.")
            self._set_recovery_plain("Nothing to recover - no update is pending.")
            return

        self.pill.set_text(result.level)
        self._set_pill_class(result.level)

        dl = sum(p.size_download for p in result.plan.all_packages)
        counts = {}
        for p in result.plan.all_packages:
            counts[p.level] = counts.get(p.level, 0) + 1
        bits = [f"{result.count} update{'s' if result.count != 1 else ''}",
                util.human_size(dl)]
        for name in ("CRITICAL", "HIGH", "MODERATE", "LOW", "SAFE"):
            if counts.get(name):
                bits.append(f"{counts[name]} {name.lower()}")
        self.summary_label.set_text("  ·  ".join(bits))

        notes = []
        if result.impact.reboot:
            notes.append("reboot required")
        elif result.impact.session_restart:
            notes.append("re-login required")
        if result.plan.removals:
            notes.append(f"{len(result.plan.removals)} removals")
        self.reboot_label.set_text("  ·  ".join(notes))
        self.status.set_text(result.summary())

        self.store.clear()
        for pkg in sorted(result.plan.all_packages, key=lambda p: (-p.score, p.name)):
            if pkg.is_new:
                version = f"NEW  {pkg.candidate}"
            else:
                version = f"{pkg.installed} → {pkg.candidate}"
            inuse = f"{len({c for _, c, _ in pkg.used_by})}" if pkg.used_by else "—"
            self.store.append([
                pkg.score, pkg.level, pkg.display_name, version,
                data.component(pkg.component)["label"],
                {"reboot": "reboot", "session": "re-login",
                 "service": "restart", "none": "none"}.get(pkg.restart_kind, "-"),
                inuse,
            ])

        self._set_actions_enabled(True)
        self.btn_safe.set_label(f"Install safe updates ({self._safe_count()})")
        self.btn_safe.set_sensitive(self._safe_count() > 0)

        self._fill_impact(self._impact_text(result))
        self._fill_recovery(self._recovery_text(result))

        # select the most dangerous package
        if len(self.store):
            self.tree.get_selection().select_path(Gtk.TreePath.new_first())

    def _set_actions_enabled(self, enabled: bool) -> None:
        self.btn_selected.set_sensitive(enabled)
        self.btn_all.set_sensitive(enabled)
        if not enabled:
            self.btn_safe.set_sensitive(False)

    def _safe_count(self) -> int:
        if not self.result:
            return 0
        threshold = util.load_config().get("safe_only_threshold", 39)
        return sum(1 for p in self.result.plan.all_packages if p.score <= threshold)

    def _set_pill_class(self, level: str) -> None:
        ctx = self.pill.get_style_context()
        for name in LEVEL_COLOUR:
            ctx.remove_class(f"pill-{name}")
        ctx.add_class(f"pill-{level}")

    # ------------------------------------------------------------------ #
    # text buffers
    # ------------------------------------------------------------------ #
    def _clear(self, buf) -> None:
        buf.set_text("")

    def _append(self, buf, text: str, tag: str | None = None) -> None:
        end = buf.get_end_iter()
        if tag:
            buf.insert_with_tags_by_name(end, text, tag)
        else:
            buf.insert(end, text)

    def _set_detail_plain(self, text: str) -> None:
        self.detail_view.get_buffer().set_text(text)

    def _set_recovery_plain(self, text: str) -> None:
        self.recovery_buf.set_text(text)

    def _fill_impact(self, text: str) -> None:
        self.impact_buf.set_text(text)

    def _fill_recovery(self, text: str) -> None:
        self.recovery_buf.set_text(text)

    def _on_selection(self, selection) -> None:
        model, it = selection.get_selected()
        if it is None or not self.result:
            return
        name = model.get_value(it, COL_PKG)
        name = name.split(":")[0] if ":" in name else name
        pkg = self._pkg_by_name.get(name)
        if not pkg:
            return
        self._render_package(pkg)

    def _render_package(self, pkg) -> None:
        buf = self.detail_view.get_buffer()
        buf.set_text("")
        comp = data.component(pkg.component)
        self._append(buf, f"{pkg.display_name}   ", "h1")
        self._append(buf, f"{pkg.score}/100  {pkg.level}\n", f"risk-{pkg.level}")
        if pkg.is_new:
            self._append(buf, f"NEW package  {pkg.candidate}\n", "dim")
        else:
            self._append(buf, f"{pkg.installed}  →  {pkg.candidate}\n", "dim")
        self._append(buf, f"source: {pkg.origin}\n", "dim")
        self._append(buf, "\n")

        from .risk import verdict
        self._append(buf, verdict(pkg) + "\n\n")

        self._append(buf, "Why this score\n", "h2")
        for points, text in pkg.signals:
            sign = f"+{points}" if points > 0 else (str(points) if points < 0 else "note")
            self._append(buf, f"  [{sign:>4}] {text}\n")

        self._append(buf, "\nWhat this touches\n", "h2")
        self._append(buf, f"  {comp['label']}  —  after the update: "
                          f"{self._restart_text(comp['restart'])}\n")
        for item in comp["breaks"]:
            self._append(buf, f"  • {item}\n")

        if pkg.used_by:
            names = sorted({c for _, c, _ in pkg.used_by})
            self._append(buf, "\nRunning programs using it right now\n", "h2")
            self._append(buf, "  " + ", ".join(names[:20])
                          + ("…" if len(names) > 20 else "") + "\n")

        if pkg.conffiles_modified:
            self._append(buf, "\nLocally modified config files\n", "h2")
            for path in pkg.conffiles_modified[:10]:
                self._append(buf, f"  {path}\n")

        if self.result:
            advice = self.result.mitigation.per_package.get(pkg.name)
            if advice:
                self._append(buf, "\nAdvice\n", "h2")
                for line in advice:
                    self._append(buf, f"  • {line}\n")

        if pkg.note:
            self._append(buf, "\nKnown failure mode\n", "h2")
            self._append(buf, "  " + pkg.note + "\n")

    @staticmethod
    def _restart_text(kind: str) -> str:
        return {"reboot": "REBOOT", "session": "log out / log in",
                "service": "services restart", "none": "nothing"}.get(kind, kind)

    def _impact_text(self, result: CheckResult) -> str:
        rep = result.impact
        out: list[str] = []
        out.append("WHAT COULD STOP WORKING AFTER THIS UPDATE\n")
        out.append("=" * 70 + "\n\n")
        if not rep.components:
            out.append("Nothing identified.\n")
            return "".join(out)
        for key, info in rep.components.items():
            out.append(f"{info['label']}\n")
            out.append("-" * len(info["label"]) + "\n")
            out.append(f"  packages : {', '.join(info['packages'][:10])}\n")
            out.append(f"  after    : {self._restart_text(info['restart'])}\n")
            for item in info["breaks"]:
                out.append(f"  • {item}\n")
            out.append("\n")

        if rep.processes:
            out.append("\nPROGRAMS AFFECTED RIGHT NOW\n")
            out.append("=" * 70 + "\n\n")
            for pkg_name, procs in sorted(rep.processes.items()):
                names = sorted({c for _, c, _ in procs})
                out.append(f"{pkg_name}\n")
                out.append("  " + ", ".join(names[:16]) + ("…" if len(names) > 16 else "") + "\n")
                svc = rep.services.get(pkg_name)
                if svc:
                    out.append(f"  services: {', '.join(svc)}\n")
                out.append("\n")

        if result.plan.removals:
            out.append("\nPACKAGES THAT DISAPPEAR\n")
            out.append("=" * 70 + "\n\n")
            for name, ver in result.plan.removals:
                out.append(f"  - {name} {ver}\n")
        return "".join(out)

    def _recovery_text(self, result: CheckResult) -> str:
        mit = result.mitigation
        out: list[str] = []
        out.append("BEFORE YOU UPDATE\n")
        out.append("=" * 70 + "\n\n")
        for i, step in enumerate(mit.checklist, 1):
            flag = "  [IMPORTANT]" if step.critical else ""
            out.append(f"{i}. {step.title}{flag}\n")
            if step.detail:
                for line in report._wrap(step.detail, 66):
                    out.append(f"     {line}\n")
            if step.command:
                for line in step.command.splitlines():
                    out.append(f"     $ {line}\n")
            out.append("\n")

        out.append("\nIF THE UPDATE BREAKS THE SYSTEM\n")
        out.append("=" * 70 + "\n\n")
        for step in mit.recovery:
            out.append(f"{step.title}\n")
            if step.detail:
                for line in report._wrap(step.detail, 66):
                    out.append(f"     {line}\n")
            if step.command:
                for line in step.command.splitlines():
                    out.append(f"     $ {line}\n")
            out.append("\n")

        if mit.rollback:
            out.append("\nROLLBACK COMMANDS\n")
            out.append("=" * 70 + "\n\n")
            for step in mit.rollback:
                out.append(f"# {step.title}\n     $ {step.command}\n")
        return "".join(out)

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def _open_folder(self, path: str) -> None:
        util.ensure_dir(path)
        try:
            subprocess.Popen(["xdg-open", path], start_new_session=True)
        except OSError:
            pass

    def selected_packages(self) -> list[str]:
        model, paths = self.tree.get_selection().get_selected_rows()
        names = []
        for path in paths:
            it = model.get_iter(path)
            names.append(model.get_value(it, COL_PKG).split(":")[0])
        return names
