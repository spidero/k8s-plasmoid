#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Install or upgrade the widget for the current user from this checkout.
set -eu
cd "$(dirname "$0")/.."
python3 tools/i18n.py compile >/dev/null
id=$(python3 -c 'import json; print(json.load(open("package/metadata.json"))["KPlugin"]["Id"])')
if kpackagetool6 -t Plasma/Applet -s "$id" >/dev/null 2>&1; then
    kpackagetool6 -t Plasma/Applet -u package
else
    kpackagetool6 -t Plasma/Applet -i package
fi
echo "Restart plasmashell to reload a widget that is already on a panel: systemctl --user restart plasma-plasmashell"
