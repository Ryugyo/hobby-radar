import unittest
from dataclasses import replace

from catalog import Catalog
from discovery import Discovery, Observation, Page, read_choices
from test_catalog import sample


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.book = Catalog({}, set())
        self.app = Discovery(self.book)
        self.original = sample("巡游车", model="TC-1")
        self.later = replace(self.original, release="再生产")
        self.edition = replace(self.original, model="TC-1V", title="巡游车 特别版")
        self.pages = {
            "one": Page((self.original, self.later), True),
            "two": Page((self.edition,), True),
        }

    def test_response_boundaries(self):
        offered = {"a": self.pages, "b": {"other": self.pages["one"]}}
        for raw in ('[]', '{"a":[]}', '{"a":[],"b":[],"b":[]}', '{"a":[],"b":["one"]}',
                    '{"a":"one","b":[]}', '{"a":[1],"b":[]}', '{"a":[],"b":[],"x":[]}',
                    '{"a":["one","one"],"b":[]}', '{"a":[{"verified":true}],"b":[]}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                read_choices(raw, offered)
        self.assertEqual(read_choices('{"b":[],"a":["two"]}', offered)["a"], {"two"})

    def test_cold_then_warm(self):
        def lookup(raw):
            self.assertEqual(raw, "新厂牌  TC-1")
            return Observation(self.pages, (frozenset(self.pages),))
        self.assertEqual(self.app.search("巡游车", self.fail).state, "clarify")
        result = self.app.search("新厂牌  TC-1", lookup, scoped=True)
        self.assertEqual((result.added, len(result.candidates)), (2, 3))
        cached = self.app.search("新厂牌 ＴＣ-1", self.fail, scoped=True)
        self.assertEqual(cached.candidates, result.candidates)
        self.assertEqual((cached.added, cached.consulted), (0, False))
        # 重写查询不自动建立别名关系。再次发现同款也不重复建档。
        self.assertEqual(self.app.search("新词", lambda _: lookup("新厂牌  TC-1"),
                                         scoped=True).added, 0)

    def test_no_authority_from_model_agreement(self):
        variants = (Page((replace(self.original, retain=False),), True),
                    Page((replace(self.original, verified=False),), True),
                    Page((self.original,)), Page((), True))
        for page in variants:
            obs = Observation({"id": page}, (frozenset({"id"}),) * 2)
            result = self.app.search("新品牌", lambda _: obs, scoped=True)
            self.assertEqual((result.state, result.pending), ("unverified", 1))
        self.assertFalse(self.book.records)

    def test_partial_then_supplement_and_failure(self):
        both = frozenset(self.pages)
        def run(*answers, gap=""):
            obs = Observation(self.pages, answers, gap)
            return self.app.search("巡游", lambda _: obs, scoped=True, refresh=True)
        first = run(both, frozenset({"one"}))
        self.assertEqual((first.state, first.pending, first.added), ("partial", 1, 1))
        self.assertNotIn(self.edition, self.book.records)
        full = run(both, both)
        self.assertEqual((full.state, full.pending, full.added), ("candidates", 0, 1))
        failed = run(frozenset(), gap="取证失败")
        self.assertEqual((failed.state, failed.gap), ("partial", "取证失败"))
        self.assertEqual(failed.candidates, full.candidates)
        self.assertEqual(self.app.search("巡游", self.fail, scoped=True).gap, "取证失败")

    def test_invalid_input_is_not_an_empty_result(self):
        for answers in [(), (frozenset({"unknown"}),)]:
            with self.assertRaises(ValueError):
                self.app.search("新名", lambda _: Observation(self.pages, answers), scoped=True)
        self.assertFalse(self.book.records)
        obs = Observation({}, (frozenset(),))
        self.assertEqual(self.app.search("新名", lambda _: obs, scoped=True).state, "empty")

    def test_omitted_pages_need_review_even_when_all_answers_agree(self):
        for selected, expected in [(frozenset(), ("unverified", 2)),
                                   (frozenset({"one"}), ("partial", 1))]:
            obs = Observation(self.pages, (selected, selected))
            result = self.app.search("新名", lambda _: obs, scoped=True, refresh=True)
            self.assertEqual((result.state, result.pending), expected)
            self.assertNotIn(self.edition, self.book.records)

    def test_release_constraint_does_not_discard_other_verified_records(self):
        limited = Page((self.original, self.later), True, frozenset({self.original.target}))
        obs = Observation({"one": limited}, (frozenset({"one"}),))
        result = self.app.search("只要首发", lambda _: obs, scoped=True)
        self.assertEqual(result.candidates, {self.original.target})
        self.assertEqual(self.book.records, {self.original, self.later})

    def test_supplement_adds_candidates_without_forgetting_earlier_results(self):
        for page_id in ("one", "two"):
            obs = Observation({page_id: self.pages[page_id]}, (frozenset({page_id}),))
            self.app.search("新厂牌", lambda _: obs, scoped=True, refresh=True)
        result = self.app.search("新厂牌", self.fail, scoped=True)
        self.assertEqual(result.candidates, {self.original.target, self.later.target,
                                             self.edition.target})
