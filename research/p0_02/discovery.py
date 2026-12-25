"""P0-02 从空库复放检索。候选编号来自程序，模型只能提交编号建议。"""
import json
from dataclasses import dataclass

from catalog import Catalog, Evidence, Result, folded


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("题号重复")
        obj[key] = value
    return obj


def read_choices(raw, offered):
    """整批校验后再交给调用者，避免错位、越组或部分入档。"""
    answers = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(answers, dict) or answers.keys() != offered.keys():
        raise ValueError("题号不符")
    for key, rows in answers.items():
        if not isinstance(rows, list) or any(
            not isinstance(row, str) or row not in offered[key] for row in rows
        ):
            raise ValueError("无效的候选编号")
        if len(set(rows)) != len(rows):
            raise ValueError("候选编号重复")
    return {k: frozenset(v) for k, v in answers.items()}


@dataclass(frozen=True)
class Page:
    # 一页可对应多次发行。与查询的相关性由来源字段或独立复核确认。
    evidence: tuple[Evidence, ...]
    relevant: bool = False
    # 指定款式或发行时，仅展示独立核实过的目标，但保留整页可入档证据。
    matches: frozenset | None = None


@dataclass(frozen=True)
class Observation:
    pages: dict[str, Page]
    choices: tuple[frozenset[str], ...]
    gap: str = ""


class Discovery:
    """个人版实验。按完整查询复用候选，私人词形不写进公共商品记录。"""

    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        self.cache = {}
        self._pending = {}

    def search(self, query, lookup, *, scoped=False, refresh=False):
        """范围由调用侧判断。lookup 收到完整原词，返回已通过编号校验的观察。"""
        key = folded(query)
        if not key or scoped is not True:
            return Result("clarify", frozenset())
        old = self.cache.get(key)
        if old and old.candidates and not refresh:
            return old

        obs = lookup(query)
        if not obs.choices or any(not ids <= obs.pages.keys() for ids in obs.choices):
            raise ValueError("未取得有效的候选建议")
        proposed = frozenset.union(*obs.choices)
        agreed = frozenset.intersection(*obs.choices)
        # 页编号须在同一查询的补搜中保持稳定。漏选页只进入待核实集合。
        pending = self._pending.get(key, set()).difference(obs.pages)
        pending.update(i for i, p in obs.pages.items() if p.relevant is True and i not in proposed)
        accepted = set()
        targets = set()
        for page_id in proposed:
            page = obs.pages[page_id]
            if page_id not in agreed or page.relevant is not True or not page.evidence:
                pending.add(page_id)
                continue
            for item in page.evidence:
                if item.admissible():
                    accepted.add(item)
                    if page.matches is None or item.target in page.matches:
                        targets.add(item.target)
                else:
                    pending.add(page_id)

        before = self.catalog.products()
        self.catalog.records.update(accepted)
        # refresh 仅增量补搜，不能根据缺席推断已有候选已被撤销。
        targets = frozenset(targets).union(old.candidates if old else ())
        if targets:
            state = "partial" if obs.gap or pending else "candidates"
        elif pending:
            state = "unverified"
        else:
            state = "unavailable" if obs.gap else "empty"
        self._pending[key] = pending
        self.cache[key] = Result(state, targets, pending=len(pending), gap=obs.gap)
        return Result(state, targets, len(self.catalog.products() - before),
                      len(pending), True, obs.gap)
