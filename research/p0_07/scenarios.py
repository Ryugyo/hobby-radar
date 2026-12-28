"""离线复用对照。轮次从 1 开始，预期仅指达标事件，不含一般降价或投递。"""
from contextlib import closing
from dataclasses import dataclass

from research.p0_04.quotes import Listing, Quote, baseline
from research.p0_05.monitor import Monitor


@dataclass(frozen=True)
class PriceCase:
    name: str
    prices: tuple[int | None, ...]  # None 为本轮无可靠价格
    expected: tuple[int, ...]


# 单一已确认整件，预算含端点。首轮即达标与从高价跨入分开观察。
LIMIT = 5000
CASES = (
    PriceCase("降价仍超预算", (5600, 5200), ()),
    PriceCase("首次达标后缺价", (5600, 5200, 4800, None, 4800), (3,)),
    PriceCase("预算内继续降", (4800, 4600), (1,)),
    PriceCase("离开后重新达标", (4800, 5200, 4800), (1, 3)),
    PriceCase("缺价后首次达标", (None, 4800), (2,)),
    PriceCase("小幅跨至上限", (5001, 5000), (2,)),
    PriceCase("重复观测", (4800, 4800), (1,)),
    PriceCase("缺价后仍超预算", (5600, None, 5300), ()),
)


@dataclass(frozen=True)
class Row:
    """已按交易对象拆分的合成观测。来源、挂牌、对象均由上游提供。"""
    source: str
    post: str
    lot: str
    listed: int
    text: str

    def quote(self):
        return baseline(Listing("星舟", self.listed, self.text))


def replay(rounds, *, used=None):
    """用已有监控原型返回 (轮次, 对象键, 整件价)。不通过价格或行号生成身份。"""
    with closing(Monitor(":memory:")) as m:
        m.add("target", "reader", ceiling=LIMIT, used=used, mail=False)
        for seq, rows in enumerate(rounds, 1):
            m.start("target", seq, str(seq))
            m.finish("target", seq, rows)
        return [tuple(row) for row in m.db.execute(
            "SELECT seq,offer,price FROM event JOIN inbox ON event.id=inbox.event "
            "ORDER BY seq,offer"
        )]


def price_events(prices):
    rows = [[("one", Quote("stock", price, "new"))] for price in prices]
    return tuple(seq for seq, _, _ in replay(rows))
