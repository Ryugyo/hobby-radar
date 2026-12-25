"""P0-05 单机故障实验。调度时刻、观察和外部投递接口均由测试提供。

任务 ID 在实验中全局唯一，不能删除后复用。批号表示同一计划时刻或批操作，
由调用者先提交同批任务，再结束检查或记为超时，最后合并投递。
"""
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from itertools import groupby

from research.p0_04.quotes import Quote, REVIEW, eligible


SCHEMA = """
CREATE TABLE IF NOT EXISTS task (
    id TEXT PRIMARY KEY, recipient TEXT NOT NULL, mail INTEGER NOT NULL,
    ceiling INTEGER, used_ceiling INTEGER, paused INTEGER NOT NULL DEFAULT 0,
    due INTEGER NOT NULL, active INTEGER, batch TEXT, last_run INTEGER,
    status TEXT NOT NULL DEFAULT 'never', last_success INTEGER
);
CREATE TABLE IF NOT EXISTS observation (
    task TEXT NOT NULL, offer TEXT NOT NULL, seq INTEGER NOT NULL,
    kind TEXT, price INTEGER, grade TEXT, reliable INTEGER, deferred INTEGER,
    PRIMARY KEY(task, offer)
);
CREATE TABLE IF NOT EXISTS price_history (
    task TEXT NOT NULL, offer TEXT NOT NULL, seq INTEGER NOT NULL, price INTEGER NOT NULL,
    PRIMARY KEY(task, offer, seq)
);
CREATE TABLE IF NOT EXISTS event (
    id INTEGER PRIMARY KEY, task TEXT NOT NULL, offer TEXT NOT NULL,
    seq INTEGER NOT NULL, price INTEGER, UNIQUE(task, offer, seq)
);
CREATE TABLE IF NOT EXISTS inbox (
    event INTEGER PRIMARY KEY REFERENCES event(id), unread INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS envelope (
    id INTEGER PRIMARY KEY, recipient TEXT NOT NULL, batch TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
    last_response TEXT,
    UNIQUE(recipient, batch)
);
CREATE TABLE IF NOT EXISTS line (
    event INTEGER PRIMARY KEY REFERENCES event(id),
    envelope INTEGER NOT NULL REFERENCES envelope(id), current_price INTEGER, hold TEXT
);
"""


def qualifies(quote, ceiling, used_ceiling):
    """未知不等于明确不达标。reject 仅用于已可靠排除的交易。"""
    if quote.kind == "reject":
        return False
    if quote.kind not in ("stock", "transfer"):
        return None
    if quote.price is None:
        if quote.kind == "stock" and ceiling is None and used_ceiling is None:
            return True
        return None
    if ceiling is None:
        return True
    return eligible(quote, ceiling, used_ceiling)


def transition(previous, current):
    """返回下一次可靠状态和是否产生事件。"""
    if current is None:
        return previous, False
    return current, bool(current and not previous)


def choose_evidence(rows):
    """只选实际出现过的最完整证据。不同入口的残缺字段不能拼成新的事实。"""
    kinds = {r.kind for r in rows}
    prices = {r.price for r in rows if r.price is not None}
    grades = {r.condition for r in rows if r.condition != "unknown"}
    if len(kinds) != 1 or len(prices) > 1 or len(grades) > 1:
        return REVIEW
    for r in rows:
        if (not prices or r.price in prices) and (not grades or r.condition in grades):
            return r
    return REVIEW


def no_fault(stage):
    pass


