"""python -B evaluate.py cases.jsonl [answers.json]。只读合成实验数据，不发请求。

每行：id、group、target、listed、text、gold、why。gold 为 [类别, 整件价, 成色]。
可选答案文件为题号到 [类别, 成色, 金额引用] 的映射。缺少时只运行规则。
示例行 {"id":"x","group":"模玩","target":"甲","listed":5,"text":"甲整套现货50元",
        "gold":["stock",50,"unknown"],"why":"正文写明整件价"}
示例答案 {"x":["stock","unknown",{"T":"n1"}]}。n1 表示正文第一处数字，L 指列表价。
"""
import argparse
import json
from collections import Counter
from pathlib import Path

from quotes import Listing, Quote, REVIEW, baseline, eligible, hybrid, unique


def load_cases(path):
    rows = [json.loads(line, object_pairs_hook=unique)
            for line in Path(path).read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not rows or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("空样本或编号重复")
    for row in rows:
        if not isinstance(row["id"], str) or not row["id"].strip():
            raise ValueError("题号异常")
        if type(row["listed"]) is not int or row["listed"] < 0:
            raise ValueError("模拟标价应为非负整数")
        if not all(isinstance(row[k], str) and row[k].strip() for k in ("target", "text", "group", "why")):
            raise ValueError("缺少样本信息")
        kind, price, condition = row["gold"]
        if kind not in {"stock", "transfer", "review", "reject"}:
            raise ValueError("类别异常")
        if condition not in {"unknown", "used", "new"}:
            raise ValueError("成色异常")
        if kind in {"stock", "transfer"}:
            if type(price) is not int or price <= 0:
                raise ValueError("整件金额异常")
        elif price is not None or condition != "unknown":
            raise ValueError("不确定或排除项不应有明确属性")
    return rows


def listing(row):
    return Listing(row["target"], row["listed"], row["text"])


def scores(rows, predictions):
    """可比交易、金额、成色合并计严格正确。待核实不等同于明确误删。"""
    n = Counter()
    for row in rows:
        expected = Quote(*row["gold"])
        actual = predictions[row["id"]]
        valid = expected.price is not None
        accepted = actual.price is not None
        n["cases"] += 1
        n["exact"] += actual == expected
        n["kind_correct"] += actual.kind == expected.kind
        n["uncertain"] += actual == REVIEW
        n["valid"] += valid
        n["accepted"] += accepted
        n["correct_quote"] += valid and actual.kind == expected.kind and actual.price == expected.price
        n["false_accept"] += accepted and not valid
        n["false_reject"] += valid and actual.kind == "reject"
        n["held_valid"] += valid and actual == REVIEW
        n["wrong_price"] += valid and accepted and actual.price != expected.price
        n["wrong_kind"] += valid and accepted and actual.kind != expected.kind
        n["wrong_grade"] += valid and accepted and actual.condition != expected.condition
        # 此处仅计算模拟预算的触发资格，不模拟通知服务。错误价格也可能碰巧达标。
        for label, caps in (("flat", (5000,)), ("split", (5000, 4000))):
            gold = eligible(expected, *caps)
            result = eligible(actual, *caps)
            n[label + "_due"] += gold is True
            n[label + "_sent"] += result is True
            n[label + "_false"] += result is True and gold is not True
            n[label + "_miss"] += gold is True and result is not True
            n[label + "_held"] += gold is True and result is None
    return dict(n)


def predict(rows, answers=None):
    if answers is None:
        return {r["id"]: baseline(listing(r)) for r in rows}
    return {r["id"]: hybrid(listing(r), answers.get(r["id"])) for r in rows}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cases", type=Path)
    ap.add_argument("answers", nargs="?", type=Path)
    args = ap.parse_args()
    cases = load_cases(args.cases)
    proposals = None
    if args.answers:
        proposals = json.loads(args.answers.read_text(encoding="utf-8"), object_pairs_hook=unique)
        if not isinstance(proposals, dict) or set(proposals) - {r["id"] for r in cases}:
            raise ValueError("无效题号")
    print(json.dumps(scores(cases, predict(cases, proposals)), ensure_ascii=False, indent=2))
