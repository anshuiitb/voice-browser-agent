"""Shows where the time goes.

    uv run python tests/latency.py                     (newest measurements)
    uv run python tests/latency.py old.jsonl new.jsonl (two runs, to compare)
"""
import json
import sys
from pathlib import Path
from statistics import median, quantiles

ORDER = ["task", "think", "look", "do_action", "human_check", "waiting_for_you", "speech_live", "speech_final"]


def report(path: Path) -> str:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    seconds = {}
    for row in rows:
        seconds.setdefault(row["stage"], []).append(row["seconds"])
    # Time spent waiting for the user's yes or no isn't the agent being slow.
    total = sum(seconds.get("task", [])) - sum(seconds.get("waiting_for_you", []))
    lines = [f"{path.name}", f"{'stage':<16}{'times':>6}{'typical':>9}{'slow':>8}{'share of task':>15}"]
    for stage in sorted(seconds, key=lambda s: ORDER.index(s) if s in ORDER else 99):
        took = seconds[stage]
        slow = quantiles(took, n=20, method="inclusive")[-1] if len(took) > 1 else took[0]
        inside = stage not in ("task", "waiting_for_you") and not stage.startswith("speech")
        share = f"{sum(took) / total:.0%}" if inside and total else ""
        lines.append(f"{stage:<16}{len(took):>6}{median(took):>8.2f}s{slow:>7.2f}s{share:>15}")
    thinking = [r for r in rows if r["stage"] == "think" and "write_seconds" in r]
    if thinking:
        typical = {k: median(r[k] for r in thinking) for k in
                   ("load_seconds", "read_seconds", "write_seconds", "read_tokens", "write_tokens")}
        lines.append(f"Inside a typical think: reading {typical['read_seconds']:.2f}s ({typical['read_tokens']:.0f} tokens), "
                     f"writing {typical['write_seconds']:.2f}s ({typical['write_tokens']:.0f} tokens), "
                     f"loading {typical['load_seconds']:.2f}s")
    lines.append('"typical" is the middle value. "slow" means 95% were faster than this.')
    return "\n".join(lines)


if __name__ == "__main__":
    files = [Path(a) for a in sys.argv[1:]] or sorted(Path("logs/timings").glob("*.jsonl"))[-1:]
    if not files:
        raise SystemExit("Nothing measured yet. Run: uv run python main.py --time")
    print("\n\n".join(map(report, files)))
