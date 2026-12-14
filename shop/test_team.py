"""Offline checks for handoffs and user-controlled operations."""
from copy import deepcopy
import unittest

from shop.team import reply


PRODUCTS = [
    dict(id=f"p{i}", name=name, price=price, kind=kind, anc=anc, battery=20, weight=weight,
         color="黑色", desc="样例", tags=[])
    for i, name, price, kind, anc, weight in (
        (1, "旧耳机", 120, "头戴式", True, 280),
        (2, "款式甲", 299, "头戴式", True, 220),
        (3, "款式乙", 399, "入耳式", True, 6),
        (4, "音响", 199, "音箱", False, 600),
        (5, "新品", 699, "头戴式", True, 250),
    )
]
STATE = dict(cart=[], orders=[
    dict(id=order, place=place, status=status, date="2026-12-14", total=100,
         lines=[dict(id=pid, qty=1, eligible=status == "已签收", receipt=None, line_id="L" + order)])
    for order, place, status, pid in (("T3", "家里", "运输中", "p3"),
                                      ("T2", "学校", "已签收", "p1"), ("T1", "家里", "已签收", "p1"))
])
START = "帮我退之前的耳机，再推荐两款500元以内的降噪耳机"


class ServiceTeam(unittest.TestCase):
    def setUp(self):
        self.memory = {}
        self.state = deepcopy(STATE)

    def ask(self, text, **kwargs):
        original = deepcopy(self.memory)
        result = reply(text, self.state, PRODUCTS, self.memory, **kwargs)
        self.assertEqual(original, self.memory)
        self.memory = result["memory"]
        return result

    def actions(self, text, **kwargs):
        return [(a["type"], a["id"]) for a in self.ask(text, **kwargs)["actions"]]

    def test_compound_request_switch_and_resume(self):
        first = self.ask(START)
        self.assertEqual([s["role"] for s in first["steps"]], ["主控", "售后", "咨询", "购物"])
        self.assertEqual(first["products"], ["p2", "p3"])
        self.assertIn("学校", first["text"])
        self.assertIn("家里", first["text"])
        self.assertNotIn("refund", [a["type"] for a in first["actions"]])
        self.assertEqual(self.actions("学校那副"), [("refund", "LT2")])
        self.assertCountEqual(self.actions("第二款加入购物车，之前那个继续退"),
                              [("refund", "LT2"), ("add", "p3")])
        self.assertEqual(self.state, STATE)

    def test_pause_change_and_cancel(self):
        self.ask("退学校那副耳机")
        self.assertFalse(self.actions("先别退"))
        self.assertTrue(self.memory["pending"]["paused"])
        self.assertIn("运输中", self.ask("物流到哪了")["text"])
        self.assertEqual(self.actions("继续退"), [("refund", "LT2")])
        self.assertEqual(self.actions("改退家里那副"), [("refund", "LT1")])
        self.assertFalse(self.actions("不退了"))
        self.assertNotIn("pending", self.memory)
        self.assertNotIn(("refund", "LT1"), self.actions("继续退"))

    def test_stale_selection_is_not_replaced(self):
        self.ask("帮我退学校那副")
        current = self.state["orders"][1]["lines"][0]
        current.update(receipt="ok", eligible=False)
        self.assertFalse(any(kind == "refund" for kind, item in self.actions("继续退")))
        self.assertNotIn("pending", self.memory)

    def test_only_latest_choice_and_ineligible_order(self):
        self.ask("帮我退货")
        self.assertEqual(self.actions("不是学校，改退家里那副"), [("refund", "LT1")])
        self.assertEqual(self.actions("帮我退刚买的耳机"), [("orders", "")])
        self.assertEqual(self.actions("我要退订单SY261214AB789012"), [("orders", "")])

    def test_advice_during_return(self):
        self.ask("退之前的耳机")
        self.assertEqual(self.ask("有降噪耳机吗")["products"], ["p2", "p3"])
        self.assertEqual(self.ask("看看第二款呢")["products"], ["p3"])
        self.assertEqual(self.actions("家里"), [("refund", "LT1")])

    def test_model_cannot_choose_an_order_in_place_of_customer(self):
        def invalid(role, text, context):
            if role == "主控":
                return {"roles": ["售后"]}
            return {"place": "学校", "intent": "return", "line_id": "LT2"}

        answer = self.ask("我要退货", planner=invalid)
        self.assertIn("还是", answer["text"])
        self.assertFalse(answer["actions"])

    def test_parameters_and_budget(self):
        self.assertIn("不支持主动降噪", self.ask("这款有降噪吗？", focus="p4")["text"])
        self.assertFalse(self.ask("推荐50元以内的降噪耳机")["products"])
        self.assertEqual(self.ask("推荐500以内的入耳式耳机")["products"], ["p3"])
        self.assertIn("支持主动降噪", self.ask("这款降噪吗")["text"])
        self.assertIn("7 天", self.ask("退货政策是什么？")["text"])

    def test_wrong_position_does_not_fall_back_to_current_product(self):
        self.ask(START)
        self.assertFalse(self.actions("第三款加购", focus="p5"))
        self.assertFalse(self.actions("第二款不要加入购物车"))
        self.assertEqual(self.ask("前两款有什么区别？")["products"], ["p2", "p3"])

    def test_compare_and_change_while_return_is_open(self):
        self.ask(START)
        self.assertEqual(self.actions("学校那副"), [("refund", "LT2")])
        self.assertEqual(self.ask("对比这两款")["products"], ["p2", "p3"])
        self.assertEqual(self.ask("看看第二款")["products"], ["p3"])
        self.assertEqual(self.actions("换成家里那副"), [("refund", "LT1")])
        self.assertEqual(self.actions("把它加入购物车"), [("add", "p3")])

    def test_product_names_and_order_scope(self):
        catalog = deepcopy(PRODUCTS)
        for product, name in zip(catalog, ["Mono Pro", "Cloud Buds", "Pebble Mini", "Mellow", "Aero Max"]):
            product["name"] = name
        def send(text):
            return reply(text, self.state, catalog, {})
        self.assertEqual(send("aero max")["products"], ["p5"])
        self.assertEqual(send("Aero Max 和 Cloud Buds 比比")["products"], ["p5", "p2"])
        self.assertIn("学校", send("退Mono")["text"])
        for phrase in ("帮我退学校的Aero Max", "退家里那台Pebble Mini", "请帮我退Unknown"):
            self.assertFalse(any(a["type"] == "refund" for a in send(phrase)["actions"]))

    def test_scenes_swap_and_type_change(self):
        catalog = deepcopy(PRODUCTS)
        catalog[2]["tags"] = ["运动", "通勤"]
        catalog.append(dict(catalog[1], name="样本", id="p6", anc=False, price=10))
        first = reply("推荐两款运动用的降噪耳机，预算500", self.state, catalog, {})
        self.assertEqual(first["products"], ["p3", "p1"])
        other = reply("换两款", self.state, catalog, first["memory"])
        self.assertEqual(other["products"], ["p2"])
        fresh = reply("我想买音箱，推荐两款", self.state, catalog, other["memory"])
        self.assertEqual(fresh["products"], ["p4"])
        self.assertEqual(self.ask("把耳机退掉，再推荐音箱")["products"], ["p4"])

    def test_llm_role_isolation_and_failure(self):
        contexts = {}

        def plan(role, text, context):
            contexts[role] = context
            if role == "主控":
                return {"roles": ["咨询", "购物", "售后", "付款"]}
            if role == "咨询":
                return {"topic": "features", "anc": True}
            if role == "售后":
                return {"intent": "return", "place": "学校"}
            raise TimeoutError()

        result = self.ask("在校园那单我不要了，还想看看别的", planner=plan)
        self.assertTrue(contexts["购物"]["replacing"])
        self.assertTrue(contexts["购物"]["anc"])
        self.assertNotIn("LT2", str(contexts))
        self.assertIn("离线接管", result["steps"][-1]["detail"])
        self.assertEqual(result["products"], ["p2", "p3"])
        self.assertEqual(self.state, STATE)
