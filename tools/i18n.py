#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal gettext tooling without external dependencies.

  tools/i18n.py extract   -> po/template.pot from i18n*() calls in package/contents/**/*.qml
  tools/i18n.py update    -> add new strings from the template to every po/<lang>.po
  tools/i18n.py compile   -> package/contents/locale/<lang>/LC_MESSAGES/<domain>.mo
  tools/i18n.py check     -> fail if a .po file misses translations
"""
import ast
import glob
import json
import os
import re
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "package")
PO_DIR = os.path.join(ROOT, "po")
PLUGIN_ID = json.load(open(os.path.join(PKG, "metadata.json")))["KPlugin"]["Id"]
DOMAIN = "plasma_applet_" + PLUGIN_ID

STR = r'"((?:[^"\\]|\\.)*)"'
SEP = r"\s*,\s*"
PATTERNS = [
    ("i18n", re.compile(r"\bi18n\(\s*" + STR)),
    ("i18nc", re.compile(r"\bi18nc\(\s*" + STR + SEP + STR)),
    ("i18np", re.compile(r"\bi18np\(\s*" + STR + SEP + STR)),
    ("i18ncp", re.compile(r"\bi18ncp\(\s*" + STR + SEP + STR + SEP + STR)),
]


def unescape(s):
    return ast.literal_eval('"' + s + '"')


def po_quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def extract():
    """Return ordered dict key -> entry; key = (context, msgid, plural)."""
    entries = {}
    files = sorted(glob.glob(os.path.join(PKG, "contents", "**", "*.qml"), recursive=True))
    for path in files:
        rel = os.path.relpath(path, ROOT)
        lines = open(path, encoding="utf-8").read().splitlines()
        for lineno, line in enumerate(lines, 1):
            for kind, rx in PATTERNS:
                for m in rx.finditer(line):
                    g = [unescape(x) for x in m.groups()]
                    if kind == "i18n":
                        ctx, msgid, plural = None, g[0], None
                    elif kind == "i18nc":
                        ctx, msgid, plural = g[0], g[1], None
                    elif kind == "i18np":
                        ctx, msgid, plural = None, g[0], g[1]
                    else:
                        ctx, msgid, plural = g
                    key = (ctx, msgid, plural)
                    entries.setdefault(key, []).append("%s:%d" % (rel, lineno))
    return entries


def write_pot(entries, path):
    out = ['msgid ""', 'msgstr ""',
           '"Project-Id-Version: k8s-plasmoid\\n"',
           '"Report-Msgid-Bugs-To: https://github.com/spidero/k8s-plasmoid/issues\\n"',
           '"MIME-Version: 1.0\\n"', '"Content-Type: text/plain; charset=UTF-8\\n"',
           '"Content-Transfer-Encoding: 8bit\\n"', ""]
    for (ctx, msgid, plural), refs in entries.items():
        out.append("#: " + " ".join(refs))
        if ctx is not None:
            out.append("msgctxt " + po_quote(ctx))
        out.append("msgid " + po_quote(msgid))
        if plural is not None:
            out += ["msgid_plural " + po_quote(plural), 'msgstr[0] ""', 'msgstr[1] ""']
        else:
            out.append('msgstr ""')
        out.append("")
    open(path, "w", encoding="utf-8").write("\n".join(out))


def parse_po(path):
    """Return (header, {key: [msgstr...]}) keeping only the fields we use."""
    entries, header = {}, ""
    cur, field = {}, None

    def flush():
        if "msgid" in cur:
            key = (cur.get("msgctxt"), cur["msgid"], cur.get("msgid_plural"))
            strs = [cur[k] for k in sorted(k for k in cur if k.startswith("msgstr"))]
            if key == (None, "", None):
                nonlocal header
                header = strs[0] if strs else ""
            else:
                entries[key] = strs
        cur.clear()

    for raw in open(path, encoding="utf-8").read().splitlines() + [""]:
        line = raw.strip()
        if not line:
            flush()
            field = None
            continue
        if line.startswith("#"):
            continue
        m = re.match(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+"(.*)"$', line)
        if m:
            if m.group(1) in ("msgctxt", "msgid") and "msgid" in cur and m.group(1) == "msgctxt":
                flush()
            if m.group(1) == "msgid" and "msgid" in cur:
                flush()
            field = m.group(1)
            cur[field] = unescape(m.group(2))
        elif line.startswith('"') and field:
            cur[field] += unescape(line[1:-1])
    return header, entries


def write_mo(header, entries, path):
    pairs = [("", header)]
    for (ctx, msgid, plural), strs in entries.items():
        if not any(strs):
            continue
        key = msgid if plural is None else msgid + "\0" + plural
        if ctx is not None:
            key = ctx + "\x04" + key
        pairs.append((key, "\0".join(strs)))
    pairs.sort(key=lambda p: p[0].encode("utf-8"))
    ids = [k.encode("utf-8") for k, _ in pairs]
    strs = [v.encode("utf-8") for _, v in pairs]
    n = len(pairs)
    keystart = 7 * 4 + 16 * n
    id_offsets, offset = [], keystart
    for b in ids:
        id_offsets.append((len(b), offset))
        offset += len(b) + 1
    str_offsets = []
    for b in strs:
        str_offsets.append((len(b), offset))
        offset += len(b) + 1
    data = struct.pack("Iiiiiii", 0x950412de, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
    for l, o in id_offsets + str_offsets:
        data += struct.pack("ii", l, o)
    data += b"".join(b + b"\0" for b in ids) + b"".join(b + b"\0" for b in strs)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(data)


def po_files():
    return sorted(glob.glob(os.path.join(PO_DIR, "*.po")))


def main(cmd):
    if cmd == "extract":
        os.makedirs(PO_DIR, exist_ok=True)
        entries = extract()
        write_pot(entries, os.path.join(PO_DIR, "template.pot"))
        print("%d strings -> po/template.pot" % len(entries))
    elif cmd == "update":
        template = extract()
        for po in po_files():
            header, existing = parse_po(po)
            added = [k for k in template if k not in existing]
            if added:
                with open(po, "a", encoding="utf-8") as f:
                    for ctx, msgid, plural in added:
                        f.write("\n")
                        if ctx is not None:
                            f.write("msgctxt %s\n" % po_quote(ctx))
                        f.write("msgid %s\n" % po_quote(msgid))
                        if plural is not None:
                            f.write('msgid_plural %s\nmsgstr[0] ""\nmsgstr[1] ""\nmsgstr[2] ""\n' % po_quote(plural))
                        else:
                            f.write('msgstr ""\n')
            print("%s: %d new" % (os.path.basename(po), len(added)))
    elif cmd == "compile":
        for po in po_files():
            lang = os.path.splitext(os.path.basename(po))[0]
            header, entries = parse_po(po)
            out = os.path.join(PKG, "contents", "locale", lang, "LC_MESSAGES", DOMAIN + ".mo")
            write_mo(header, entries, out)
            print("%s -> %s" % (os.path.basename(po), os.path.relpath(out, ROOT)))
    elif cmd == "check":
        template = extract()
        bad = 0
        for po in po_files():
            _, entries = parse_po(po)
            missing = [k[1] for k in template if not any(entries.get(k, []))]
            for m in missing:
                print("%s: missing translation: %s" % (os.path.basename(po), m))
            bad += len(missing)
        return 1 if bad else 0
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
