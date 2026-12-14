"""Single-customer demo. One order line is one returnable unit, including its quantity."""
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, timedelta
from threading import RLock
from uuid import uuid4

from policy import Item, ReturnTask
from return_store import ReturnStore


class Store:
    def __init__(self, path, products, *, today=date.today):
        self.path = path
        self.products = {p["id"]: p for p in products}
        self.today = today
        self.returns = ReturnStore(path, user_id="shop-demo", today=today)
        self._lock = RLock()
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS shop_cart (
                id TEXT PRIMARY KEY, qty INTEGER NOT NULL CHECK(qty BETWEEN 1 AND 9))""")
            db.execute("""CREATE TABLE IF NOT EXISTS shop_orders (
                id TEXT PRIMARY KEY, placed TEXT NOT NULL, place TEXT NOT NULL, received TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS shop_lines (
                line_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES shop_orders ON DELETE CASCADE,
                id TEXT NOT NULL, qty INTEGER NOT NULL, price INTEGER NOT NULL)""")
            if not db.execute("SELECT 1 FROM shop_orders LIMIT 1").fetchone():
                self._seed(db)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _order(self, db, place, items, placed, received=None):
        oid = f"SY{placed:%y%m%d}{uuid4().hex[:8].upper()}"
        db.execute("INSERT INTO shop_orders VALUES (?,?,?,?)",
                   (oid, placed.isoformat(), place, received and received.isoformat()))
        for pid, qty in items:
            line = "L" + uuid4().hex[:14].upper()
            db.execute("INSERT INTO shop_lines VALUES (?,?,?,?,?)",
                       (line, oid, pid, qty, self.products[pid]["price"]))
        return oid

    def _seed(self, db):
        day = self.today()
        self._order(db, "家里", [("p1", 1)], day - timedelta(days=5), day - timedelta(days=3))
        self._order(db, "学校", [("p1", 1)], day - timedelta(days=3), day - timedelta(days=1))
        self._order(db, "家里", [("p3", 1)], day)

    def reset(self):
        # Clear only this demo account. New IDs invalidate old confirmation cards.
        with self._lock, self._transaction() as db:
            db.execute("DELETE FROM shop_cart")
            db.execute("DELETE FROM shop_orders")
            owner = (self.returns.user_id,)
            for table in ("events", "applications"):
                db.execute(f"DELETE FROM {table} WHERE task_id IN "
                           "(SELECT task_id FROM tasks WHERE owner_id=?)", owner)
            db.execute("DELETE FROM tasks WHERE owner_id=?", owner)
            self._seed(db)

    def cart(self, id, qty):
        if not isinstance(id, str) or id not in self.products:
            raise ValueError("找不到这件商品")
        if type(qty) is not int or not 0 <= qty <= 9:
            raise ValueError("购物车数量须为 0 至 9 的整数")
        with self._transaction() as db:
            if qty:
                db.execute("""INSERT INTO shop_cart VALUES (?,?)
                           ON CONFLICT(id) DO UPDATE SET qty=excluded.qty""", (id, qty))
            else:
                db.execute("DELETE FROM shop_cart WHERE id=?", (id,))

    def add_each(self, ids):
        """Add one of each confirmed product, rolling back the whole batch on failure."""
        if not isinstance(ids, (list, tuple)) or not ids:
            raise ValueError("请选择要加入购物车的商品")
        ids = tuple(ids)
        if any(not isinstance(pid, str) or pid not in self.products for pid in ids):
            raise ValueError("找不到指定商品，请重新选择")
        if len(set(ids)) != len(ids):
            raise ValueError("商品重复，请重新选择")
        with self._transaction() as db:
            for pid in ids:
                added = db.execute("""INSERT INTO shop_cart(id, qty) VALUES (?, 1)
                                   ON CONFLICT(id) DO UPDATE SET qty=qty+1 WHERE qty<9""", (pid,))
                if not added.rowcount:
                    raise ValueError(f"{self.products[pid]['name']} 已达 9 件上限，本次未加购任何商品")

    def checkout(self, place):
        if not isinstance(place, str) or not 0 < len(place.strip()) <= 80:
            raise ValueError("请填写收货地点")
        with self._transaction() as db:
            items = db.execute("SELECT id,qty FROM shop_cart ORDER BY rowid").fetchall()
            if not items:
                raise ValueError("购物车是空的")
            oid = self._order(db, place.strip(), items, self.today())
            db.execute("DELETE FROM shop_cart")
            return oid

    def receive(self, order_id):
        with self._transaction() as db:
            # A duplicate click must not extend the return window.
            if not db.execute("UPDATE shop_orders SET received=coalesce(received,?) WHERE id=?",
                              (self.today().isoformat(), order_id)).rowcount:
                raise ValueError("找不到此订单")

    def _item(self, row):
        product = self.products[row["id"]]
        return Item(row["line_id"], product.get("color", ""), row["received"] or "", row["place"],
                    True, row["received"], product["name"], row["order_id"])

    def _lines(self, db, line_id=None):
        return db.execute("""
            SELECT l.*, o.placed, o.place, o.received, a.number AS receipt
            FROM shop_orders o JOIN shop_lines l ON o.id=l.order_id
            LEFT JOIN (SELECT a.item_id, a.number FROM applications a JOIN tasks t USING(task_id)
                       WHERE t.owner_id=? AND a.withdrawn=0) a ON a.item_id=l.line_id
            WHERE ? IS NULL OR l.line_id=?
            ORDER BY o.rowid DESC, l.rowid""", (self.returns.user_id, line_id, line_id))

    def state(self):
        orders = {}
        with self._transaction() as db:
            cart = [dict(r) for r in db.execute("SELECT * FROM shop_cart ORDER BY rowid")]
            for row in self._lines(db):
                oid = row["order_id"]
                order = orders.setdefault(oid, dict(id=oid, date=row["placed"], place=row["place"],
                    status="已签收" if row["received"] else "运输中", lines=[], total=0))
                order["total"] += row["price"] * row["qty"]
                eligible = False
                if row["received"] and not row["receipt"]:
                    try:
                        ReturnTask([self._item(row)], today=self.today).check()
                        eligible = True
                    except ValueError:
                        pass
                order["lines"].append(dict(id=row["id"], qty=row["qty"], line_id=row["line_id"],
                                           eligible=eligible, receipt=row["receipt"]))
        for order in orders.values():
            returned = sum(bool(line["receipt"]) for line in order["lines"])
            if returned:
                order["status"] = "已退货" if returned == len(order["lines"]) else "部分退货"
        return dict(cart=cart, orders=list(orders.values()))

    def refund(self, line_id):
        """Called only after the user confirms a specific line. Never issue real payments."""
        if not isinstance(line_id, str) or not line_id:
            raise ValueError("请选择要退货的商品")
        with self._lock:
            with self._transaction() as db:
                row = self._lines(db, line_id).fetchone()
            if not row:
                raise ValueError("找不到这条订单明细，请刷新订单")
            if row["receipt"]:
                return row["receipt"]
            if not row["received"]:
                raise ValueError("商品尚未签收")
            task = self.returns.create([self._item(row)])
            try:
                choice = self.returns.check(task)
                key = self.returns.confirm(choice)
                return self.returns.submit(choice, key).number
            except ValueError:
                # Another worker may have submitted the same line in the meantime.
                with self._transaction() as db:
                    current = self._lines(db, line_id).fetchone()
                if current and current["receipt"]:
                    return current["receipt"]
                raise
