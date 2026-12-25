import unittest
from dataclasses import replace

from quotes import (AnalysisCache, Listing, Quote, REJECT, REVIEW, baseline,
                    eligible, hybrid, interpret, parse_batch, settle, tagged)


class QuoteTests(unittest.TestCase):
    def setUp(self):
        self.stock = Listing("晨曦白", 4980, "晨曦白全新未拆，现货，另付运费200元")
        self.item = Listing("晨曦白", 600, "晨曦白转单，返我600元，余款4400给店家")
        self.transfer = ["transfer", "unknown", {"P": "n1", "B": "n2"}]

    def test_cost_and_budget(self):
        q = baseline(self.stock)
        self.assertEqual(q, Quote("stock", 4980, "new"))
        self.assertTrue(eligible(q, 4980))
        self.assertFalse(eligible(q, 4979))
        self.assertEqual(baseline(replace(self.stock, text="展示不出，晨曦白")), REJECT)
        self.assertEqual(baseline(replace(self.stock, text="出晨曦白，拆摆过")), Quote("stock", 4980, "used"))

    def test_unlimited_condition_and_distinct_limits(self):
        q = interpret(self.item, self.transfer)
        self.assertTrue(eligible(q, 5000))
        self.assertIsNone(eligible(q, 5800, 4800))
        self.assertIsNone(eligible(REVIEW, 5000))
        self.assertFalse(eligible(REJECT, 5000))

    def test_deposit_and_total(self):
        for parts, price in [({"P": 800, "B": 4200}, 5000),
                             ({"P": 300, "R": 1000, "B": 4200}, 5500),
                             ({"R": 1000, "B": 4200, "T": 5200}, 5200),
                             ({"T": 4600}, 4600)]:
            self.assertEqual(settle("transfer", parts, "unknown").price, price)
        for parts in ({"P": 300}, {"B": 3500}, {"T": 4000, "P": 500, "B": 3700},
                      {"P": -100, "B": 3000}, {"P": True, "B": 2000}, {"T": 0}):
            self.assertEqual(settle("transfer", parts, "unknown"), REVIEW)

    def test_mixed_lots(self):
        mixed = Listing("晨曦白豪华", 2600, "晨曦白标准版补货2600，豪华版现货4,800元，到付")
        self.assertEqual(baseline(mixed), REVIEW)
        self.assertEqual(tagged(mixed)[1]["n2"], 4800)
        self.assertEqual(hybrid(mixed, ["stock", "unknown", {"T": "n2"}]),
                         Quote("stock", 4800, "unknown"))

    def test_reply_and_reference_guards(self):
        for bad in ('{"a": 1, "a": 2}', '{"b": 1}', '{}', '[1]', 'null', None, 'not json'):
            self.assertEqual(parse_batch(bad, {"a"}), {})
        for bad in ([], None, ["stock", "new", {"T": "n3"}], ["transfer", "new", {"T": "L"}],
                    ["transfer", "new", {"P": "n1", "B": "n1"}], ["stock", "new", {"T": 8500}],
                    ["sell", "new", {"T": "n2"}], ["reject", "used", {}]):
            self.assertEqual(interpret(self.item, bad), REVIEW)
        self.assertEqual(hybrid(self.stock, ["reject", "unknown", {}]), baseline(self.stock))
        opened = Listing("晨曦", 3000, "晨曦，已拆检")
        self.assertEqual(interpret(opened, ["stock", "new", {"T": "L"}]), REVIEW)

    def test_reuse_and_invalidation(self):
        cache = AnalysisCache()
        calls = []

        def parse(item):
            calls.append(item)
            return ["stock", "unknown", {"T": "L"}]

        plain = Listing("晨曦", 5000, "晨曦，按页面数字来")

        def check(item=plain, owner="a", lot="1", version="v1", permitted=True):
            return cache.judge(owner, lot, version, item, parse, reusable=permitted)

        self.assertEqual(check().price, 5000)
        self.assertFalse(eligible(check(), 4900))
        self.assertTrue(eligible(check(replace(plain, listed=4800)), 4900))
        self.assertEqual(len(calls), 1)
        check(owner="b")
        check(lot="2")
        check(version="v2")
        check(replace(plain, text="晨曦，按页面数字来，拆摆"))
        check(replace(plain, target="晨曦蓝"))
        check(permitted=False)
        self.assertEqual(len(calls), 7)

    def test_thousands_and_fees(self):
        text = "晨曦白整件转单，给我800元，尾款4,800元"
        q = baseline(Listing("晨曦白", 800, text))
        self.assertEqual(q, Quote("transfer", 5600))
        self.assertFalse(eligible(q, 5000))

    def test_only_accessory(self):
        for sale in ("原装空盒", "专用充电底座", "替换外壳"):
            item = Listing("晨曦白", 300, f"出晨曦白{sale}，现货可拍")
            self.assertIsNone(baseline(item).price)
            self.assertIsNone(hybrid(item, ["stock", "unknown", {"T": "L"}]).price)

    def test_transfer_obligation_and_contradictions(self):
        one = Listing("晨曦", 88, "晨曦订单可接手，商家已结清，你只付我88元")
        self.assertEqual(interpret(one, ["transfer", "unknown", {"P": "n1"}]).price, 88)
        two = Listing("晨曦", 200, "整件转单，一分不收，尾款还有650元")
        self.assertEqual(interpret(two, ["transfer", "unknown", {"B": "n1"}]).price, 650)
        clash = Listing("晨曦", 500, "转单一口价500元，给我100元另加尾款600元")
        for roles in ({"P": "n2", "B": "n3"}, {"T": "n1"}, {"T": "n1", "P": "n2", "B": "n3"}):
            self.assertEqual(interpret(clash, ["transfer", "unknown", roles]), REVIEW)
        self.assertEqual(interpret(self.item, ["transfer", "unknown", {"P": "n1"}]), REVIEW)

    def test_unsupported_condition_and_wrong_payment_reference(self):
        case = Listing("暮星", 88, "暮星本体售450元，另卖替换件88元，邮费22元")
        for ref in ["n2", "n3", "L"]:
            self.assertEqual(interpret(case, ["stock", "unknown", {"T": ref}]), REVIEW)
        self.assertEqual(interpret(case, ["stock", "new", {"T": "n1"}]),
                         Quote("stock", 450, "unknown"))

    def test_cache_price_conflict(self):
        book = AnalysisCache()
        case = Listing("晨曦白", 5800, "晨曦白，整件5800元，即页面标价")

        def lookup(_):
            return ["stock", "unknown", {"T": "L"}]

        first = book.judge("a", "b", "v1", case, lookup, reusable=True)
        self.assertEqual(first.price, 5800)
        changed = replace(case, listed=300)
        self.assertEqual(book.judge("a", "b", "v1", changed, None, reusable=True), REVIEW)
        self.assertEqual(hybrid(changed, lookup(changed)), REVIEW)

    def test_no_unverified_transfer_total(self):
        for text in ("晨曦白800元转单", "晨曦白转单，给我800元，尾款待定",
                     "晨曦白转单，无需退还定金，返我800元，尾款4500元"):
            for role in ("T", "P"):
                self.assertEqual(interpret(Listing("晨曦白", 800, text),
                                           ["transfer", "unknown", {role: "n1"}]), REVIEW)

    def test_opened_or_no_invoice(self):
        sealed = Listing("晨曦白", 4800, "出晨曦白，现货未开票")
        self.assertEqual(baseline(sealed).condition, "unknown")
        self.assertIsNone(eligible(baseline(sealed), 5000, 4000))
        opened = replace(sealed, text="出晨曦白，现货全新仅拆")
        self.assertEqual(baseline(opened).condition, "used")
        self.assertFalse(eligible(baseline(opened), 5000, 4000))

    def test_model_numbers_and_capacity_are_not_prices(self):
        card = Listing("北岸 1TB", 3700, "出北岸512G，和1TB那款同色，3700元")
        self.assertEqual(interpret(card, ["stock", "unknown", {"T": "n3"}]), REVIEW)
        both = replace(card, text="北岸512G卖3100，1TB原封卖4100")
        for ref in ("n1", "n2", "n3"):
            self.assertEqual(interpret(both, ["stock", "new", {"T": ref}]), REVIEW)
        self.assertEqual(interpret(both, ["stock", "new", {"T": "n4"}]),
                         Quote("stock", 4100, "new"))
        sole = replace(card, text="北岸1TB现货，标价出售")
        self.assertEqual(interpret(sole, ["stock", "unknown", {"T": "L"}]),
                         Quote("stock", 3700))

    def test_invalid_json_whole_batch(self):
        broken = '{"a":["reject","unknown",{}],"b":["stock","used",{"T":"n1"}]]}'
        self.assertEqual(parse_batch(broken, {"a", "b"}), {})

    def test_reuse_explicit_review_but_not_a_failure(self):
        cache = AnalysisCache()
        log = []

        def ask(item):
            log.append(item)
            return ["review", "unknown", {}]

        for callback in [lambda _: None, lambda _: ["review", "new", {}], ask, ask]:
            q = cache.judge("owner", "lot", "v1", self.item, callback, reusable=True)
            self.assertEqual(q, REVIEW)
        self.assertEqual(len(log), 1)
        changed = replace(self.item, text=self.item.text + "，已补充说明")
        cache.judge("owner", "lot", "v1", changed, ask, reusable=True)
        self.assertEqual(len(log), 2)

    def test_failure_and_budget_fallback(self):
        cache = AnalysisCache()

        def timeout(_):
            raise TimeoutError
        for callback in (timeout, None, lambda _: []):
            self.assertEqual(cache.judge("a", "1", "v", self.item, callback, reusable=True), REVIEW)
        self.assertFalse(cache.entries)
        self.assertEqual(cache.judge("a", "1", "v", self.stock, None), baseline(self.stock))
