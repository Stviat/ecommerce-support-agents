"""Ground one reference against the product cards shown to this conversation."""
import re

# Derive exact names from the catalog. Basic color words intentionally match a family.
HUE = re.compile(r"[黑白蓝橙红黄绿紫灰粉棕银金青]")
EXTREMES = (
    (r"续航(?:时间)?(?:更|较|最)?(?:久|长|强)|最耐用", "battery", max),
    (r"续航(?:时间)?(?:更|较|最)?短", "battery", min),
    (r"(?:更|较|最|偏)?贵|价[格位]?(?:更|较|最)?高", "price", max),
    (r"便宜|价[格位]?(?:更|较|最)?低", "price", min),
    (r"轻[一的点]|[最较更]轻", "weight", min),
)


def card(product):
    """Only catalog facts. No internal ID, account, order, or transcript."""
    return {k: product[k] for k in ("name", "color", "kind", "price", "battery", "weight", "anc")
            if k in product}


def remember_batch(memory, ids):
    old = memory.get("suggestions", [])
    if ids != old and old:
        memory["earlier"] = old.copy()
    memory["suggestions"] = ids.copy()
    memory.pop("subject", None)
    memory.pop("choosing", None)


def colors(text, catalog):
    text = re.sub("蓝牙|白天|黑科技|金属|黄金|白噪音|黑名单|小红书", "", text.replace("橘", "橙"))
    names = {p["color"] for p in catalog.values() if p.get("color")}
    exact = {c for c in names if c in text}
    for c in exact:
        text = text.replace(c, "")
    return exact, set(HUE.findall(text))


class Selection:
    """A model hint cannot override explicit evidence, conflicting clues, or a tie."""
    def __init__(self, text, catalog, memory, focus, named, rank, kind):
        self.text = text
        self.catalog = catalog
        self.focus = focus
        self.subject = memory.get("subject")
        self.named = named
        self.rank = rank
        self.kind = kind
        self.earlier = bool(re.search("前一批|上一批", text) or (memory.get("earlier") and
                            re.search("上次|先前|之前|最早|最开始|刚开始|第一批", text)))
        if not re.search("这批|刚才|当前", text) and memory.get("choosing") == "earlier":
            self.earlier = True
        self.group = "earlier" if self.earlier else "suggestions"
        self.ids = [i for i in memory.get(self.group, []) if i in catalog]
        self.exact, self.hues = colors(text, catalog)
        self.price = re.search(r"(?:[¥￥](\d+)|(\d+)(?:元|块))", text)
        self.hours = re.search(r"(\d+)(?:小时|[hH])", text)
        self.extreme = next(((k, fn) for pattern, k, fn in EXTREMES if re.search(pattern, text)), None)
        self.has_color = bool(self.exact or self.hues or re.search("色的|色那|色这", text))
        self.has_detail = bool(self.has_color or kind or self.price or self.hours or self.extreme)
        self.within_batch = bool(self.ids and (self.earlier or re.search(
            r"(?:刚才|这|那|上面|刚刚|前面)(?:的)?(?:[两二三四五六七八九\d]款|些|几个|批)|里面|其中|那[款副个]的?$", text)))
        self.matches = []

    def context(self):
        fields = {}
        if self.ids:
            fields["candidates"] = [card(self.catalog[i]) for i in self.ids[:9]]
            fields["earlier_batch"] = self.earlier
        selected = self.focus or self.subject
        if not self.earlier and selected in self.catalog:
            fields["selected"] = card(self.catalog[selected])
        return fields

    def resolve(self, hint=None):
        ids = self.ids.copy()
        if self.rank is not None:
            ids = [ids[self.rank - 1]] if 1 <= self.rank <= len(ids) else []
        if self.named:
            if self.rank is not None or self.earlier:
                ids = [i for i in ids if i in self.named]
            else:
                ids = self.named.copy()
        elif self.rank is None and not self.earlier:
            if self.focus and (not ids or not self.has_detail):
                ids = [self.focus]
            elif not self.has_detail and self.subject in self.catalog and re.search("它|这个|这款|刚才那款", self.text):
                ids = [self.subject]
            elif not self.has_detail and type(hint) is int and not re.fullmatch(
                    "(?:可以[，,]?)?(?:就)?(?:要|买|选)?(?:这个|那个|那款|这款|它|加购)(?:吧|了|的)?", self.text):
                ids = [ids[hint - 1]] if 1 <= hint <= len(ids) else []
            elif self.subject in self.catalog and (not ids or not self.has_detail):
                ids = [self.subject]

        def fits(p):
            c = p.get("color", "")
            if self.has_color and not (self.exact or self.hues):
                return False
            return (all(x == c for x in self.exact) and all(h in c for h in self.hues)
                    and (not self.kind or self.kind == p["kind"])
                    and (not self.price or int(self.price[1] or self.price[2]) == p["price"])
                    and (not self.hours or int(self.hours[1]) == p["battery"]))

        ids = [i for i in ids if fits(self.catalog[i])]
        if ids and self.extreme:
            field, pick = self.extreme
            value = pick(self.catalog[i][field] for i in ids)
            ids = [i for i in ids if self.catalog[i][field] == value]
        self.matches = ids
        return ids[0] if len(ids) == 1 else None

    def clarification(self):
        batch = "上一批" if self.earlier else "这批"
        if not self.ids:
            return "没有对应的推荐记录。可以告诉我商品名，或先让我推荐几款。"
        display = self.matches or self.ids
        labels = [f"第{self.ids.index(i)+1}款 {p['name']}（{p.get('color','')}，¥{p['price']}）"
                  for i in display if i in self.ids for p in [self.catalog[i]]]
        note = "有多款符合" if self.matches else "没有符合全部条件的商品"
        return f"{batch}{note}。{'、'.join(labels)}。想选哪一款？"
