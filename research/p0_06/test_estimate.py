"""在根目录执行 python -B -m unittest discover -s research/p0_06 -v。"""
import unittest
from fractions import Fraction as F

from research.p0_06.cost import Tariff, Usage, estimate, max_feasible, scheduled, visits
from research.p0_06.local_probe import lookup_indices
from research.p0_06.queueing import Job, p95, simulate


class PricingTests(unittest.TestCase):
    def setUp(self):
        # 虚构价格，最低消费 10，包含 10 的用量。
        self.t = Tariff(F("0.1"), F("0.05"), F("0.03"), F("0.02"), 10, 50)
        self.args = dict(fx=3, fixed=4, per_analysis=F("0.01"), share=F("0.5"))

    def test_real_calendar_and_tier_crossing(self):
        self.assertEqual(scheduled(2024, 2, range(7)), 29)
        self.assertEqual(scheduled(2024, 2, [3, 3]), 5)
        days = [scheduled(2024, 4, [d]) for d in range(7)]
        self.assertEqual(sorted(days), [4] * 5 + [5] * 2)
        self.assertEqual(sum(max(F("4.5"), n) for n in days) / 7, F(65, 14))
        self.assertEqual(max(F("4.5"), visits(30, 1)), F("4.5"))

    def test_lookup_covers_whole_dictionary(self):
        self.assertEqual(sorted(lookup_indices(5000, 100)), list(range(25, 5000, 50)))

    def test_weekly_and_calendar_bound(self):
        self.assertEqual(visits(31, 7), 31)
        self.assertEqual(visits(30, 2), F(60, 7))
        self.assertEqual(visits(31, 2, peak=True), 10)
        self.assertEqual(visits(29, 2, peak=True), 9)
        self.assertEqual(visits(28, 1, peak=True), 4)
        self.assertEqual(visits(30, 0), 0)
        with self.assertRaises(ValueError):
            visits(31, 8)

    def test_billing_floor_and_variable_overage(self):
        low = estimate(Usage(starts=1), self.t, **self.args)
        self.assertEqual(low.usage, F("0.1"))
        self.assertEqual(low.total, 34)
        high = estimate(Usage(starts=200), self.t, **self.args)
        self.assertEqual(high.total, 64)

    def test_free_is_limited_not_a_paid_discount(self):
        t = Tariff(1, 2, 1, 1, 0, 4)
        self.assertEqual(estimate(Usage(full=2), t, **self.args).total, F("4.01"))
        self.assertIsNone(estimate(Usage(full=3), t, **self.args).total)
        self.assertTrue(estimate(Usage(starts=500), self.t, **self.args).fits)
        self.assertFalse(estimate(Usage(starts=501), self.t, **self.args).fits)

    def test_paid_tier_overage_is_an_explicit_assumption(self):
        restricted = Tariff(1, 1, 1, 1, 10, 10)
        self.assertTrue(estimate(Usage(full=10), restricted, **self.args).fits)
        self.assertIsNone(estimate(Usage(full=11), restricted, **self.args).total)
        with self.assertRaises(ValueError):
            Tariff(1, 1, 1, 1, 10, 9)

    def test_retry_share_and_unit_cost_share_are_not_identical(self):
        job = Usage(starts=2, full=10, details=10)
        initial = estimate(job, self.t, **self.args)
        padded = estimate(job, self.t, reserve=F(1, 2), **self.args)
        retry = estimate(Usage(starts=3, full=20, details=10), self.t, **self.args)
        self.assertGreater(retry.usage, padded.usage)
        self.assertEqual(padded.usage, initial.usage * F(3, 2))

    def test_paid_rows_before_reuse_and_seed_cost(self):
        use = Usage(starts=2, full=5, summaries=20, details=4, recommendations=10, seeds=1)
        bill = estimate(use, self.t, **self.args)
        self.assertEqual((bill.search, bill.details, bill.related),
                         (F("1.05"), F("0.08"), F("0.22")))
        self.assertEqual(bill.analysis, F("0.095"))
        no_ai = estimate(use, self.t, **dict(self.args, share=0))
        self.assertEqual(bill.usage, no_ai.usage)

    def test_reserve_does_not_multiply_subscription(self):
        b = estimate(Usage(starts=20), self.t, **self.args, reserve=F("0.2"))
        self.assertEqual((b.usage, b.total), (F("2.4"), 34))

    def test_no_unaffordable_or_invalid_volume(self):
        self.assertEqual(max_feasible(3, [7, 5, 7, None].__getitem__, 5), 1)
        self.assertIsNone(max_feasible(3, lambda _: None, 500))
        for bad in (-1, 0.3, True):
            with self.assertRaises(ValueError):
                Usage(full=bad)
        with self.assertRaises(ValueError):
            estimate(Usage(), self.t, **dict(self.args, share=2))


class QueueTests(unittest.TestCase):
    def test_burst(self):
        jobs = [Job(0, (("external", 30),))] * 5
        trace = simulate(jobs, {"external": 2})
        self.assertEqual([t.waiting for t in trace], [0, 0, 30, 30, 60])
        self.assertEqual([t.finish for t in trace], [30, 30, 60, 60, 90])

    def test_stagger_is_planned_delay(self):
        jobs = [Job(i * 30, (("a", 30),)) for i in range(5)]
        trace = simulate(jobs, {"a": 1})
        self.assertEqual(max(t.elapsed for t in trace), 30)
        self.assertEqual(max(t.finish for t in trace), 150)
        self.assertEqual(sum(t.waiting for t in trace), 0)

    def test_next_resource_uses_actual_release_time(self):
        jobs = [Job(0, (("a", 30), ("b", 10))), Job(5, (("a", 10), ("b", 25)))]
        x, y = simulate(jobs, {"a": 2, "b": 1})
        self.assertEqual((x.start, x.finish, x.waiting), (0, 50, 10))
        self.assertEqual((y.start, y.finish, y.waiting), (5, 40, 0))
        self.assertEqual((x.stages[1].ready, x.stages[1].start), (30, 40))

    def test_equal_stage_arrival_uses_dispatch_order(self):
        jobs = [Job(0, (("a", 1), ("d", 3), ("c", 3000))),
                Job(0, (("b", 4), ("c", 2000)))]
        a, b = simulate(jobs, dict.fromkeys("abcd", 1))
        self.assertEqual((a.finish, b.finish), (5004, 2004))

    def test_retry_waits_behind_already_queued_work(self):
        jobs = [Job(0, (("a", 20), ("a", 20))), Job(1, (("a", 8),))]
        x, y = simulate(jobs, {"a": 1})
        self.assertEqual((x.finish, x.waiting, y.finish), (48, 8, 28))

    def test_empty_and_invalid(self):
        self.assertIsNone(p95([]))
        self.assertEqual(p95(range(1, 101)), 95)
        self.assertEqual(simulate([], {}), [])
        with self.assertRaises(ValueError):
            simulate([Job(1, (("a", 1),))], {"a": 0})
        with self.assertRaises(ValueError):
            simulate([Job(1, (("b", 1),))], {"a": 2})
