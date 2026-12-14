"""One shared demo customer, bounded browser conversations and read-only assistants."""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from shop.catalog import PRODUCTS
from shop.store import Store
from shop import team

WEB = Path(__file__).with_name("web")
MAX_SESSIONS = 64
PRODUCT_IDS = frozenset(p["id"] for p in PRODUCTS)


@dataclass
class Conversation:
    revision: str = field(default_factory=lambda: uuid4().hex)
    messages: list = field(default_factory=list)
    memory: dict = field(default_factory=dict)
    busy: bool = False

    def favorite_offer(self):
        """Only the newest message in this browser can authorize an addition."""
        if self.messages:
            last = self.messages[-1]
            for action in last["actions"]:
                if action["type"] == "add_favorites":
                    return action["id"]
        return None

    def retire_favorites(self, status):
        if self.favorite_offer():
            # Earlier API views may still be serialized outside the application lock.
            last = self.messages[-1]
            remaining = [a for a in last["actions"] if a["type"] != "add_favorites"]
            self.messages[-1] = {**last, "actions": remaining, "favorite_status": status}


def cookie_name(request):
    # Cookies normally cross ports. Keep the local and online demos separate.
    return f"soundbay_{request.url.port or 80}"


def conflict(message="页面已更新，请核对后重试"):
    return JSONResponse({"error": message}, status_code=409)


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    op: Literal["cart", "checkout", "receive", "refund", "reset", "clear", "chat", "add_favorites"]
    revision: str
    id: str = ""
    qty: int | None = None
    place: Literal["学校", "家里"] | None = None
    text: str = Field(default="", max_length=500)
    favorites: list[str] = Field(default_factory=list, max_length=len(PRODUCT_IDS))

    @field_validator("favorites")
    @classmethod
    def valid_favorites(cls, ids):
        if len(set(ids)) != len(ids) or not set(ids) <= PRODUCT_IDS:
            raise ValueError("收藏包含重复或无效商品")
        return ids


def bind_favorites(response, favorites):
    """Bind the reviewed subset and the full selection to one fresh action."""
    offers = [a for a in response["actions"] if a["type"] == "add_favorites"]
    if not offers:
        return response
    ids = response["products"]
    if (len(offers) != 1 or not ids or any(i not in favorites for i in ids)
            or len(ids) != len(set(ids))):
        raise ValueError("请重新核对收藏的商品")
    actions = [{**a, "id": uuid4().hex} if a["type"] == "add_favorites" else a
               for a in response["actions"]]
    return {**response, "actions": actions, "favorite_ids": list(favorites), "products": list(ids)}


def create_app(database, planner=None):
    app = FastAPI(title="声屿", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
    store = Store(database, PRODUCTS)
    lock = RLock()
    sessions = OrderedDict()

    def view(chat, snapshot=None):
        return {**(store.state() if snapshot is None else snapshot), "products": PRODUCTS, "revision": chat.revision,
                "messages": list(chat.messages), "online": planner is not None, "favorites_enabled": True}

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/state")
    def state(request: Request, response: Response):
        name = cookie_name(request)
        sid = request.cookies.get(name)
        response.headers["Cache-Control"] = "no-store"
        with lock:
            if sid not in sessions:
                if len(sessions) >= MAX_SESSIONS:
                    idle = next((k for k, v in sessions.items() if not v.busy), None)
                    if idle is None:
                        return JSONResponse({"error": "请稍后再试"}, status_code=503)
                    del sessions[idle]
                sid = uuid4().hex
                sessions[sid] = Conversation()
                response.set_cookie(name, sid, path="/api", httponly=True, samesite="strict")
            sessions.move_to_end(sid)
            return view(sessions[sid])

    def apply(body, sid):
        """Called under lock. Only shared business changes invalidate other sessions."""
        if body.op == "clear":
            sessions[sid] = Conversation()
            return ""
        if body.op == "reset":
            store.reset()
            for key in sessions:
                sessions[key] = Conversation()
            return "已恢复演示订单"
        if body.op == "cart":
            store.cart(body.id, body.qty)
            notice = "购物车已更新" if body.qty else "已从购物车移除"
        elif body.op == "add_favorites":
            ids = sessions[sid].messages[-1]["products"]
            store.add_each(ids)
            notice = f"已加入购物车 · {len(ids)} 件"
        elif body.op == "checkout":
            store.checkout(body.place)
            notice = "模拟下单成功，订单已发货"
        elif body.op == "receive":
            store.receive(body.id)
            notice = "已模拟签收"
        elif body.op == "refund":
            receipt = store.refund(body.id)
            notice = "退货已登记 · " + receipt[:10].upper()
        for chat in sessions.values():
            chat.revision = uuid4().hex
            added = body.op == "add_favorites" and chat is sessions[sid]
            chat.retire_favorites(notice if added else "购物车或订单已更新，请重新核对收藏")
            pending = chat.memory.get("pending", {})
            if body.op == "refund" and (pending.get("line_id") == body.id
                                        or body.id in pending.get("candidates", [])):
                chat.memory.pop("pending", None)
        return notice

    @app.post("/api/command")
    def command(body: Command, request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"error": "仅支持从本地商城操作"}, status_code=403)
        sid = request.cookies.get(cookie_name(request))
        with lock:
            chat = sessions.get(sid)
            if chat is None or body.revision != chat.revision:
                return conflict()
            sessions.move_to_end(sid)
            if body.op == "add_favorites":
                if chat.busy or body.id != chat.favorite_offer():
                    return conflict("这次加购建议已失效，请重新核对收藏")
                if set(body.favorites) != set(chat.messages[-1]["favorite_ids"]):
                    chat.retire_favorites("收藏已变化，请重新核对")
                    chat.revision = uuid4().hex
                    return conflict("收藏已变化，请重新核对")
            if body.op != "chat":
                try:
                    notice = apply(body, sid)
                except ValueError as exc:
                    return JSONResponse({"error": str(exc)}, status_code=400)
                return {**view(sessions[sid]), "notice": notice}
            if not body.text.strip():
                return JSONResponse({"error": "请输入要咨询的内容"}, status_code=400)
            if chat.busy:
                return conflict("客服正在回复，请稍后再试")
            snapshot, memory = store.state(), deepcopy(chat.memory)
            chat.busy = True

        # No application lock or SQLite transaction during model calls.
        try:
            response = team.reply(body.text, snapshot, PRODUCTS, memory, focus=body.id, planner=planner,
                                  favorites=body.favorites)
            with lock:
                if sessions.get(sid) is not chat or body.revision != chat.revision:
                    return conflict()
                response = bind_favorites(response, body.favorites)
                chat.retire_favorites("已开始下一轮对话，加购建议已失效")
                chat.memory = response.pop("memory")
                chat.messages.append({"question": body.text, "focus": body.id, **response})
                del chat.messages[:-30]
                chat.revision = uuid4().hex
                # Business writes would have invalidated the revision checked above.
                return {**view(chat, snapshot), "notice": ""}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        finally:
            with lock:
                chat.busy = False

    app.mount("/assets", StaticFiles(directory=WEB), name="assets")
    return app
