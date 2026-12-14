import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from return_store import ReturnStore
from shop.store import Store


PRODUCTS = [dict(id=f"p{i}", name=f"商品{i}", price=i * 100) for i in range(1, 4)]


class ShopStore(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "demo.db"
        self.day = date(2026, 12, 14)
        self.shop = self.open()

    def open(self):
        return Store(self.path, PRODUCTS, today=lambda: self.day)

    def orders(self):
        return self.shop.state()["orders"]

    def test_two_deliveries_and_retry_after_restart(self):
        transit, school, home = self.orders()
        self.assertEqual([school["place"], home["place"]], ["学校", "家里"])
        self.assertEqual([s["lines"][0]["id"] for s in (school, home)], ["p1", "p1"])
        self.assertFalse(transit["lines"][0]["eligible"])
        self.assertTrue(school["lines"][0]["eligible"])
        line = school["lines"][0]["line_id"]
        number = self.shop.refund(line)
        self.shop = self.open()
        self.assertEqual(self.shop.refund(line), number)
        transit, school, home = self.orders()
        self.assertEqual(school["status"], "已退货")
        self.assertIsNone(home["lines"][0]["receipt"])
        self.assertTrue(home["lines"][0]["eligible"])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT item_id, number FROM applications").fetchall(), [(line, number)])
            self.assertEqual(db.execute("SELECT kind FROM events ORDER BY seq").fetchall(),
                             [("check",), ("confirm",), ("submit",)])

    def test_full_checkout_and_partial_returns(self):
        self.shop.cart("p1", 3)
        self.shop.cart("p2", 1)
        self.shop.cart("p1", 2)
        self.shop.cart("p3", 1)
        self.shop.cart("p3", 0)
        self.assertEqual(self.open().state()["cart"], [{"id": "p1", "qty": 2}, {"id": "p2", "qty": 1}])
        oid = self.shop.checkout("学校")
        self.assertEqual(self.shop.state()["cart"], [])
        with self.assertRaises(ValueError):
            self.shop.checkout("学校")
        order = self.orders()[0]
        self.assertEqual((order["id"], order["total"], order["status"]), (oid, 400, "运输中"))
        a, b = (line["line_id"] for line in order["lines"])
        with self.assertRaisesRegex(ValueError, "尚未签收"):
            self.shop.refund(a)
        self.shop.receive(oid)
        self.assertTrue(all(line["eligible"] for line in self.orders()[0]["lines"]))
        first = self.shop.refund(a)
        self.assertEqual(self.orders()[0]["status"], "部分退货")
        self.assertNotEqual(self.shop.refund(b), first)
        self.assertEqual(self.orders()[0]["status"], "已退货")

    def test_add_each_increments_existing_and_inserts_missing(self):
        self.shop.cart("p1", 8)
        self.shop.cart("p3", 4)
        self.shop.add_each(("p1", "p2"))
        self.assertEqual(self.open().state()["cart"], [
            {"id": "p1", "qty": 9}, {"id": "p3", "qty": 4}, {"id": "p2", "qty": 1}])

    def test_add_each_rolls_back_insert_and_increment_if_last_is_full(self):
        self.shop.cart("p1", 2)
        self.shop.cart("p2", 9)
        before = self.shop.state()
        with self.assertRaisesRegex(ValueError, "9 件"):
            self.shop.add_each(["p1", "p3", "p2"])
        self.assertEqual(self.open().state(), before)

    def test_add_each_rejects_invalid_or_duplicate_ids_without_changes(self):
        self.shop.cart("p2", 1)
        before = self.shop.state()
        for ids in (None, "p1", {"p1"}, [], (), ["p1", "p1"], ["p1", "unknown"], ["p1", []], [True]):
            with self.subTest(ids=ids):
                with self.assertRaises(ValueError):
                    self.shop.add_each(ids)
                self.assertEqual(self.shop.state(), before)

    def test_add_each_concurrent_batches_preserve_both_increments(self):
        workers = [self.shop, self.open()]
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda worker: worker.add_each(["p1", "p2"]), workers))
        self.assertEqual(self.shop.state()["cart"], [{"id": "p1", "qty": 2}, {"id": "p2", "qty": 2}])

    def test_deadline_and_duplicate_delivery(self):
        order = self.orders()[0]
        self.shop.receive(order["id"])
        self.day += timedelta(days=7)
        self.assertTrue(self.orders()[0]["lines"][0]["eligible"])
        self.shop.receive(order["id"])
        self.day += timedelta(days=1)
        self.assertFalse(self.orders()[0]["lines"][0]["eligible"])
        with self.assertRaisesRegex(ValueError, "超过退货期限"):
            self.shop.refund(order["lines"][0]["line_id"])

    def test_bad_requests_leave_cart_and_orders_intact(self):
        before = self.shop.state()
        for value in [-1, 10, True, "1", 1.0, None]:
            with self.assertRaises(ValueError):
                self.shop.cart("p1", value)
        with self.assertRaises(ValueError):
            self.shop.cart("unknown", 1)
        with self.assertRaises(ValueError):
            self.shop.receive("missing")
        for line in [None, "", "missing"]:
            with self.assertRaises(ValueError):
                self.shop.refund(line)
        self.assertEqual(self.shop.state(), before)
        self.shop.cart("p1", 1)
        with self.assertRaises(ValueError):
            self.shop.checkout(" ")
        self.assertEqual(len(self.shop.state()["cart"]), 1)

    def test_reset_preserves_other_account_and_invalidates_old_cards(self):
        other = ReturnStore(self.path, user_id="other", today=lambda: self.day)
        untouched = other.create([])
        line = self.orders()[1]["lines"][0]["line_id"]
        self.shop.refund(line)
        self.shop.cart("p1", 2)
        self.shop.reset()
        self.assertEqual(len(self.orders()), 3)
        self.assertEqual(self.shop.state()["cart"], [])
        self.assertTrue(self.orders()[1]["lines"][0]["eligible"])
        self.assertEqual(other.read_task(untouched).task_id, untouched)
        with self.assertRaises(ValueError):
            self.shop.refund(line)

    def test_two_workers_one_receipt(self):
        line = self.orders()[1]["lines"][0]["line_id"]
        workers = [self.shop, self.open()]
        with ThreadPoolExecutor(max_workers=2) as pool:
            numbers = list(pool.map(lambda worker: worker.refund(line), workers))
        self.assertEqual(numbers[0], numbers[1])
        self.assertEqual(self.orders()[1]["lines"][0]["receipt"], numbers[0])


if __name__ == "__main__":
    unittest.main()
