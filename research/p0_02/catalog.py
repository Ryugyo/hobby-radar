"""P0-02 离线实验。输入为已审阅的证据，不下载网页，也不启动监控。

用可复查的显式词表检验检索和入档的边界。词表只提供检索线索。
来源许可、身份是否核实、跨页面的同款关系均是实验输入。
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from unicodedata import normalize


def folded(text):
    return " ".join(normalize("NFKC", text).casefold().split())


@dataclass(frozen=True)
class Evidence:
    source: str
    checked: date
    publisher: str
    line: str
    title: str       # 包含独立版本，不能从中删除换色、联名等信息
    kind: str        # 本体、配件、套装
    style: str       # 无独立颜色等款式时显式标记为标准款
    release: str     # 限定发行批次时使用，未知可留空
    terms: frozenset[str]
    model: str       # 经核实的商品级标识，不能直接套用页面、支付选项或批次编号
    facts: tuple[tuple[str, str], ...] = ()
    retain: bool = False
    verified: bool = False

    @property
    def product(self):
        return folded(self.publisher), folded(self.line), self.model.strip(), folded(self.kind)

    @property
    def target(self):
        return self.product, folded(self.style), folded(self.release)

    def admissible(self):
        identity = (self.source, self.publisher, self.line, self.title, self.kind,
                    self.style, self.model)
        return (self.retain is True and self.verified is True
                and isinstance(self.checked, date)
                and all(isinstance(v, str) and v.strip() for v in identity)
                and isinstance(self.release, str))


@dataclass(frozen=True)
class Result:
    state: str
    candidates: frozenset
    added: int = 0
    pending: int = 0
    consulted: bool = False
    gap: str = ""


class Catalog:
    def __init__(self, vocabulary, scopes):
        # 同形异义不能按字典写入顺序选取一种含义。
        self.lexicon = defaultdict(set)
        for term, aliases in vocabulary.items():
            for name in (term, *aliases):
                word = folded(name).replace(" ", "")
                if not word:
                    raise ValueError("空检索词")
                self.lexicon[word].add(term)
        self.words = sorted(self.lexicon, key=len, reverse=True)
        self.scopes = set(scopes)
        self.records = set()
        self.private_targets = set()
        self.coverage = {}

    def parse(self, query):
        """最长词优先。对生词、歧义、否定句保守退出，避免丢掉限定条件。"""
        rest = folded(query).replace(" ", "")
        terms = set()
        while rest:
            word = next((w for w in self.words if rest.startswith(w)), None)
            if word is None or len(self.lexicon[word]) != 1:
                return None
            terms.update(self.lexicon[word])
            rest = rest[len(word):]
        return frozenset(terms)

    def search(self, query, lookup, *, supplement=False):
        terms = self.parse(query)
        if terms is None or not terms.intersection(self.scopes):
            return Result("clarify", frozenset())

        def matches(rows):
            return {r.target for r in rows if terms <= r.terms}

        known = matches(self.records)
        if known and not supplement:
            pending, gap = self.coverage.get(terms, (0, ""))
            return Result("partial" if gap else "candidates", frozenset(known),
                          pending=pending, gap=gap)

        # lookup 返回 (本次已取得的证据, 覆盖缺口)。失败与查无结果分开。
        incoming, gap = lookup(terms)
        pending = 0
        products = self.products()
        for row in incoming:
            if not terms <= row.terms:
                continue
            if not row.admissible():
                pending += 1
                continue
            self.records.add(row)
        self.coverage[terms] = pending, gap
        found = matches(self.records)
        if gap:
            state = "partial" if found else "unavailable"
        elif found:
            state = "candidates"
        else:
            state = "unverified" if pending else "empty"
        return Result(state, frozenset(found), len(self.products() - products),
                      pending, True, gap)

    def products(self):
        return {r.product for r in self.records}

    def values(self, target, field):
        """返回该款该批次的全部取值及出处。多个值须待核实，不按先后覆盖。"""
        evidence = defaultdict(set)
        for row in self.records:
            if row.target == target:
                for name, value in row.facts:
                    if name == field and value:
                        evidence[value].add((row.source, row.checked))
        return dict(evidence)

    def save_private(self, query, reference=""):
        # 实验仅记录本人手动保存的目标，不访问链接或建立公共档案。
        self.private_targets.add((query, reference))
