"""Cross-layer checks for local routing, compact model inputs and clarification."""
import json
from threading import Event, Thread
import unittest

import httpx

from shop.catalog import PRODUCTS
from shop.planner import DeepSeekPlanner
from shop.team import reply


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.state = {"cart": [], "orders": []}
        self.memory = {}

    def ask(self, text, planner=None):
        result = reply(text, self.state, PRODUCTS, self.memory, planner=planner)
        self.memory = result["memory"]
        return result

    def pair(self):
        self.ask("推荐耳机")
        self.ask("有没有更贵一点的")

    def test_shortcuts_keep_context_and_read_live_state(self):
        self.pair()
        before = self.memory.copy()
        calls = []

        def spy(*args):
            calls.append(args)
            return {}

        self.assertEqual(self.ask("请问退货期限是几天？", spy)["route"], "faq")
        self.assertIn("0 件", self.ask("查看购物车", spy)["text"])
        self.state["cart"] = [{"id": "p1", "qty": 2}]
        self.assertIn("2 件", self.ask("查看购物车", spy)["text"])
        self.assertEqual(self.ask("我的快递到哪了？", spy)["route"], "lookup")
        self.assertFalse(calls)
        self.assertEqual(before, self.memory)
        self.assertEqual(self.ask("我要那个橘色的")["products"], ["p6"])

    def test_individual_eligibility_does_not_start_return_or_grab_faq(self):
        self.state["orders"] = [dict(id="A1", place="学校", status="已签收",
            lines=[dict(id="p2", line_id="L1", eligible=False, receipt="returned", qty=1)])]
        r = self.ask("我这单还能退吗", lambda *args: {})
        self.assertEqual(r["route"], "agent")
        self.assertIn("无法申请", r["text"])
        self.assertNotIn("pending", self.memory)
        self.assertNotIn("refund", [a["type"] for a in r["actions"]])
        self.assertEqual(self.ask("退货期限是几天，另外推荐两款耳机")["products"], ["p5", "p2"])

    def test_attribute_conflict_and_clarification(self):
        self.pair()
        r = self.ask("第一款橙色的加购")
        self.assertFalse(r["actions"])
        self.assertIn("珊瑚橙", r["text"])
        self.assertEqual(self.ask("珊瑚橙")["actions"][0]["id"], "p6")
        self.ask("推荐三款耳机")
        two = self.ask("就买白色的")
        self.assertFalse(two["actions"])
        self.assertIn("云朵白", two["text"])
        self.assertIn("燕麦白", two["text"])
        self.ask("怎么下单？")
        self.assertEqual(self.ask("燕麦白")["actions"][0]["id"], "p8")

    def test_rejection_and_missing_batch_never_reuse_an_unrelated_card(self):
        self.ask("推荐耳机")
        self.assertFalse(self.ask("就买上一批白色的")["actions"])
        self.ask("推荐耳机")
        self.assertFalse(self.ask("我不想要那个白色的")["actions"])
        self.assertEqual(self.ask("就买之前那款白色的")["products"], ["p2"])

    def test_relative_ranking_within_cards_and_history_bound(self):
        self.pair()
        r = self.ask("刚刚两款里面续航更久的呢")
        self.assertEqual(r["products"], ["p8"])
        self.assertIn("42 小时", r["text"])
        self.assertEqual(self.ask("算了，还是之前那款白色的吧")["actions"][0]["id"], "p2")
        self.ask("推荐两款头戴式耳机")
        self.assertEqual(self.memory["earlier"], ["p8", "p6"])
        self.assertEqual(self.ask("上一批白色的那款加购")["products"], ["p8"])

    def test_model_context_contains_only_bounded_catalog_fields(self):
        self.pair()
        self.memory["pending"] = {"line_id": "secret-line"}
        seen = []
        def handler(request):
            messages = json.loads(request.content)["messages"]
            seen.append(json.loads(messages[1]["content"])["context"])
            plan = {"roles": ["购物"]} if len(seen) == 1 else {"intent": "add", "budget": None, "rank": 1}
            data = {"message": {"content": json.dumps(plan)}, "finish_reason": "stop"}
            return httpx.Response(200, json={"choices": [data]})
        model = DeepSeekPlanner("fake-token", transport=httpx.MockTransport(handler))
        answer = self.ask("就买这个橙色的", model)
        self.assertEqual(answer["products"], ["p6"])
        self.assertNotIn("candidates", seen[0])
        self.assertNotIn("secret-line", str(seen))
        self.assertEqual([p["name"] for p in seen[1]["candidates"]], ["Mellow", "Loop Fit"])
        self.assertEqual(seen[1]["candidates"][1]["color"], "珊瑚橙")
        self.assertEqual(set(seen[1]["candidates"][1]), {"name","color","kind","price","battery","weight","anc"})
        with self.assertRaises(ValueError):
            model("购物", "测试", {"candidates": [{**seen[1]["candidates"][0], "order": "private"}]})
        self.assertEqual(len(seen), 2)

    def test_saturated_planner_falls_back_then_releases_slot(self):
        busy, release = Event(), Event()
        calls = []
        def blocked(request):
            calls.append(1)
            busy.set()
            release.wait(4)
            return httpx.Response(200, json={"choices": [
                {"finish_reason": "stop", "message": {"content": '{"roles":[]}'}}]})
        model = DeepSeekPlanner("fake-token", transport=httpx.MockTransport(blocked), max_in_flight=1)
        first = Thread(target=model, args=("主控", "先来", {}))
        first.start()
        try:
            self.assertTrue(busy.wait(2))
            r = self.ask("推荐耳机", model)
            self.assertEqual(r["products"], ["p5","p2"])
            self.assertTrue(all(step["source"] == "fallback" for step in r["steps"]))
            self.assertEqual(len(calls), 1)
            self.assertEqual(self.ask("你好", model)["planner_calls"], 0)
        finally:
            release.set()
            first.join(5)
        self.assertEqual(model("主控", "再来", {}), {"roles":[]})
