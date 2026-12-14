"""Browser favorites are read-only hints until a specific, current offer is clicked."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

from shop.app import create_app


ASK = "帮我把我喜欢的两件加入购物车"
LIKES = ["p3", "p6"]


class FavoriteAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app(Path(folder.name) / "favorites.db")
        self.client = self.new_client()
        self.initial = await self.read()
        self.assertTrue(self.initial["favorites_enabled"])

    def new_client(self):
        client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://localhost:8771")
        self.addAsyncCleanup(client.aclose)
        return client

    async def read(self, client=None):
        return (await (client or self.client).get("/api/state")).raise_for_status().json()

    async def send(self, state, op="chat", *, client=None, status=200, **fields):
        result = await (client or self.client).post("/api/command", json={
            "revision": state["revision"], "op": op, **fields})
        self.assertEqual(result.status_code, status, result.text)
        payload = result.json()
        payload.pop("notice", None)  # This transient toast is absent from GET /api/state.
        return payload

    async def propose(self, state, client=None):
        state = await self.send(state, text=ASK, favorites=LIKES, client=client)
        msg = state["messages"][-1]
        self.assertCountEqual(msg["favorite_ids"], LIKES)
        self.assertCountEqual(msg["products"], LIKES)
        self.assertEqual([a["type"] for a in msg["actions"]], ["add_favorites"])
        token = msg["actions"][0]["id"]
        self.assertTrue(token)
        return state, token

    async def test_two_hearts_produce_one_confirmation_even_after_single_recommendation(self):
        state = await self.send(self.initial, text="推荐一款绿色音箱")
        self.assertEqual(state["messages"][-1]["products"], ["p3"])
        state, token = await self.propose(state)
        self.assertFalse(state["cart"])
        self.assertIn("628", state["messages"][-1]["text"])
        result = await self.send(state, "add_favorites", id=token, favorites=LIKES[::-1])
        self.assertCountEqual(result["cart"], [{"id": i, "qty": 1} for i in LIKES])
        self.assertEqual(result["orders"], self.initial["orders"])
        self.assertFalse(result["messages"][-1]["actions"])
        self.assertIn("已加入购物车", result["messages"][-1]["favorite_status"])
        for outdated in (state, result):
            await self.send(outdated, "add_favorites", id=token, favorites=LIKES, status=409)
        self.assertEqual((await self.read())["cart"], result["cart"])

    async def test_empty_and_malformed_favorites_never_use_the_last_card(self):
        state = await self.send(self.initial, text="推荐一款绿色音箱")
        state = await self.send(state, text=ASK, favorites=[])
        self.assertFalse(any(a["type"] in ("add", "add_favorites") for a in state["messages"][-1]["actions"]))
        await self.send(state, "add_favorites", favorites=LIKES, status=409)
        for ids in (["p3", "p3"], ["p3", "p99"], [3], "p3", None):
            await self.send(state, text=ASK, favorites=ids, status=422)
        self.assertEqual(await self.read(), state)

    async def test_changed_favorites_require_new_offer(self):
        state, token = await self.propose(self.initial)
        await self.send(state, "add_favorites", id=token, favorites=["p3", "p2"], status=409)
        current = await self.read()
        self.assertFalse(current["messages"][-1]["actions"])
        await self.send(current, "add_favorites", id=token, favorites=LIKES, status=409)
        self.assertFalse((await self.read())["cart"])

    async def test_tokens_do_not_cross_browsers_or_survive_a_cart_change(self):
        state, token = await self.propose(self.initial)
        other = self.new_client()
        blank = await self.read(other)
        self.assertFalse(blank["messages"])
        second, other_token = await self.propose(blank, other)
        self.assertNotEqual(token, other_token)
        await self.send(second, "add_favorites", client=other, id=token, favorites=LIKES, status=409)
        await self.send(second, "cart", client=other, id="p3", qty=2)
        current = await self.read()
        self.assertFalse(current["messages"][-1]["actions"])
        self.assertNotEqual(state["revision"], current["revision"])
        await self.send(current, "add_favorites", id=token, favorites=LIKES, status=409)
        fresh, token = await self.propose(current)
        added = await self.send(fresh, "add_favorites", id=token, favorites=LIKES)
        self.assertCountEqual(added["cart"], [{"id": "p3", "qty": 3}, {"id": "p6", "qty": 1}])

    async def test_new_message_retires_suggestion_even_if_the_cart_did_not_change(self):
        state, token = await self.propose(self.initial)
        newer = await self.send(state, text="你好")
        await self.send(newer, "add_favorites", id=token, favorites=LIKES, status=409)
        self.assertFalse((await self.read())["cart"])

    async def fake_proposal(self, state, products, status=200):
        # Exercise the API boundary independently of the shopping agent's own safeguards.
        reply = dict(actions=[dict(type="add_favorites", id="untrusted", label="确认")],
                     products=products, memory={}, text="待确认", steps=[])
        with patch("shop.app.team.reply", return_value=reply):
            return await self.send(state, text=ASK, favorites=LIKES, status=status)

    async def test_only_the_server_validated_subset_is_added(self):
        for items in ([], ["p1"], ["p3", "p3"]):
            await self.fake_proposal(self.initial, items, status=400)
        self.assertEqual(await self.read(), self.initial)
        state = await self.fake_proposal(self.initial, ["p6"])
        token = state["messages"][-1]["actions"][0]["id"]
        self.assertNotEqual(token, "untrusted")
        added = await self.send(state, "add_favorites", id=token, favorites=LIKES)
        self.assertEqual(added["cart"], [{"id": "p6", "qty": 1}])

    async def test_cart_limit_rolls_back_entire_addition(self):
        full = await self.send(self.initial, "cart", id="p6", qty=9)
        state = await self.fake_proposal(full, LIKES)
        token = state["messages"][-1]["actions"][0]["id"]
        await self.send(state, "add_favorites", id=token, favorites=LIKES, status=400)
        self.assertEqual(await self.read(), state)
