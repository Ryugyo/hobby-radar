"""从仓库根目录运行 python -B -m unittest discover -s research/p0_07 -v。

每对历史经指定的简化处理后输入完全一致，业务预期却不同。
只检验丢掉哪些字段会影响判断，不模拟某个供应商或推算市场漏报率。
"""
import json
import unittest

from research.p0_04.quotes import Quote
from research.p0_07.scenarios import CASES, LIMIT, Row, price_events, replay


def full_key(row):
    return json.dumps([row.source, row.post, row.lot])


def observations(history, key=full_key):
    return [[(key(row), row.quote()) for row in rows] for rows in history]


def observe(history):
    return replay(observations(history), used=4200)


class InputCompatibility(unittest.TestCase):
    def test_common_price_cases(self):
        for case in CASES:
            with self.subTest(case=case.name):
                self.assertEqual(price_events(case.prices), case.expected)

    def test_filter_above_limit_hides_exit(self):
        # 仅当来源只返回限价内记录、也无旧帖独立复查或其他补充信号时成立。
        low = Row("A", "7", "x", 4800, "星舟全新现货")
        high = Row("A", "7", "x", 5200, low.text)
        crossed = [[low], [high], [low]]
        absent = [[low], [], [low]]
        filtered = [[r for r in rows if r.listed <= LIMIT] for rows in crossed]
        self.assertEqual(filtered, absent)
        self.assertEqual(observe(crossed), [(1, full_key(low), 4800), (3, full_key(low), 4800)])
        self.assertEqual(observe(absent), [(1, full_key(low), 4800)])

    def test_same_listing_price_different_meaning(self):
        for initial in ("求购星舟", "星舟拆摆现货", "星舟现货成色不明"):
            with self.subTest(initial=initial):
                old = Row("A", "7", "x", 4800, initial)
                new = Row("A", "7", "x", 4800, "星舟全新现货")
                self.assertEqual((full_key(old), old.listed), (full_key(new), new.listed))
                self.assertEqual(observe([[old], [old]]), [])
                self.assertEqual(observe([[old], [new]]), [(2, full_key(new), 4800)])

    def test_transfer_balance_changes_while_list_price_stays(self):
        high = Row("A", "7", "x", 800, "星舟转单只收800尾款4300")
        low = Row("A", "7", "x", 800, "星舟转单只收800尾款4200")
        self.assertEqual((full_key(high), high.listed), (full_key(low), low.listed))
        self.assertEqual(high.quote(), Quote("transfer", 5100, "unknown"))
        self.assertEqual(low.quote(), Quote("transfer", 5000, "unknown"))
        # 分档预算下，未知成色不能套用全新上限。
        self.assertEqual(observe([[high], [low]]), [])
        # 不限成色时，按整件总价判断。
        for last, expected in [(high, []), (low, [(2, "x", 5000)])]:
            self.assertEqual(replay([[("x", high.quote())], [("x", last.quote())]]), expected)

    def test_repeat_path_is_not_another_offer(self):
        one = Row("A", "7", "x", 4800, "星舟全新现货")
        for other in (Row("A", "7", "y", 4800, one.text), Row("B", "7", "x", 4800, one.text)):
            with self.subTest(other=other):
                repeated = [[one, one], [one, one]]
                distinct = [[other, one], [one, other]]
                self.assertEqual(observations(repeated, lambda row: row.post),
                                 observations(distinct, lambda row: row.post))
                self.assertEqual(observe(repeated), [(1, full_key(one), 4800)])
                self.assertEqual(observe(distinct),
                                 [(1, full_key(one), 4800), (1, full_key(other), 4800)])
