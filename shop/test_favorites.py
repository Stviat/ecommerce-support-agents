"""Favorites are a live browser selection, independent of the last recommendation."""
from copy import deepcopy
import unittest
from unittest.mock import Mock

from shop.catalog import PRODUCTS
from shop.team import reply
from shop.test_team import STATE


PAIR = ("p3", "p6")
ADD_PAIR = "帮我把我喜欢的两件加入购物车"


class FavoriteConversations(unittest.TestCase):
    def setUp(self):
        self.memory = {}
        self.state = deepcopy(STATE)

    def ask(self, text, favorites=PAIR, **kwargs):
        before = deepcopy(self.memory)
        result = reply(text, self.state, PRODUCTS, self.memory, favorites=list(favorites), **kwargs)
        self.assertEqual(self.state, STATE)
        self.assertEqual(self.memory, before)
        self.memory = result["memory"]
        return result

    def assert_preview(self, result, expected):
        self.assertCountEqual(result["products"], expected)
        self.assertEqual([a["type"] for a in result["actions"]], ["add_favorites"])

    def assert_no_add(self, result):
        self.assertFalse({"add", "add_favorites", "checkout"} & {a["type"] for a in result["actions"]})

    def test_liked_pair_overrides_last_card_and_preserves_pending_return(self):
        self.ask("帮我退家里那副耳机")
        pending = deepcopy(self.memory["pending"])
        self.ask("帮我挑一个绿色耳机，价格不要太高")
        self.assertEqual(self.ask("那不只是耳机了，音箱也行")["products"], ["p3"])
        planner = Mock(side_effect=AssertionError("favorites should be resolved locally"))
        result = self.ask(ADD_PAIR, planner=planner)
        self.assert_preview(result, PAIR)
        self.assertIn("628", result["text"])
        self.assertEqual(result["planner_calls"], 0)
        planner.assert_not_called()
        self.assertEqual(self.memory["pending"], pending)

    def test_no_favorites_does_not_fall_back_to_last_card(self):
        self.ask("推荐一个绿色音箱", favorites=[])
        result = self.ask(ADD_PAIR, favorites=[])
        self.assert_no_add(result)
        self.assertFalse(result["products"])

    def test_one_favorite_cannot_satisfy_two_distinct_items(self):
        result = self.ask(ADD_PAIR, favorites=["p3"])
        self.assert_no_add(result)
        self.assertTrue(set(result["products"]) <= {"p3"})

    def test_more_than_two_requires_clarification(self):
        favorites = ["p2", *PAIR]
        result = self.ask(ADD_PAIR, favorites=favorites)
        self.assert_no_add(result)
        self.assertTrue(set(result["products"]) <= set(favorites))

    def test_explicit_all_includes_every_favorite(self):
        favorites = ["p2", *PAIR]
        result = self.ask("把我收藏的商品全部加入购物车", favorites=favorites)
        self.assert_preview(result, favorites)

    def test_negated_add_does_not_offer_a_purchase(self):
        self.ask(ADD_PAIR)
        self.assert_no_add(self.ask("先不要把我喜欢的两件加入购物车"))

    def test_list_is_read_only_and_uses_the_latest_snapshot(self):
        result = self.ask("查看我的收藏")
        self.assertCountEqual(result["products"], PAIR)
        self.assert_no_add(result)
        updated = self.ask("查看我的收藏", favorites=["p2"])
        self.assertEqual(updated["products"], ["p2"])
        self.assert_no_add(updated)

    def test_filter_saved_headphones_only(self):
        result = self.ask("看看我收藏里的耳机")
        self.assertEqual(result["products"], ["p6"])
        self.assert_no_add(result)

    def test_preference_is_not_a_favorites_query(self):
        result = self.ask("我喜欢蓝色耳机，给我推荐一个蓝色的")
        self.assertEqual(result["products"], ["p5"])
        self.assert_no_add(result)

    def test_open_product_does_not_override_explicit_favorites(self):
        self.assert_preview(self.ask(ADD_PAIR, focus="p4"), PAIR)

    def test_regular_product_selection_still_uses_current_recommendation(self):
        self.ask("推荐一个蓝色耳机")
        result = self.ask("就买这款")
        self.assertEqual([(a["type"], a["id"]) for a in result["actions"]], [("add", "p5")])

    def test_pick_by_displayed_order_after_ambiguity(self):
        ids = ["p6", "p3", "p2"]
        shown = self.ask(ADD_PAIR, ids)["products"]
        self.assert_preview(self.ask("第一件和第三件", ids), [shown[0], shown[2]])

    def test_follow_up_requires_unchanged_selection(self):
        self.ask("查看我的收藏")
        self.assert_no_add(self.ask("这些都加购", ["p2", "p6"]))
        self.assert_preview(self.ask("把我的收藏全部加购", ["p2", "p6"]), ["p2", "p6"])

    def test_heart_is_not_a_red_color_filter(self):
        self.assert_preview(self.ask("把我点红心的两件都加入购物车"), PAIR)
        self.assert_preview(self.ask("收藏里最便宜的那件加购"), ["p3"])
        self.ask("看看我收藏了什么")
        self.assert_preview(self.ask("把耳机加到购物车"), ["p6"])

    def test_mixed_query_keeps_the_order_separate(self):
        result = self.ask("把我喜欢的两件加入购物车，顺便查下物流")
        self.assertCountEqual(result["products"], PAIR)
        self.assertCountEqual([a["type"] for a in result["actions"]], ["orders", "add_favorites"])

    def test_full_cart_item_does_not_offer_partial_addition(self):
        state = {"cart": [{"id": "p6", "qty": 9}], "orders": []}
        result = reply(ADD_PAIR, state, PRODUCTS, {}, favorites=PAIR)
        self.assert_no_add(result)
        self.assertIn("Loop Fit", result["text"])
