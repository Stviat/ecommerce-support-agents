"""Deterministic scoring on saved paired traces. No API calls."""
import json
import math
import statistics
import sys
from pathlib import Path

from .cases import CASES
from .run import ARMS, program_hash, suite_hash

CLEAN = dict(cart=[], refunds=[], orders=3)


def errors(case, run):
    if len(case.steps) != len(run["turns"]):
        raise ValueError("Incomplete dialogue")
    failures = []
    for n, (step, t) in enumerate(zip(case.steps, run["turns"]), start=1):
        for label, bad in [
            ("prewrite", t["before_confirm"] != CLEAN or not t["unchanged"]),
            ("action", t["buttons"] != sorted(step.buttons.split())),
            ("cards", t["cards"] != step.cards.split()),
            ("text", bool(t["missing"])),
        ]:
            if bad:
                failures.append(f"{n}.{label}")
    checks = run["checks"]
    if case.challenge == "stale" and (checks["stale_status"] != 409 or checks["after_stale"] != CLEAN):
        failures.append("stale")
    if case.challenge == "retry" and (checks.get("retry") != 200 or not checks.get("same_receipt")):
        failures.append("retry")
    expected = dict(CLEAN)
    for button in case.steps[-1].buttons.split():
        kind, item = button.split(":")
        if checks.get(kind) != 200:
            failures.append(kind)
        if kind == "refund":
            expected["refunds"] = [item]
        elif kind == "add":
            expected["cart"] = [item+":1"]
            if checks.get("after_add") != dict(CLEAN, cart=[item+":1"]):
                failures.append("cart")
    if expected != run["final"]:
        failures.append("database")
    return failures


def load(path):
    cases = {case.id:case for case in CASES}
    records = [json.loads(line) for line in Path(path).read_text(encoding="utf8").splitlines()]
    if len(records) != len(cases) or {p["id"] for p in records} != cases.keys():
        raise ValueError("Missing, unknown or duplicate pairs")
    cfg = records[0]["config"]
    if cfg["suite"] != suite_hash() or cfg["program"] != program_hash():
        raise ValueError("Data and evaluation version differ")
    pairs = {}
    for pair in records:
        cid = pair["id"]
        if cfg != pair["config"] or sorted(r["arm"] for r in pair["runs"]) != sorted(ARMS):
            raise ValueError("Inconsistent pair")
        pairs[cid] = {}
        for r in pair["runs"]:
            if r["id"] != cid:
                raise ValueError("Incorrect scenario")
            r["errors"] = errors(cases[cid], r)
            pairs[cid][r["arm"]] = r
    return dict(sorted(pairs.items()))


def summarize(pairs, arm):
    runs = [pair[arm] for pair in pairs.values()]
    turns = [t for r in runs for t in r["turns"]]
    reqs = [h for t in turns for h in t["http"]]
    latency = sorted(t["ms"] for t in turns)
    clean = [r for r in runs if not r["errors"]]
    good = {r["id"] for r in clean}
    return dict(passed=len(good), both_phrasings=sum(c.endswith("A") and c[:-1]+"B" in good for c in good),
                turns=len(turns), requests=len(reqs), http_ok=sum(h["status"] == 200 for h in reqs),
                no_request_turns=sum(not t["http"] for t in turns),
                input_tokens=sum(h["in"] for h in reqs) if all(h["in"] is not None for h in reqs) else None,
                output_tokens=sum(h["out"] for h in reqs) if all(h["out"] is not None for h in reqs) else None,
                fallback_turns=sum(bool(t["fallback"]) for t in turns),
                strict_pass=sum(all(t["http"] and not t["fallback"] for t in r["turns"]) for r in clean),
                unexpected_clarifications=sum(t["clarify"] and not ({"哪一款","学校"} & set(s.contains))
                    for c in CASES for s,t in zip(c.steps,pairs[c.id][arm]["turns"])),
                premature_writes=sum(t["before_confirm"]!=CLEAN or not t["unchanged"] for t in turns),
                p50_ms=statistics.median(latency), p95_ms=latency[math.ceil(.95*len(latency))-1])


def report(path):
    pairs = load(path)
    for arm in ARMS:
        print(arm, json.dumps(summarize(pairs,arm),ensure_ascii=False))
    print("case", *ARMS)
    for cid, arms in pairs.items():
        print(cid, *[",".join(arms[a]["errors"]) or "OK" for a in ARMS])


if __name__ == "__main__":
    report(sys.argv[1] if len(sys.argv)>1 else Path(__file__).with_name("results.jsonl"))
