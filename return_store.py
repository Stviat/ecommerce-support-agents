"""Adapted from Stviat/returns-agent under MIT. See docs/returns-agent-LICENSE.txt.

The caller supplies the owner ID. Soundbay uses a single simulated customer.
"""
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict
from uuid import uuid4

from policy import Application, Item, ReturnTask, Selection, business_day


class TaskNotFound(ValueError):
    pass


class ReturnStore:
    def __init__(self, path, *, user_id, today=business_day):
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("需要有效的用户身份")
        self.user_id = user_id
        self.today = today
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY, items TEXT NOT NULL, owner_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks,
                    kind TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_by_task ON events(task_id, seq);
                CREATE TABLE IF NOT EXISTS applications (
                    task_id TEXT PRIMARY KEY REFERENCES tasks, version INTEGER NOT NULL,
                    item_id TEXT NOT NULL, request_key TEXT NOT NULL UNIQUE,
                    number TEXT NOT NULL UNIQUE
                );
            """)
        with self._transaction() as db:
            if "owner_id" not in {c["name"] for c in db.execute("PRAGMA table_info(tasks)")}:
                # 旧版没有归属记录。保留原数据，等待从可信来源补齐归属。
                db.execute("ALTER TABLE tasks ADD COLUMN owner_id TEXT")
            if "withdrawn" not in {c["name"] for c in db.execute("PRAGMA table_info(applications)")}:
                db.execute("ALTER TABLE applications ADD COLUMN withdrawn INTEGER NOT NULL DEFAULT 0")
            db.execute("CREATE INDEX IF NOT EXISTS active_item ON applications(item_id) WHERE withdrawn=0")
            # 归属以 tasks 为准。已有历史行参与检查，包括旧版产生的重复行。
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS prevent_duplicate_return BEFORE INSERT ON applications
                WHEN EXISTS (
                    SELECT 1 FROM applications a JOIN tasks t ON t.task_id=a.task_id
                    WHERE a.item_id=NEW.item_id AND a.withdrawn=0
                    AND t.owner_id=(SELECT owner_id FROM tasks WHERE task_id=NEW.task_id)
                )
                BEGIN SELECT RAISE(ABORT,'active_return_exists'); END
            """)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _record(db, task_id, kind, data):
        db.execute("INSERT INTO events(task_id,kind,data) VALUES(?,?,?)",
                   (task_id, kind, json.dumps(data, ensure_ascii=False)))

    def create(self, items, *, verify_import=False):
        task = ReturnTask(items)
        with self._transaction() as db:
            if verify_import:
                incoming = {i.item_id:i for i in task.original}
                existing = db.execute("""SELECT DISTINCT j.value FROM tasks t, json_each(t.items) j
                    WHERE t.owner_id=? AND json_extract(j.value,'$.item_id') IN (SELECT value FROM json_each(?))""",
                    (self.user_id,json.dumps(list(incoming))))
                for row in existing:
                    saved = Item(**json.loads(row[0]))
                    if saved != incoming[saved.item_id]:
                        raise ValueError(f"明细号 {saved.item_id} 已对应其他数据，请核对编号")
            db.execute("INSERT INTO tasks(task_id,items,owner_id) VALUES(?,?,?)",
                       (task.task_id, json.dumps([asdict(i) for i in task.original]), self.user_id))
        return task.task_id

    def _restore(self, db, task_id):
        row = db.execute("SELECT items FROM tasks WHERE task_id=? AND owner_id=?",
                         (task_id, self.user_id)).fetchone()
        if row is None:
            raise TaskNotFound("任务不存在")
        task = ReturnTask((Item(**item) for item in json.loads(row["items"])), today=self.today)
        task.task_id = task_id
        key = None
        # 按发生顺序重放已成功的操作，继续使用 policy.py 的规则。
        for event in db.execute("SELECT kind,data FROM events WHERE task_id=? ORDER BY seq",
                                (task_id,)):
            data = json.loads(event["data"])
            if event["kind"] == "update":
                task.update(data["field"], data["value"])
                key = None
            elif event["kind"] == "check":
                # 恢复过去已成功的检查。新的业务操作才使用今天的日期。
                task.checked = Selection(**data)
            elif event["kind"] == "confirm":
                task.confirmed = Selection(**data["selection"])
                key = data["key"]
            elif event["kind"] == "submit":
                task.application = Application(**data)
            elif event["kind"] == "cancel":
                task.cancel(data.get("application_number"))
                key = None
            elif event["kind"] == "reconsider":
                task.invalidate_selection()
                key = None
            else:
                raise ValueError("无法识别任务事件")
        return task, key

    def read_task(self, task_id):
        """读取当前用户的任务快照，供界面显示。"""
        with self._transaction() as db:
            task, _ = self._restore(db, task_id)
            return task

    def check(self, task_id):
        with self._transaction() as db:
            task, _ = self._restore(db, task_id)
            return self._check(db, task)

    def _check(self, db, task):
        current = task.check()
        active = db.execute("""
            SELECT 1 FROM applications a JOIN tasks t ON t.task_id=a.task_id
            WHERE t.owner_id=? AND a.item_id=? AND a.withdrawn=0 AND a.task_id<>?
            LIMIT 1
        """, (self.user_id, current.item_id, task.task_id)).fetchone()
        if active:
            raise ValueError("这件商品已有有效退货申请")
        self._record(db, task.task_id, "check", asdict(current))
        return current

    def confirm(self, selection):
        with self._transaction() as db:
            task, key = self._restore(db, selection.task_id)
            task.confirm(selection)
            if key is None:
                key = uuid4().hex
                self._record(db, task.task_id, "confirm", {"selection": asdict(selection), "key": key})
            return key

    def confirmed_request(self, task_id):
        """找回当前用户在这项任务上的选择和请求键。"""
        with self._transaction() as db:
            task, key = self._restore(db, task_id)
            task.ensure_open()
            if key is None:
                raise ValueError("当前选择尚未确认")
            return task.confirmed, key

    def submit(self, selection, key):
        with self._transaction() as db:
            task, confirmed_key = self._restore(db, selection.task_id)
            task.ensure_open()
            saved = db.execute("SELECT * FROM applications WHERE task_id=? AND request_key=?",
                               (task.task_id, key)).fetchone()
            if saved is not None:
                if Selection(saved["task_id"], saved["version"], saved["item_id"]) != selection:
                    raise ValueError("请求键已用于其他内容")
                return Application(saved["number"], saved["item_id"])

            if not key or key != confirmed_key:
                raise ValueError("请求键与当前确认不符")
            return self._save_application(db,task,selection,key)

    def _save_application(self, db, task, selection, key):
        result = task.submit(selection)
        try:
            db.execute("INSERT INTO applications(task_id,version,item_id,request_key,number) VALUES(?,?,?,?,?)",
                       (task.task_id, task.version, result.item_id, key, result.number))
        except sqlite3.IntegrityError as exc:
            if str(exc) == "active_return_exists":
                raise ValueError("这件商品已有有效退货申请") from exc
            raise
        self._record(db, task.task_id, "submit", asdict(result))
        return result

    def cancel(self, task_id, version, application_number=None):
        with self._transaction() as db:
            task, _ = self._restore(db, task_id)
            if version != task.version and not (task.cancelled and version == task.version - 1):
                raise ValueError("任务版本已更新，请重新查看")
            already_cancelled = task.cancelled
            task.cancel(application_number)
            if not already_cancelled:
                if task.application:
                    db.execute("UPDATE applications SET withdrawn=1 WHERE task_id=?", (task_id,))
                self._record(db, task_id, "cancel", {"application_number": application_number})
            return task.version
