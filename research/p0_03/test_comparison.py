import unittest

from comparison import Offer, Sample, compare, fraction


def sample(*items, state="complete"):
    return Sample(state, frozenset(items))


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        a, b, c, d, e = [Offer(x, "whole") for x in "abcde"]
        self.keys = a, b, c, d, e
        self.args = dict(
            manual=sample(a, b, c, d), first=sample(a), extra=sample(a, b),
            related=sample(a, c, e), seed="system", seed_listing="b",
            verdict=dict.fromkeys(self.keys, "valid"),
            screened={a: "keep", b: "drop", c: "review", e: "keep"},
        )

    def test_retrieval_filter_and_unknown_are_separate(self):
        a, b, c, d, e = self.keys
        r = compare(**self.args)
        self.assertEqual(r["first_valid"], {a})
        self.assertEqual(r["extra_gain"], {b})
        self.assertEqual(r["related_gain"], {c, e})
        self.assertEqual(r["paths"][a], {"manual", "first", "extra", "related"})
        self.assertEqual(r["manual_raw"], (3, 4))
        self.assertEqual(r["manual_kept"], (1, 4))
        self.assertEqual(r["relative_raw"], (4, 5))
        self.assertEqual(r["relative_kept"], (2, 5))
        self.assertEqual(r["wrongly_dropped"], {b})
        self.assertEqual(r["held_valid"], {c})
        self.assertEqual(r["missed"], {d})
        self.assertEqual(r["system_only"], {e})

    def test_same_post_two_offers_and_one_ineligible_part(self):
        a, b, c, d, e = self.keys
        part, second = Offer("a", "part"), Offer("a", "another")
        self.args["first"] = sample(a, second, part, a, state="capped")
        self.args["screened"].update({part: "keep", second: "keep"})
        self.args["verdict"].update({part: "invalid", second: "valid", e: "unknown"})
        history = Offer("historic", "whole")
        r = compare(**self.args, history={history, a})
        self.assertEqual(r["first_valid"], {a, second})
        self.assertEqual(r["wrongly_kept"], {part})
        self.assertEqual(r["unresolved"], {e})
        self.assertEqual(r["related_gain"], {c})
        self.assertEqual(r["history_only"], {history})
        self.assertNotIn(history, r["paths"])
        self.assertEqual(r["states"][1], "capped")

    def test_assistance_gets_no_independent_credit(self):
        a, b, c, d, e = self.keys
        for seed in ("external", "reviewer"):
            r = compare(**dict(self.args, seed=seed, seed_listing="old" if seed == "external" else "b"))
            self.assertEqual(r["related_gain"], {c, e})
            self.assertEqual(r["independent_valid"], {a, b})
            self.assertEqual(r["assisted_only"], {c, e})
            self.assertEqual(r["manual_raw"], (2, 4))
            self.assertEqual(r["system_only"], set())
            self.assertEqual(r["missed"], {c, d})
            self.assertEqual(r["held_valid"], set())
            self.assertEqual(r["assisted_held"], {c})
            self.assertEqual(r["with_assistance_raw"], (3, 4))

    def test_seed_must_be_traceable_and_not_returned_as_recommendation(self):
        for key in ("", "not-in-keywords", "a"):
            with self.assertRaises(ValueError):
                compare(**dict(self.args, seed_listing=key))
        with self.assertRaises(ValueError):
            compare(**dict(self.args, first=sample(state="failed"), extra=sample(state="skipped")))

    def test_previously_known_and_new_are_separate(self):
        a, b, c, d, e = self.keys
        r = compare(**self.args, history={c, d})
        self.assertEqual(r["related_gain"], {c, e})
        self.assertEqual(r["history_reseen"], {c, d})
        self.assertEqual(r["related_novel"], {e})
        self.assertEqual(r["new_independent"], {a, b, e})

    def test_no_ratio_when_a_required_path_failed(self):
        a, b, c, d, e = self.keys
        self.args.update(first=sample(state="failed"), extra=sample(a, b))
        result = compare(**self.args)
        self.assertIsNone(result["related_gain"])
        self.assertIsNone(result["manual_kept"])
        self.assertIsNone(result["missed"])
        self.assertEqual(result["independent_valid"], {a, b, c, e})

    def test_no_observation_and_no_hit_differ(self):
        for state in ("complete", "failed", "skipped"):
            r = compare(manual=sample(), first=sample(state=state), extra=sample(state=state),
                        related=sample(state="skipped"), seed="none", verdict={}, screened={})
            self.assertIsNone(r["manual_raw"])
            self.assertIsNone(r["relative_raw"])
            self.assertIsNone(r["related_gain"])
            self.assertEqual(r["extra_gain"], set() if state == "complete" else None)
        self.assertIsNone(fraction(set(), set()))

    def test_incomplete_baseline_and_absent_human(self):
        a, b, c, d, e = self.keys
        self.args.update(manual=sample(state="skipped"), extra=sample(a, b, state="partial"))
        del self.args["verdict"][d]
        r = compare(**self.args)
        for name in ("extra_gain", "related_gain", "manual_raw", "system_only", "missed"):
            self.assertIsNone(r[name])
        self.assertEqual(r["independent_valid"], {a, b, c, e})

    def test_refuse_inconsistent_inputs(self):
        with self.assertRaises(ValueError):
            compare(**dict(self.args, seed="none"))
        with self.assertRaises(ValueError):
            compare(**dict(self.args, screened={}))
        with self.assertRaises(ValueError):
            compare(**dict(self.args, verdict={}))
        with self.assertRaises(ValueError):
            sample(self.keys[0], state="failed")
