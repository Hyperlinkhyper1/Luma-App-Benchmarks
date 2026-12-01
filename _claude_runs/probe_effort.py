"""Tiny check that --effort reaches the API: same short prompt at low and xhigh,
debug log scanned for the effort sent, and thinking tokens compared."""
import json, os, pathlib, subprocess, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from run_claude import find_cli, LOGS

cli = find_cli(None)
model = sys.argv[1] if len(sys.argv) > 1 else "claude-haiku-5-5"
prompt = "How many prime numbers are there between 1000 and 1100? Answer with just the number."
LOGS.mkdir(exist_ok=True)
for effort in ("low", "xhigh"):
    dbg = LOGS / f"probe_{effort}.debug.log"
    with tempfile.TemporaryDirectory() as cwd:
        p = subprocess.run([cli, "-p", "--model", model, "--effort", effort,
                            "--output-format", "json", "--tools", "", "--setting-sources", "",
                            "--strict-mcp-config", "--disable-slash-commands",
                            "--no-session-persistence", "--system-prompt", "You are Claude.",
                            "--debug-file", str(dbg)],
                           input=prompt, capture_output=True, text=True, encoding="utf-8", cwd=cwd)
    r = json.loads(p.stdout or "{}")
    log = dbg.read_text(encoding="utf-8", errors="replace") if dbg.exists() else ""
    hits = sorted({line.strip()[:200] for line in log.splitlines() if "effort" in line.lower()})[:8]
    u = r.get("usage") or {}
    print(effort, "answer:", (r.get("result") or "")[:40], "| output_tokens:", u.get("output_tokens"),
          "| thinking:", (u.get("output_tokens_details") or {}).get("thinking_tokens"))
    for h in hits:
        print("   log:", h)
