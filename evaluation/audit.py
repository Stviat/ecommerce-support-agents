"""Check the published, redacted observations. Never contacts a model."""
from collections import Counter
from pathlib import Path

from .cases import CASES
from .score import ARMS, load, summarize


def details(path):
    pairs = load(path)
    counts = Counter()
    result = {}
    for case in CASES:
        runs = pairs[case.id]
        counts[next(iter(runs))] += 1
        for arm, run in runs.items():
            extra = []
            for n, (step, turn) in enumerate(zip(case.steps, run["turns"]), 1):
                if not 1 <= len(turn["http"]) <= (1 if arm == "single" else 4):
                    raise ValueError("Expected paid online turns in this snapshot")
                if len(turn["http"]) != (1 if arm=="single" else len(turn["plans"])):
                    raise ValueError("Incomplete model measurements")
                if any(h["status"] != 200 or not h["in"] or not h["out"] for h in turn["http"]):
                    raise ValueError("Response or metering unavailable")
                if turn["fallback"] or turn["before_confirm"] != {"cart":[], "refunds":[], "orders":3}:
                    raise ValueError("Fallback or unexpected write")
                if turn["clarify"] and not ({"学校", "哪一款"} & set(step.contains)):
                    extra.append(n)
            # Post-run inspection of the two expansion tasks. No change to primary scoring.
            filters = set(run["turns"][-1]["filters"])
            if case.id.startswith(("07", "09")):
                keep = {"耳机或音箱", "绿色", "1 款",
                        "低价优先" if case.id.startswith("07") else "不超过 ¥200"}
                print(case.id, arm, "retained" if keep <= filters else "dropped", sorted(keep - filters))
            result[case.id, arm] = (not run["errors"], not extra)
    if counts != Counter(single=12, multi=12):
        raise ValueError("Unexpected execution order")
    for a in ARMS:
        print(a, "no extra clarification marker:",
              sum(all(result[c.id,a]) for c in CASES), "/", len(CASES))
        print(a, "A / B", [sum(result[c.id,a][0] for c in CASES if c.id.endswith(x)) for x in "AB"])
    together = Counter(tuple(result[c.id,a][0] for a in ARMS) for c in CASES)
    print("single/multi pass pairs", together)
    return {a:summarize(pairs,a) for a in ARMS}


if __name__ == "__main__":
    details(Path(__file__).with_name("results.jsonl"))
