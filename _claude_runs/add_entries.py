"""Merge finished Claude runs into manifest.json.

Each run thread writes only two files: its scene (scenes/<id>.html) and
_claude_runs/entries/<id>.json. This script, run once at the end, adds every
entry whose scene exists to manifest.json, so no two threads ever edit the
manifest at the same time.

    python -X utf8 _claude_runs/add_entries.py          # dry run
    python -X utf8 _claude_runs/add_entries.py --write  # update manifest.json
"""
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "manifest.json"
ENTRIES = ROOT / "_claude_runs" / "entries"
ID = re.compile(r"^[a-z0-9_]{1,80}$")
KEYS = {"id", "kind", "model", "vendor", "description"}


def runner_made(sid: str) -> bool:
    runs = {r["id"]: r for r in json.loads((ROOT / "_claude_runs" / "runs.json").read_text(encoding="utf-8"))}
    log = ROOT / "_claude_runs" / "logs" / f"{sid}.json"
    if sid not in runs or not log.exists():
        return False
    meta = json.loads(log.read_text(encoding="utf-8"))
    want = runs[sid]["modelId"]
    return (bool(meta.get("responseModels")) and not meta.get("isError")
            and all(m.startswith(want) for m in meta["responseModels"])
            and meta.get("requestedEffort") == runs[sid]["effort"]
            and meta.get("sceneSha256") == hashlib.sha256(
                (ROOT / "scenes" / f"{sid}.html").read_bytes()).hexdigest())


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
        elif not runner_made(sid):
            problems.append(f"{sid}: no matching run_claude.py log (not made by the runner?)")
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
