"""Conversation-level checks for changing scope without losing shopping constraints."""
from copy import deepcopy
import unittest

from shop.catalog import PRODUCTS
from shop.team import reply
from shop.test_team import STATE


def plan(role, text, context):
    if role == "主控":
        return {"roles": ["售后", "购物"] if "退" in text else ["购物"]}
    if role == "售后":
        return {"intent": "return", "place": "家里" if "家里" in text else ""}
    if role == "咨询":
        return {"topic": "features", "kind": "音箱" if "音箱" in text else "", "anc": False}
    return {"intent": "add" if "就要这个" in text else "recommend", "rank": None,
            "budget": None, "preference": "lower" if "不要太高" in text else None}


class CategoryChanges(unittest.TestCase):
    def setUp(self):
        self.memory = {}
        self.state = deepcopy(STATE)

    def ask(self, text, planner=None, actions=()):
        result = reply(text, self.state, PRODUCTS, self.memory, planner=planner)
        self.memory = result["memory"]
        self.assertEqual(self.state, STATE)
        self.assertCountEqual([(a["type"], a["id"]) for a in result["actions"]], actions)
        return result["products"]

    def test_mixed_shopping_and_return(self):
        for planner in (None, plan):
            with self.subTest(planner=planner):
                self.memory = {}
                self.assertEqual(self.ask("我喜欢蓝色耳机，给我推荐一个蓝色的", planner), ["p5"])
                self.assertEqual(self.ask("有没有更贵一点的", planner), ["p4"])
                self.ask("就要这个，然后帮我把之前买的耳机退了", planner, [("add", "p4")])
                self.assertCountEqual(self.memory.get("pending", {}).get("candidates", []), ["LT1", "LT2"])
                items = self.ask("再帮我挑一个绿色耳机，送到家里那个帮我把他退了，然后绿耳机的价格不要太高",
                                 planner, [("refund", "LT1")])
                self.assertEqual(items, [])
                self.assertEqual(self.ask("那不只是耳机了，音箱也行", planner), ["p3"])
                self.assertEqual(self.memory["filters"]["colors"], ["绿"])
                self.assertEqual(self.memory["filters"]["count"], 1)
                self.assertEqual(self.memory.get("pending", {}).get("line_id"), "LT1")

    def test_expanding_keeps_both_categories(self):
        self.assertEqual(self.ask("推荐两款黑色耳机"), ["p1"])
        self.assertCountEqual(self.ask("音箱也行"), ["p1", "p7"])

    def test_replacing_keeps_color_and_only_the_new_category(self):
        self.ask("推荐两款黑色耳机")
        self.assertEqual(self.ask("换成音箱吧"), ["p7"])

    def test_expanding_keeps_explicit_budget_until_cleared(self):
        self.ask("推荐一款200元以内的绿色耳机")
        self.assertEqual(self.ask("音箱也可以"), [])
        self.assertEqual(self.ask("预算不限了"), ["p3"])

    def test_new_topic_or_restart_drops_old_constraints(self):
        for text in ("我想看看音箱", "算了，重新给我推荐几款音箱"):
            with self.subTest(text=text):
                self.memory = {}
                self.ask("推荐一款200元以内的绿色耳机")
                self.assertEqual(self.ask(text), ["p3", "p7"])

    def test_price_negation_does_not_exclude_green(self):
        self.assertEqual(self.ask("推荐一款绿色音箱价格不要太高"), ["p3"])
        self.assertEqual(self.ask("不要绿色的"), ["p7"])

    def test_low_price_preference_supersedes_old_relative_price(self):
        self.ask("推荐一个蓝色耳机")
        self.ask("有没有更贵一点的")
        self.assertEqual(self.ask("蓝色耳机的价格不要太高"), ["p5"])

    def test_scope_of_negation_without_punctuation(self):
        self.assertEqual(self.ask("推荐一个绿色音箱不要太贵"), ["p3"])
        self.assertEqual(self.ask("推荐一个耳机不要蓝色"), ["p2"])
        self.assertEqual(self.memory["filters"]["excluded"], ["蓝"])
        self.assertEqual(self.ask("也可以看看音箱"), ["p3"])
        self.assertEqual(self.ask("音箱不要了"), ["p2"])

    def test_budget_and_price_ranking_are_independent_of_model_guess(self):
        def guessed(role, text, context):
            if role == "购物":
                return {"intent": "recommend", "budget": 799, "preference": "lower",
                        "clear": ["price"], "count": 2}
            return plan(role, text, context)

        self.ask("推荐一款200元以内的绿色耳机")
        self.assertFalse(self.ask("价格不要太高", guessed))
        self.assertFalse(self.ask("音响也行", guessed))
        filters = self.memory["filters"]
        self.assertEqual((filters["budget"], filters["count"], filters["sort"]), (200, 1, "price"))
        self.assertIsNone(filters["anchor"])
        self.assertEqual(self.ask("预算改成250元"), ["p3"])

    def test_headphone_only_filters_do_not_hide_speakers(self):
        self.ask("推荐两款入耳式降噪耳机")
        self.assertEqual(self.ask("音箱也行"), ["p3", "p5"])
        self.assertEqual(self.ask("只看耳机"), ["p5", "p2"])
        self.assertEqual(self.ask("换成音箱吧"), ["p3", "p7"])
        self.assertFalse(self.memory["filters"]["kind"])
        self.assertIsNone(self.memory["filters"]["anc"])

    def test_numerical_price_limit_is_not_color_negation(self):
        self.assertFalse(self.ask("推荐一款绿色耳机价格不要高于200元"))
        self.assertFalse(self.ask("音箱也行"))
        self.assertEqual(self.ask("价格不要超过239元"), ["p3"])
        self.assertEqual(self.memory["filters"]["colors"], ["绿"])
