"""Resolve hearted products against the current browser snapshot, never an LLM guess."""
import re

from shop.preferences import DIGITS, Request
from shop.references import EXTREMES, remember_batch


HEART = re.compile(r"收藏(?:夹|列表)?|(?:点过|点了|点亮|标了|标记)?(?:小?红心|爱心|[❤♥]️?)|"
                   r"(?:我最?|最)?喜欢的(?!颜色|色系|款式|品牌|是|类型|风格)")
ADD = re.compile(r"(?:加|放|丢|扔|装|添).{0,10}(?:购物车|购物?袋|车里|车中)|加购|一起买|都买|全买|全加|都加")
CANCEL = re.compile(r"不要(?!下单|结算|太贵|太高|超过)|不想|先别|别加|别放|不加|不买|不用|暂不|取消|移除|清空|删掉|算了|怎么|如何|能否")
MANAGE = re.compile(r"(?:帮我|给我|想|取消|加入|添加到|移出|移除)收藏(?!的)|收藏(?:一下|这[个件款]|那[个件款])")
DIGIT = r"零一二两三四五六七八九十百\d"
NUM = rf"[{DIGIT}]+"
QUANTITY = re.compile(rf"(?<![第{DIGIT}])({NUM})[件个款台副只]")
RANK = re.compile(rf"第({NUM})")
FOLLOW = re.compile(r"都|全部|一起|这[几些两俩]|那[几些两俩]|第[一二三四五六七八九\d]|[两三四五六七八九\d][件款个台副]|只加|[各全]加|耳机|音[箱响]")
PICK = re.compile(rf"(?:就要|我要|选)?(?:第{NUM}[件个款台副只]?[和与、,，]?)+[吧。！!]?")


def _number(s):
    s = s.replace("两", "二")
    if s.isdecimal():
        return int(s)
    return DIGITS.index(s) if len(s) == 1 and s in DIGITS else None


def wants_favorites(text, memory):
    if HEART.search(text):
        return True
    batch = memory.get("favorite_batch")
    if not batch or re.search("推荐|上一批|之前那|上次|刚才推荐", text):
        return False
    return bool((batch.get("choosing") and PICK.fullmatch(text))
                or (ADD.search(text) and FOLLOW.search(text)))


def handle(turn, favorites):
    """The only proposed write is one unit per explicitly matched, current favorite."""
    t = turn.shopping
    explicit = bool(HEART.search(t))
    saved = [pid for pid in turn.catalog if pid in favorites]
    prior = turn.mem.pop("favorite_batch", {})
    choosing = prior.get("choosing") and PICK.fullmatch(t)
    turn.note("购物", f"核对当前浏览器的 {len(saved)} 件收藏")
    if MANAGE.search(t) and not ADD.search(t):
        turn.lines.append("点商品卡片上的爱心就能收藏，再点一次可以取消。")
        return
    if not saved:
        turn.lines.append("收藏夹还是空的。先点商品右上角的爱心，再告诉我想加购哪几件。")
        return
    if not explicit and saved != prior.get("source"):
        turn.lines.append("收藏已变化，请先说“查看我的收藏”重新核对。")
        return
    ids = saved if explicit else prior["shown"]
    # “点红心” identifies the source, not a request for red items.
    request = Request(HEART.sub("", t), turn.catalog)
    filters = request.merge({}, {}, kind=request.kind, anc=False, prices=[],
                            reference=None, fallback_category="")
    if turn.named:
        ids = [pid for pid in ids if pid in turn.named]
    ranks = [_number(s) for s in RANK.findall(t)]
    requested = QUANTITY.search(t)
    wanted = _number(requested[1]) if requested else 2 if "俩" in t else None
    if not ranks and requested and t[:requested.start()].endswith("前") and wanted:
        ranks = list(range(1, wanted + 1)) if wanted <= len(ids) else [None]
    if ranks:
        if any(i is None or not 1 <= i <= len(ids) for i in ranks):
            turn.lines.append("收藏中没有对应的序号，请先查看我的收藏。")
            return
        ids = list(dict.fromkeys(ids[i - 1] for i in ranks))
    ids = [pid for pid in ids if filters.accepts(turn.catalog[pid])]
    if ids and re.search("最|更|便宜的那|贵的那|轻的那", t) and not re.search("对比|比较|区别", t):
        for pattern, key, pick in EXTREMES:
            if re.search(pattern, t):
                target = pick(turn.catalog[i][key] for i in ids)
                ids = [i for i in ids if turn.catalog[i][key] == target]
                break
    if not ids:
        turn.lines.append("收藏里没有符合这些条件的商品。可以说“查看我的收藏”。")
        return

    turn.cards = ids
    remember_batch(turn.mem, ids)
    turn.mem["favorite_batch"] = {"source": saved, "shown": ids.copy()}
    count = len(ids)
    total = sum(turn.catalog[pid]["price"] for pid in ids)
    if not (ADD.search(t) or choosing) or CANCEL.search(t):
        if ADD.search(t):
            turn.lines.append("购物车保持原样。")
        if re.search("对比|比较|区别", t) and count == 2:
            for pid in ids:
                p = turn.catalog[pid]
                turn.lines.append(f"{p['name']} · ¥{p['price']}，续航 {p['battery']} 小时，重 {p['weight']} 克。")
        else:
            turn.lines.append(f"收藏里有这 {count} 件商品，合计 ¥{total}。")
        return

    if (requested or wanted is not None) and wanted != count:
        if wanted and wanted < count:
            turn.mem["favorite_batch"]["choosing"] = True
            turn.lines.append(f"收藏里有 {count} 件符合条件。想加哪几件？请按下方顺序告诉我序号。")
        else:
            turn.lines.append(f"收藏里只有 {count} 件符合条件。请核对红心，或说“把这些都加购”。")
        return
    if count > 1 and re.search("那[个款件副台]|这[个款件副台]|其中一|选一|挑一", t):
        turn.mem["favorite_batch"]["choosing"] = True
        turn.lines.append(f"收藏中有 {count} 件符合条件。你想加哪一件？")
        return
    full = [turn.catalog[i["id"]]["name"] for i in turn.state["cart"] if i["id"] in ids and i["qty"] >= 9]
    if full:
        turn.lines.append("、".join(full) + " 已达到每款 9 件的上限。请先调整购物车数量。")
        turn.button("cart", "查看购物车")
        return
    turn.lines.append(f"已找到你收藏的 {count} 件商品。每款加 1 件，合计 ¥{total}。")
    turn.button("add_favorites", f"确认加入购物车 · {count} 件")
