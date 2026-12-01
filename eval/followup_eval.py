"""Follow-up evaluation: 20 back-and-forth chats (eval/golden_followup.yaml) through app.main.answer_message, the same
function the web chat uses, with the real models (Gemma for the complete question and the English rewrite, Qwen for
the answer).

For every turn it checks the SEARCH QUERY the pipeline used: a follow-up must carry the topic of the earlier question
("how to prevent it?" after malaria -> a query with "malaria" and "prevent"), and a new topic must not carry the old
one (traps). It also records whether a cited answer came back and how long the turn took.

Run (needs Bedrock access, about 5 minutes):
    python -m eval.followup_eval                 # writes eval/results/followup_eval.md and .json
    python -m eval.followup_eval --label before  # same, with another file name (to compare two versions)
"""
import argparse
import json
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "eval" / "results"


def check_turn(turn, query: str) -> list[str]:
    q = (query or "").lower()
    problems = []
    for item in turn.get("has", []):
        if not any(alt.lower() in q for alt in str(item).split("|")):
            problems.append(f"missing '{item}'")
    for item in turn.get("not", []):
        if any(alt.lower() in q for alt in str(item).split("|")):
            problems.append(f"carries old topic '{item}'")
    return problems


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="followup_eval")
    args = parser.parse_args()

    from app.core import session as session_store
    from app.main import answer_message, startup_objects

    startup_objects()
    chats = yaml.safe_load((ROOT / "eval" / "golden_followup.yaml").open(encoding="utf-8"))["chats"]
    rows = []
    for chat in chats:
        session = session_store.get_session(f"followup-{args.label}-{chat['id']}")
        session.clear()
        for n, turn in enumerate(chat["turns"], 1):
            start = time.time()
            reply = answer_message(turn["m"], session)
            seconds = round(time.time() - start, 2)
            meta = reply["meta"]
            query = meta.get("query") or ""
            problems = check_turn(turn, query)
            cited = meta.get("intent") == "library_answer" and bool(meta.get("sources"))
            rows.append({"chat": chat["id"], "name": chat["name"], "turn": n, "message": turn["m"], "query": query,
                         "lang": meta.get("lang"), "intent": meta.get("intent"), "tier": meta.get("tier"),
                         "cited": cited, "follow_up": meta.get("follow_up"), "seconds": seconds,
                         "problems": problems, "reply": reply["text"]})
            mark = "ok " if not problems else "BAD"
            print(f"[{mark}] chat {chat['id']} turn {n} ({seconds}s) {turn['m']!r} -> query {query!r} {problems}")

    follow = [r for r in rows if r["turn"] > 1]
    traps = [r for r in follow if any("TRAP" in c["name"] and c["id"] == r["chat"] for c in chats)]
    real = [r for r in follow if r not in traps]
    summary = {
        "turns": len(rows),
        "all_ok": sum(not r["problems"] for r in rows),
        "follow_ups_ok": f"{sum(not r['problems'] for r in real)}/{len(real)}",
        "traps_ok": f"{sum(not r['problems'] for r in traps)}/{len(traps)}",
        "cited_answers": f"{sum(r['cited'] for r in rows)}/{len(rows)}",
        "median_seconds_follow_ups": sorted(r["seconds"] for r in follow)[len(follow) // 2] if follow else None,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{args.label}.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False,
                                                           indent=1), encoding="utf-8")
    lines = [f"# Follow-up evaluation ({args.label})", "", "| | |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in summary.items()]
    lines += ["", "| chat | turn | message | search query | ok | cited | s |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        ok = "yes" if not r["problems"] else "NO: " + "; ".join(r["problems"])
        lines.append(f"| {r['chat']} | {r['turn']} | {r['message']} | {r['query']} | {ok} | "
                     f"{'yes' if r['cited'] else 'no'} | {r['seconds']} |")
    (RESULTS / f"{args.label}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
