#!/usr/bin/env bash
# Build dist/ou-update-manager_<version>_amd64.deb
set -euo pipefail
cd "$(dirname "$0")/.."

PKG=ou-update-manager
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ou_update_manager/__init__.py | head -1)"
ARCH=amd64
DIST=dist
APPDIR=/usr/lib/ou-update-manager
STAGE="$(mktemp -d)"
chmod 755 "$STAGE"
trap 'rm -rf "$STAGE"' EXIT

install -d "$STAGE$APPDIR" "$STAGE/usr/bin" "$STAGE/usr/share/applications" \
    "$STAGE/usr/share/icons/hicolor/scalable/apps" "$STAGE/etc/xdg/autostart" \
    "$STAGE/DEBIAN"

cp -r ou_update_manager assets bin "$STAGE$APPDIR/"
find "$STAGE$APPDIR" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

for f in assets/*.svg; do
    install -m 0644 "$f" "$STAGE/usr/share/icons/hicolor/scalable/apps/$(basename "$f")"
done
install -m 0644 assets/oum-app.svg "$STAGE/usr/share/icons/hicolor/scalable/apps/ou-update-manager.svg"

cat > "$STAGE/usr/bin/ou-update-manager" <<'LAUNCHER'
#!/usr/bin/env bash
export PYTHONPATH="/usr/lib/ou-update-manager${PYTHONPATH:+:$PYTHONPATH}"
if python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    exec python3 -P -m ou_update_manager.main "$@"
fi
exec python3 -m ou_update_manager.main "$@"
LAUNCHER
chmod 755 "$STAGE/usr/bin/ou-update-manager"

cat > "$STAGE/usr/share/applications/ou-update-manager.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Version=1.0
Name=OU Update Manager
GenericName=Update Manager
Comment=Check for updates and assess the risk to this running system
Exec=ou-update-manager
Icon=ou-update-manager
Terminal=false
Categories=System;PackageManager;Settings;
Keywords=update;upgrade;apt;risk;recovery;
StartupNotify=true
DESKTOP

cat > "$STAGE/etc/xdg/autostart/ou-update-manager.desktop" <<'AUTOSTART'
[Desktop Entry]
Type=Application
Name=OU Update Manager
Comment=Update risk monitor in the system tray
Exec=ou-update-manager --tray
Icon=ou-update-manager
Terminal=false
X-GNOME-Autostart-enabled=true
Hidden=false
AUTOSTART

cat > "$STAGE/DEBIAN/control" <<CONTROL
Package: $PKG
Version: $VERSION
Architecture: $ARCH
Maintainer: OU Linux <164853302+PatrickNoFilter@users.noreply.github.com>
Section: admin
Priority: optional
Depends: python3, python3-gi, gir1.2-gtk-3.0, apt, pkexec | policykit-1
Description: OU Update Manager - update risk monitor for OU Linux
 Checks available APT updates, scores their risk for the running system and
 offers a safe apply with snapshots and automatic dpkg repair.
CONTROL

cat > "$STAGE/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor || true
exit 0
POSTINST
chmod 755 "$STAGE/DEBIAN/postinst"

mkdir -p "$DIST"
dpkg-deb --build --root-owner-group "$STAGE" "$DIST/${PKG}_${VERSION}_${ARCH}.deb"
echo "built $DIST/${PKG}_${VERSION}_${ARCH}.deb"
