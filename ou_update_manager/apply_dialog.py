"""GTK3 progress dialog for applying updates via pkexec."""

from __future__ import annotations

import os
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from . import theme, util  # noqa: E402


class ApplyDialog(Gtk.Dialog):
    """Modal dialog showing live progress of an apt upgrade via pkexec."""

    def __init__(self, parent, packages: list[str], config: dict, all_upgrade: bool, on_done):
        super().__init__(
            title="Applying Updates",
            transient_for=parent,
            flags=Gtk.DialogFlags.MODAL | Gtk.DialogFlags.DESTROY_WITH_PARENT,
        )
        self.set_default_size(700, 500)
        self.set_resizable(True)
        self.set_icon_name("software-update-urgent")
        theme.decorate(self)

        self._packages = packages
        self._config = config
        self._all_upgrade = all_upgrade
        self._on_done = on_done

        self._script_path = ""
        self._status_path = ""
        self._proc = None
        self._watch_thread = None

        # Header
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(False)
        hb.props.title = "Applying Updates"
        hb.props.subtitle = "Please enter your password when prompted"
        self.set_titlebar(hb)

        # Cancel button (disabled during critical phases)
        self.cancel_btn = Gtk.Button.new_from_icon_name("process-stop-symbolic", Gtk.IconSize.BUTTON)
        self.cancel_btn.set_tooltip_text("Cancel (only safe after current package)")
        self.cancel_btn.connect("clicked", self._on_cancel)
        hb.pack_end(self.cancel_btn)

        # Main box
        box = self.get_content_area()
        box.set_spacing(12)
        box.set_margin_start(16)
        box.set_margin_end(16)
        box.set_margin_top(12)
        box.set_margin_bottom(12)

        # Progress bar
        self.progress = Gtk.ProgressBar()
        self.progress.set_show_text(True)
        self.progress.set_text("Preparing…")
        box.pack_start(self.progress, False, False, 0)

        # Phase label
        self.phase_label = Gtk.Label(label="")
        self.phase_label.set_xalign(0)
        self.phase_label.set_margin_top(4)
        box.pack_start(self.phase_label, False, False, 0)

        # Log view
        log_frame = Gtk.Frame(label="Live log")
        log_frame.set_shadow_type(Gtk.ShadowType.IN)
        box.pack_start(log_frame, True, True, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        log_frame.add(scroller)

        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_left_margin(8)
        self.log_view.set_right_margin(8)
        self.log_view.set_top_margin(6)
        self.log_view.set_bottom_margin(6)
        self.log_view.override_font(Pango.FontDescription("Monospace 9"))
        buf = self.log_view.get_buffer()
        buf.create_tag("dim", foreground="#77767b")
        buf.create_tag("err", foreground="#c01c28", weight=Pango.Weight.BOLD)
        buf.create_tag("ok", foreground="#26a269", weight=Pango.Weight.BOLD)
        buf.create_tag("cmd", foreground="#1c71d8")
        scroller.add(self.log_view)

        # Bottom bar with Close button (enabled only after done)
        self.close_btn = Gtk.Button(label="Close")
        self.close_btn.set_sensitive(False)
        self.close_btn.connect("clicked", lambda *_: self.destroy())
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        btn_box.pack_end(self.close_btn, False, False, 0)
        box.pack_start(btn_box, False, False, 0)

        self.show_all()

        # Start the apply process
        GLib.idle_add(self._start_apply)

    def _log(self, text: str, tag: str | None = None) -> None:
        buf = self.log_view.get_buffer()
        end = buf.get_end_iter()
        if tag:
            buf.insert_with_tags_by_name(end, text + "\n", tag)
        else:
            buf.insert(end, text + "\n")
        # Auto-scroll to bottom
        mark = buf.create_mark(None, buf.get_end_iter(), False)
        self.log_view.scroll_mark_onscreen(mark)

    def _set_phase(self, phase: str, fraction: float = -1) -> None:
        self.phase_label.set_text(phase)
        if fraction >= 0:
            self.progress.set_fraction(fraction)
            self.progress.set_text(f"{int(fraction * 100)}%")

    def _start_apply(self) -> None:
        # Build script
        from .apply import build_script, write_script
        self._script_path = write_script("")  # reserve path first
        self._status_path = self._script_path + ".status"
        script_text = build_script(
            self._packages, self._config, self._all_upgrade,
            status_path=self._status_path
        )
        # Rewrite with correct status path
        with open(self._script_path, "w", encoding="utf-8") as fh:
            fh.write(script_text)

        try:
            os.unlink(self._status_path)
        except FileNotFoundError:
            pass

        self._log(f"Script: {self._script_path}", "dim")
        self._log("Starting pkexec…", "dim")

        # Launch via pkexec (shows GUI password prompt)
        err_path = self._script_path + ".err"
        try:
            with open(err_path, "w", encoding="utf-8") as err:
                self._proc = subprocess.Popen(
                    ["pkexec", "bash", self._script_path],
                    stdout=subprocess.PIPE,
                    stderr=err,
                    start_new_session=True,
                    text=True,
                    bufsize=1,
                )
        except OSError as exc:
            self._log(f"Failed to start pkexec: {exc}", "err")
            self._finish(1)
            return

        # Start watching the status file + stdout
        self._watch_thread = threading.Thread(
            target=self._watch_process, name="ou-apply-watch", daemon=True
        )
        self._watch_thread.start()

        # Also read stdout line by line for live log
        self._read_stdout()

    def _read_stdout(self) -> None:
        if not self._proc or not self._proc.stdout:
            return

        def reader() -> None:
            for line in self._proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                # Classify log lines
                if line.startswith(">>") or "Reading package lists" in line or "Building dependency" in line:
                    tag = "cmd"
                elif "error" in line.lower() or "failed" in line.lower() or "E:" in line:
                    tag = "err"
                elif "done" in line.lower() or "complete" in line.lower() or "installed" in line.lower():
                    tag = "ok"
                else:
                    tag = None
                GLib.idle_add(self._log, line, tag)
            self._proc.stdout.close()

        threading.Thread(target=reader, name="ou-apply-stdout", daemon=True).start()

    def _watch_process(self) -> None:
        deadline = time.monotonic() + 6 * 60 * 60
        rc = None
        last_phase = ""
        while time.monotonic() < deadline:
            rc = self._read_status()
            if rc is not None:
                break

            # Read phase from log file
            phase = self._get_current_phase()
            if phase != last_phase:
                last_phase = phase
                if phase:
                    GLib.idle_add(self._set_phase, phase)

            code = self._proc.poll() if self._proc else None
            if code is not None:
                for _ in range(4):
                    rc = self._read_status()
                    if rc is not None:
                        break
                    time.sleep(0.25)
                if rc is None:
                    rc = code
                break
            time.sleep(0.5)

        if rc is None:
            rc = 124
            if self._proc:
                try:
                    self._proc.terminate()
                except OSError:
                    pass

        GLib.idle_add(self._finish, rc)

    def _read_status(self) -> int | None:
        try:
            with open(self._status_path, "r", encoding="utf-8") as fh:
                return int(fh.read().strip())
        except (OSError, ValueError):
            return None

    def _get_current_phase(self) -> str:
        """Extract the current phase from the apply log."""
        try:
            import glob
            log_dir = os.path.join(util.STATE_DIR, "logs")
            log_files = glob.glob(os.path.join(log_dir, "apply-*.log"))
            if not log_files:
                return ""
            # Get the most recent log file
            log_path = max(log_files, key=os.path.getmtime)
            with open(log_path, "r", encoding="utf-8") as fh:
                lines = fh.readlines()
                for line in reversed(lines[-50:]):
                    if line.startswith(">>"):
                        return line[2:].strip()
        except (OSError, IndexError, ValueError):
            pass
        return ""

    def _finish(self, rc: int) -> None:
        if rc == 0:
            self._set_phase("Updates applied successfully!", 1.0)
            self._log("✓ All updates installed successfully", "ok")
        else:
            self._set_phase(f"Finished with errors (status {rc})", 1.0)
            self._log(f"✗ Update failed with status {rc}", "err")

        self.cancel_btn.set_sensitive(False)
        self.close_btn.set_sensitive(True)

        # Call the callback
        if self._on_done:
            try:
                self._on_done(rc, self._script_path)
            except Exception as exc:
                util.log(f"apply callback failed: {type(exc).__name__}: {exc}")

    def _on_cancel(self, *_) -> None:
        if self._proc:
            try:
                self._proc.terminate()
            except OSError:
                pass
        self._log("Cancelling…", "dim")
        self.cancel_btn.set_sensitive(False)


def launch_apply_dialog(parent, packages: list[str], config: dict | None = None,
                        all_upgrade: bool = False, on_done=None) -> tuple[bool, str]:
    """Show the apply progress dialog and start the update.

    Returns (ok, script_path). If ok is False, script_path contains error message.
    """
    config = config or util.load_config()
    if not packages and not all_upgrade:
        return False, "No packages selected."

    util.ensure_dir(util.STATE_DIR)

    dialog = ApplyDialog(parent, packages, config, all_upgrade, on_done)
    return True, ""


def refresh_package_lists_gui(parent, on_done=None) -> bool:
    """Run apt-get update with a GUI password prompt (pkexec).

    Returns True if started, False if pkexec not available.
    """
    from .apply import refresh_package_lists

    # First try non-interactive
    ok, msg = refresh_package_lists(interactive=False)
    if ok:
        if on_done:
            GLib.idle_add(on_done, True, msg)
        return True

    # Need interactive - use pkexec with GUI dialog
    if not util.which("pkexec"):
        if on_done:
            GLib.idle_add(on_done, False, "pkexec not available")
        return False

    # Simple dialog for refresh
    dialog = Gtk.Dialog(
        title="Refreshing Package Lists",
        transient_for=parent,
        flags=Gtk.DialogFlags.MODAL | Gtk.DialogFlags.DESTROY_WITH_PARENT,
    )
    dialog.set_default_size(400, 200)
    dialog.set_icon_name("software-update-available")
    theme.decorate(dialog)

    box = dialog.get_content_area()
    box.set_spacing(12)
    box.set_margin_start(16)
    box.set_margin_end(16)
    box.set_margin_top(12)
    box.set_margin_bottom(12)

    spinner = Gtk.Spinner()
    spinner.start()
    box.pack_start(spinner, False, False, 0)

    label = Gtk.Label(label="Running apt-get update…\nPlease enter your password when prompted.")
    label.set_xalign(0)
    box.pack_start(label, False, False, 0)

    close_btn = dialog.add_button("Close", Gtk.ResponseType.CLOSE)
    close_btn.set_sensitive(False)

    dialog.show_all()

    def worker() -> None:
        ok, msg = refresh_package_lists(interactive=True)
        GLib.idle_add(_finish_refresh, dialog, ok, msg, on_done)

    def _finish_refresh(dlg, ok, msg, cb):
        spinner.stop()
        if ok:
            label.set_text("✓ Package lists refreshed")
        else:
            label.set_text(f"✗ Failed: {msg}")
        close_btn.set_sensitive(True)
        if cb:
            try:
                cb(ok, msg)
            except Exception:
                pass

    threading.Thread(target=worker, name="ou-refresh-gui", daemon=True).start()
    return True