class Monitor:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    @contextmanager
    def write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def task(self, task):
        row = self.db.execute("SELECT * FROM task WHERE id=?", (task,)).fetchone()
        if row is None:
            raise KeyError(task)
        return row

    def last_price(self, task, offer):
        """仅供回查。序号代表模拟时点。"""
        row = self.db.execute(
            "SELECT seq,price FROM price_history WHERE task=? AND offer=? ORDER BY seq DESC LIMIT 1",
            (task, offer),
        ).fetchone()
        return tuple(row) if row else None

    def current(self, task):
        """只列本次见到的价格，不根据历史填充缺失项。"""
        return dict(self.db.execute(
            "SELECT h.offer,h.price FROM price_history h JOIN task t ON h.task=t.id "
            "WHERE t.id=? AND t.last_run=h.seq", (task,),
        ))

    def add(self, task, recipient, *, due=1, ceiling=5000, used=None, mail=True):
        if used is not None and ceiling is None:
            raise ValueError("分档预算需要两个上限")
        self.db.execute(
            "INSERT INTO task(id,recipient,due,ceiling,used_ceiling,mail) VALUES(?,?,?,?,?,?)",
            (task, recipient, due, ceiling, used, mail),
        )

    def pause(self, task, paused=True):
        with self.write():
            self.db.execute("UPDATE task SET paused=? WHERE id=?", (paused, task))
            if not paused:
                return
            self._withdraw(task)

    def _withdraw(self, task, offer=None):
        """暂停可等到恢复复核；明确失效则永久移除此条外发意图。均不删站内历史。"""
        reason = "pause" if offer is None else "expired"
        # 投递期间仅标记，不能更改已经交给接收方的内容。若明确失败再拆分。
        self.db.execute(
            "UPDATE line SET hold=? WHERE (hold IS NULL OR hold!='expired') "
            "AND event IN (SELECT id FROM event WHERE task=? AND (? IS NULL OR offer=?)) "
            "AND envelope IN (SELECT id FROM envelope WHERE state IN ('pending','failed','sending'))",
            (reason, task, offer, offer),
        )
        self._detach()

    def _detach(self):
        pending = self.db.execute(
            "SELECT e.id,e.task,e.offer,l.hold FROM event e JOIN line l ON e.id=l.event "
            "JOIN envelope m ON m.id=l.envelope "
            "WHERE l.hold IS NOT NULL AND m.state IN ('pending','failed')"
        ).fetchall()
        for event, task, offer, reason in pending:
            if reason == "pause":
                self.db.execute(
                    "UPDATE observation SET deferred=? WHERE task=? AND offer=? AND reliable=1 "
                    "AND ?=(SELECT MAX(id) FROM event WHERE task=? AND offer=?)",
                    (event, task, offer, event, task, offer),
                )
            # 由投递阶段判空，此时同批可能仍有未完成的其他任务。
            self.db.execute("DELETE FROM line WHERE event=?", (event,))

    def start(self, task, seq, batch, *, next_due=None):
        """seq 是单任务递增检查编号。next_due 为调度器计算的下次时间，手动不传。"""
        with self.write():
            row = self.task(task)
            if row["active"] is not None:
                if (next_due is not None and not row["paused"]
                        and next_due > row["due"] and seq >= row["active"]):
                    self.db.execute("UPDATE task SET due=? WHERE id=?", (next_due, task))
                return row["active"]
            if row["last_run"] is not None and seq <= row["last_run"]:
                return None
            if next_due is not None and (row["paused"] or next_due <= row["due"]):
                return None
            closed = self.db.execute(
                "SELECT 1 FROM envelope WHERE recipient=? AND batch=? AND state!='pending'",
                (row["recipient"], batch),
            ).fetchone()
            if closed:
                raise ValueError("已投递或正在投递的批次不能追加任务")
            self.db.execute(
                "UPDATE task SET active=?,batch=?,due=COALESCE(?,due) WHERE id=?",
                (seq, batch, next_due, task),
            )
            return seq

    def unfinished(self):
        return list(self.db.execute(
            "SELECT id,active,batch FROM task WHERE active IS NOT NULL ORDER BY id"
        ))

    def _queue(self, task, event, price):
        self.db.execute(
            "INSERT INTO envelope(recipient,batch) VALUES(?,?) ON CONFLICT DO NOTHING",
            (task["recipient"], task["batch"]),
        )
        self.db.execute(
            "INSERT INTO line(event,envelope,current_price) "
            "SELECT ?,id,? FROM envelope WHERE recipient=? AND batch=? AND state='pending'",
            (event, price, task["recipient"], task["batch"]),
        )
        if self.db.execute("SELECT changes()").fetchone()[0] != 1:
            raise ValueError("批次已关闭")

    def _observe(self, task, offer, quote, fault):
        key = task["id"], offer
        old = self.db.execute(
            "SELECT reliable,deferred FROM observation WHERE task=? AND offer=?", key
        ).fetchone()
        previous, deferred = old if old else (None, None)
        current = qualifies(quote, task["ceiling"], task["used_ceiling"])
        reliable, create = transition(previous, current)
        if quote.kind in ("stock", "transfer") and quote.price is not None:
            self.db.execute("INSERT INTO price_history VALUES(?,?,?,?)",
                            (*key, task["active"], quote.price))
        if current is False:
            deferred = None
            if previous:
                self._withdraw(task["id"], offer)
        if create:
            event = self.db.execute(
                "INSERT INTO event(task,offer,seq,price) VALUES(?,?,?,?)",
                (*key, task["active"], quote.price),
            ).lastrowid
            fault("event")
            self.db.execute("INSERT INTO inbox(event) VALUES(?)", (event,))
            fault("inbox")
            if task["mail"]:
                deferred = event
        # 暂停时只记站内。未知或未覆盖时不使用历史价格外发。
        if deferred and current and not task["paused"]:
            self._queue(task, deferred, quote.price)
            deferred = None
            fault("queued")
        self.db.execute(
            "INSERT INTO observation VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(task,offer) DO UPDATE SET seq=excluded.seq,kind=excluded.kind,"
            "price=excluded.price,grade=excluded.grade,reliable=excluded.reliable,"
            "deferred=excluded.deferred",
            (*key, task["active"], quote.kind, quote.price, quote.condition, reliable, deferred),
        )
        return int(create)

    def finish(self, task, seq, observations=(), *, status="complete", fault=no_fault):
        """同轮入口合并。同一报价出现矛盾证据时转待核实，不能按到达顺序选。"""
        if status not in ("complete", "partial", "failed"):
            raise ValueError(status)
        with self.write():
            row = self.task(task)
            if row["active"] != seq or seq is None:
                return 0
            by_offer = defaultdict(list)
            for key, quote in observations:
                if status == "failed":
                    raise ValueError("已取得部分数据时应使用 partial")
                by_offer[key].append(quote)
            count = sum(self._observe(row, key, choose_evidence(rows), fault)
                        for key, rows in by_offer.items())
            self.db.execute(
                "UPDATE task SET active=NULL,batch=NULL,last_run=?,status=?,"
                "last_success=CASE WHEN ?='complete' THEN ? ELSE last_success END WHERE id=?",
                (seq, status, status, seq, task),
            )
            fault("before_commit")
        fault("after_commit")
        return count

    def edit_budget(self, task, ceiling, used=None):
        """只重算最近一轮有可靠证据的目标，仅返回变更列表，不生成投递。"""
        if used is not None and ceiling is None:
            raise ValueError("分档预算需要两个上限")
        changed = []
        with self.write():
            row = self.task(task)
            self.db.execute("UPDATE task SET ceiling=?,used_ceiling=? WHERE id=?",
                            (ceiling, used, task))
            fresh = self.db.execute(
                "SELECT * FROM observation WHERE task=? AND seq=?", (task, row["last_run"])
            ).fetchall()
            for r in fresh:
                q = Quote(r["kind"], r["price"], r["grade"])
                new = qualifies(q, ceiling, used)
                if new is None:
                    continue
                if new and not r["reliable"]:
                    changed.append(r["offer"])
                if not new and r["reliable"]:
                    self._withdraw(task, r["offer"])
                self.db.execute(
                    "UPDATE observation SET reliable=?,deferred=? WHERE task=? AND offer=?",
                    (new, r["deferred"] if new else None, task, r["offer"]),
                )
        return changed

    def recover_sender(self):
        """实验假设单投递进程，确认前一个进程退出后才可调用。"""
        return self.db.execute(
            "UPDATE envelope SET state='unknown' WHERE state='sending'"
        ).rowcount

    def deliver(self, message, transport, *, manual=False, fault=no_fault):
        """transport 只接收模拟编号和合成报价。受理不等于收件人收到。"""
        with self.write():
            env = self.db.execute("SELECT * FROM envelope WHERE id=?", (message,)).fetchone()
            if not env:
                raise KeyError(message)
            if env["state"] not in {"pending", "failed"} and not (
                env["state"] == "unknown" and manual is True
            ):
                return env["state"]
            active = self.db.execute(
                "SELECT 1 FROM task WHERE recipient=? AND batch=? AND active IS NOT NULL",
                (env["recipient"], env["batch"]),
            ).fetchone()
            if active:
                return "waiting"
            rows = self.db.execute(
                "SELECT t.id AS task,t.paused,e.id,e.offer,l.current_price AS price "
                "FROM line l JOIN event e ON e.id=l.event JOIN task t ON t.id=e.task "
                "WHERE l.envelope=? ORDER BY t.id,e.id", (message,),
            ).fetchall()
            if not rows:
                self.db.execute("UPDATE envelope SET state='cancelled' WHERE id=?", (message,))
                return "cancelled"
            if any(r["paused"] for r in rows):
                return "paused"
            self.db.execute(
                "UPDATE envelope SET state='sending',attempts=attempts+1 WHERE id=?", (message,)
            )
        fault("claimed")
        groups = {task: [(r["id"], r["offer"], r["price"]) for r in lines]
                  for task, lines in groupby(rows, lambda r: r["task"])}
        try:
            outcome = transport(env["recipient"], message, groups)
        except (TimeoutError, ConnectionError):
            outcome = "unknown"
        if outcome not in ("accepted", "failed"):
            outcome = "unknown"
        fault("after_send")
        # 后一次明确失败不能证明先前不明的那次没被受理。
        state = "unknown" if env["state"] == "unknown" and outcome == "failed" else outcome
        with self.write():
            self.db.execute(
                "UPDATE envelope SET state=?,last_response=? WHERE id=? AND state='sending'",
                (state, outcome, message),
            )
            if state == "failed":
                self._detach()
        return state
