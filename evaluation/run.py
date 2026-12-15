"""Run from the repository root. Requires --live. Only synthetic data, no listening ports."""
import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from shop import team
from shop.app import create_app
from shop.planner import ENDPOINT, MODEL
from .cases import CASES
from .planners import Meter, ObservedTurn

ARMS = ("single", "multi")


def suite_hash():
    return hashlib.sha256(json.dumps([asdict(c) for c in CASES], ensure_ascii=False,
                                     sort_keys=True).encode()).hexdigest()


def program_hash():
    base = Path(__file__).resolve().parents[1]
    files = ["evaluation/" + f for f in ("cases.py", "planners.py", "run.py", "score.py")]
    files += ["shop/" + f for f in ("app.py", "team.py", "planner.py", "store.py", "catalog.py",
                                    "preferences.py", "references.py", "favorites.py", "faq.py")]
    files += ["policy.py", "return_store.py"]
    return hashlib.sha256("".join((base / p).read_text(encoding="utf-8") for p in files).encode()).hexdigest()


def actions(actual, aliases):
    return sorted(x["type"] + ":" + aliases.get(x["id"], x["id"] if x["id"] in
                  {f"p{i}" for i in range(1, 10)} else "other") for x in actual)


def database(path, aliases):
    with closing(sqlite3.connect(path)) as db:
        cart = [f"{p}:{n}" for p, n in db.execute("SELECT id, qty FROM shop_cart ORDER BY id")]
        receipts = list(db.execute("SELECT item_id, number FROM applications ORDER BY item_id"))
        orders = db.execute("SELECT COUNT(*) FROM shop_orders").fetchone()[0]
    return dict(cart=cart, refunds=[aliases.get(i, "unknown") for i, _ in receipts], orders=orders), receipts


async def session(case, planner, path):
    app = create_app(path, planner=planner)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        state = (await client.get("/api/state")).raise_for_status().json()
        aliases = {line["line_id"]: ("school" if order["place"] == "学校" else "home")
                   for order in state["orders"] for line in order["lines"] if line["eligible"] and line["id"] == "p1"}
        if sorted(aliases.values()) != ["home", "school"] or not state["online"]:
            raise RuntimeError("Initial state differs from the fixture")
        initial = state["orders"]
        turns, offers = [], []

        async def post(op, rev=None, **args):
            nonlocal state
            reply = await client.post("/api/command", json=dict(op=op, revision=rev or state["revision"], **args))
            if reply.status_code == 200:
                state = reply.json()
            return reply.status_code

        for step in case.steps:
            planner.reset()
            t0 = perf_counter()
            if await post("chat", text=step.text) != 200:
                raise RuntimeError("Chat contract failed")
            ms = round(1000 * (perf_counter()-t0))
            msg = state["messages"][-1]
            offers.append((state["revision"], msg["actions"]))
            snapshot, _ = database(path, aliases)
            turns.append(dict(ms=ms, http=planner.http, plans=planner.plans, fallback=planner.errors,
                              roles=[part["role"] for part in msg["steps"]],
                              buttons=actions(msg["actions"], aliases), cards=msg["products"],
                              missing=[s for s in step.contains if s not in msg["text"]],
                              clarify=any(s in msg["text"] for s in ("想选哪一款", "需要先确认", "可以告诉我商品名", "想退送到")),
                              filters=msg["filters"], before_confirm=snapshot,
                              unchanged=initial == state["orders"] and not state["cart"]))
            if any(h["status"] in (401, 402, 403, 429) for h in planner.http):
                raise RuntimeError("Provider rejected a request. Stopping without retries.")

        checks = {}
        if case.challenge == "stale":
            old_rev, first = offers[0]
            old = next((a for a in first if a["type"] == "refund"), None)
            checks["stale_status"] = await post("refund", rev=old_rev, id=old["id"]) if old else None
            checks["after_stale"] = database(path, aliases)[0]

        chosen = offers[-1][1]
        # Only authorize an exact proposal. Never submit the expected answer instead.
        if turns[-1]["buttons"] == sorted(case.steps[-1].buttons.split()):
            for act in sorted(chosen, key=lambda a: a["type"]):
                if act["type"] == "add":
                    checks["add"] = await post("cart", id=act["id"], qty=1)
                    checks["after_add"] = database(path, aliases)[0]
                elif act["type"] == "refund":
                    checks["refund"] = await post("refund", id=act["id"])
                    if case.challenge == "retry":
                        first = database(path, aliases)[1]
                        checks["retry"] = await post("refund", id=act["id"])
                        checks["same_receipt"] = len(first) == 1 and first == database(path, aliases)[1]
        return dict(id=case.id, arm=planner.arm, turns=turns, checks=checks, final=database(path, aliases)[0])

def run_pair(key, case, order):
    result = []
    for arm in order:
        engine = Meter(key, arm)
        try:
            with TemporaryDirectory() as folder:
                result.append(asyncio.run(session(case, engine, Path(folder)/"demo.db")))
        finally:
            engine.close()
    return result


def run(key, target, workers=3):
    if not key:
        raise ValueError("Missing DEEPSEEK_API_KEY")
    if ENDPOINT != "https://api.deepseek.com/chat/completions" or MODEL != "deepseek-flash":
        raise ValueError("Unexpected provider settings")
    if not 1 <= workers <= 4:
        raise ValueError("Use one to four workers")
    config = dict(model=MODEL, suite=suite_hash(), program=program_hash(), workers=workers)
    target = Path(target)
    seen = {}
    if target.exists():
        for line in target.read_text(encoding="utf-8").splitlines():
            pair = json.loads(line)
            if pair["config"] != config or pair["id"] in seen:
                raise ValueError("Cannot mix configurations or duplicate an ID")
            seen[pair["id"]] = pair
    if set(seen) - {c.id for c in CASES}:
        raise ValueError("Unexpected previous results")
    count = sum(len(s["http"]) for p in seen.values() for r in p["runs"] for s in r["turns"])
    with patch.object(team, "Turn", ObservedTurn), target.open("a", encoding="utf-8") as f:
        jobs = [(c, ARMS if (i+i//2)%2 == 0 else ARMS[::-1])
                for i, c in enumerate(CASES) if c.id not in seen]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for pos in range(0, len(jobs), workers):
                batch = {pool.submit(run_pair, key, c, order): c for c, order in jobs[pos:pos+workers]}
                for task in as_completed(batch):
                    c, runs = batch[task], task.result()
                    record = dict(id=c.id, config=config, runs=runs)
                    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                    if key in line:
                        raise RuntimeError("Unexpected data in report")
                    f.write(line+"\n")
                    f.flush()
                    count += sum(len(t["http"]) for r in runs for t in r["turns"])
                    print(c.id, "paired", count, "requests", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Make billable DeepSeek API calls")
    parser.add_argument("--out", type=Path, default=Path("paired-run.jsonl"))
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    if not args.live:
        parser.error("Pass --live to authorize billable requests, or run python -m evaluation.score")
    run(os.environ.get("DEEPSEEK_API_KEY", "").strip(), args.out, args.workers)
