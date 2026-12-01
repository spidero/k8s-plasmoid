#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Build dist/<name>-<version>.plasmoid (a zip of package/) with compiled translations.
set -eu
cd "$(dirname "$0")/.."
python3 tools/i18n.py compile >/dev/null
version=$(python3 -c 'import json; print(json.load(open("package/metadata.json"))["KPlugin"]["Version"])')
out="dist/kubernetes-cluster-status-$version.plasmoid"
mkdir -p dist
rm -f "$out"
(cd package && find . -name __pycache__ -prune -o -type f -print | sort | zip -q -X "../$out" -@)
echo "$out"
