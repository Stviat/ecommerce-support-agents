"""Customer-facing recommendation regressions on the shop's real demo catalog."""
import unittest

from shop.catalog import PRODUCTS
from shop.team import reply


CATALOG = {p["id"]: p for p in PRODUCTS}
ABOVE = "给我推荐两款500元以上的耳机"
LONG = "我要一个续航长一点的耳机"


class Recommendations(unittest.TestCase):
    def setUp(self):
        self.state = {"cart": [], "orders": []}
        self.memory = {}

    def ask(self, text, **kwargs):
        response = reply(text, self.state, PRODUCTS, self.memory, **kwargs)
        self.memory = response["memory"]
        return response

    def test_more_expensive_refers_to_previous_headphones(self):
        initial = self.ask("推荐耳机")["products"]
        self.assertTrue(initial)
        self.assertTrue(all(CATALOG[i]["kind"] != "音箱" for i in initial))
        ceiling = max(CATALOG[i]["price"] for i in initial)
        offers = self.ask("我要更贵一点的")["products"]
        candidates = sorted(p["price"] for p in PRODUCTS if p["kind"] != "音箱" and p["price"] > ceiling)
        self.assertTrue(offers)
        self.assertTrue(all(CATALOG[i]["kind"] != "音箱" for i in offers))
        self.assertEqual([CATALOG[i]["price"] for i in offers], candidates[:len(offers)])

    def test_not_enough_at_or_above_floor(self):
        result = self.ask(ABOVE)
        self.assertEqual(result["products"], ["p4"])
        self.assertIn("Aero Max", result["text"])
        self.assertRegex(result["text"], r"(只|仅|就).{0,12}[一1]\s*款")

    def test_user_floor_overrides_incorrect_model_ceiling(self):
        def wrong(role, text, context):
            return {"roles": ["购物"]} if role == "主控" else {"intent": "recommend", "budget": 500}
        self.assertEqual(self.ask(ABOVE, planner=wrong)["products"], ["p4"])

    def test_one_longest_battery(self):
        result = self.ask(LONG)
        self.assertEqual(result["products"], ["p4"])
        self.assertRegex(result["text"], r"60\s*(?:小时|[hH])")

    def test_named_reference_and_lower_price_keep_category(self):
        self.ask("推荐耳机")
        self.assertEqual(self.ask("比 Mono Pro 便宜一点")["products"], ["p9", "p6"])
        self.assertEqual(self.ask("哪款更便宜")["products"], ["p9", "p6"])
        self.assertEqual(self.ask("再便宜一点的")["products"], ["p8", "p2"])

    def test_planner_preference_and_count(self):
        def plan(role, text, context):
            return {"roles": ["购物"]} if role == "主控" else {
                "intent": "recommend", "preference": "battery", "min_price": 350, "budget": 500, "count": 1}
        self.assertEqual(self.ask("帮我挑选耳机", planner=plan)["products"], ["p1"])

    def test_price_limits_inclusive_and_exclusive(self):
        for request, expected in [
            ("推荐459元以上的耳机", ["p1", "p4"]),
            ("推荐比459元贵的耳机", ["p4"]),
            ("推荐不超过269元的耳机", ["p5"]),
            ("推荐低于329元的耳机", ["p5"]),
            ("推荐329到359元的耳机", ["p2", "p8"]),
        ]:
            with self.subTest(request=request):
                self.memory = {}
                self.assertCountEqual(self.ask(request)["products"], expected)

    def test_empty_results_do_not_relax_requirements(self):
        self.ask("推荐耳机")
        result = self.ask("推荐高于799元的耳机")
        self.assertEqual(result["products"], [])
        self.assertRegex(result["text"], r"没有|暂无|没找到|无符合|未找到")

    def test_battery_question_is_not_a_shopping_request(self):
        result = self.ask("这款耳机续航多长？", focus="p2")
        self.assertEqual(result["products"], ["p2"])
        self.assertRegex(result["text"], r"32\s*(?:小时|[hH])")
        self.assertFalse(result["actions"])

    def test_shopping_followups_preserve_pending_return(self):
        self.state["orders"] = [
            dict(id="A1", place="学校", status="已签收", date="2026-12-14", total=459,
                 lines=[dict(id="p1", qty=1, line_id="L1", eligible=True, receipt=None)])
        ]
        self.ask("帮我退学校那副耳机")
        self.ask("推荐耳机")
        self.assertTrue(self.ask("我要更贵一点的")["products"])
        self.assertEqual(self.ask(ABOVE)["products"], ["p4"])
        self.assertEqual(self.ask(LONG)["products"], ["p4"])
        actions = self.ask("之前那个继续退")["actions"]
        self.assertEqual([(a["type"], a["id"]) for a in actions], [("refund", "L1")])
