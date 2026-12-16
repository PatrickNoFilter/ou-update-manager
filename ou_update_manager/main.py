"""Entry point: CLI report mode and the GTK tray application."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

from . import APP_ID, APP_NAME, __version__, apply, core, data, privileges, report, util
from .apply_dialog import launch_apply_dialog, refresh_package_lists_gui


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _result_to_dict(result: core.CheckResult) -> dict:
    return {
        "generated": result.timestamp,
        "host": os.uname().nodename,
        "system": result.state.distro,
        "kernel": result.state.kernel,
        "overall_score": result.overall,
        "overall_level": result.level,
        "reboot_required": result.impact.reboot,
        "counts": {
            "upgraded": len(result.plan.upgrades),
            "new": len(result.plan.installs),
            "removed": len(result.plan.removals),
        },
        "packages": [
            {
                "name": p.name,
                "arch": p.arch,
                "installed": p.installed,
                "candidate": p.candidate,
                "origin": p.origin,
                "component": p.component,
                "component_label": data.component(p.component)["label"],
                "score": p.score,
                "level": p.level,
                "restart": p.restart_kind,
                "signals": [{"points": pts, "reason": txt} for pts, txt in p.signals],
                "in_use_by": sorted({c for _, c, _ in p.used_by}),
                "conffiles_modified": p.conffiles_modified,
                "note": p.note,
            }
            for p in sorted(result.plan.all_packages, key=lambda p: (-p.score, p.name))
        ],
        "removals": [{"name": n, "version": v} for n, v in result.plan.removals],
        "components": {
            k: {"label": v["label"], "restart": v["restart"], "breaks": v["breaks"],
                "packages": v["packages"]}
            for k, v in result.impact.components.items()
        },
        "affected_processes": {
            k: sorted({c for _, c, _ in v}) for k, v in result.impact.processes.items()
        },
        "checklist": [{"title": s.title, "detail": s.detail, "command": s.command,
                       "critical": s.critical} for s in result.mitigation.checklist],
        "recovery": [{"title": s.title, "detail": s.detail, "command": s.command}
                     for s in result.mitigation.recovery],
        "rollback": [{"title": s.title, "command": s.command}
                     for s in result.mitigation.rollback],
    }


def cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="ou-update-manager",
        description="Tray update manager with risk assessment for Debian systems.")
    parser.add_argument("-r", "--report", action="store_true",
                        help="print the full text report and exit")
    parser.add_argument("--html", metavar="PATH", nargs="?", const="AUTO",
                        help="write the HTML report (default: auto path) and exit")
    parser.add_argument("--json", action="store_true", help="print machine readable JSON")
    parser.add_argument("--summary", action="store_true", help="print one summary line")
    parser.add_argument("--demo", action="store_true",
                        help="use a synthetic upgrade plan (for testing)")
    parser.add_argument("--refresh", action="store_true",
                        help="run apt-get update first (needs root, uses pkexec)")
    parser.add_argument("--tray", action="store_true",
                        help="start minimised to the tray")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = parser.parse_args(argv)

    cli_mode = args.report or args.html or args.json or args.summary

    if cli_mode:
        if args.refresh:
            ok, msg = apply.refresh_package_lists(interactive=True)
            if not ok:
                util.eprint(f"warning: apt-get update failed: {msg}")
        result = core.run_check(deep=True, demo=args.demo,
                                refresh=False if args.refresh else None)
        if args.json:
            print(json.dumps(_result_to_dict(result), indent=2))
        elif args.summary:
            print(result.summary())
            for pkg in sorted(result.plan.all_packages, key=lambda p: -p.score)[:5]:
                print(f"  {pkg.score:>3} {pkg.level:<8} {pkg.name}")
        elif args.html:
            text = result.html()
            if args.html == "AUTO":
                path = report.save(text, "html")
            else:
                path = args.html
                os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
            print(path)
        else:
            print(result.text())
        return 0 if not result.error else 1

    return run_gui(demo=args.demo, start_hidden=args.tray)


# --------------------------------------------------------------------------- #
# GUI
# --------------------------------------------------------------------------- #

def run_gui(demo: bool = False, start_hidden: bool = False) -> int:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gio, GLib, Gtk

    from .tray import Tray
    from .theme import decorate as theme_decorate
    from .window import UpdateWindow

    class OUUpdateManagerApp(Gtk.Application):
        def __init__(self):
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
            self.demo = demo
            self.start_hidden = start_hidden
            self.config = util.load_config()
            self.result: core.CheckResult | None = None
            self.window: UpdateWindow | None = None
            self.tray: Tray | None = None
            self._busy = False
            self._applying = False
            self._last_signature = None

        # -- lifecycle --------------------------------------------------- #
        def do_startup(self):
            Gtk.Application.do_startup(self)
            self.hold()
            self.tray = Tray(self)
            GLib.timeout_add_seconds(1, self._initial_check)
            self._schedule_timer()

        def _initial_check(self):
            if self.config.get("check_on_start", True):
                self.refresh(force=False)
            return False

        def _schedule_timer(self):
            minutes = max(5, int(self.config.get("check_interval_minutes", 360)))
            GLib.timeout_add_seconds(minutes * 60, self._timer_tick)
            return False

        def _timer_tick(self):
            self.refresh(force=False)
            return True

        def do_command_line(self, command_line):
            self.activate()
            return 0

        def do_activate(self):
            if not self.start_hidden:
                self.show_window()
            else:
                self.start_hidden = False

        # -- actions ----------------------------------------------------- #
        def show_window(self):
            if self.window is None:
                self.window = UpdateWindow(self)
                self.window.connect("delete-event", self._on_window_delete)
                if self.result:
                    self.window.show_result(self.result)
                else:
                    self.window.set_loading(True, "Checking for updates…")
            self.window.show_all()
            self.window.present()
            # The tray can live for hours while packages are updated outside
            # this app.  Re-check when the window is opened so an old list does
            # not keep showing packages that are already installed.
            if (not self._busy and not self._applying
                    and (self.result is None
                         or time.time() - self.result.timestamp > 300)):
                self.refresh(force=False)

        def _on_window_delete(self, *_args):
            self.window.hide()
            return True  # keep running in the tray

        def refresh(self, force: bool = False):
            if self._busy or self._applying:
                return
            self._busy = True
            if self.tray:
                self.tray.set_state(None, busy=True)
            if self.window:
                self.window.set_loading(True)
            threading.Thread(target=self._worker, daemon=True).start()

        def refresh_package_lists(self):
            """Run apt-get update with GUI password prompt, then refresh."""
            if self._busy or self._applying:
                return
            if self.tray:
                self.tray.set_state(None, busy=True,
                                    busy_text="Refreshing package lists…")
            parent = self.window if self.window else None
            refresh_package_lists_gui(parent, on_done=self._on_refresh_done)

        def _on_refresh_done(self, ok: bool, msg: str):
            if ok:
                util.log(f"Manual apt refresh succeeded: {msg}")
                if self.tray:
                    self.tray.notify("Package lists refreshed", "Checking for updates…", "normal")
            else:
                util.log(f"Manual apt refresh failed: {msg}")
                if self.tray:
                    self.tray.notify("Refresh failed", msg, "normal")
            # After refresh, do a full check
            self.refresh(force=True)

        def set_silent_refresh(self, enabled: bool):
            """Install/remove the scoped sudoers rule for the startup refresh."""
            if getattr(self, "_silent_busy", False):
                return
            self._silent_busy = True
            if self.tray:
                self.tray.set_state(None, busy=True,
                                    busy_text=("Enabling silent refresh…" if enabled
                                               else "Disabling silent refresh…"))

            def work():
                if enabled:
                    ok, msg = privileges.install(interactive=True)
                else:
                    ok, msg = privileges.remove(interactive=True)
                GLib.idle_add(self._silent_refresh_done, ok, msg)

            threading.Thread(target=work, daemon=True).start()

        def _silent_refresh_done(self, ok: bool, msg: str):
            self._silent_busy = False
            if self.tray:
                item = self.tray.items.get("silent_refresh")
                if item is not None:
                    handler = self.tray._silent_handler
                    item.handler_block(handler)
                    item.set_active(privileges.is_installed())
                    item.handler_unblock(handler)
                self.tray.set_state(None)
                self.tray.notify("Silent package-list refresh" if ok else "Could not change it",
                                 msg, "normal")
            util.log(f"silent refresh: {msg}")
            if ok:
                self.refresh(force=True)
            return False

        def _worker(self):
            result, error = None, ""
            try:
                result = core.run_check(deep=True, demo=self.demo, config=self.config)
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {exc}"
                util.log(f"check failed: {error}")
            GLib.idle_add(self._checked, result, error)

        def _checked(self, result, error):
            self._busy = False
            if result is None:
                if self.tray:
                    self.tray.set_state(None)
                    self.tray.header.set_label("OU Update Manager — check failed")
                if self.window:
                    self.window.set_loading(False, error)
                return False

            self.result = result
            if self.tray:
                self.tray.set_state(result)
            if self.window:
                self.window.set_loading(False)
                self.window.show_result(result)
            self._maybe_notify(result)
            return False

        def _maybe_notify(self, result: core.CheckResult):
            if not self.config.get("notify", True):
                return
            signature = (result.count, result.level, result.error)
            if self.config.get("notify_only_when_changed", True):
                if signature == self._last_signature:
                    return
            self._last_signature = signature
            if result.error:
                self.tray.notify("Update check failed", result.error, "normal")
            elif result.has_updates:
                urgency = "critical" if result.level in ("HIGH", "CRITICAL") else "normal"
                body = (f"{result.count} update(s), overall risk {result.level} "
                        f"({result.overall}/100)")
                if result.impact.reboot:
                    body += " — reboot required afterwards"
                self.tray.notify("Updates available", body, urgency)

        # -- applying ----------------------------------------------------- #
        def safe_count(self, result: core.CheckResult | None = None) -> int:
            result = result or self.result
            if not result:
                return 0
            threshold = self.config.get("safe_only_threshold", 39)
            return sum(1 for p in result.plan.all_packages if p.score <= threshold)

        def apply_safe(self):
            if not self.result or not self.result.has_updates:
                return
            threshold = self.config.get("safe_only_threshold", 39)
            names = [p.name for p in self.result.plan.all_packages if p.score <= threshold]
            if not names:
                self._info("Nothing to do", "No update is rated safe enough to apply automatically.")
                return
            if self._confirm(
                    "Install safe updates?",
                    f"{len(names)} update(s) rated SAFE or LOW will be installed.\n"
                    "A terminal window will open and ask for your password.\n\n"
                    + ", ".join(names[:10]) + ("…" if len(names) > 10 else "")):
                self._launch(names, all_upgrade=False)

        def apply_selected(self):
            if not self.result or not self.window:
                return
            names = self.window.selected_packages()
            if not names:
                self._info("Nothing selected", "Select one or more packages in the list first.")
                return
            risky = [p for p in self.result.plan.all_packages
                     if p.name in names and p.score >= 60]
            msg = f"Install {len(names)} selected package(s)?"
            if risky:
                msg += ("\n\nWARNING: " + ", ".join(p.name for p in risky[:6]) +
                        " are rated HIGH or CRITICAL risk.")
            if self._confirm("Install selected updates", msg):
                self._launch(names, all_upgrade=False)

        def apply_all(self):
            if not self.result or not self.result.has_updates:
                return
            r = self.result
            body = (f"Install all {r.count} update(s).\n\n"
                    f"Overall risk: {r.level} ({r.overall}/100).\n")
            if r.impact.reboot:
                body += "A reboot is required afterwards.\n"
            if r.plan.removals:
                body += f"{len(r.plan.removals)} package(s) will be REMOVED.\n"
            if r.level in ("HIGH", "CRITICAL"):
                body += ("\nThis is the risky path. Read the Recovery tab first: it contains "
                         "the commands to fix the system from a text console.\n")
            if self._confirm("Install all updates?", body, destructive=True):
                self._launch([], all_upgrade=True)

        def _launch(self, names: list[str], all_upgrade: bool):
            if self._applying:
                return
            self._applying = True
            if self.window:
                self.window.set_applying(True)
            if self.tray:
                self.tray.set_state(None, busy=True, busy_text="Applying updates…")

            def done(returncode: int, script: str):
                GLib.idle_add(self._apply_finished, returncode, script)

            parent = self.window if self.window else None
            ok, msg = launch_apply_dialog(parent, names, self.config, all_upgrade=all_upgrade,
                                          on_done=done)
            if not ok:
                self._applying = False
                if self.window:
                    self.window.set_applying(False)
                    self.window.set_loading(False)
                if self.tray:
                    self.tray.set_state(self.result)
                self._info("Could not start the update", msg, error=True)
            elif self.tray:
                self.tray.notify(
                    "Update started",
                    "Authenticate if prompted. The update list refreshes automatically "
                    "when the upgrade finishes.", "normal")

        def _apply_finished(self, returncode: int, script: str):
            self._applying = False
            if self.window:
                self.window.set_loading(False)
            if returncode != 0:
                self._info(
                    "Update did not finish cleanly",
                    f"The upgrade script exited with status {returncode}.\n\n"
                    f"Logs: {util.LOG_DIR}\nScript: {script}\n\n"
                    "See the Recovery tab if the system needs repair.",
                    error=True)
            elif self.tray:
                self.tray.notify("Updates installed",
                                 "Refreshing the update list…", "normal")
            # Always re-scan: this is what clears packages that were just
            # installed and makes the tray show the real state immediately.
            self.refresh(force=True)
            return False

        # -- reports ------------------------------------------------------ #
        def export_report(self):
            if not self.result:
                self._info("Nothing to export", "Run a check first.")
                return
            txt = report.save(self.result.text(), "txt")
            html_path = report.save(self.result.html(), "html")
            self._info("Report saved", f"Text: {txt}\nHTML: {html_path}")
            try:
                import subprocess
                subprocess.Popen(["xdg-open", html_path], start_new_session=True)
            except OSError:
                pass

        def save_recovery_card(self):
            if not self.result:
                return
            from .mitigation import recovery_card
            card = recovery_card(self.result.plan, self.result.impact, self.result.state)
            path = report.save(card, "txt", prefix="recovery-card")
            self._info("Recovery card saved",
                       f"{path}\n\nPrint it or copy it to a USB stick before updating.")

        # -- dialogs ------------------------------------------------------ #
        def _info(self, title: str, message: str, error: bool = False):
            parent = self.window
            dlg = Gtk.MessageDialog(transient_for=parent, modal=True,
                                    message_type=Gtk.MessageType.ERROR if error
                                    else Gtk.MessageType.INFO,
                                    buttons=Gtk.ButtonsType.OK, text=title)
            theme_decorate(dlg)
            dlg.format_secondary_text(message)
            dlg.run()
            dlg.destroy()

        def _confirm(self, title: str, message: str, destructive: bool = False) -> bool:
            dlg = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                    message_type=Gtk.MessageType.WARNING,
                                    buttons=Gtk.ButtonsType.NONE, text=title)
            theme_decorate(dlg)
            dlg.format_secondary_text(message)
            dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
            dlg.add_button("Continue", Gtk.ResponseType.OK)
            resp = dlg.run()
            dlg.destroy()
            return resp == Gtk.ResponseType.OK

        def quit(self):
            if self.tray and self.tray.status_icon:
                self.tray.status_icon.set_visible(False)
            self.release()
            # Call the GTK/GApplication implementation, not this override again:
            # self.quit() here would recurse until Python raises RecursionError.
            Gtk.Application.quit(self)

    app = OUUpdateManagerApp()
    return app.run([sys.argv[0]])


def main(argv: list[str] | None = None) -> int:
    return cli(argv if argv is not None else sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
