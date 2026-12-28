"""P0-06 离线试算。外部用量按计费币种，固定支出和分析费用按本币。

输入整月包含的检查次数或日历期望值。按返回量计费，不能先按业务身份去重。
不在本模块内设定供应商单价、账户或产品上限。
"""
from calendar import monthrange
from dataclasses import dataclass, fields
from fractions import Fraction as F


def _nonnegative(obj):
    for field in fields(obj):
        value = getattr(obj, field.name)
        if not isinstance(value, (int, F)) or isinstance(value, bool) or value < 0:
            raise ValueError(field.name)


def visits(days, per_week, *, peak=False):
    """起始星期均匀时的均值或次数上界。非线性收费要用实际月历逐月算。"""
    if type(days) is not int or days <= 0 or type(per_week) is not int or not 0 <= per_week <= 7:
        raise ValueError("周期或执行日数无效")
    weeks, remainder = divmod(days, 7)
    if peak:
        return weeks * per_week + min(per_week, remainder)
    return F(days * per_week, 7)


def scheduled(year, month, weekdays):
    """指定月每周执行的总次数，周一为 0，重复选同一天不重复计数。"""
    start, days = monthrange(year, month)
    selected = set(weekdays)
    if any(type(day) is not int or not 0 <= day <= 6 for day in selected):
        raise ValueError("星期必须为 0 至 6")
    return sum((start + i) % 7 in selected for i in range(days))


@dataclass(frozen=True)
class Usage:
    starts: F = 0
    full: F = 0
    summaries: F = 0
    details: F = 0
    recommendations: F = 0
    seeds: F = 0

    def __post_init__(self):
        _nonnegative(self)

    @property
    def analyzable(self):
        # 已分析过的推荐起点不再送分析。原帖如有变化，另作详情复查。
        return self.full + self.details + self.recommendations


@dataclass(frozen=True)
class Tariff:
    start: F
    full: F
    summary: F
    listing: F
    minimum: F
    ceiling: F

    def __post_init__(self):
        _nonnegative(self)
        if self.minimum > self.ceiling:
            raise ValueError("月费超过当前计划上限")


@dataclass(frozen=True)
class Estimate:
    search: F
    details: F
    related: F
    analysis: F
    usage: F
    fits: bool
    total: F | None


def estimate(volume, tariff, *, fx, fixed, per_analysis, share, reserve=0):
    """最低月费含等额用量。免费档不可透支，超限不产生虚构的可支付账单。

    reserve 是对可变用量和分析费用的比例预留，不增加月费底线。
    share 同时反映去重、初筛和语义复用。它不折减来源费用。
    """
    if any(type(x) not in (int, F) for x in (fx, fixed, per_analysis, share, reserve)):
        raise ValueError("金额与比例须使用整数或 Fraction")
    if fx <= 0 or min(fixed, per_analysis, reserve) < 0 or not 0 <= share <= 1:
        raise ValueError("费用参数无效")
    search = (volume.starts * tariff.start + volume.full * tariff.full
              + volume.summaries * tariff.summary)
    details = volume.details * tariff.listing
    related = (volume.recommendations + volume.seeds) * tariff.listing
    analysis = volume.analyzable * per_analysis * share * (1 + reserve)
    usage = (search + details + related) * (1 + reserve)
    fits = usage <= tariff.ceiling
    # minimum=0 表示只用免费额度。超过 ceiling 时需另选计划再按相应单价重算。
    provider = max(tariff.minimum, usage) if tariff.minimum else 0
    total = fixed + analysis + provider * fx if fits else None
    return Estimate(search, details, related, analysis, usage, fits, total)


def max_feasible(upper, cost_at, budget):
    """枚举整数选择。允许跨计费档位，不假定总成本严格递增。"""
    if type(upper) is not int or upper < 0 or budget < 0:
        raise ValueError("上界无效")
    for n in range(upper, -1, -1):
        total = cost_at(n)
        if total is not None and total <= budget:
            return n
    return None
