#!/usr/bin/env bash
# Install OU Update Manager into the current user's home directory.
# No root needed: the app elevates only when it actually applies updates.
set -euo pipefail

SRC="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")" && pwd)"
PREFIX="${PREFIX:-$HOME/.local}"
APPDIR="$PREFIX/share/ou-update-manager"
BINDIR="$PREFIX/bin"
APPS="$PREFIX/share/applications"
ICONS="$PREFIX/share/icons/hicolor/scalable/apps"
AUTOSTART="$HOME/.config/autostart"

echo "Installing OU Update Manager"
echo "  from : $SRC"
echo "  into : $APPDIR"

mkdir -p "$APPDIR" "$BINDIR" "$APPS" "$ICONS" "$AUTOSTART"

# code
rm -rf "$APPDIR/ou_update_manager"
cp -r "$SRC/ou_update_manager" "$APPDIR/"
cp -r "$SRC/assets" "$APPDIR/"
cp -r "$SRC/bin" "$APPDIR/"
find "$APPDIR" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

# icons
cp "$SRC/assets/oum-app.svg" "$ICONS/ou-update-manager.svg"
for f in "$SRC"/assets/oum-*.svg; do
    cp "$f" "$ICONS/$(basename "$f")"
done

# launcher
cat > "$BINDIR/ou-update-manager" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APPDIR\${PYTHONPATH:+:\$PYTHONPATH}"
# -P keeps the current directory out of sys.path so a local checkout cannot
# shadow the installed package.
if python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    exec python3 -P -m ou_update_manager.main "\$@"
fi
exec python3 -m ou_update_manager.main "\$@"
EOF
chmod +x "$BINDIR/ou-update-manager"

# desktop entry
cat > "$APPS/ou-update-manager.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=OU Update Manager
GenericName=Update Manager
Comment=Check for updates and assess the risk to this running system
Exec=$BINDIR/ou-update-manager
Icon=ou-update-manager
Terminal=false
Categories=System;PackageManager;Settings;
Keywords=update;upgrade;apt;risk;recovery;
StartupNotify=true
EOF

# autostart (tray only)
cat > "$AUTOSTART/ou-update-manager.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OU Update Manager
Comment=Update risk monitor in the system tray
Exec=$BINDIR/ou-update-manager --tray
Icon=ou-update-manager
Terminal=false
X-GNOME-Autostart-enabled=true
Hidden=false
EOF

command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -f -t "$PREFIX/share/icons/hicolor" 2>/dev/null || true

echo
echo "Done."
echo "  Run now      : $BINDIR/ou-update-manager"
echo "  Tray only    : $BINDIR/ou-update-manager --tray"
echo "  Text report  : $BINDIR/ou-update-manager --report"
echo "  JSON report  : $BINDIR/ou-update-manager --json"
echo "  Demo mode    : $BINDIR/ou-update-manager --demo"
echo
echo "Make sure $BINDIR is in your PATH."
