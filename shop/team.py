"""One conversation, role-specific tools and a typed handoff. No write tools live here."""
import re
from copy import deepcopy

from shop import faq, favorites as saved_items
from shop.preferences import DIGITS, KEEP_COLOR, KINDS, SCENES, SWAP, Request, describe, suggest_color_change
from shop.references import Selection, remember_batch

SCHEMA = {
    "主控": ("只返回一个字段 roles，数组中列出本轮需要的全部角色。可选 咨询（商品参数或政策）、购物（选购、偏好调整、购物车或结算）、售后（退货、订单或物流）。"
           "suggestions 是已展示候选数，choosing 表示上轮等待用户明确要加购的款式。衔接购买选择交给购物，纯参数问题只交咨询。寒暄或无关话题返回空数组。"),
    "咨询": "提取用户明确提到的选购条件。topic 为 policy/compare/spec/features，anc 布尔值，kind 为 头戴式/入耳式/开放式/音箱 或空字符串。",
    "购物": ("intent 为 recommend/add/cart/checkout。min_price、budget 分别为含端点的价格下限、上限（整数元），"
           "500元以上仅设 min_price=500。preference 为 higher（更贵）、lower（更便宜）、battery（长续航）或 light（轻）。"
           "count 为要推荐几款（1 至 9）。candidates 为本轮指向的一批实际商品，按展示顺序，selected 是在看的商品。"
           "从候选中选定购买用 add，rank 为候选序号（从 1 开始），可据配色、款式和参数判断。没有唯一匹配时 rank 必须为 null。"
           "改偏好、放宽条件、要更贵的都用 recommend，别误判为购买。filters 为已有条件，只提取本轮变化，不复制历史值。"
           "color 为用户本轮说的颜色，scene 为运动/通勤/办公/户外/游戏/居家/旅行/学习，min_hours 为最低续航小时数。"
           "clear 是本轮明确取消的条件数组，限 color/price/kind/scene/battery/anc/count/sort，未取消填 []。"
           "“音箱也行”扩展品类，“换成音箱”只替换品类，两者都不清空预算和颜色。"
           "“价格不要太高”表示偏好低价，不是排除颜色。未说金额时不得猜测预算。未提及的其他字段用 null。"),
    "售后": "intent 为 return/orders/shipping/pause/cancel，place 为用户明确说的 学校/家里 或空字符串。不要替用户选订单。",
}
POLICY = "退货政策|退货规则|售后政策|退换政策|退货期|退货条件|怎么退|如何退|几天.*退|退.*运费|支持.*退|无理由|可以退吗|能退吗"
RETURN = "退货|退掉|帮我退|我想退|我要退|退上|退之前|退这|退那|改退|退学校|退家里|退耳机|退一下|退一|继续退|办理退|退回|申请退|退款|退刚|退[a-zA-Z]|退$"
RETURN += r"|(?:帮我把|请把|想把|要把|把)[^，,。；;]{1,24}退了"
SHOP = "推荐|挑选|帮我选|帮我挑|想买|选购|来两款|换一款|换两款|换个|找一|有没有|有哪|看看|预算|以内|以下|不超过|便宜|平替|更轻|新款"
ADD = "加.{0,5}购物车|放.{0,5}购物车|放车里|加购|买第|买这|买那|买它|下单第|就要第|就买|就要|要这[个款副只台]|要那[个款副只台]|来这[个款副]"
NEGATIVE = "先别加|不要加|不加|不用加|别加|先不买|不买|别放|不要放|别买|不想买|不要|不想要|先别|不需要|别下单|算了[吧。]?$"
PAUSE = "暂停|暂时不退|先不退|先别退|稍后再退|等会再退|晚点退|先放放"
CANCEL = "取消退|不想退|不退|不用退|不要退|别退|算了|撤销退|取消$"
SHIP = "物流|快递|配送|发货|送到哪|到哪了|运输中"


def ordinal(text):
    match = re.search(r"第(\d+|[一二两三四五六七八九])", text)
    if match:
        return int(match[1]) if match[1].isdigit() else DIGITS.index(match[1].replace("两", "二"))


def specs(p):
    noise = "支持主动降噪" if p["anc"] else "不支持主动降噪"
    return f"{p['name']} · ¥{p['price']}，{noise}，续航 {p['battery']} 小时，重 {p['weight']} 克。"


