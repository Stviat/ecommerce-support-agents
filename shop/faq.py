"""Conservative full-utterance shortcuts. Never cache a customer's answer or state."""
import re
from typing import Literal
from unicodedata import normalize

from policy import RETURN_DAYS


def _key(text: str) -> str:
    text = "".join(normalize("NFKC", text).casefold().split())
    return re.sub(r"^请问[,、]?", "", text).rstrip("?!。.…~")


# Canonical question, approved public answer and additional full-sentence variants.
_FAQ = (
    ("你好", "你好，我是小屿。想挑耳机、看物流，还是了解退货流程？",
     ("您好", "你好呀", "你好啊", "小屿你好", "嗨", "hello", "hi", "在吗")),
    ("你能做什么", "我可以推荐耳机和音箱、比较商品、查询物流，也能帮你选中要加购或退货的商品。操作前会请你确认。",
     ("你能做什么呢", "你会做什么", "你有什么功能", "你能帮我做什么", "你能干什么")),
    ("退货期限是几天", f"在模拟商城，符合条件的商品可以在签收后 {RETURN_DAYS} 天内申请退货，含截止当天。"
                       "在「我的订单」中可以查看哪些商品可退。",
     ("退货期限", "退货期限是多久", "退货期是几天", "退货期有多久", "几天内可以退货",
      "多久可以退货", "签收后几天内可以退货", "签收后多久可以退货", "退货政策", "退货政策是什么")),
    ("怎么退货", "打开「我的订单」，找到已签收的商品，点「申请退货」。核对商品和收货地点后再点「确认退货」。"
                 "同一行商品会按整行数量退回。",
     ("如何退货", "怎么申请退货", "如何申请退货", "退货流程", "退货流程是什么")),
    ("怎么查看物流", "打开「我的订单」，选择「运输中」查看配送状态。这里模拟配送流程，没有真实快递轨迹。",
     ("如何查看物流", "怎么查物流", "在哪看物流", "哪里可以查物流", "如何查询物流")),
    ("怎么加入购物车", "打开商品详情，点「加入购物车」。也可以点商品卡片上的购物车图标。",
     ("如何加入购物车", "怎么加购", "如何加购", "怎么把商品加入购物车")),
    ("怎么下单", "打开购物车，核对数量后点「去结算」，选好收货地点，再点「模拟下单」。",
     ("如何下单", "怎样下单", "怎么结算", "如何结算")),
    ("会真的扣款吗", "这里是模拟商城。下单不会实际扣款或发货，退货也不涉及真实退款。",
     ("真的会扣款吗", "会扣钱吗", "会真的扣钱吗", "会真实扣款吗", "会真的发货吗", "这是模拟商城吗")),
)
_ANSWERS = {_key(phrase): (question, answer)
            for question, answer, variants in _FAQ for phrase in (question, *variants)}

# These are read-only intents. Resolve against the current customer's state on every hit.
_QUERIES = {
    "cart": ("购物车", "查看购物车", "看看购物车", "我的购物车", "查看我的购物车", "购物车里有几件商品", "购物车里有几件"),
    "shipping": ("查物流", "查看物流", "查询物流", "帮我查物流", "查一下物流", "物流到哪了", "我的物流到哪了",
                 "我的快递到哪了", "快递到哪了", "我的快递到哪儿了"),
}
_INTENTS = {_key(phrase): intent for intent, phrases in _QUERIES.items() for phrase in phrases}


def lookup(text: str) -> tuple[str, str] | None:
    """Return only a context-independent answer, never a transaction or a user-specific result."""
    return _ANSWERS.get(_key(text))


def local_query(text: str) -> Literal["cart", "shipping"] | None:
    return _INTENTS.get(_key(text))
