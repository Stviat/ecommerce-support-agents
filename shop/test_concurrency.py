"""A blocked, in-process planner must not lock out visitors or overwrite newer state."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from shop.app import create_app


SLOW = "请帮我挑两款玩游戏用的耳机"
FAQ = "退货政策是什么"


class ConcurrentChat(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.started, self.release = Event(), Event()
        self.calls = []

        def planner(role, text, context):
            if text == SLOW and role == "主控":
                self.calls.append(text)
                self.started.set()
                self.release.wait(8)  # safety bound only, tests release the event explicitly
            return {}

        self.app = create_app(Path(folder.name) / "demo.db", planner=planner)
        self.a, self.b = self.client(), self.client()
        self.first, self.second = await self.state(self.a), await self.state(self.b)
        self.assertNotEqual(self.first["revision"], self.second["revision"])

    def client(self):
        client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://localhost:8765")
        self.addAsyncCleanup(client.aclose)
        return client

    async def state(self, client):
        result = await asyncio.wait_for(client.get("/api/state"), 3)
        self.assertEqual(result.status_code, 200)
        return result.json()

    async def send(self, client, state, op="chat", status=200, **fields):
        body = {"revision": state["revision"], "op": op, **fields}
        result = await asyncio.wait_for(client.post("/api/command", json=body), 3)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    @asynccontextmanager
    async def stalled(self, expected=409):
        body = dict(op="chat", text=SLOW, revision=self.first["revision"])
        pending = asyncio.create_task(self.a.post("/api/command", json=body))
        try:
            self.assertTrue(await asyncio.to_thread(self.started.wait, 3))
            yield
            self.assertFalse(pending.done())
        finally:
            self.release.set()
            result = await pending
        self.assertEqual(result.status_code, expected, result.text)
        self.assertEqual(self.calls, [SLOW])

    async def test_independent_faq_and_duplicate_chat_while_planning(self):
        async with self.stalled(expected=200):
            self.assertEqual(await self.state(self.a), self.first)
            self.assertEqual(await self.state(self.b), self.second)
            await self.send(self.a, self.first, text=SLOW, status=409)
            answer = await self.send(self.b, self.second, text=FAQ)
            self.assertIn("7", answer["messages"][0]["text"])
            self.assertEqual(answer["messages"][0]["route"], "faq")
            self.assertEqual(answer["messages"][0]["planner_calls"], 0)
            self.assertEqual(await self.state(self.a), self.first)
        for client, question in [(self.a, SLOW), (self.b, FAQ)]:
            self.assertEqual([m["question"] for m in (await self.state(client))["messages"]], [question])

    async def test_shared_cart_change_invalidates_pending_result_and_old_write(self):
        async with self.stalled():
            await self.send(self.b, self.second, "cart", id="p1", qty=1)
            await self.send(self.a, self.first, "cart", id="p1", qty=2, status=409)
        current = await self.state(self.a)
        self.assertFalse(current["messages"])
        self.assertEqual(current["cart"], [{"id": "p1", "qty": 1}])
        await self.send(self.a, current, text=FAQ)

    async def test_clear_is_local_and_can_start_a_new_conversation(self):
        other = await self.send(self.b, self.second, text="退学校那副耳机")
        async with self.stalled():
            cleared = await self.send(self.a, self.first, "clear")
            fresh = await self.send(self.a, cleared, text=FAQ)
        self.assertEqual((await self.state(self.a))["messages"], fresh["messages"])
        self.assertEqual((await self.state(self.b))["revision"], other["revision"])
        resumed = await self.send(self.b, other, text="继续退")
        self.assertEqual(resumed["messages"][-1]["actions"][0]["type"], "refund")

    async def test_reset_supersedes_slow_reply_and_invalidates_old_orders(self):
        self.first = await self.send(self.a, self.first, text="退学校那副耳机")
        async with self.stalled():
            reset = await self.send(self.b, self.second, "reset")
            self.assertNotEqual(reset["orders"], self.first["orders"])
        state = await self.state(self.a)
        self.assertFalse(state["messages"])
        self.assertEqual(state["orders"], reset["orders"])
        self.assertFalse((await self.send(self.a, state, text="继续退"))["messages"][-1]["actions"])

    async def test_older_sessions_expire_and_cannot_replay_a_revision(self):
        with patch("shop.app.MAX_SESSIONS", 2):
            await self.send(self.a, self.second, text="你好", status=409)
            third = self.client()
            await self.state(third)
            await self.send(self.a, self.first, text="你好", status=409)
            await self.send(self.b, self.second, text=FAQ)
            self.assertNotEqual((await self.state(self.a))["revision"], self.first["revision"])

    async def test_planning_error_releases_the_session(self):
        with patch("shop.app.team.reply", side_effect=ValueError("模拟异常")):
            await self.send(self.a, self.first, text=FAQ, status=400)
        self.assertEqual(await self.state(self.a), self.first)
        await self.send(self.a, self.first, text=FAQ)


if __name__ == "__main__":
    unittest.main()
