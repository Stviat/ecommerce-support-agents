"""Offline integration from the browser's HTTP contract down to SQLite."""
import sqlite3
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from httpx import ASGITransport, AsyncClient

from policy import Item
from return_store import ReturnStore
from shop.app import create_app
from shop.catalog import PRODUCTS


class ShopFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "shop.db"
        self.client = AsyncClient(transport=ASGITransport(app=create_app(self.path)),
                                  base_url="http://127.0.0.1:8140",
                                  headers={"Origin": "http://127.0.0.1:8140"})
        self.addAsyncCleanup(self.client.aclose)
        self.state = await self.read()
        self.assertFalse(self.state["online"])

    async def read(self):
        return (await self.client.get("/api/state")).raise_for_status().json()

    async def send(self, op, *, expected=200, revision=None, **params):
        current = self.state["revision"]
        body = {"op": op, "revision": revision or current, **params}
        result = await self.client.post("/api/command", json=body)
        self.assertEqual(result.status_code, expected, result.text)
        if expected == 200:
            self.state = result.json()
            self.assertNotEqual(current, self.state["revision"])
        return result.json()

    async def say(self, text):
        await self.send("chat", text=text)
        return self.state["messages"][-1]

    def applications(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT item_id,number FROM applications").fetchall()

    async def test_three_turn_shopping_and_return_are_proposals_until_clicked(self):
        self.assertEqual(self.state["products"], PRODUCTS)
        before = self.state["orders"]
        school = next(o for o in before if o["place"] == "学校")["lines"][0]["line_id"]
        first = await self.say("帮我退之前的耳机，再推荐两款500元以内的降噪耳机")
        self.assertEqual([s["role"] for s in first["steps"]], ["主控", "售后", "咨询", "购物"])
        self.assertEqual(first["products"], ["p5", "p2"])
        self.assertIn("学校", first["text"])
        self.assertIn("家里", first["text"])
        self.assertFalse(first["actions"])
        second = await self.say("学校那副")
        self.assertEqual(second["actions"][0]["id"], school)
        third = await self.say("第二款加入购物车，之前那个继续退")
        actions = {a["type"]: a["id"] for a in third["actions"]}
        self.assertEqual(actions, {"refund": school, "add": first["products"][1]})
        self.assertEqual(self.state["cart"], [])
        self.assertEqual(self.state["orders"], before)
        self.assertEqual(self.applications(), [])
        await self.send("cart", id=actions["add"], qty=1)
        self.assertEqual(self.state["cart"], [{"id": "p2", "qty": 1}])
        self.assertEqual(self.applications(), [])
        old = self.state["revision"]
        await self.send("refund", id=actions["refund"])
        line, number = self.applications()[0]
        self.assertEqual(line, school)
        self.assertIn(number[:10].upper(), self.state["notice"])
        await self.send("refund", id=school, revision=old, expected=409)
        await self.send("refund", id=school)
        self.assertEqual(self.applications(), [(school, number)])
        self.assertEqual(self.state["orders"][1]["lines"][0]["receipt"], number)
        self.assertTrue(self.state["orders"][2]["lines"][0]["eligible"])

    async def test_switching_delivery_invalidates_previous_revision(self):
        first = await self.say("把学校那副耳机退掉")
        old = self.state["revision"]
        target = (await self.say("改退家里那副"))["actions"][0]["id"]
        self.assertNotEqual(first["actions"][0]["id"], target)
        await self.send("refund", revision=old, id=first["actions"][0]["id"], expected=409)
        self.assertEqual(self.applications(), [])
        await self.send("refund", id=target)
        self.assertEqual([line for line, _ in self.applications()], [target])

    async def test_checkout_receive_and_return(self):
        await self.send("cart", id="p3", qty=2)
        await self.send("cart", id="p1", qty=1)
        await self.send("cart", id="p1", qty=0)
        await self.send("checkout", expected=400)
        old = self.state["revision"]
        await self.send("checkout", place="家里")
        await self.send("checkout", revision=old, place="家里", expected=409)
        await self.send("checkout", place="家里", expected=400)
        self.assertEqual(len(self.state["orders"]), 4)
        self.assertFalse(self.state["cart"])
        order = self.state["orders"][0]
        self.assertEqual((order["status"], order["total"]), ("运输中", 478))
        line = order["lines"][0]
        self.assertEqual(line["qty"], 2)
        await self.send("refund", id=line["line_id"], expected=400)
        self.assertIn(order["id"], (await self.say("我的物流到哪了"))["text"])
        await self.send("receive", id=order["id"])
        self.assertTrue(self.state["orders"][0]["lines"][0]["eligible"])
        suggestion = await self.say("我要退订单" + order["id"])
        self.assertEqual(suggestion["actions"][0]["id"], line["line_id"])
        await self.send("refund", id=line["line_id"])
        self.assertEqual((await self.read())["orders"][0]["status"], "已退货")

    async def test_clear_chat_preserves_business_state_reset_invalidates_line_ids(self):
        line = (await self.say("退学校那副耳机"))["actions"][0]["id"]
        await self.send("cart", id="p8", qty=1)
        await self.send("clear")
        self.assertEqual(self.state["messages"], [])
        self.assertEqual(len(self.state["cart"]), 1)
        self.assertFalse((await self.say("继续退"))["actions"])
        await self.send("refund", id=line)
        await self.send("reset")
        self.assertFalse(self.state["messages"] or self.state["cart"] or self.applications())
        self.assertEqual(len(self.state["orders"]), 3)
        await self.send("refund", id=line, expected=400)

    async def test_separate_owner_receipt_not_exposed_even_for_matching_line_id(self):
        # A fixed demo account, not a login system. Test the existing ownership boundary.
        line = self.state["orders"][1]["lines"][0]["line_id"]
        other = ReturnStore(self.path, user_id="another-account", today=date.today)
        tid = other.create([Item(line, "黑", "今天", "学校", True, date.today().isoformat())])
        selection = other.check(tid)
        receipt = other.submit(selection, other.confirm(selection))
        self.assertEqual(await self.read(), self.state)
        await self.send("refund", id=tid, expected=400)
        await self.send("refund", id=receipt.number, expected=400)
        await self.send("refund", id=line, user_id="another-account", expected=422)
        await self.send("refund", id=line)
        self.assertNotIn(receipt.number, str(self.state))
        self.assertEqual(len(self.applications()), 2)
        await self.send("reset")
        self.assertEqual(self.applications(), [(line, receipt.number)])

    async def test_invalid_messages_quantity_and_origin_do_not_mutate_state(self):
        await self.send("chat", text=" ", expected=400)
        await self.send("chat", text="啊" * 501, expected=422)
        await self.send("cart", id="p1", qty=True, expected=422)
        await self.send("cart", id="p1", qty=10, expected=400)
        await self.send("receive", id="SY-invalid", expected=400)
        response = await self.client.post("/api/command", headers={"Origin": "http://example.org"},
            json=dict(op="cart", id="p1", qty=1, revision=self.state["revision"]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(await self.read(), self.state)


if __name__ == "__main__":
    unittest.main()