class Turn:
    def __init__(self, text, state, products, memory, focus, planner):
        self.text = re.sub(r"\s+", "", text)[:500]
        self.state = state
        self.catalog = {p["id"]: p for p in products}
        self.mem = deepcopy(memory or {})
        self.offer_reply = None
        if self.mem.pop("offer_color", False) and not focus:
            short = self.text.rstrip("。！？.!?")
            if re.fullmatch("好[的啊呀吧]?|可以[的啊]?|行[吧啊]?|嗯+|要|是的?|看看吧?|没问题|那看看吧?", short):
                self.offer_reply = True
            elif (re.fullmatch("先?不[用了要必]?了?|算了|不用吧|暂时不用", short)
                  or KEEP_COLOR.fullmatch(short.rstrip("了吧"))):
                self.offer_reply = False
        self.focus = focus if focus in self.catalog else None
        self.previous = [i for i in self.mem.get("suggestions", []) if i in self.catalog]
        self.planner = planner
        self.calls = 0
        self.labels = []
        self.path = "agent" if planner else "rules"
        self.fallback = set()
        self.steps, self.lines, self.cards, self.actions = [], [], [], []
        self.exclude = set()
        # Keep the order's “那个” and its category out of the shopping request.
        parts = re.split(r"[，,。；;]", self.text)
        original = "，".join(p for p in parts if "退" not in p) or self.text
        self.shopping = original
        if "退" in self.text and not re.search(SHOP, original):
            self.shopping = re.split("推荐|想买|再买|帮我挑|另外", self.text, maxsplit=1)[-1]
        self.request = Request(self.shopping, self.catalog)
        self.kind = self.request.kind
        self.named = self.mentioned(self.text)
        self.rank = ordinal(self.text)
        self.minimum, self.budget = self.request.low, self.request.high
        self.preference = self.request.sort
        self.previous_prices = [self.catalog[i]["price"] for i in self.previous]
        self.compare_items = bool((self.previous or len(self.named) >= 2) and
                                  re.search("哪[款个副台只].{0,5}(更|贵|便宜|轻|续航)|谁更", self.text))
        wanted = re.split("改退|换成|改成|还是退", self.text)[-1]
        self.place = "学校" if re.search("学校|校园|宿舍", wanted) else "家里" if re.search("家里|家中|回家|家那|到家|^家$", wanted) else ""
        self.check_order = bool(re.search("能退|能不能退|可不可以退|可以退|退得了|退不了|还能申请退", self.text)
                                and re.search("这|那|我的|买的|刚买|订单|学校|家里|SY[0-9]|第", self.text))
        self.policy = not self.check_order and bool(re.search(POLICY, self.text))
        # An order reference in a second clause must not select a different shopping batch.
        selection_text = original
        if self.previous and not re.search("哪|还是.*[？?]|对比|改退|家里|学校", original):
            selection_text = re.split("还是(?:要|买|选)?|改成|改要|换成", original)[-1] or original
        self.selection = Selection(selection_text, self.catalog, self.mem, self.focus,
                                   self.mentioned(selection_text), ordinal(selection_text),
                                   next((k for k, word in KINDS.items() if re.search(word, selection_text)), ""))
        self.spec_question = bool(re.search("续航.*(?:多长|多久|几小时|多少|长吗|久吗)|多少钱|多重|有降噪吗|什么颜色|怎么样|(?:价格|重量|参数).*?(?:多少|如何)", self.text))
        self.picking = bool(re.search(ADD, self.text) or (
            self.selection.has_detail and re.search(r"^(?:那|我)?(?:要|买|选|拿|换成)(?:之前|刚才|较|最|更|.{0,6}色|.{0,6}那款)", selection_text)
            and not re.search("推荐|一点|有没有|想买", selection_text)))
        self.reselect = (selection_text != original
                         and bool(self.selection.has_detail or self.selection.rank or self.selection.named))
        self.picking |= self.reselect and not self.spec_question
        if self.mem.get("choosing") and not (self.spec_question or re.search("退|推荐|看看|比较|对比|换一批|有没有", self.text)):
            self.picking |= bool(self.selection.has_detail or self.named or self.rank)
        # A new search is separate from resolving a particular card for a purchase.
        self.editing = self.request.is_edit(bool(self.mem.get("filters"))) and not (
            self.spec_question or self.compare_items or re.search("退", self.text) and self.shopping == self.text
            or self.mem.get("choosing") and self.picking and not self.request.clear and not self.reselect
            or self.picking and re.search("就要|就买|加购|加入购物车|第[一二两三四五六七八九1-9]|那款|这个", self.text)
        )
        if self.editing:
            self.picking = False

    def plan(self, role, **context):
        if self.planner:
            if role in ("购物", "咨询"):
                context.update(self.selection.context())
                if self.mem.get("filters"):
                    context["filters"] = deepcopy(self.mem["filters"])
            if role in ("主控", "购物"):
                context["choosing"] = bool(self.mem.get("choosing"))
            self.calls += 1
            try:
                data = self.planner(role, self.text, {"schema": SCHEMA[role], **context})
                if isinstance(data, dict):
                    return data
            except Exception:
                # The local agents have the same limited rights as their online versions.
                pass
            self.fallback.add(role)
        return {}

    def note(self, role, detail):
        if role in self.fallback:
            detail = "离线接管 · " + detail
        source = "fallback" if role in self.fallback else "model" if self.planner else "local"
        self.steps.append(dict(role=role, detail=detail, source=source))

    def button(self, kind, label, target=""):
        self.actions.append({"type": kind, "id": target, "label": label})

    def mentioned(self, text):
        """Keep the user's product order. Individual words like 'Mono' also narrow a query."""
        hits = []
        for i, p in self.catalog.items():
            words = p["name"].split()
            names = ["".join(words)] + [w for w in words if len(w) >= 3]
            match = re.search(r"(?<![a-z])(?:" + "|".join(map(re.escape, names)) + r")(?![a-z])",
                              text, re.I)
            if match:
                hits.append((match.start(), i))
        return [i for _, i in sorted(hits)]

    def referenced(self):
        if self.rank is not None:
            return self.previous[self.rank - 1] if 1 <= self.rank <= len(self.previous) else None
        if self.named:
            return self.named[0] if len(self.named) == 1 else None
        if self.focus:
            return self.focus
        if self.mem.get("subject"):
            return self.mem.get("subject")
        if len(self.previous) == 1:
            return self.previous[0]

    def route(self):
        t = self.text
        pending = self.mem.get("pending", {})
        data = self.plan("主控", pending_return=bool(pending), suggestions=len(self.previous),
                         product_open=bool(self.focus))
        requested = data.get("roles")
        roles = [r for r in ("咨询", "购物", "售后") if isinstance(requested, list) and r in requested]
        if (self.check_order or re.search(SHIP + "|订单", t) or (re.search(RETURN, t) and not self.policy)
                or (pending and (self.place or re.search(CANCEL + "|" + PAUSE + "|继续|改选|恢复", t)))):
            roles.append("售后")
        if (re.search(ADD + "|购物车|结账|结算|去下单", t) or self.preference
                or self.budget is not None or self.minimum is not None):
            roles.append("购物")
        if (re.search(SHOP + "|" + SWAP + "|" + SCENES, t) and not ((self.focus or self.named) and re.search("有没有|看看", t) and "推荐" not in t)
                and not (self.rank and self.previous and "推荐" not in t)):
            roles.append("购物")
        if (self.policy or re.search("降噪|续航|参数|规格|区别|对比|比较|哪个好|介绍|这款|多少钱|重量|多重|颜色|价格|支持", t)
                or (self.named and "售后" not in roles and "购物" not in roles)
                or (self.rank and self.previous and "购物" not in roles)):
            roles.append("咨询")
        if self.check_order and not re.search(ADD + "|推荐|想买|续航|参数", t):
            roles = ["售后"]
        if self.picking:
            roles.append("购物")
            if not self.policy and not self.spec_question and not re.search("比较|对比|区别", t):
                roles = [r for r in roles if r != "咨询"]
        if self.editing:
            roles.append("购物")
        elif not self.picking and (self.spec_question or self.compare_items or self.selection.within_batch or (not self.preference and (self.rank or self.named or self.selection.has_color or re.search("对比|比较|区别", t)))) and not re.search(
                ADD + "|购物车|结账|结算|推荐|想买|订单|退", t):
            roles = [r for r in roles if r != "购物"] + ["咨询"]
        if not self.focus and re.search("有.*(耳机|音响|音箱).*吗", t) and not self.policy:
            roles.append("购物")
        if self.kind and not roles:
            roles.extend(("咨询", "购物"))
        if "购物" in roles and self.kind and not self.picking:
            roles.append("咨询")
        chosen = [r for r in ("售后", "咨询", "购物") if r in roles]
        self.note("主控", "分配给" + "、".join(chosen) if chosen else "提供服务入口")
        return chosen

    def after_sales(self):
        t = self.text
        pending = self.mem.get("pending", {})
        data = self.plan("售后", pending_return=bool(pending), paused=pending.get("paused", False))
        intent = data.get("intent")
        orders = self.state["orders"]
        if not self.check_order and (re.search(SHIP, t) or intent == "shipping"):
            moving = [o for o in orders if o["status"] == "运输中"]
            self.lines.append("运输中有 " + "、".join(f"{o['id']}（送往{o['place']}）" for o in moving) + "。"
                              if moving else "目前没有运输中的订单。")
            self.button("orders", "查看订单")
            self.note("售后", f"查到 {len(moving)} 笔运输中的订单")
            if not re.search(RETURN, t):
                return
        if not self.check_order and (re.search(PAUSE, t) or intent == "pause"):
            if pending:
                pending["paused"] = True
            self.lines.append("先暂停退货，稍后说“继续退”就能接着办。" if pending else "目前没有待确认的退货。")
            self.note("售后", "暂停处理")
            return
        if not self.check_order and (re.search(CANCEL, t) or intent == "cancel") and not re.search("改退|换成|改成|还是退", t):
            self.mem.pop("pending", None)
            self.lines.append("取消了本次退货咨询，已提交的申请不受影响。")
            self.note("售后", "清除待确认的选择")
            return
        if self.policy and not pending:
            return
        if not (self.check_order or re.search(RETURN, t) or intent == "return" or (pending and
                (self.place or re.search("继续|改选|恢复", t)))):
            self.note("售后", f"读取 {len(orders)} 笔订单")
            self.lines.append(f"共 {len(orders)} 笔订单，详情里可以查物流、签收和办理退货。")
            self.button("orders", "我的订单")
            return
        place = self.place
        lines = [(o, line) for o in orders for line in o["lines"]]
        clauses = re.split("[，。；,;]", t)
        segment = next((s for s in clauses if "退" in s), t) if re.search(ADD + "|推荐|帮我挑", t) else t
        scope = re.split("推荐|再买|想买|帮我挑|另外|加购|加入购物车", segment)[0].upper()
        scope = re.split("改退|还是退", scope)[-1]
        named = self.mentioned(scope)
        explicit = [(o, line) for o, line in lines if o["id"] in scope or line["line_id"] in scope]
        if explicit or re.search(r"SY[0-9A-F]{5,}|L[0-9A-F]{8,}", scope):
            lines = explicit
        elif orders and re.search("刚买|刚下单|最新|最近一", scope):
            lines = [(o, line) for o, line in lines if o["id"] == orders[0]["id"]]
        elif pending.get("candidates") and not named and not re.search("改退|重选|换一件", t):
            lines = [(o, line) for o, line in lines if line["line_id"] in pending["candidates"]]
        if place:
            lines = [(o, line) for o, line in lines if o["place"] == place]
        elif pending.get("line_id") and not explicit and not named and not re.search("改退|重选|换一件|刚买|最新", t):
            lines = [(o, line) for o, line in lines if line["line_id"] == pending["line_id"]]
        if named:
            lines = [(o, line) for o, line in lines if line["id"] in named]
        elif not explicit and re.search("[A-Z]{3,}", scope):
            lines = []  # Unknown product name, never fall through to another order.
        elif re.search("退这款|退这一款|退第", scope):
            target = self.referenced()
            lines = [(o, line) for o, line in lines if line["id"] == target]
        if "耳机" in scope or re.search("音箱|音响", scope):
            speaker = bool(re.search("音箱|音响", scope))
            lines = [(o, line) for o, line in lines if (self.catalog[line["id"]]["kind"] == "音箱") == speaker]
        eligible = [(o, line) for o, line in lines if line["eligible"] and not line.get("receipt")]
        if self.check_order:
            if len(lines) == 1:
                order, line = lines[0]
                result = "当前可以申请退货" if eligible else "当前无法申请退货"
                self.lines.append(f"送到{order['place']}的 {self.catalog[line['id']]['name']} {result}。")
            else:
                self.lines.append("需要先确认具体订单。请在「我的订单」里选择商品，或告诉我订单号。")
            self.note("售后", "核对当前订单的可退状态，未提交申请")
            self.button("orders", "查看订单")
            return
        self.exclude = {line["id"] for _, line in eligible}
        self.mem.pop("pending", None)
        self.note("售后", f"核对订单和退货资格，符合 {len(eligible)} 项")
        if not eligible:
            self.lines.append("没找到符合条件的商品，请核对订单是否已签收、已过退货期或已退货。")
            self.button("orders", "查看订单")
        elif len(eligible) > 1:
            self.mem["pending"] = {"paused": False, "candidates": [l["line_id"] for _, l in eligible]}
            places = list(dict.fromkeys(o["place"] for o, _ in eligible))
            if len(places) == len(eligible):
                self.lines.append(f"有 {len(eligible)} 件可退，想退送到" + "还是".join(places) + "的那件？")
            else:
                self.lines.append("有多件可退，请在订单中选择具体商品，或告诉我订单号。")
                self.button("orders", "选择订单")
        else:
            order, line = eligible[0]
            self.mem["pending"] = {"line_id": line["line_id"], "paused": False}
            product = self.catalog[line["id"]]
            self.lines.append(f"送到{order['place']}的 {product['name']} × {line['qty']} 可以退，"
                              f"订单 {order['id']}。请核对后确认。")
            self.button("refund", f"确认退货 · {order['place']}", line["line_id"])

    def consult(self, shopping):
        t = self.text
        data = self.plan("咨询", has_focus=bool(self.focus), suggestions=len(self.previous))
        if self.policy or data.get("topic") == "policy":
            self.lines.append("模拟商城支持签收后 7 天内申请退货，按整行商品退回。在已签收订单里选择商品即可办理。")
            self.note("咨询", "查询商城退货规则")
            return False, ""
        anc = "降噪" in t or data.get("anc") is True
        if re.search("不(要|用|需要|必).*降噪", t):
            anc = False
        kind = self.kind or (data.get("kind") if data.get("kind") in tuple(KINDS) else "")
        if shopping and (self.rank is None or self.picking) and not re.search("比较|对比|区别", t):
            self.note("咨询", "提取选购条件" + (" · 主动降噪" if anc else "") + (f" · {kind}" if kind else ""))
            return anc, kind
        target = self.selection.resolve()
        if len(self.named) >= 2:
            self.cards = self.named[:2]
            remember_batch(self.mem, self.cards)
        elif (self.compare_items or re.search("比较|对比|区别|哪个好", t) or data.get("topic") == "compare") and len(self.previous) >= 2:
            self.cards = self.previous[:2]
        elif target in self.catalog:
            self.cards = [target]
            self.mem["subject"] = target
        if self.cards:
            self.note("咨询", f"核对 {len(self.cards)} 款商品参数")
            self.lines.extend(specs(self.catalog[i]) for i in self.cards)
            if len(self.cards) == 1 and self.catalog[self.cards[0]].get("color"):
                self.lines.append("配色为" + self.catalog[self.cards[0]]["color"] + "。")
        elif not shopping and self.selection.ids and (self.selection.has_detail or self.rank):
            self.note("咨询", "核对候选商品，等待澄清")
            self.lines.append(self.selection.clarification())
        elif not shopping:
            self.note("咨询", "等待确认商品")
            self.lines.append("想了解哪一款？从商品详情里提问，或直接告诉我商品名称。")
        return anc, kind

    def shop(self, anc, kind):
        t = self.text
        data = self.plan("购物", suggestions=len(self.previous), has_focus=bool(self.focus),
                         previous_min_price=min(self.previous_prices, default=None),
                         previous_max_price=max(self.previous_prices, default=None),
                         anc=anc, kind=kind, replacing=bool(self.exclude))
        intent = "recommend" if self.editing else data.get("intent")
        if not self.editing and re.search(NEGATIVE, self.selection.text if self.reselect else t) and (self.picking or intent == "add" or self.mem.get("choosing")):
            self.mem.pop("choosing", None)
            self.lines.append("好的，购物车保持原样。")
            self.note("购物", "取消加购建议")
            return
        if re.search("结账|结算|去下单", t) or (intent == "checkout" and not self.picking):
            self.note("购物", "核对购物车")
            self.lines.append("购物车有商品，可以去核对并模拟下单。" if self.state["cart"] else "购物车还是空的，先挑件商品吧。")
            self.button("checkout" if self.state["cart"] else "cart", "去结算" if self.state["cart"] else "查看购物车")
            return
        if self.picking or (intent == "add" and not self.spec_question):
            target = self.selection.resolve(data.get("rank"))
            if target not in self.catalog:
                self.mem["choosing"] = self.selection.group
                self.lines.append(self.selection.clarification())
                self.note("购物", "没有唯一匹配，保留候选顺序")
                return
            self.cards = [target]
            self.mem["subject"] = target
            self.mem.pop("choosing", None)
            p = self.catalog[target]
            color = f"（{p['color']}）" if p.get("color") else ""
            self.lines.append(f"你选的是 {p['name']}{color}，¥{p['price']}。点下方按钮加入购物车。")
            self.note("购物", f"核对商品 {p['name']}{color}，等待确认")
            self.button("add", "加入购物车", target)
            return
        if "购物车" in t or intent == "cart":
            qty = sum(item["qty"] for item in self.state["cart"])
            self.lines.append(f"购物车里有 {qty} 件商品。")
            self.button("cart", "查看购物车")
            self.note("购物", "读取购物车")
            return
        self.recommend(data, anc, kind)

    def recommend(self, data, anc, kind):
        if not self.exclude and self.mem.get("pending"):
            pending = self.mem["pending"]
            ids = pending.get("candidates", [pending.get("line_id")])
            self.exclude = {line["id"] for order in self.state["orders"] for line in order["lines"]
                            if line["line_id"] in ids}
        fallback = ""
        if self.exclude:
            fallback = "音箱" if all(self.catalog[i]["kind"] == "音箱" for i in self.exclude) else "耳机"
        reference = None
        if self.named or self.rank or re.search("这款|比它", self.shopping) or not self.previous_prices:
            reference = self.catalog.get(self.referenced())
        previous = self.mem.get("filters", {})
        filters = self.request.merge(previous, data, kind=kind, anc=anc,
                                     reference=reference, prices=self.previous_prices, fallback_category=fallback)
        self.mem["filters"] = filters.model_dump()
        self.labels = filters.labels()
        skip = set(self.previous) if re.search(SWAP, self.shopping) else set()
        candidates = [p for i, p in self.catalog.items() if i not in self.exclude and i not in skip]
        options = [p for p in candidates if filters.accepts(p)]
        chosen = sorted(options, key=filters.score)[:filters.count]
        # A refusal applies until the customer changes the category or color.
        if (self.request.reset or (previous.get("category") != filters.category and not self.request.category_action)
                or previous.get("colors") != filters.colors):
            self.mem.pop("keep_color", None)
        if self.request.keep_color and filters.colors:
            self.mem["keep_color"] = True
        offer = not self.mem.get("keep_color") and suggest_color_change(filters, chosen, candidates)
        if offer:
            self.mem["offer_color"] = True
        self.cards = [p["id"] for p in chosen]
        remember_batch(self.mem, self.cards)
        self.note("购物", f"选出 {len(chosen)} 款" + (" · 已排除待退商品" if self.exclude else ""))
        self.lines.append(describe(filters, chosen, offer))

    def run(self, query=None, favorites=()):
        if saved_items.wants_favorites(self.shopping, self.mem):
            self.path, self.planner = "favorites", None
            if re.search(RETURN + "|" + SHIP, self.text):
                self.after_sales()
            saved_items.handle(self, favorites)
            roles = []
        elif self.offer_reply is not None:
            self.path, self.planner = "preference", None
            roles = []
            if self.offer_reply:
                self.request.clear.add("color")
                self.recommend({}, False, "")
            else:
                self.mem["keep_color"] = True
                self.note("购物", "保留原来的颜色限制")
                self.lines.append("好的，继续按原来的颜色筛选。")
        elif query:
            self.path = "lookup"
            roles = ["购物"] if query == "cart" else ["售后"]
        else:
            roles = self.route()
        if "售后" in roles:
            self.after_sales()
        anc, kind = self.consult("购物" in roles) if "咨询" in roles else (False, "")
        if "购物" in roles:
            self.shop(anc, kind)
        if self.path != "favorites" and (self.cards or self.labels or "购物" in roles and not query):
            self.mem.pop("favorite_batch", None)
        return dict(text="\n\n".join(self.lines) or "我能帮你挑选商品、比较参数、查物流和办理退货。试试“推荐两款 500 元以内的降噪耳机”。",
                    steps=self.steps, products=self.cards, actions=self.actions, memory=self.mem,
                    route=self.path, planner_calls=self.calls, filters=self.labels)


def reply(text, state, products, memory, focus=None, planner=None, *, favorites=()):
    # Context-free answers bypass candidate parsing and all model calls.
    fixed = faq.lookup(text)
    if fixed:
        step = dict(role="常见问题", detail=f"匹配「{fixed[0]}」", source="local")
        saved = deepcopy(memory or {})
        saved.pop("offer_color", None)
        return dict(text=fixed[1], steps=[step], products=[], actions=[],
                    memory=saved, route="faq", planner_calls=0)
    query = faq.local_query(text)
    return Turn(text, state, products, memory, focus, None if query else planner).run(query, favorites)
