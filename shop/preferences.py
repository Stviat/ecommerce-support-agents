"""Conversation-scoped recommendation preferences, kept separate from cart selections."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from shop.references import colors


KINDS = {"头戴式": "头戴", "开放式": "开放|耳挂", "入耳式": "入耳", "音箱": "音箱|音响"}
SWAP = "换一款|换两款|换几款|换一批|换个|其他的|别的款|再来两款|再推荐[一二两三四五六七八九1-9][个款副只台]"
SCENES = "运动|通勤|办公|户外|游戏|居家|旅行|学习"
DIGITS = "零一二三四五六七八九"

# Explicitly selecting both categories must survive the pending return's default category.
BOTH = "耳机或音箱"
CATEGORY = r"(?:耳机|音箱|音响)"
EXPAND = re.compile(
    rf"{CATEGORY}(?:我)?也(?:行|可以|好|成|要|接受|看看|考虑|能接受|没问题)|"
    rf"也(?:可以|能)?(?:是|选|看看?|考虑|接受|加上)?(?:蓝牙)?{CATEGORY}|"
    rf"(?:不限于?|不局限于|不只(?:是|看|限于)?|不光是|不一定(?:是|要|非得是)?){CATEGORY}|"
    rf"{CATEGORY}(?:和|或是?|或者|还是|、|跟|以及)?{CATEGORY}(?:都|均)?(?:行|可|好|考虑)|"
    rf"(?:加上|也算上){CATEGORY}|(?:品类|类别)不限"
)
REPLACE = re.compile(
    rf"(?:换成|改成|换为|改为|换到|换个|换一[个款台副]|换看|只看|只要|改看|改选|换|那就)(?:蓝牙)?{CATEGORY}|"
    rf"(?:换成|换为|改成|改为|只看|改看)[^，。；,;]{{1,12}}{CATEGORY}|"
    r"其他(?:条件|要求)?不变|同样(?:的)?(?:条件|要求)|按(?:刚才|之前|原来)(?:的)?(?:条件|要求)"
)
EXCLUDE_CATEGORY = re.compile(
    rf"(?:不要|不看|不考虑|不想要)({CATEGORY})|"
    rf"({CATEGORY})(?:就|也)?(?:不要|不看|不考虑)(?:了|吧)?(?=$|[，,。！？;；])"
)
# A vague request for a low price changes ranking, never invents a numeric ceiling.
LOW_PRICE = re.compile(
    r"(?:价[格钱位]|预算|售价)(?:上)?(?:不要|别|不能|不宜|不用|不想|不必)(?:太|过|那么|很|特别)?高(?!于)|"
    r"(?:不要|别|不能|不想要|不用)(?:太|过|那么|很|特别)?贵|尽量(?:便宜|实惠|省钱)|实惠点|平价"
)


def price_limits(text):
    """Normalize literal prices to an inclusive interval in whole yuan."""
    text = re.sub("(?:不要|别|不能)(超过|高于|低于)", r"不\1", text)
    text = re.sub("([一二两三四五六七八九])百", lambda m: str(DIGITS.index(m[1].replace("两", "二")) * 100), text)
    span = re.search(r"(\d+)元?(?:到|至|[-~～–])[¥￥]?(\d+)(?!\d|小时|[hH])", text)
    if span:
        return int(span[1]), int(span[2])
    low = high = None
    for m in re.finditer(r"(\d+)(元|块)?", text):
        amount = int(m[1])
        prefix, suffix = text[:m.start()].rstrip("¥￥"), text[m.end():]
        if re.match(r"(?:个)?(?:小时|分钟|天|款|副|件|[hH])", suffix) and not m[2]:
            continue
        if prefix.endswith(("不低于", "至少", "最低", "不少于")) or suffix.startswith(("以上", "起")):
            low = amount
        elif re.search("(?:不高于|不超过|不超|上限|最多)$", prefix) or suffix.startswith(("以内", "以下", "之内", "内")):
            high = amount
        elif re.search("(?:高于|大于|超过)$", prefix) or (prefix.endswith("比") and suffix.startswith("贵")):
            low = amount + 1
        elif re.search("(?:低于|小于|不到)$", prefix) or (prefix.endswith("比") and suffix.startswith("便宜")):
            high = amount - 1
        elif (m[2] or suffix.startswith(("左右", "的有吗"))
              or re.search("(?:预算|上限|价位|价格)(?:是|为|改成|提高到|调到|降到|到)?$", prefix)):
            high = amount
    return low, high


def preference(text):
    if LOW_PRICE.search(text):
        return "price"
    if re.search("长续航|续航(?:时间)?(?:更|最)?(?:长|久|强)|更耐用|更持久", text):
        return "battery"
    if re.search("更贵|贵一?点|贵一些|再贵|贵的|价[格位]更高", text):
        return "higher"
    if re.search("便宜|更实惠|更低价|再低|价[格位]更低", text):
        return "lower"
    if re.search("轻|舒适|舒服|久戴|长时间", text):
        return "light"


Scene = Literal["运动", "通勤", "办公", "户外", "游戏", "居家", "旅行", "学习"]
ClearField = Literal["color", "price", "kind", "scene", "battery", "anc", "count", "sort"]
COUNT = re.compile(r"(?<![第上下这那\d])([1-9一二两三四五六七八九])[个款副只台]")
HOURS = re.compile(r"(\d{1,3})\s*(?:个)?(?:小时|[hH])")
RESET = re.compile("从头|重新(?:给我|帮我)?(?:来|选|挑|推荐|开始)|清空(?:所有)?(?:条件|偏好)|全部不限|不要之前的条件")
FIELDS = {
    "color": "颜色|配色|色系", "price": "预算|价[格位钱]|价格区间|价钱|钱",
    "kind": "款式|佩戴方式|类型|耳机类型|耳机样式|样式|外形",
    "anc": "(?:主动)?降噪", "scene": "用途|场景|使用场景", "battery": "续航(?:时间)?",
    "count": "数量|款数", "sort": "排序|重量",
}
RELAX = ("不限(?:制)?|随意|随便|都(?:行|可以|行了)|无所谓|不挑|不重要|不管|没(?:有)?要求|不考虑|不要求|不限制|无要求|"
         "不用管|不用考虑|不需要|不再要求|没有限制|不看|取消|去掉|放开|放宽|忽略|不在意|不是必须|不强求")
CLEAR = {field: re.compile(fr"(?:{phrase})(?:方面|就|也|上|的要求)?(?:{RELAX})|(?:{RELAX})(?:对)?(?:{phrase})")
         for field, phrase in FIELDS.items()}
OTHER_COLOR = r"其他(?:的)?颜色|别的颜色|其他配色|换个颜色|换种颜色"
KEEP_COLOR = re.compile(
    rf"(?:先|暂时)?(?:不(?:用|要|想|需要)?|别)(?:再)?"
    rf"(?:(?:看(?:看)?|考虑|选|换成|接受)?(?:{OTHER_COLOR})|(?:放宽|更换|换|改)(?:颜色|配色)(?:限制)?)|"
    rf"(?:{OTHER_COLOR})(?:先)?(?:不要|不看|不用|不考虑)|"
    r"(?:颜色|配色)(?:保持不变|不变|(?:不(?:要|用)?|别)(?:换|改|变|放宽))"
)


def number(match):
    digit = match[1].replace("两", "二")
    return int(digit) if digit.isdigit() else DIGITS.index(digit)


def palette(text, catalog):
    """Recognise named finishes and basic hue families, including requested alternatives."""
    exact, hues = colors(text, catalog)
    return sorted(exact | hues)


def color_changes(text, catalog):
    """Keep a price/feature negation out of the color phrase it follows or precedes."""
    text = LOW_PRICE.sub("，", text)
    text = re.sub(r"(?:不要|别|不想要|不需要)(?:超过|高于|低于|太|带|主动降噪|降噪|头戴|入耳|开放)", "，", text)
    want, avoid = set(), set()
    for part in re.split(r"[，,。；;]|改成|换成|改为|还是要|只要|而要", text):
        denial = re.search("不要|排除|除了|不想要|不喜欢|别给我|不考虑|不选", part)
        if not denial:
            want.update(palette(part, catalog))
            continue
        before, after = part[:denial.start()], part[denial.end():]
        if after in ("", "了", "吧"):
            avoid.update(palette(before, catalog))
        else:
            want.update(palette(before, catalog))
            avoid.update(palette(after, catalog))
    return sorted(want), sorted(avoid - want)


def format_colors(values):
    return "或".join(c + "色" if len(c) == 1 else c for c in values)


Color = Annotated[str, Field(pattern=r"^[\u4e00-\u9fff]{1,12}$")]


class Preferences(BaseModel):
    """Only validated, non-identifying slots may cross the model boundary."""
    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)
    category: Literal["耳机", "音箱", "耳机或音箱", ""] = ""
    kind: Literal["头戴式", "入耳式", "开放式", ""] = ""
    colors: list[Color] = Field(default_factory=list, max_length=32)
    excluded: list[Color] = Field(default_factory=list, max_length=32)
    min_price: int | None = None
    budget: int | None = None
    anc: bool | None = None
    scene: Scene | None = None
    min_hours: int | None = None
    sort: Literal["battery", "light", "price"] | None = None
    count: int = Field(default=2, ge=1, le=9)
    direction: Literal["higher", "lower"] | None = None
    anchor: int | None = None

    def accepts(self, p):
        color = p.get("color", "")
        if self.colors and not any(c in color for c in self.colors):
            return False
        if any(c in color for c in self.excluded):
            return False
        speaker = p["kind"] == "音箱"
        if self.category in ("音箱", "耳机") and (self.category == "音箱") != speaker:
            return False
        # In a mixed search, wearing style and headphone ANC only constrain headphones.
        if not (speaker and self.category == BOTH):
            if self.kind and p["kind"] != self.kind:
                return False
            if self.anc is not None and p["anc"] != self.anc:
                return False
        if self.min_hours is not None and p["battery"] < self.min_hours:
            return False
        if self.min_price is not None and p["price"] < self.min_price:
            return False
        if self.budget is not None and p["price"] > self.budget:
            return False
        if self.anchor is not None:
            return p["price"] > self.anchor if self.direction == "higher" else p["price"] < self.anchor
        return True

    def matches_scene(self, p):
        return bool(self.scene and any(self.scene in tag for tag in p.get("tags", [])))

    def score(self, p):
        if self.anchor is not None and not self.sort:
            primary = abs(p["price"] - self.anchor)
        elif self.sort == "battery":
            primary = -p["battery"]
        elif self.sort == "light":
            primary = p["weight"]
        else:
            primary = p["price"]
        gap = abs(p["price"] - self.anchor) if self.anchor is not None else p["price"]
        return (not self.matches_scene(p), primary, gap, p["price"])

    def labels(self, *, required_only=False):
        prefix = "耳机限" if self.category == BOTH else ""
        result = [v for v in (self.category, prefix + self.kind if self.kind else "", format_colors(self.colors)) if v]
        if self.excluded:
            result.append("排除" + format_colors(self.excluded))
        if self.min_price is not None:
            result.append(f"至少 ¥{self.min_price}")
        if self.budget is not None:
            result.append(f"不超过 ¥{self.budget}")
        if self.anchor is not None:
            result.append(("高于" if self.direction == "higher" else "低于") + f" ¥{self.anchor}")
        if self.anc is not None:
            result.append(prefix + ("主动降噪" if self.anc else "无主动降噪"))
        if self.min_hours is not None:
            result.append(f"续航至少 {self.min_hours} 小时")
        if required_only:
            return result
        if self.scene:
            result.append(self.scene + "优先")
        if self.sort:
            result.append({"battery": "长续航优先", "light": "轻量优先", "price": "低价优先"}[self.sort])
        return result + [f"{self.count} 款"]


class Request:
    """Extract changes once. Only the recommendation branch commits the merged state."""
    def __init__(self, text, catalog):
        self.text = text
        self.reset = bool(RESET.search(text))
        self.clear = {key for key, pattern in CLEAR.items() if pattern.search(text)}
        self.keep_color = bool(KEEP_COLOR.search(text))
        if self.keep_color:
            self.clear.discard("color")
        elif re.search(OTHER_COLOR, text):
            self.clear.add("color")
        self.low, self.high = price_limits(text)
        self.count = COUNT.search(text)
        self.single = bool(re.search("来个|来款|要个|挑个|选个|推荐个|给个|一对", text))
        self.sort = preference(text)
        self.hours = HOURS.search(text)
        self.scene = re.search(SCENES, text.replace("跑步", "运动").replace("上班路上", "通勤"))
        target = re.split("换成|改成|改为|换到|换为", text)[-1]
        self.kind = next((k for k, word in KINDS.items() if re.search(word, target)), "")
        self.category = "音箱" if self.kind == "音箱" else "耳机" if self.kind or "耳机" in text else ""
        self.category_action = None
        excluded = EXCLUDE_CATEGORY.search(text)
        if excluded:
            self.category_action = "replace"
            self.category = "音箱" if (excluded[1] or excluded[2]) == "耳机" else "耳机"
        elif EXPAND.search(text):
            self.category_action = "expand"
            if ("耳机" in text and re.search("音箱|音响", text)
                    or re.search("品类不限|类别不限|不限|不局限|不只|不光|不一定", text)):
                self.category = BOTH
        elif self.category and REPLACE.search(text):
            self.category_action = "replace"
        if re.search("不(?:用|必|要)(?:主动)?降噪|降噪(?:可有可无|不必|不要|不用)", text):
            self.clear.add("anc")
        if re.search("不(?:用|要|必)(?:长)?续航|续航不作要求", text):
            self.clear.add("battery")
        if re.search("不(?:需要|用|要|必)(?:适合)?(?:" + SCENES + ")", text):
            self.clear.add("scene")
        if re.search("不(?:限|要求|要|用)(?:是)?(?:头戴|入耳|开放)(?:式)?", text):
            self.clear.add("kind")
        self.colors, self.excluded = color_changes(target, catalog)
        self.catalog = catalog

    def is_edit(self, active):
        """A request to change constraints must not turn into an add-to-cart suggestion."""
        t = self.text
        if re.search("加购|购物车|去下单|结算|就买|买这|买那|买第|要这[个款副]|要那[个款副]|第[一二两三四五六七八九1-9]|之前那|上一批|刚才那|退货|退掉|继续退|物流|订单", t):
            return False
        if re.search("推荐|想买|挑选|选购|帮我选|帮我挑|偏好|我喜欢|再来|帮我找", t):
            return True
        if re.search("哪款|对比|比较|区别|哪一个|多少钱|怎么样|多长|多久|什么颜色|几小时|多少小时|支持吗|降噪吗|多重|有多", t):
            return False
        if self.clear or self.reset or self.keep_color or self.category_action:
            return True
        if re.search("这款|那款|那副|这个|那个|它|这两|那两|刚刚|之前|里面|其中", t):
            return False
        if self.category or self.colors or self.excluded or self.scene or self.hours or "降噪" in t:
            return bool(active or self.category or re.search("想要|有没有|请给|来个", t))
        return bool(active and (self.count or self.low is not None or self.high is not None
                                or self.sort or re.search("换一批|换几款|其他的", t)))

    def merge(self, previous, data, *, kind, anc, prices, reference, fallback_category):
        t = self.text
        category = self.category
        if not category and not previous and kind:
            category = "音箱" if kind == "音箱" else "耳机"
        old = previous.get("category")
        if self.category_action == "expand" and not self.reset and old and old != category:
            category = BOTH
        changed = category and old not in (None, "", category)
        fresh = self.reset or bool(changed and not self.category_action)
        p = Preferences() if fresh else Preferences.model_validate(previous)
        if fresh:
            prices = []
        p.category = category or p.category or fallback_category
        clear = self.clear.copy()
        # Model hints are deltas. Never drop unrelated filters on an ungrounded reset.
        requested = data.get("clear")
        if isinstance(requested, list):
            for key in FIELDS:
                if key in requested and re.search(FIELDS[key], t) and re.search(RELAX + "|不强求|不要|免了", t):
                    clear.add(key)
        # “价格不要太高” must not let a planner discard an existing hard budget.
        if self.sort == "price" and "price" not in self.clear:
            clear.discard("price")
        style = self.kind or (kind if not previous else "")
        if "kind" in clear or p.category == "音箱":
            p.kind = ""
        elif style and style != "音箱":
            p.kind = style
        if "anc" in clear or (changed and p.category == "音箱" and "降噪" not in t):
            p.anc = None
        elif re.search("不支持降噪|不带(?:主动)?降噪|没有降噪功能", t):
            p.anc = False
        elif "降噪" in t or anc and not previous:
            p.anc = True

        if "color" in clear and not self.keep_color:
            other = re.search(OTHER_COLOR, t)
            p.colors, p.excluded = [], p.colors if other else []
        if self.colors:
            p.colors, p.excluded = self.colors, self.excluded
        elif self.excluded:
            p.excluded = sorted(set(p.excluded + self.excluded))
            p.colors = [c for c in p.colors if not any(x in c or c in x for x in p.excluded)]
        elif "color" not in clear and not p.colors and isinstance(data.get("color"), str):
            clue = data["color"]
            if clue and clue in t:
                p.colors = palette(clue, self.catalog)

        if "scene" in clear:
            p.scene = None
        elif self.scene:
            p.scene = self.scene[0]
        elif not p.scene and not self.clear and isinstance(data.get("scene"), str) and re.fullmatch(SCENES, data["scene"]):
            p.scene = data["scene"]
        if "battery" in clear:
            p.min_hours = None
            if p.sort == "battery":
                p.sort = None
        elif self.hours:
            p.min_hours = int(self.hours[1])
        elif type(data.get("min_hours")) is int and "续航" in t:
            p.min_hours = data["min_hours"]
        if "count" in clear:
            p.count = 2
        elif self.count:
            p.count = number(self.count)
        elif self.single:
            p.count = 1
        elif (fresh or not previous or re.search("来个|一对|两对|一部|给个", t)) and type(data.get("count")) is int and 1 <= data["count"] <= 9:
            p.count = data["count"]

        low, high = self.low, self.high
        explicit = low is not None or high is not None
        prefer = self.sort
        if (not prefer and not self.clear and not self.category_action
                and data.get("preference") in ("higher", "lower", "battery", "light")):
            prefer = data["preference"]
        relative = prefer in ("higher", "lower") and (
            not explicit or reference is not None or bool(re.search("更贵|更便宜|贵一点|便宜一点", t)))
        if "price" in clear:
            p.min_price = p.budget = None
            if "预算" not in t:
                p.anchor = p.direction = None
        if (not explicit and not relative and prefer != "price" and "price" not in clear
                and (not previous or fresh or re.search("预算|元|块|价位", t))):
            low, high = (v if type(v) is int and v >= 0 else None
                         for v in (data.get("min_price"), data.get("budget")))
        if low is not None or high is not None:
            p.min_price, p.budget = low, high
            p.anchor = p.direction = None
        if "sort" in clear or "price" in clear and p.sort == "price":
            p.sort = None
        if prefer == "price":
            p.sort = "price"
            p.anchor = p.direction = None
        if prefer in ("light", "battery") and "sort" not in clear and "battery" not in clear:
            p.sort = prefer
        if relative:
            if p.sort == "price":
                p.sort = None
            if reference:
                prices = [reference["price"]]
                if not category and p.category != BOTH:
                    p.category = "音箱" if reference["kind"] == "音箱" else "耳机"
            if prices:
                p.anchor = max(prices) if prefer == "higher" else min(prices)
                p.direction = prefer
        elif (not self.category_action and re.search("推荐|重新|最便宜|最贵", t)
              and not re.search("再推荐|继续|仍然|还是", t)):
            p.anchor = p.direction = None
        return p


def suggest_color_change(p, chosen, candidates):
    """Only offer a relaxation that could produce an actual alternative."""
    if not p.colors:
        return False
    if chosen:
        if p.anchor is None or p.direction != "higher":
            return False
        diff = chosen[0]["price"] - p.anchor
        if diff < 200 or diff < p.anchor * 0.5:
            return False
    loose = p.model_copy(update={"colors": []})
    return any(loose.accepts(item) and not p.accepts(item)
               and (not chosen or item["price"] < chosen[0]["price"]) for item in candidates)


def describe(p, chosen, offer):
    if not chosen:
        constraints = "、".join(p.labels(required_only=True))
        tip = "要放宽颜色限制吗？" if offer else "可以调整一下筛选条件。"
        return f"暂时没有满足「{constraints}」的商品。{tip}" if constraints else "暂时没有其他符合条件的商品。"
    labels = []
    for item in chosen:
        attrs = [f"¥{item['price']}"]
        if item.get("color"):
            attrs.insert(0, item["color"])
        if p.sort == "battery" or p.min_hours is not None:
            attrs.append(f"续航 {item['battery']} 小时")
        labels.append(f"{item['name']}（{'，'.join(attrs)}）")
    prefix = f"符合条件的只有 {len(chosen)} 款。" if len(chosen) < p.count else ""
    if p.anchor is not None:
        diff = chosen[0]["price"] - p.anchor
        change = f"比刚才的 ¥{p.anchor} " + ("贵" if diff > 0 else "便宜") + f" {abs(diff)} 元"
        line = prefix + "、".join(labels) + "。" + ("第一款" if len(chosen) > 1 else "") + change + "。"
        if offer:
            line += "价差较大。如果只想稍微加点预算，要看看其他颜色吗？"
        return line
    if p.scene and p.matches_scene(chosen[0]):
        reason = f"优先推荐适合{p.scene}的款式"
    elif len(chosen) == 1:
        reason = "推荐这款"
        if p.category == BOTH:
            reason += "音箱" if chosen[0]["kind"] == "音箱" else "耳机"
    else:
        reason = {"battery": "按续航从长到短", "light": "按重量从轻到重"}.get(p.sort, "按价格从低到高")
    return prefix + reason + "，" + "、".join(labels) + "。"
