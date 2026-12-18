#!/usr/bin/env bash
# Starts TSTime on Linux. The first run creates .venv, installs TSTime and
# downloads Playwright's Chromium (Edge isn't used on Linux).
# It also keeps a launcher in ~/.local/share/applications/tstime.desktop: that
# gives TSTime its icon (Wayland takes it from there) and an app-menu entry.
set -euo pipefail
here="$(dirname "$(readlink -f "$0")")"
cd "$here"

if [ ! -x .venv/bin/python ]; then
    echo "First run: setting up .venv ..."
    if command -v uv >/dev/null 2>&1; then
        uv venv .venv
        uv pip install --python .venv/bin/python -e .
    else
        python3 -m venv .venv
        .venv/bin/python -m pip install --upgrade pip
        .venv/bin/python -m pip install -e .
    fi
    .venv/bin/python -m playwright install chromium
fi

apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
desktop="[Desktop Entry]
Type=Application
Name=TSTime
Comment=Track work time and fill it into FlexHRM
Exec=\"$here/run.sh\"
Icon=$here/tstime/icons/tstime.svg
Terminal=false
Categories=Office;
StartupWMClass=tstime"
if [ "$(cat "$apps/tstime.desktop" 2>/dev/null)" != "$desktop" ]; then
    mkdir -p "$apps" && printf '%s\n' "$desktop" > "$apps/tstime.desktop" || true
fi

exec .venv/bin/python -m tstime "$@"
