"""Run from the repository root: python -B -m shop.bench_routing. No external calls."""
import asyncio
from contextlib import AsyncExitStack
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

from httpx import ASGITransport, AsyncClient

from shop.app import create_app


FAQ = [("你好", "小屿"), ("你能做什么", "查询物流"), ("退货期限是几天", "截止当天"),
       ("怎么退货", "确认退货"), ("怎么查看物流", "运输中"), ("怎么加入购物车", "商品详情"),
       ("怎么下单", "模拟下单"), ("会真的扣款吗", "不会实际扣款")] * 2
SLOW = "请帮我挑两款玩游戏用的耳机"


async def benchmark(database):
    entered, release, expired = Event(), Event(), Event()
    calls = []

    def planner(role, text, context):
        calls.append(text)
        if text == SLOW and role == "主控":
            entered.set()
            if not release.wait(15):
                expired.set()
        return {}

    app = create_app(database, planner=planner)
    async with AsyncExitStack() as stack:
        clients, states = [], []
        for _ in range(len(FAQ) + 1):
            client = await stack.enter_async_context(
                AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost:8765"))
            clients.append(client)
            states.append((await client.get("/api/state")).raise_for_status().json())
        if len({s["revision"] for s in states}) != len(states):
            raise RuntimeError("会话未分离")
        moving = next(o["id"] for o in states[0]["orders"] if o["status"] == "运输中")
        queries = [("我的快递到哪了？", moving), ("查看购物车", "0 件商品")]

        async def send(i, text, expected, route):
            body = dict(op="chat", text=text, revision=states[i]["revision"])
            start = perf_counter()
            response = await clients[i].post("/api/command", json=body)
            ms = (perf_counter() - start) * 1000
            if response.status_code != 200:
                return False, ms
            states[i] = response.json()
            msg = states[i]["messages"][-1]
            ok = (msg["route"] == route and msg["question"] == text and expected in msg["text"]
                  and (route == "agent" or msg["planner_calls"] == 0))
            return ok, ms

        async def batch(items, route):
            return await asyncio.gather(*(send(i, q, answer, route)
                                          for i, (q, answer) in enumerate(items, start=1)))

        slow = asyncio.create_task(send(0, SLOW, "", "agent"))
        try:
            if not await asyncio.to_thread(entered.wait, 4):
                raise RuntimeError("模拟慢请求未进入规划器")
            faq = await asyncio.wait_for(batch(FAQ, "faq"), 6)
            lookups = await asyncio.wait_for(batch(queries, "lookup"), 6)
            blocked = not (slow.done() or expired.is_set() or release.is_set())
        finally:
            release.set()
            slow_ok, _ = await slow

        def report(label, items, results):
            successes = sum(ok for ok, _ in results)
            count = sum(text in {q for q, _ in items} for text in calls)
            print(f"{label} {successes}/{len(items)} ({successes/len(items):.1%})，规划器调用 {count}")
            return successes == len(items) and count == 0

        print("临时 SQLite · 进程内 ASGI · 17 个独立会话 · 不含会话初始化")
        passed = report("FAQ", FAQ, faq)
        times = sorted(ms for _, ms in faq)
        print(f"FAQ P50 {median(times):.2f} ms，P95 {times[ceil(.95*len(times))-1]:.2f} ms（最近秩）")
        passed &= report("动态只读", queries, lookups)
        print(f"两组完成时慢请求仍阻塞 {blocked}，释放后正常结束 {slow_ok}，模拟调用 {calls.count(SLOW)}")
        if not (passed and blocked and slow_ok):
            raise SystemExit(1)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        asyncio.run(benchmark(Path(folder) / "bench.db"))
