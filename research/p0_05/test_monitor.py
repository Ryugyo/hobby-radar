"""仓库根目录运行 python -B -m unittest discover -s research/p0_05 -v。"""
import itertools
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from research.p0_04.quotes import Quote, REJECT, REVIEW
from research.p0_05.monitor import Monitor, qualifies, transition


def stock(price):
    return Quote("stock", price, "new")


class Transitions(unittest.TestCase):
    def test_all_short_sequences(self):
        # 独立预期：先忽略未知，再计算从未命中或不达标进入达标的位置。
        for items in itertools.product((False, True, None), repeat=8):
            known = [(i, v) for i, v in enumerate(items) if v is not None]
            expected = [i for n, (i, v) in enumerate(known)
                        if v and (not n or not known[n-1][1])]
            seen = []
            last = None
            for i, value in enumerate(items):
                last, emit = transition(last, value)
                if emit:
                    seen.append(i)
            self.assertEqual(seen, expected, items)

    def test_conditions_and_unknowns(self):
        self.assertIsNone(qualifies(stock(None), 5000, None))
        self.assertTrue(qualifies(stock(None), None, None))
        self.assertIsNone(qualifies(Quote("transfer"), None, None))
        self.assertIsNone(qualifies(Quote("transfer", 1000), 5000, 4000))
        self.assertFalse(qualifies(Quote("stock", 4001, "used"), 5000, 4000))
        self.assertTrue(qualifies(Quote("transfer", 4000, "used"), 5000, 4000))
        self.assertFalse(qualifies(REJECT, None, None))


