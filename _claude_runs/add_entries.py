"""Merge finished Claude runs into manifest.json.

Each run thread writes only two files: its scene (scenes/<id>.html) and
_claude_runs/entries/<id>.json. This script, run once at the end, adds every
entry whose scene exists to manifest.json, so no two threads ever edit the
manifest at the same time.

    python -X utf8 _claude_runs/add_entries.py          # dry run
    python -X utf8 _claude_runs/add_entries.py --write  # update manifest.json
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "manifest.json"
ENTRIES = ROOT / "_claude_runs" / "entries"
ID = re.compile(r"^[a-z0-9_]{1,80}$")
KEYS = {"id", "kind", "model", "vendor", "description"}


def main() -> None:
    write = "--write" in sys.argv
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    ids = {e["id"] for e in manifest["benchmarks"]}
    added, problems = [], []
    for path in sorted(ENTRIES.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        sid = entry.get("id", "")
        scene = ROOT / "scenes" / f"{sid}.html"
        if set(entry) != KEYS or not ID.match(sid) or not sid.startswith(entry["kind"] + "_"):
            problems.append(f"{path.name}: bad fields or id")
        elif not scene.is_file():
            problems.append(f"{sid}: scene file missing")
        elif not scene.read_text(encoding="utf-8", errors="replace").rstrip().lower().endswith("</html>"):
            problems.append(f"{sid}: scene does not end with </html> (truncated?)")
        elif sid in ids:
            continue
        else:
            manifest["benchmarks"].append(dict(sorted(entry.items())))
            ids.add(sid)
            added.append(sid)
    for p in problems:
        print("SKIP", p)
    print(f"{len(added)} new entries", *added, sep="\n  ")
    if write and added:
        MANIFEST.write_text(
            json.dumps(manifest, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        print("manifest.json updated")


if __name__ == "__main__":
    main()
