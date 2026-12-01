"""Run missing benchmark combos through the local Claude Code CLI (headless).

Run this from a normal terminal, not from inside a Claude Code session (the CLI
refuses to nest). Each run sends the test's prompt verbatim as the only user
message, with no tools, no settings, no MCP and a near-empty system prompt, so
it stays as close as the CLI allows to the dashboard's bare API call.

    python -X utf8 _claude_runs/run_claude.py --only pagoda_haiku_55_xhigh
    python -X utf8 _claude_runs/run_claude.py --model haiku --jobs 3
    python -X utf8 _claude_runs/run_claude.py --jobs 3          # everything left

Runs whose scene already exists are skipped. Per-run metadata (model actually
used, effort, tokens, cost) goes to _claude_runs/logs/<id>.json.
"""
import argparse
import hashlib
import concurrent.futures as cf
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
KIT = ROOT / "_claude_runs"
LOGS = KIT / "logs"
SYSTEM = "You are Claude."
DEFAULT_CLI = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Claude-Data"


def find_cli(explicit: str | None) -> str:
    if explicit:
        return explicit
    # Prefer the desktop app's bundled CLI (newest), then PATH.
    found = sorted(DEFAULT_CLI.glob("*/claude-code/*/*/claude.exe"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if found:
        return str(found[0])
    cli = shutil.which("claude")
    if not cli:
        sys.exit("Claude Code CLI not found; pass --cli")
    return cli


def trim_to_page(text: str) -> str | None:
    start = re.search(r"<!doctype html|<html", text, re.I)
    end = text.lower().rfind("</html>")
    if not start or end < start.start():
        return None
    return text[start.start():end + len("</html>")] + "\n"


QUOTA_LOCK = threading.Lock()
RATE = {"util": 0.0, "resetsAt": 0}
PAUSE_AT = float(os.environ.get("PAUSE_AT", "0.85"))


def note_rate_limit(events: list) -> None:
    for e in events:
        info = e.get("rate_limit_info") if e.get("type") == "rate_limit_event" else None
        if info and info.get("rateLimitType") == "five_hour":
            RATE["util"] = info.get("utilization") or 0.0
            RATE["resetsAt"] = info.get("resetsAt") or 0


def wait_for_quota() -> None:
    """Hold new runs while the 5-hour window is nearly used, until it resets."""
    while RATE["util"] >= PAUSE_AT and time.time() < RATE["resetsAt"]:
        mins = int((RATE["resetsAt"] - time.time()) / 60) + 1
        print(f"  5-hour window at {RATE['util']:.0%}; waiting {mins} min for reset", flush=True)
        time.sleep(min(600, max(30, RATE["resetsAt"] - time.time() + 60)))
    if time.time() >= RATE["resetsAt"]:
        RATE["util"] = 0.0


def run_one(cli: str, run: dict, timeout: int) -> str:
    sid = run["id"]
    with QUOTA_LOCK:
        wait_for_quota()
    prompt = (ROOT / run["prompt"]).read_text(encoding="utf-8")
    cmd = [cli, "-p", "--model", run["modelId"], "--effort", run["effort"],
           "--output-format", "stream-json", "--verbose", "--include-partial-messages",
           "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--disable-slash-commands", "--no-session-persistence",
           "--system-prompt", SYSTEM]
    env = dict(os.environ)
    env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = "128000"  # model max; 64k left Haiku stuck thinking
    env["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"] = "1"  # no Opus advisor helping smaller models
    t0 = time.time()
    LOGS.mkdir(exist_ok=True)
    stream_path = LOGS / f"{sid}.stream.jsonl"
    with tempfile.TemporaryDirectory() as cwd, \
            open(stream_path, "w", encoding="utf-8") as out:  # no CLAUDE.md / AGENTS.md
        p = subprocess.run(cmd, input=prompt, stdout=out, stderr=subprocess.PIPE,
                           text=True, encoding="utf-8", cwd=cwd, env=env, timeout=timeout)
    events = []
    for line in stream_path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    note_rate_limit(events)
    resumed = sum(1 for e in events if e.get("type") == "user")
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    models = sorted({e["message"].get("model") for e in events
                     if e.get("type") == "assistant" and isinstance(e.get("message"), dict)} - {None})
    meta = {
        "id": sid, "requestedModel": run["modelId"], "requestedEffort": run["effort"],
        "initModel": init.get("model"), "initEffort": init.get("effort") or init.get("effortLevel"),
        "responseModels": models, "modelUsage": result.get("modelUsage"),
        "usage": result.get("usage"), "costUsd": result.get("total_cost_usd"),
        "isError": result.get("is_error"), "subtype": result.get("subtype"),
        "resumedAfterOutputCap": resumed,
        "seconds": round(time.time() - t0), "exitCode": p.returncode,
        "stderr": p.stderr[-2000:],
    }
    if not trim_to_page(result.get("result") or ""):
        meta["resultText"] = (result.get("result") or "")[:3000]
        meta["lastEvents"] = [json.dumps(e)[:1500] for e in events[-4:]]
    LOGS.mkdir(exist_ok=True)
    (LOGS / f"{sid}.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    page = trim_to_page(result.get("result") or "")
    if not page:  # a page split across an output-cap continuation
        texts = [b.get("text", "") for e in events if e.get("type") == "assistant"
                 for b in (e.get("message") or {}).get("content") or [] if b.get("type") == "text"]
        page = trim_to_page("".join(texts))
    if not page:
        return f"FAIL {sid}: no complete page (exit {p.returncode}, {result.get('subtype')})"
    if not models or any(m != run["modelId"] and not m.startswith(run["modelId"]) for m in models):
        return f"FAIL {sid}: answered by {models}, wanted {run['modelId']}"
    (ROOT / run["scene"]).write_text(page, encoding="utf-8")
    meta["sceneSha256"] = hashlib.sha256((ROOT / run["scene"]).read_bytes()).hexdigest()
    (LOGS / f"{sid}.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    entry = {
        "id": sid, "kind": run["kind"], "model": run["model"], "vendor": "anthropic",
        "description": f"Generated with Claude Code (headless CLI): {run['modelId']} · {run['effort']} effort"
                       + (" (continued after hitting the output cap)" if resumed else "") + ".",
    }
    (KIT / "entries" / f"{sid}.json").write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
    out = (meta["usage"] or {}).get("output_tokens")
    return f"OK   {sid}: window {RATE['util']:.0%}, resumed {resumed}x, {len(page)//1024} KB, {out} output tokens, ${meta['costUsd']}, {meta['seconds']}s, model {models}"


def produced_by_runner(run: dict) -> bool:
    """True when this runner made the current scene (old threads also wrote some)."""
    log = LOGS / f"{run['id']}.json"
    if not (ROOT / run["scene"]).exists() or not log.exists():
        return False
    meta = json.loads(log.read_text(encoding="utf-8"))
    return bool(meta.get("responseModels")) and all(
        m.startswith(run["modelId"]) for m in meta["responseModels"]) and not meta.get("isError") \
        and meta.get("sceneSha256") == hashlib.sha256((ROOT / run["scene"]).read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="scene ids to run")
    ap.add_argument("--model", choices=["haiku", "sonnet", "opus"])
    ap.add_argument("--effort", choices=["low", "xhigh"])
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--cli")
    a = ap.parse_args()
    cli = find_cli(a.cli)
    # Start from the newest window reading any earlier run saw.
    for log in sorted(LOGS.glob("*.stream.jsonl"), key=lambda f: f.stat().st_mtime):
        note_rate_limit([json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()
                         if '"rate_limit_event"' in l])
    runs = json.loads((KIT / "runs.json").read_text(encoding="utf-8"))
    runs = [r for r in runs
            if (not a.only or r["id"] in a.only)
            and (not a.model or a.model in r["modelId"])
            and (not a.effort or r["effort"] == a.effort)
            and not produced_by_runner(r)]
    print(f"CLI {cli}\n{len(runs)} runs, {a.jobs} at a time", flush=True)
    with cf.ThreadPoolExecutor(a.jobs) as pool:
        futs = {pool.submit(run_one, cli, r, a.timeout): r["id"] for r in runs}
        for f in cf.as_completed(futs):
            try:
                print(f.result(), flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"FAIL {futs[f]}: {e!r}", flush=True)


if __name__ == "__main__":
    main()
