"""All model requests are intercepted by MockTransport."""
import json
import unittest

import httpx

from shop.planner import DeepSeekPlanner
from shop.team import SCHEMA, reply


def response(data, reason="stop"):
    content = data if isinstance(data, str) else json.dumps(data)
    return httpx.Response(200, json={"choices": [{"finish_reason": reason, "message": {"content": content}}]})


class PlannerTests(unittest.TestCase):
    def planner(self, handler):
        return DeepSeekPlanner("sample-token", transport=httpx.MockTransport(handler))

    def test_role_plans_handoff_once_and_no_writes(self):
        plans = [{"roles": ["售后", "咨询", "购物"]}, {"intent": "return", "place": ""},
                 {"topic": "features", "anc": True, "kind": "头戴式"},
                 {"intent": "recommend", "rank": None, "budget": 450}]
        bodies = []

        def handler(request):
            self.assertEqual(str(request.url), "https://api.deepseek.com/chat/completions")
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.headers["Authorization"], "Bearer sample-token")
            body = json.loads(request.content)
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertEqual(body["model"], "deepseek-flash")
            self.assertEqual(body["thinking"], {"type": "disabled"})
            bodies.append(body)
            return response(plans[len(bodies) - 1])

        products = [dict(id=i, name=i, kind="头戴式", price=350, anc=True, tags=[], weight=150, battery=8)
                    for i in ("p1", "p2")]
        state = {"cart": [], "orders": [dict(id="private-order", place="学校", date="2026-12-12",
                 status="已签收", lines=[dict(id="p1", line_id="private-line", qty=1, eligible=True)])]}
        result = reply("帮我退耳机，再推荐两款降噪耳机", state, products, {}, planner=self.planner(handler))
        self.assertEqual(len(bodies), 4)
        self.assertEqual(result["products"], ["p2"])
        for role, body in zip(("主控", "售后", "咨询", "购物"), bodies):
            self.assertIn(SCHEMA[role], body["messages"][0]["content"])
            self.assertNotIn("private-", str(body))
        self.assertNotIn("离线接管", str(result))
        handoff = json.loads(bodies[-1]["messages"][1]["content"])["context"]
        self.assertTrue(handoff["replacing"] and handoff["anc"])
        self.assertEqual(state["cart"], [])
        self.assertTrue(state["orders"][0]["lines"][0]["eligible"])

    def test_context_isolation_and_masked_identifiers(self):
        captured = []

        def handler(request):
            captured.append(json.loads(request.content)["messages"])
            return response({"roles": []})

        text = "查SY261214ABCD3333、L0AA03BC1112222、" + "A" * 32 + " sample-token " + "sk-" + "x" * 10
        self.planner(handler)("主控", text, dict(has_focus=True, suggestions=2, history="private"))
        data = json.loads(captured[0][1]["content"])
        self.assertEqual(data["context"], {"suggestions": 2})
        self.assertEqual(data["text"].count("[已隐藏]"), 5)

    def test_price_context_and_recommendation_fields(self):
        plan = {"intent": "recommend", "budget": None, "rank": None, "min_price": 500,
                "preference": "battery", "count": 2}
        def handler(request):
            messages = json.loads(request.content)["messages"]
            self.assertEqual(json.loads(messages[1]["content"])["context"],
                             {"previous_min_price": 269, "previous_max_price": 329})
            return response(plan)

        self.assertEqual(self.planner(handler)("购物", "两款五百元以上长续航的",
                         dict(previous_min_price=269, previous_max_price=329, history="private")), plan)

    def test_only_shopping_and_consultation_receive_validated_filters(self):
        seen = []
        plans = [{"roles": ["购物"]}, {"intent": "orders", "place": ""},
                 {"topic": "features", "anc": False, "kind": ""},
                 {"intent": "recommend", "budget": None, "rank": None, "clear": ["color"]}]

        def handler(request):
            body = json.loads(request.content)["messages"][1]["content"]
            seen.append(json.loads(body)["context"])
            return response(plans[len(seen) - 1])

        planner = self.planner(handler)
        self.addCleanup(planner.close)
        filters = {"category": "耳机", "colors": ["蓝"], "count": 1, "budget": 500}
        for role in ("主控", "售后", "咨询", "购物"):
            planner(role, "颜色不限", dict(filters=filters, history="private"))
        self.assertEqual(seen, [{}, {}, {"filters": filters}, {"filters": filters}])
        for extra in ({"history": "private"}, {"count": True}, {"colors": ["invalid-id"]}):
            with self.assertRaises(ValueError):
                planner("购物", "继续", {"filters": {**filters, **extra}})
        self.assertEqual(len(seen), 4)

    def test_reject_bad_roles_values_and_duplicate_fields(self):
        for role, value in (
            ("主控", {"roles": ["管理员"]}), ("主控", {"roles": ["购物", "购物"]}),
            ("主控", '{"roles":["咨询"],"roles":[]}'), ("主控", "[]"), ("主控", "{"),
            ("购物", {"intent": "add", "budget": True, "rank": 2}),
            ("购物", {"intent": "add", "budget": 250, "rank": 0}),
            ("购物", {"intent": "add", "budget": 250}),
            ("购物", {"intent": "recommend", "rank": None, "budget": None, "min_price": -2}),
            ("购物", {"intent": "recommend", "rank": None, "budget": None, "count": 10}),
            ("购物", {"intent": "recommend", "rank": None, "budget": None, "preference": "other"}),
            ("咨询", {"topic": "spec", "anc": 1, "kind": ""}),
            ("咨询", {"topic": "ad", "anc": True, "kind": "其它"}),
            ("售后", {"intent": "return", "place": "学校", "line_id": "L3"}),
            ("售后", {"intent": "submit", "place": ""}),
        ):
            with self.subTest(role=role, value=value), self.assertRaises(ValueError):
                self.planner(lambda r: response(value))(role, "测试", {})

    def test_failures_are_redacted_and_not_retried(self):
        def timeout(request):
            raise httpx.ReadTimeout("private")

        for handler in (timeout, lambda r: httpx.Response(401, text="private"),
                        lambda r: httpx.Response(302, headers={"Location": "https://example.org/"}),
                        lambda r: response({"roles": []}, reason="length")):
            urls = []

            def counted(request):
                urls.append(request.url)
                return handler(request)

            with self.subTest(handler=handler), self.assertRaises(ValueError) as error:
                self.planner(counted)("主控", "测试", {})
            self.assertEqual(len(urls), 1)
            self.assertNotIn("private", str(error.exception))
            self.assertNotIn("sample-token", str(error.exception))

    def test_no_request_for_bad_inputs_and_offline_fallback(self):
        planner = self.planner(lambda r: self.fail("Unexpected request"))
        with self.assertRaises(ValueError):
            planner("下单", "测试", {})
        with self.assertRaises(ValueError):
            planner("主控", "测试", {"schema": "额外指令"})
        with self.assertRaises(ValueError):
            DeepSeekPlanner(" ")
        result = reply("想听听适合我的耳机推荐", {"orders": [], "cart": []}, [], {},
                       planner=self.planner(lambda r: httpx.Response(503)))
        self.assertIn("离线接管", result["steps"][0]["detail"])


if __name__ == "__main__":
    unittest.main()
