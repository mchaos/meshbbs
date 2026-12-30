#!/bin/bash
# Installs or upgrades MeshBBS in /opt/meshbbs.
#   sudo ./install.sh              install, or upgrade (config, database and logs are kept)
#   sudo ./install.sh --rollback   go back to the version before the last upgrade
set -euo pipefail

DEST=/opt/meshbbs
PREV=$DEST/.previous
SRC=$(cd "$(dirname "$0")" && pwd)
CODE=(main.py requirements.txt requirements-meshtastic.txt core radio database admin services scheduler deploy)

say() { echo "==> $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run this with sudo."

install_packages() {
    "$DEST/venv/bin/pip" install --disable-pip-version-check --no-cache-dir \
        -r "$DEST/requirements.txt"
    "$DEST/venv/bin/pip" install --disable-pip-version-check --no-cache-dir --no-deps \
        -r "$DEST/requirements-meshtastic.txt"
    # Compile now: the service cannot write here, and it makes starting much faster.
    "$DEST/venv/bin/python" -m compileall -q "$DEST/main.py" "$DEST/core" "$DEST/radio" \
        $(for d in database admin services scheduler; do [ -d "$DEST/$d" ] && echo "$DEST/$d"; done)
}

start_service() {
    install -m 644 "$DEST/deploy/meshbbs.service" /etc/systemd/system/meshbbs.service
    systemctl daemon-reload
    systemctl enable meshbbs
    systemctl restart meshbbs
}

if [ "${1:-}" = "--rollback" ]; then
    [ -f "$PREV/main.py" ] || die "There is no earlier version to go back to."
    say "Restoring the previous version"
    systemctl stop meshbbs || true
    for item in "${CODE[@]}"; do
        rm -rf "${DEST:?}/$item"
        if [ -e "$PREV/$item" ]; then cp -a "$PREV/$item" "$DEST/$item"; fi
    done
    install_packages
    start_service
    say "Restored version $("$DEST/venv/bin/python" "$DEST/main.py" --version)."
    exit 0
fi
[ $# -eq 0 ] || die "Unknown option: $1"
[ "$SRC" != "$DEST" ] || die "Run this from the unpacked download, not from $DEST."

command -v python3 >/dev/null || die "python3 is not installed."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || die "Python 3.10 or newer is needed."
if ! python3 -c 'import ensurepip' 2>/dev/null; then
    say "Installing python3-venv"
    apt-get update
    apt-get install -y python3-venv
fi

if ! id meshbbs >/dev/null 2>&1; then
    say "Creating the meshbbs user"
    useradd --system --home-dir "$DEST" --shell /usr/sbin/nologin meshbbs
fi
usermod -a -G dialout meshbbs

install -d -m 755 "$DEST"
if [ -f "$DEST/main.py" ]; then
    say "Upgrading. The current version is saved for --rollback"
    systemctl stop meshbbs || true
    rm -rf "$PREV"
    install -d "$PREV"
    for item in "${CODE[@]}"; do
        if [ -e "$DEST/$item" ]; then cp -a "$DEST/$item" "$PREV/$item"; fi
    done
fi

say "Copying files to $DEST"
for item in "${CODE[@]}"; do
    rm -rf "${DEST:?}/$item"
    cp -r "$SRC/$item" "$DEST/$item"
    chown -R root:root "$DEST/$item"
done
chmod -R u=rwX,go=rX "${CODE[@]/#/$DEST/}"
install -d -m 750 -o root -g meshbbs "$DEST/config"
install -d -m 750 -o meshbbs -g meshbbs "$DEST/logs"
install -d -m 750 -o meshbbs -g meshbbs "$DEST/data"
install -m 640 -o root -g meshbbs "$SRC/config/config.example.yaml" \
    "$SRC/config/parks.example.yaml" "$DEST/config/"
if [ ! -f "$DEST/config/config.yaml" ]; then
    install -m 640 -o root -g meshbbs "$SRC/config/config.example.yaml" "$DEST/config/config.yaml"
else
    say "Keeping your config.yaml"
fi
if [ ! -f "$DEST/config/parks.yaml" ]; then
    install -m 640 -o root -g meshbbs "$SRC/config/parks.example.yaml" "$DEST/config/parks.yaml"
fi

say "Installing Python packages (can take several minutes on a Pi Zero W)"
[ -x "$DEST/venv/bin/python" ] || python3 -m venv "$DEST/venv"
install_packages

say "Checking the configuration"
"$DEST/venv/bin/python" "$DEST/main.py" --check-config ||
    die "Fix the file named above, in $DEST/config, then run: sudo systemctl restart meshbbs"

if [ -f "$DEST/data/meshbbs.db" ]; then
    say "Backing up the database"
    (cd "$DEST" && runuser -u meshbbs -- "$DEST/venv/bin/python" "$DEST/main.py" --backup)
fi

start_service
say "Done. Watch it connect to the radio with: journalctl -u meshbbs -f"