class Journal(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "case.db"
        self.m = Monitor(self.path)
        self.addCleanup(lambda: self.m.close())
        self.m.add("a", "reader")

    def restart(self):
        self.m.close()
        self.m = Monitor(self.path)

    def read(self, sql):
        return [tuple(r) for r in self.m.db.execute(sql)]

    def counts(self):
        return [self.read(f"SELECT COUNT(*) FROM {t}")[0][0]
                for t in ("event", "inbox", "envelope", "line")]

    def check(self, seq, *items, task="a", status="complete"):
        self.assertEqual(self.m.start(task, seq, str(seq)), seq)
        return self.m.finish(task, seq, items, status=status)

    def test_lost_price_is_not_departure(self):
        seq = [5600, 5200, 4800, None, 4800, 5200, 5000, 4700]
        for n, price in enumerate(seq, 1):
            self.check(n, ("one", stock(price)))
            if n == 3:
                self.assertEqual(self.m.deliver(1, lambda *_: "accepted"), "accepted")
            if n == 4:
                self.restart()
                self.assertEqual(self.read("SELECT price,reliable FROM observation"), [(None, 1)])
        self.assertEqual(self.read("SELECT seq FROM event ORDER BY seq"), [(3,), (7,)])
        self.assertEqual(self.counts(), [2, 2, 2, 2])

    def test_partial_empty_failure_and_recovery(self):
        self.check(1, ("one", stock(4800)))
        self.check(2, ("two", stock(4200)), status="partial")
        self.assertEqual(self.m.task("a")["last_success"], 1)
        self.assertEqual(self.m.task("a")["status"], "partial")
        self.check(3, status="failed")
        self.assertEqual(self.m.task("a")["last_success"], 1)
        self.check(4)
        self.assertEqual(self.m.task("a")["last_success"], 4)
        self.assertEqual(self.check(5, ("one", stock(4800)), ("two", stock(4200))), 0)
        self.assertEqual(self.counts(), [2, 2, 2, 2])

    def test_conflicting_same_round_and_duplicate_paths(self):
        self.check(1, ("x", stock(4900)), ("x", stock(6000)), ("x", stock(4900)))
        self.assertEqual(self.counts(), [0, 0, 0, 0])
        self.check(2, ("x", stock(4900)), ("x", stock(4900)))
        self.check(3, ("x", REVIEW))
        self.check(4, ("x", stock(4500)))
        self.assertEqual(self.counts(), [1, 1, 1, 1])

    def test_multiple_lots_and_tasks(self):
        self.m.add("b", "reader", ceiling=4000)
        rows = [("post/1", stock(4500)), ("post/2", stock(3900))]
        self.assertEqual(self.check(1, *rows), 2)
        self.assertEqual(self.check(1, *rows, task="b"), 1)
        self.assertEqual(self.counts(), [3, 3, 1, 3])
        self.check(2, ("post/1", REJECT))
        self.assertEqual(self.check(3, *rows), 1)

    def test_late_work_and_plan_survive_restart(self):
        self.check(1, ("one", stock(4800)))
        self.m.start("a", 2, "2", next_due=700)
        self.restart()
        self.assertEqual([tuple(r) for r in self.m.unfinished()], [("a", 2, "2")])
        self.assertEqual(self.m.start("a", 3, "manual"), 2)
        self.assertEqual(self.m.finish("a", 1, [("one", stock(5500))]), 0)
        self.m.finish("a", 2, [("one", stock(4700))])
        self.assertIsNone(self.m.start("a", 1, "old"))
        self.assertEqual(self.m.finish("a", 1, [("one", stock(6000))]), 0)
        self.check(3, ("one", stock(4800)))
        self.assertEqual(self.m.task("a")["due"], 700)
        self.assertEqual(self.counts(), [1, 1, 1, 1])

    def test_edit_no_external_event(self):
        self.check(1, ("offer", stock(5200)))
        self.assertEqual(self.m.edit_budget("a", 5300), ["offer"])
        self.check(2, ("offer", stock(5200)))
        self.assertEqual(self.counts(), [0, 0, 0, 0])
        self.m.edit_budget("a", 5000)
        self.assertEqual(self.check(3, ("offer", stock(5000))), 1)
        self.check(4, status="failed")
        self.m.edit_budget("a", 4900)
        self.assertEqual(self.read("SELECT reliable FROM observation"), [(1,)])

    def test_pause_manual_and_inflight(self):
        self.check(1, ("old", stock(4600)))
        self.m.deliver(1, lambda *_: "accepted")
        self.m.start("a", 2, "2", next_due=500)
        self.m.pause("a")
        self.m.finish("a", 2, [("lost", stock(4800)), ("new", stock(4000))])
        self.assertEqual(self.counts(), [3, 3, 1, 1])
        self.assertIsNone(self.m.start("a", 3, "3", next_due=800))
        self.check(3, ("other", stock(4700)), ("old", stock(4600)))
        self.assertEqual(self.counts(), [4, 4, 1, 1])
        self.restart()
        self.m.pause("a", False)
        self.check(4, ("lost", stock(5100)), ("new", stock(3900)),
                   ("old", stock(4600)), ("other", stock(4700)))
        self.check(5, ("new", stock(3900)), ("other", stock(4700)))
        self.assertEqual(self.counts(), [4, 4, 2, 3])
        self.assertEqual(self.read("SELECT current_price FROM line WHERE envelope=2 ORDER BY 1"),
                         [(3900,), (4700,)])
        self.assertEqual(self.m.task("a")["due"], 500)

    def test_no_email_and_read_state(self):
        self.m.add("b", "reader", mail=False)
        self.check(1, ("new", stock(4000)), task="b")
        self.m.db.execute("UPDATE inbox SET unread=0")
        self.check(2, ("new", stock(3800)), task="b")
        self.assertEqual(self.counts(), [1, 1, 0, 0])
        self.assertEqual(self.read("SELECT unread FROM inbox"), [(0,)])
        self.assertEqual(self.read("SELECT reliable FROM observation"), [(1,)])

    def test_recipient_batch_and_explicit_failure(self):
        for task, user in [("b", "reader"), ("c", "second"), ("timeout", "reader")]:
            self.m.add(task, user)
            self.m.start(task, 1, "1")
        self.check(1, ("one", stock(3500)))
        self.m.finish("b", 1, [("two", stock(4200)), ("three", stock(4000))])
        self.m.finish("c", 1, [("one", stock(4500))])
        self.assertEqual(self.m.deliver(1, self.fail), "waiting")
        self.assertEqual(self.m.deliver(2, lambda *_: "failed"), "failed")
        self.m.finish("timeout", 1, status="failed")
        sent = []
        def accept(recipient, message, groups):
            sent.append((recipient, sorted(groups)))
            return "accepted"
        self.m.deliver(1, accept)
        self.restart()
        self.m.deliver(1, self.fail)
        self.m.deliver(2, accept)
        self.assertEqual(sent, [("reader", ["a", "b"]), ("second", ["c"])])
        self.assertEqual(self.counts(), [4, 4, 2, 4])
        self.assertEqual(self.read("SELECT attempts FROM envelope ORDER BY id"), [(1,), (2,)])

    def test_lost_receipt(self):
        self.check(1, ("item", stock(4500)))
        def interrupted(*args):
            raise TimeoutError
        self.assertEqual(self.m.deliver(1, interrupted), "unknown")
        self.restart()
        self.assertEqual(self.m.deliver(1, self.fail), "unknown")
        self.assertEqual(self.m.deliver(1, lambda *_: "accepted", manual=True), "accepted")
        self.assertEqual(self.counts(), [1, 1, 1, 1])

    def test_concurrent_claims(self):
        self.m.start("a", 1, "1")
        def race(action):
            gate = Barrier(6)
            def worker(_):
                with closing(Monitor(self.path)) as other:
                    gate.wait(timeout=15)
                    return action(other)
            with ThreadPoolExecutor(max_workers=6) as pool:
                return list(pool.map(worker, range(6)))

        results = race(lambda m: m.finish("a", 1, [("one", stock(4300))]))
        self.assertEqual(sum(results), 1)
        accepted = []
        def send(*args):
            accepted.append(args)
            return "accepted"
        race(lambda m: m.deliver(1, send))
        self.assertEqual(len(accepted), 1)
        self.assertEqual(self.counts(), [1, 1, 1, 1])

    def crash(self, phase):
        # 只结束隔离的子进程。外部受理用独立文件模拟，不读写工作区。
        code = """
import os, sys
from research.p0_05.monitor import Monitor, Quote
m = Monitor(sys.argv[1])
def stop(point):
    if point == sys.argv[2]:
        os._exit(73)
def transport(*args):
    with open(sys.argv[1]+'.receipts', 'a') as f:
        f.write('accepted\\n')
    return 'accepted'
if sys.argv[2] in ('claimed','after_send'):
    m.deliver(1, transport, fault=stop)
else:
    m.finish('a', 1, [('one',Quote('stock', 4900,'new'))], fault=stop)
"""
        run = subprocess.run([sys.executable, "-B", "-c", code, str(self.path), phase],
                             cwd=Path(__file__).resolve().parents[2], timeout=20)
        self.assertEqual(run.returncode, 73)
        self.restart()

    def test_process_death_between_writes(self):
        self.m.start("a", 1, "1", next_due=50)
        for phase in ("event", "inbox", "queued", "before_commit"):
            self.crash(phase)
            self.assertEqual(self.counts(), [0, 0, 0, 0], phase)
            self.assertEqual(self.m.task("a")["active"], 1)
        self.crash("after_commit")
        self.assertEqual(self.counts(), [1, 1, 1, 1])
        self.assertEqual(self.m.finish("a", 1, [("one", stock(4900))]), 0)
        self.assertEqual(self.check(2, ("one", stock(4900))), 0)
        self.assertEqual(self.m.task("a")["due"], 50)
        self.assertEqual(self.counts(), [1, 1, 1, 1])

    def test_crash_after_service_accepts(self):
        self.check(1, ("one", stock(4900)))
        self.crash("after_send")
        self.assertEqual(self.m.recover_sender(), 1)
        self.assertEqual(self.m.deliver(1, self.fail), "unknown")
        self.assertEqual(Path(str(self.path)+".receipts").read_text().splitlines(), ["accepted"])
        self.assertEqual(self.counts(), [1, 1, 1, 1])

    def test_crash_before_sending(self):
        self.check(1, ("one", stock(4900)))
        self.crash("claimed")
        self.assertEqual(self.m.recover_sender(), 1)
        self.assertEqual(self.m.deliver(1, self.fail), "unknown")
        self.assertFalse(Path(str(self.path)+".receipts").exists())
        self.assertEqual(self.counts(), [1, 1, 1, 1])

    def test_failed_manual_retry_does_not_enable_automatic_retry(self):
        self.check(1, ("a", stock(4700)))
        self.m.deliver(1, lambda *_: "unknown")
        self.m.deliver(1, lambda *_: "failed", manual=True)
        self.restart()
        self.assertEqual(self.read("SELECT last_response,attempts FROM envelope"), [("failed", 2)])
        self.assertEqual(self.m.deliver(1, self.fail), "unknown")

    def test_schedule_coalesced_into_manual(self):
        self.m.start("a", 1, "manual")
        self.assertEqual(self.m.start("a", 2, "tick", next_due=25), 1)
        self.m.finish("a", 1)
        self.assertEqual(self.m.task("a")["due"], 25)
        self.assertIsNone(self.m.start("a", 2, "tick", next_due=25))

    def test_complete_observation_beats_missing_fields_in_both_orders(self):
        entries = [stock(4800), stock(None), Quote("stock", 4800)]
        for i, order in enumerate(itertools.permutations(entries), 1):
            self.assertEqual(self.check(i, *[(str(i), q) for q in order]), 1)
        self.assertEqual(self.check(7, ("x", stock(4200)), ("x", stock(None)),
                                    ("x", stock(6100))), 0)

    def test_pause_does_not_block_other_tasks_in_queued_mail(self):
        self.m.add("b", "reader")
        self.check(1, ("a1", stock(4800)))
        self.check(1, ("b1", stock(4500)), task="b")
        self.m.pause("a")
        sent = []
        def record(_, __, rows):
            sent.append(set(rows))
            return "accepted"
        self.m.deliver(1, record)
        self.assertEqual(sent, [{"b"}])
        self.m.pause("a", False)
        self.check(2, ("a1", stock(4700)))
        self.m.deliver(2, record)
        self.assertEqual(sent, [{"b"}, {"a"}])
        self.assertEqual(self.counts(), [2, 2, 2, 2])

    def test_pause_while_another_task_still_running(self):
        self.m.add("b", "reader")
        self.m.start("b", 1, "1")
        self.check(1, ("one", stock(4800)))
        self.m.pause("a")
        self.m.finish("b", 1, [("two", stock(4900))])
        sent = []
        self.m.deliver(1, lambda _, m, rows: sent.extend(rows) or "accepted")
        self.assertEqual(sent, ["b"])

    def test_observation_history_separates_current_and_last_known(self):
        self.check(1, ("post", stock(5300)))
        self.check(2, ("post", stock(None)))
        self.check(3, status="failed")
        self.restart()
        self.assertEqual(self.m.last_price("a", "post"), (1, 5300))
        self.assertEqual(self.m.current("a"), {})
        self.check(4, ("post", stock(4800)), status="partial")
        self.assertEqual(self.m.current("a"), {"post": 4800})
        self.assertEqual(self.m.last_price("a", "post"), (4, 4800))
        self.check(5)
        self.assertEqual(self.m.current("a"), {})
        self.assertEqual(self.m.last_price("a", "post"), (4, 4800))

    def test_resume_without_current_evidence_sends_nothing_stale(self):
        self.m.pause("a")
        self.check(1, ("p", stock(4100)), ("q", stock(4300)))
        self.m.pause("a", False)
        self.check(2, ("p", stock(None)), status="partial")
        self.assertEqual(self.counts(), [2, 2, 0, 0])
        self.check(3, ("p", stock(6000)), ("q", stock(4090)))
        self.assertEqual(self.read("SELECT current_price FROM line"), [(4090,)])
        self.assertEqual(self.counts(), [2, 2, 1, 1])

    def test_incomplete_fragments_do_not_invent_a_match(self):
        self.m.add("b", "reader", ceiling=5000, used=3000)
        self.check(1, ("one", Quote("stock", 4000)), ("one", stock(None)), task="b")
        self.assertEqual(self.counts(), [0, 0, 0, 0])
        self.assertEqual(self.check(2, ("one", stock(4000)), task="b"), 1)

    def test_pause_during_transport_then_failure(self):
        self.m.add("b", "reader")
        self.check(1, ("one", stock(4800)))
        self.check(1, ("two", stock(4500)), task="b")

        def failed(*_):
            self.m.pause("a")
            return "failed"

        self.assertEqual(self.m.deliver(1, failed), "failed")
        self.restart()
        groups = []
        self.m.deliver(1, lambda _, msg, rows: groups.append(rows) or "accepted")
        self.assertEqual([set(g) for g in groups], [{"b"}])
        self.m.pause("a", False)
        self.check(2, ("one", stock(5500)))
        self.assertEqual(self.counts(), [2, 2, 1, 1])
        self.assertEqual(self.m.deliver(1, self.fail), "accepted")

    def test_pause_in_flight_then_unknown_or_accepted_never_requeues(self):
        for n, answer in enumerate(("unknown", "accepted"), 1):
            self.check(n*2, (str(n), stock(4800)))

            def send(*_):
                self.m.pause("a")
                return answer

            self.assertEqual(self.m.deliver(n, send), answer)
            self.m.pause("a", False)
            self.assertEqual(self.check(n*2+1, (str(n), stock(4400))), 0)
            self.assertEqual(self.m.deliver(n, self.fail), answer)
            self.assertEqual(self.counts(), [n, n, n, n])

    def test_pause_and_resume_inside_transport_requires_recheck(self):
        self.check(1, ("one", stock(4800)))

        def failed(*_):
            self.m.pause("a")
            self.m.pause("a", False)
            return "failed"

        self.m.deliver(1, failed)
        self.assertEqual(self.m.deliver(1, self.fail), "cancelled")
        self.check(2, ("one", stock(4600)))
        self.assertEqual(self.counts(), [1, 1, 2, 1])
        self.assertEqual(self.read("SELECT current_price FROM line"), [(4600,)])

    def test_explicit_exit_before_send_notifies_only_remaining_rows(self):
        self.check(1, ("gone", stock(4200)), ("still", stock(4300)), ("over", stock(4700)))
        self.check(2, ("gone", REJECT), ("still", stock(4300)), ("over", stock(5200)))
        captured = []
        self.m.deliver(1, lambda _, msg, rows: captured.extend(rows["a"]) or "accepted")
        self.assertEqual([(o, p) for _, o, p in captured], [("still", 4300)])
        self.assertEqual(self.counts(), [3, 3, 1, 1])

    def test_budget_change_before_retry_keeps_inbox(self):
        self.check(1, ("one", stock(4700)))
        self.m.deliver(1, lambda *_: "failed")
        self.m.edit_budget("a", 4300)
        self.assertEqual(self.m.deliver(1, self.fail), "cancelled")
        self.assertEqual(self.counts(), [1, 1, 1, 0])

    def test_exit_during_send_followed_by_failure(self):
        self.check(1, ("one", stock(4700)))

        def failed(*_):
            self.check(2, ("one", stock(5500)))
            self.check(3, ("one", stock(4400)))
            return "failed"

        self.m.deliver(1, failed)
        self.assertEqual(self.m.deliver(1, self.fail), "cancelled")
        self.assertEqual(self.counts(), [2, 2, 2, 1])
        self.assertEqual(self.read("SELECT current_price FROM line"), [(4400,)])

    def test_waiting_then_over_limit_does_not_restore_old_mail(self):
        self.check(1, ("one", stock(4800)))
        self.check(2, ("one", stock(None)))
        self.assertEqual(self.counts(), [1, 1, 1, 1])
        self.check(3, ("one", stock(5200)))
        self.check(4, ("one", stock(4900)))
        self.assertEqual(self.m.deliver(1, self.fail), "cancelled")
        self.assertEqual(self.counts(), [2, 2, 2, 1])
        self.assertEqual(self.read("SELECT current_price FROM line"), [(4900,)])
