"""从仓库根目录运行 python -B -m unittest discover -s research/p0_02 -v。"""
import unittest
from dataclasses import replace
from datetime import date

from catalog import Catalog, Evidence


DAY = date(2026, 12, 25)


def sample(title, *words, **changes):
    base = Evidence(
        source="https://example.org/a", checked=DAY,
        publisher="北岸", line="轨道", title=title, kind="本体",
        style="标准", release="首发",
        terms=frozenset(("北岸", "轨道", *words)),
        model=title, facts=(("高度", "18 cm"),), retain=True, verified=True,
    )
    return replace(base, **changes)


def source(*rows, gap=""):
    return lambda _: (rows, gap)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.book = Catalog({
            "北岸": ["BA"], "轨道": ["轨"], "太空车": ["小车"],
            "双车": [], "基地": [], "初版": [], "复刻": [],
            "蓝": [], "红": [], "车轮": [], "星环": ["星"], "星舰": ["星"],
        }, scopes={"北岸", "轨道"})
        self.one = sample("太空车", "太空车", "初版")
        self.two = sample("太空车对战基地", "太空车", "双车", source="https://example.org/b")

    def test_collect_all_then_reuse_an_unselected_result(self):
        result = self.book.search("北岸太空车", source(self.one, self.two, sample("月台")))
        self.assertEqual(result.candidates, {self.one.target, self.two.target})
        self.assertEqual(result.added, 2)
        other = self.book.search("ＢＡ 小车 双车", self.fail)
        self.assertEqual(other.candidates, {self.two.target})
        self.assertFalse(other.consulted)
        self.assertEqual(self.book.values(self.two.target, "高度"),
                         {"18 cm": {(self.two.source, DAY)}})
        self.assertFalse(self.book.private_targets)

    def test_broad_unknown_negative_or_ambiguous_input(self):
        for query in ("", "小车", "BA星", "BA小车不要双车", "北岸车轮外包装"):
            with self.subTest(query=query):
                self.assertEqual(self.book.search(query, self.fail).state, "clarify")

    def test_browse_types_together_keep_independent_identities(self):
        part = replace(self.one, kind="配件", terms=self.one.terms | {"车轮"})
        bundle = replace(self.one, kind="套装")
        result = self.book.search("轨道", source(self.one, part, bundle))
        self.assertEqual(result.added, 3)
        self.assertEqual(self.book.search("轨道车轮", self.fail).candidates, {part.target})

    def test_reissue_and_styles(self):
        blue = sample("巡游车", "蓝", "初版", style="蓝")
        red = sample("巡游车", "红", "初版", style="红")
        again = sample("巡游车", "蓝", "复刻", style="蓝", release="再生产")
        result = self.book.search("BA", source(blue, red, again))
        self.assertEqual(result.added, 1)
        self.assertEqual(len(result.candidates), 3)
        self.assertEqual(self.book.search("BA蓝初版", self.fail).candidates, {blue.target})
        self.assertEqual(self.book.search("BA红", self.fail).candidates, {red.target})

    def test_same_name_different_line_maker_or_edition(self):
        rows = [self.one, replace(self.one, publisher="西岸"),
                replace(self.one, line="深空"), replace(self.one, model="A-limited")]
        rows = [replace(row, terms=row.terms | {"车展"}) for row in rows]
        self.book = Catalog({"车展": []}, scopes={"车展"})
        self.assertEqual(self.book.search("车展", source(*rows)).added, 4)

    def test_identity_is_not_the_display_name_or_store_url(self):
        first = replace(self.one, model="M-001")
        other = replace(first, model="M-002")
        reissue = replace(first, title="太空车（复刻）", release="复刻",
                          source="https://example.org/new")
        result = self.book.search("BA", source(first, other, reissue))
        self.assertEqual((result.added, len(result.candidates)), (2, 3))
        self.assertNotEqual(first.product, other.product)
        self.assertEqual(first.product, reissue.product)

    def test_ambiguous_identity_and_string_flags_block_public_writes(self):
        rows = (replace(self.one, model=""), replace(self.one, retain="false"),
                replace(self.one, verified="true"))
        result = self.book.search("北岸", source(*rows))
        self.assertEqual((result.added, result.pending), (0, 3))

    def test_reuse_preserves_known_gaps_until_explicit_recheck(self):
        rows = source(self.one, replace(self.two, verified=False), gap="仅第一页")
        self.book.search("北岸", rows)
        old = self.book.search("BA", self.fail)
        self.assertEqual((old.state, old.gap, old.pending), ("partial", "仅第一页", 1))
        self.book.search("BA", source(self.one, self.two), supplement=True)
        complete = self.book.search("北岸", self.fail)
        self.assertEqual((complete.state, complete.gap, complete.pending), ("candidates", "", 0))

    def test_conflict_duplicates_and_missing_nonessential_fact(self):
        later = replace(self.one, source="https://example.org/c",
                        checked=date(2026, 12, 26), facts=(("高度", "19 cm"),))
        self.book.search("BA", source(self.one, self.one, replace(self.two, facts=())))
        result = self.book.search("BA", source(self.one, later), supplement=True)
        self.assertEqual((len(self.book.products()), result.added), (2, 0))
        self.assertEqual(len(self.book.records), 3)
        self.assertEqual(self.book.values(self.one.target, "高度"), {
            "18 cm": {(self.one.source, DAY)}, "19 cm": {(later.source, later.checked)}})
        self.assertEqual(self.book.values(self.two.target, "高度"), {})

    def test_private_or_unsupported_facts_never_enrich_verified_product(self):
        rows = [replace(self.one, **change) for change in (
            {"verified": False}, {"retain": False}, {"source": " "},
            {"checked": None}, {"title": ""}, {"style": ""})]
        result = self.book.search("北岸", source(*rows))
        self.assertEqual((result.state, result.pending), ("unverified", len(rows)))
        self.book.save_private("北岸小车", "https://example.org/reference")
        self.assertEqual(len(self.book.private_targets), 1)
        self.assertFalse(self.book.records)
        suspect = replace(self.one, verified=False, facts=(("高度", "1 cm"),))
        self.book.search("北岸", source(self.one, suspect))
        self.assertEqual(set(self.book.values(self.one.target, "高度")), {"18 cm"})

    def test_partial_unavailable_and_empty_are_distinct(self):
        book = self.book
        self.assertEqual(book.search("BA", source()).state, "empty")
        self.assertEqual(book.search("BA", source(gap="读取失败")).state, "unavailable")
        partial = book.search("BA", source(self.one, gap="仅第一页"))
        self.assertEqual((partial.state, partial.gap), ("partial", "仅第一页"))
        self.assertEqual(book.search("BA", source(self.two), supplement=True).added, 1)
        self.assertEqual(len(book.search("BA", self.fail).candidates), 2)
