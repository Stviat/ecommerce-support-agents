"""Check the FAQ and read-only routes without any model or order database."""
import unittest

from policy import RETURN_DAYS
from shop import faq


class FAQTests(unittest.TestCase):
    def test_approved_answers(self):
        for phrase, expected in (
            ("  请问，退货期限 是几天？？ ", f"{RETURN_DAYS} 天"),
            ("退货政策是什么？", "截止当天"),
            ("怎么退货", "确认退货"),
            ("如何查看物流", "运输中"),
            ("怎么加入购物车", "商品详情"),
            ("怎么下单？", "模拟下单"),
            ("会真的扣款吗", "不会实际扣款"),
            ("你能做什么", "查询物流"),
            ("你好！", "小屿"),
            ("ＨｅＬＬＯ!", "小屿"),
        ):
            with self.subTest(phrase=phrase):
                question, answer = faq.lookup(phrase)
                self.assertIn(expected, answer)
                self.assertEqual(faq.lookup(question), (question, answer))
                self.assertIsNone(faq.local_query(phrase))

    def test_personal_queries_require_current_data(self):
        for phrase, intent in (
            ("我的快递到哪了？", "shipping"),
            ("请问，查物流", "shipping"),
            ("查看物流", "shipping"),
            ("购物车里有几件商品？", "cart"),
            ("查看我的购物车", "cart"),
        ):
            with self.subTest(phrase=phrase):
                self.assertIsNone(faq.lookup(phrase))
                self.assertEqual(faq.local_query(phrase), intent)

    def test_ambiguous_negative_compound_or_stateful_text_is_not_shortcut(self):
        for phrase in (
            "", "请问", "怎么退货？学校那副", "我这单还能退吗", "我的退货期限是几天",
            "不查物流", "不要加入购物车", "先别退", "你好，我要退货", "退货政策是什么再查物流",
            "查物流，顺便看看购物车", "退货期限是几天？再帮我退货", "谢谢，之前那个继续退",
            "查看订单SY261214AB789012的物流", "就买这个橙色的", "这款怎么退货", "购物车结算",
        ):
            with self.subTest(phrase=phrase):
                self.assertIsNone(faq.lookup(phrase))
                self.assertIsNone(faq.local_query(phrase))

    def test_every_variant_is_unique_across_routes(self):
        phrases = [p for q, _, variants in faq._FAQ for p in (q, *variants)]
        phrases += [p for variants in faq._QUERIES.values() for p in variants]
        self.assertEqual(len(phrases), len({faq._key(p) for p in phrases}))
