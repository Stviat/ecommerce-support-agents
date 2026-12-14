"""Black-box checks for references to products across conversational turns."""
import unittest

from shop.catalog import PRODUCTS
from shop.team import reply


def wrong_rank(role, text, context):
    if role == "主控":
        return {"roles": ["购物"]}
    if role == "购物":
        return {"intent": "add", "rank": 1, "budget": None}
    return {}


class ProductReferences(unittest.TestCase):
    def setUp(self):
        self.state = {"orders": [], "cart": []}
        self.memory = {}

    def ask(self, text, **kwargs):
        result = reply(text, self.state, PRODUCTS, self.memory, **kwargs)
        self.memory = result["memory"]
        return result

    def pair(self):
        self.memory = {}
        self.assertEqual(self.ask("推荐耳机")["products"], ["p5", "p2"])
        self.assertEqual(self.ask("有没有更贵一点的")["products"], ["p8", "p6"])

    def actions(self, text, **kwargs):
        return [(a["type"], a["id"]) for a in self.ask(text, **kwargs)["actions"]]

    def test_screenshot_conversation(self):
        self.pair()
        self.assertEqual(self.actions("可以，就买这个橙色的"), [("add", "p6")])
        self.assertEqual(self.actions("要这个珊瑚橙的"), [("add", "p6")])

    def test_full_color_is_enough_on_first_try(self):
        for phrase in ("就要这个珊瑚橙的", "要这个珊瑚橙的"):
            with self.subTest(phrase=phrase):
                self.pair()
                self.assertEqual(self.actions(phrase), [("add", "p6")])

    def test_select_from_pair_by_type_price_or_comparison(self):
        for phrase, target in [("就买开放式那款", "p6"), ("就买359元那款", "p8"),
                               ("就买较贵的那款", "p6"), ("就买续航更久的那款", "p8")]:
            with self.subTest(phrase=phrase):
                self.pair()
                self.assertEqual(self.actions(phrase), [("add", target)])

    def test_previous_pair_has_its_own_white_headphones(self):
        self.pair()
        self.assertEqual(self.actions("就买之前那款白色的"), [("add", "p2")])

    def test_model_rank_does_not_override_user_color(self):
        self.pair()
        self.assertEqual(self.actions("可以，就买这个橙色的", planner=wrong_rank), [("add", "p6")])

    def test_unknown_color_does_not_reuse_last_subject(self):
        self.pair()
        self.ask("看看第一款")
        self.assertFalse(self.actions("就买这个红色的"))

    def test_ambiguous_white_does_not_guess(self):
        result = self.ask("推荐三款耳机")
        self.assertTrue({"p2", "p8"}.issubset(result["products"]))
        self.assertFalse(self.actions("就买白色的那款"))

    def test_question_and_negation_do_not_add(self):
        self.pair()
        result = self.ask("橙色那款续航多久？")
        self.assertFalse(result["actions"])
        self.assertRegex(result["text"], r"35\s*(小时|[hH])")
        self.assertFalse(self.actions("不要买这个橙色的", planner=wrong_rank))

    def test_policy_keeps_reference(self):
        self.pair()
        self.assertIn("退货", self.ask("退货政策是什么？")["text"])
        self.assertEqual(self.actions("就要这个橙色的"), [("add", "p6")])

    def test_pending_return_and_new_purchase_stay_separate(self):
        self.state["orders"] = [
            dict(id="A1", place="学校", date="2026-12-14", status="已签收", total=459,
                 lines=[dict(id="p1", qty=1, line_id="L1", eligible=True, receipt=None)])
        ]
        self.ask("帮我退学校那副耳机")
        self.ask("推荐耳机")
        self.ask("有没有更贵一点的")
        self.assertEqual(self.actions("就买这个珊瑚橙的"), [("add", "p6")])
        self.assertEqual(self.actions("之前那副继续退"), [("refund", "L1")])
