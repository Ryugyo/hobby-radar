"""P0-03 单个款式、同一观察窗口的报价对照。纯集合计算，不访问市场。

调用者先按交易对象拆分报价，独立完成身份、价格及交易性质的复核。
每个集合都是证据下界。观察窗口不完整时保留已见结果和缺口。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Offer:
    listing: str
    lot: str  # 同一挂牌下的交易对象，不能用价格作为键

    def __post_init__(self):
        if not self.listing.strip() or not self.lot.strip():
            raise ValueError("报价缺少挂牌或交易对象")


@dataclass(frozen=True)
class Sample:
    state: str  # complete 为约定深度内完成，capped 表示触及采样上限
    items: frozenset[Offer] = frozenset()

    def __post_init__(self):
        if self.state not in {"complete", "capped", "partial", "failed", "skipped"}:
            raise ValueError("未知采样状态")
        if not self.observed and self.items:
            raise ValueError("未执行或失败的入口不能包含结果，部分交付请标 partial")

    @property
    def observed(self):
        return self.state not in {"failed", "skipped"}

    @property
    def finished(self):
        return self.state in {"complete", "capped"}


def fraction(found, reference):
    """只返回分子和分母，空分母或缺测不产生百分比。"""
    if found is None or not reference:
        return None
    return len(found & reference), len(reference)


def compare(*, manual, first, extra, related, seed, verdict, screened,
            seed_listing=None, history=frozenset()):
    """first 复用首组词，extra 为其余词。related 已剔除返回中的输入帖。

    seed 由系统独立选择、研究者从系统结果挑选或由外部提供。
    只有第一种推荐进入独立系统成绩。history 是已知报价，重现与首次发现分开。
    verdict 是独立复核，screened 是复核前冻结的系统判断。两者不能互相代填。
    """
    if seed not in {"system", "reviewer", "external", "none"}:
        raise ValueError("未知起点来源")
    keywords = first.items | extra.items
    if related.observed:
        if seed == "none" or not seed_listing or not seed_listing.strip():
            raise ValueError("推荐缺少起点来源")
        if seed in {"system", "reviewer"} and seed_listing not in {x.listing for x in keywords}:
            raise ValueError("未在关键词结果中找到声明的起点")
        if any(x.listing == seed_listing for x in related.items):
            raise ValueError("原帖不能作为自身的推荐结果")
    raw = keywords | related.items
    independent = keywords | (related.items if seed == "system" else frozenset())
    seen = raw | manual.items
    if set(verdict) != seen or not set(verdict.values()) <= {"valid", "invalid", "unknown"}:
        raise ValueError("每个已见对象需要独立复核状态，未定者显式标为 unknown")
    if set(screened) != raw or not set(screened.values()) <= {"keep", "drop", "review"}:
        raise ValueError("每个系统候选都需保留筛选结果")
    valid = {x for x in seen if verdict[x] == "valid"}
    unknown = {x for x in seen if verdict[x] == "unknown"}
    kept = {x for x in raw if screened[x] == "keep"}
    dropped = {x for x in raw if screened[x] == "drop"}
    held = raw - kept - dropped
    human = manual.items & valid if manual.observed else None
    # 不完整采样仍保留已见记录，缺少可比基准时不报正式比率和路径增量。
    words_complete = first.finished and extra.finished
    available = first.observed or extra.observed or (seed == "system" and related.observed)
    paired = manual.finished and words_complete and (seed != "system" or related.finished)
    reference = (manual.items | independent) & valid if paired else None
    gain = (related.items - keywords) & valid if words_complete and related.finished else None
    assisted = (raw - independent) & valid
    return {
        "states": tuple(s.state for s in (manual, first, extra, related)),
        "seed": seed,
        "paths": {x: frozenset(name for name, sample in (
            ("manual", manual), ("first", first), ("extra", extra), ("related", related)
        ) if x in sample.items) for x in seen},
        "first_valid": first.items & valid if first.observed else None,
        "extra_gain": (extra.items - first.items) & valid if words_complete else None,
        "related_gain": gain,
        "related_novel": gain - history if gain is not None else None,
        "independent_valid": independent & valid if available else None,
        "new_independent": (independent & valid) - history if available else None,
        "assisted_only": assisted,
        "assisted_held": assisted & held,
        "assisted_dropped": assisted & dropped,
        "history_only": history - seen,
        "history_reseen": history & seen,
        "unresolved": unknown,
        "wrongly_kept": independent & kept & (seen - valid - unknown),
        "wrongly_dropped": independent & dropped & valid,
        "held_valid": independent & held & valid,
        "missed": human - independent if paired else None,
        "system_only": (independent & valid) - human if paired else None,
        "manual_raw": fraction(independent, human) if paired else None,
        "manual_kept": fraction(independent & kept, human) if paired else None,
        "with_assistance_raw": fraction(raw, human) if paired and related.finished else None,
        "with_assistance_kept": fraction(kept, human) if paired and related.finished else None,
        "relative_raw": fraction(independent, reference),
        "relative_kept": fraction(independent & kept, reference),
    }
