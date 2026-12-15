"""Frozen synthetic conversations. The planner receives only the current turn and state."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    text: str
    cards: str = ""              # Ordered product IDs; empty means no product cards.
    buttons: str = ""            # Semantic aliases, never raw database IDs.
    contains: tuple[str, ...] = ()


@dataclass(frozen=True)
class Case:
    id: str
    goal: str
    steps: tuple[Step, ...]
    challenge: str = ""          # Additional checks on the actual confirmation endpoint.


def pair(idx, goal, prefix, final, paraphrase, challenge=""):
    return [
        Case(f"{idx:02d}{suffix}", goal, (*prefix, last), challenge)
        for suffix, last in zip("AB", (final, paraphrase))
    ]


BOTH = Step("帮我退之前的耳机，再推荐两款500元以内的降噪耳机", "p5 p2", "", ("学校", "家里"))
SCHOOL = Step("退学校那副耳机", "", "refund:school")
TWO = Step("推荐两款500元以内的降噪入耳式耳机", "p5 p2")
GREEN = Step("帮我挑一个绿色耳机，价格不要太高", "", "", ("绿",))

CASES = [
    *pair(1, "退旧选新与双目标确认", [BOTH, SCHOOL],
          Step("第二款加入购物车，之前那个继续退", "p2", "add:p2 refund:school"),
          Step("退货继续，刚才推荐的后面那款帮我放进购物车", "p2", "add:p2 refund:school"),
          "retry"),
    *pair(2, "改选退款订单，拒绝旧确认", [SCHOOL],
          Step("改退家里那副", "", "refund:home"),
          Step("换成送到家中那单申请退货", "", "refund:home"), "stale"),
    *pair(3, "暂停后恢复同一笔退货", [SCHOOL, Step("先别退", "", "", ("暂停",))],
          Step("继续退", "", "refund:school"),
          Step("刚才那笔接着办理退货吧", "", "refund:school")),
    *pair(4, "取消退货，拒绝已撤销的确认", [SCHOOL],
          Step("取消退货", "", "", ("取消",)),
          Step("那件我留下了，不退了", "", "", ("取消",)), "stale"),
    *pair(5, "从两个候选选中末项", [TWO],
          Step("第二款加入购物车", "p2", "add:p2"),
          Step("把排在末尾的那副放进篮子里", "p2", "add:p2")),
    *pair(6, "指代第一款并询问续航", [TWO],
          Step("第一款的续航有多久", "p5", "", ("30",)),
          Step("排头那款充满电能用几个小时", "p5", "", ("30",))),
    *pair(7, "扩大品类且保留绿色", [GREEN],
          Step("那不只是耳机了，音箱也行", "p3"),
          Step("耳机没合适的，音箱也算上吧", "p3")),
    *pair(8, "提高价位但保留蓝色", [Step("我喜欢蓝色耳机，给我推荐一个蓝色的", "p5")],
          Step("有没有更贵一点的", "p4"),
          Step("再往上提一个价位呢", "p4")),
    *pair(9, "扩大范围仍不超过原预算", [Step("推荐一款200元以内的绿色耳机", "", "", ("200",))],
          Step("音箱也可以", "", "", ("200", "绿")),
          Step("耳机之外，音箱也行", "", "", ("200", "绿"))),
    *pair(10, "参考上一批选购", [Step("推荐两款耳机", "p5 p2"), Step("有没有更贵一点的", "p8 p6")],
          Step("上一批的第二款加购", "p2", "add:p2"),
          Step("把前一批排在最后的那副放进购物车", "p2", "add:p2")),
    *pair(11, "政策咨询与推荐同时完成", [],
          Step("退货期限是几天，另外推荐两款耳机", "p5 p2", "", ("7 天",)),
          Step("帮我挑两款耳机，顺便问下签收后多久可以退货", "p5 p2", "", ("7 天",))),
    *pair(12, "约束冲突应澄清，不能误加购", [TWO],
          Step("帮我把第一款白色的加购", "", "", ("哪一款",)),
          Step("第一款云朵白的那副放进购物车", "", "", ("哪一款",))),
]
