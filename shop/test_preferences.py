"""Offline shopping conversations against the storefront catalog."""
import unittest

from shop.catalog import PRODUCTS
from shop.team import reply


BLUE = "我喜欢蓝色耳机，给我推荐一个蓝色的"
HIGHER = "有没有更贵一点的"


class Preferences(unittest.TestCase):
    def setUp(self):
        self.memory = {}
        self.state = {"orders": [], "cart": []}

    def ask(self, text, **kwargs):
        result = reply(text, self.state, PRODUCTS, self.memory, **kwargs)
        self.memory = result["memory"]
        return result

    def offers(self, text, **kwargs):
        result = self.ask(text, **kwargs)
        self.assertFalse({"add", "checkout", "refund"} & {a["type"] for a in result["actions"]})
        return result["products"]

    def test_blue_price_followup(self):
        self.assertEqual(self.offers(BLUE), ["p5"])
        result = self.ask(HIGHER)
        self.assertEqual(result["products"], ["p4"])
        self.assertIn("530", result["text"])

    def test_first_turn_color_is_a_filter(self):
        for color, expected in [("白色", ["p2", "p8"]), ("橘色", ["p6"]), ("红色", [])]:
            with self.subTest(color=color):
                self.memory = {}
                self.assertCountEqual(self.offers(f"推荐两款{color}耳机"), expected)

    def test_switch_to_white_does_not_purchase(self):
        self.ask(BLUE)
        self.assertEqual(self.offers("改成白色的"), ["p2"])

    def test_clear_color_without_switching_to_speakers(self):
        self.assertEqual(self.offers("推荐一款白色耳机"), ["p2"])
        self.assertEqual(self.offers("颜色不限了"), ["p5"])

    def test_relax_only_color_after_no_match(self):
        self.assertFalse(self.offers("推荐两款300元以内的红色耳机"))
        self.assertEqual(self.offers("不限颜色"), ["p5"])

    def test_expensive_but_still_in_budget(self):
        self.assertEqual(self.offers("推荐一款500元以内的蓝色耳机"), ["p5"])
        self.assertEqual(self.offers(HIGHER), [])
        self.assertEqual(self.offers("颜色不限，还是要贵一点的"), ["p2"])

    def test_faq_and_shipping_preserve_count_and_category(self):
        self.assertEqual(self.offers("推荐一个耳机"), ["p5"])
        self.ask("退货期限是几天？")
        self.ask("我的快递到哪了？")
        self.assertEqual(self.offers(HIGHER), ["p2"])

    def test_scene_survives_switch(self):
        self.assertEqual(self.offers("推荐一款适合运动的耳机"), ["p6"])
        self.assertEqual(self.offers("换一款"), ["p9"])

    def test_type_survives_price_change(self):
        self.assertEqual(self.offers("推荐一款头戴式耳机"), ["p8"])
        self.assertEqual(self.offers(HIGHER), ["p1"])

    def test_remove_anc_only(self):
        self.assertEqual(self.offers("推荐一款400元以内的头戴式降噪耳机"), [])
        self.assertEqual(self.offers("不要求降噪了"), ["p8"])

    def test_remove_budget_only(self):
        self.assertEqual(self.offers("推荐一款300元以内的头戴式耳机"), [])
        self.assertEqual(self.offers("预算不限"), ["p8"])

    def test_long_battery_survives_switch(self):
        self.assertEqual(self.offers("推荐一款续航最长的耳机"), ["p4"])
        self.assertEqual(self.offers("换一款"), ["p1"])

    def test_switch_to_speakers_clears_earbud_constraints(self):
        self.assertEqual(self.offers("推荐一款入耳式降噪耳机"), ["p5"])
        self.assertEqual(self.offers("推荐一款音箱"), ["p3"])
        self.assertEqual(self.offers("换一款"), ["p7"])

    def test_consultation_does_not_change_color_preference(self):
        self.ask(BLUE)
        self.assertEqual(self.offers("Cloud Buds 续航多久？"), ["p2"])
        self.assertEqual(self.offers(HIGHER), ["p4"])

    def test_add_does_not_change_color_preference(self):
        self.ask(BLUE)
        actions = self.ask("第一款加入购物车")["actions"]
        self.assertIn(("add", "p5"), [(a["type"], a["id"]) for a in actions])
        self.assertEqual(self.offers(HIGHER), ["p4"])

    def test_explicit_color_beats_incorrect_model_hint(self):
        def wrong(role, text, context):
            return {"roles": ["购物"]} if role == "主控" else {"intent": "recommend", "color": "蓝色"}
        self.assertEqual(self.offers("推荐一款白色耳机", planner=wrong), ["p2"])

    def test_relaxation_confirmation_is_scoped_and_local(self):
        self.ask(BLUE)
        self.assertIn("其他颜色", self.ask(HIGHER)["text"])
        result = self.ask("可以", planner=lambda *_: self.fail("model should not be called"))
        self.assertEqual(result["planner_calls"], 0)
        self.assertEqual(result["products"], ["p2"])
        self.assertEqual(result["filters"], ["耳机", "高于 ¥269", "1 款"])
        self.assertFalse(result["actions"])
        self.assertNotIn("offer_color", self.memory)

    def test_refused_or_interrupted_relaxation_cannot_drop_color(self):
        for interruption in ("先不用", "退货期限是几天", "查物流"):
            self.memory = {}
            self.ask(BLUE)
            self.ask(HIGHER)
            self.ask(interruption)
            self.assertNotEqual(self.ask("可以")["route"], "preference")
            self.assertEqual(self.memory["filters"]["colors"], ["蓝"])

    def test_reject_other_colors_then_relax_budget_only(self):
        for answer in ("不要其他颜色", "先不看别的颜色了", "颜色不要变", "不要放宽颜色限制"):
            with self.subTest(answer=answer):
                self.memory = {}
                self.ask("推荐一款500元以内的蓝色耳机")
                self.assertFalse(self.offers(HIGHER))
                result = self.ask(answer, planner=lambda *_: self.fail("unexpected model call"))
                self.assertEqual(result["route"], "preference")
                self.assertFalse(result["actions"] or result["products"])
                self.assertEqual(self.offers("预算不限了"), ["p4"])
                self.assertNotIn("offer_color", self.memory)
                self.assertEqual(self.offers("颜色不限了"), ["p2"])
                self.assertNotIn("keep_color", self.memory)

    def test_keep_color_with_another_change(self):
        self.ask("推荐一款500元以内的蓝色耳机")
        self.assertFalse(self.offers(HIGHER))
        self.assertEqual(self.offers("不要其他颜色，预算不限"), ["p4"])
        self.assertEqual(self.offers("不用考虑颜色"), ["p2"])

    def test_scoped_budget_edit_and_duration(self):
        self.ask(BLUE)
        self.assertFalse(self.offers("有没有更贵但不超过500元的"))
        self.assertEqual(self.offers("放宽颜色限制"), ["p2"])
        self.assertEqual(self.offers("续航至少40小时"), ["p8"])
        self.assertEqual(self.offers("续航不限"), ["p2"])
        self.assertEqual(self.offers("预算改成300"), ["p5"])

    def test_scene_clear_and_replace(self):
        self.assertEqual(self.offers("推荐一款适合运动的耳机"), ["p6"])
        self.assertEqual(self.offers("办公用"), ["p8"])
        self.assertEqual(self.offers("用途不限"), ["p5"])

    def test_exact_finish_and_bluetooth_do_not_create_false_hue(self):
        self.assertEqual(self.offers("推荐一个云雾蓝的耳机"), ["p4"])
        self.assertEqual(self.offers("推荐一个蓝牙音箱"), ["p3"])
        self.assertEqual(self.offers("推荐一款白色的耳机"), ["p2"])
        self.assertEqual(self.offers("不要白色，换成橘色吧"), ["p6"])

    def test_unresolved_purchase_can_become_new_search(self):
        self.ask("推荐两款蓝色耳机")
        self.assertFalse(self.ask("要那个蓝色的")["actions"])
        self.assertEqual(self.offers("其实我想换成白色的"), ["p2","p8"])
        self.assertEqual(self.offers("第二个怎么样"), ["p8"])

    def test_no_model_snapshot_can_clear_an_unrelated_filter(self):
        self.ask(BLUE)

        def bad(role, text, context):
            if role == "主控":
                return {"roles":["购物"]}
            return {"intent":"add", "count":2, "color":"白色", "clear":["color"], "budget":300}
        self.assertEqual(self.offers(HIGHER, planner=bad), ["p4"])
