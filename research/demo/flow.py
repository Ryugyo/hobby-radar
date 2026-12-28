"""只用虚构挂牌。以正文里的明确对象区分同帖报价，不向解析器提供行号或预期。"""
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
import json
import re
from unicodedata import normalize

from research.p0_02.catalog import Catalog, Evidence
from research.p0_03.comparison import Offer
from research.p0_04.quotes import Listing, Quote, REJECT, REVIEW, baseline
from research.p0_05.monitor import Monitor, qualifies


@dataclass(frozen=True)
class Model:
    code: str
    name: str
    kind: str
    aliases: tuple[str, ...]
    new: int
    used: int


MODELS = (
    Model("XZ-01S", "星舟推进套装", "套装", ("推进套装", "星舟套装", "星舟机体+推进器", "套装"), 9000, 8000),
    Model("XZ-01", "星舟机体", "本体", ("机体", "星舟本体", "单体", "标准机体"), 7000, 6200),
)
PART = "推进器"
NAMES = {k: m.name for m in MODELS for k in (m.name, m.code, *m.aliases)}
NAMES.update({"推进器": PART, "星舟推进器": PART})
SUBJECT = re.compile("|".join(map(re.escape, sorted(NAMES, key=len, reverse=True))), re.I)
AMOUNT = r"(?:[1-9]\d{0,2},\d{3}|[1-9],\d{3},\d{3}|[1-9]\d{0,6})"
PRICE = re.compile(rf"[¥￥]?({AMOUNT})元?(?:包邮|到付)?")
TRANSFER = re.compile(rf"转单只收({AMOUNT})元?[,]?尾款({AMOUNT})元?")
GRADES = {"全新": "new", "未拆": "new", "拆摆": "used", "二手": "used",
          "仅拆检": "used", "成色不明": "unknown"}

START = "星舟机体 全新 7200元\n星舟推进套装 全新 9300元\n推进器 全新 2200元"
DROP = "推进器 全新 2100元\n星舟套装 全新 8800元\n星舟机体 全新 6800元"
STAGES = ("首次检索", "换序降价", "来源故障", "无命中", "恢复复查")
MAX_ACTIONS = 40


def catalog(query):
    """两款虚构档案，按实际词表查找。"""
    terms = {"星舟": ("星舟系列",)}
    evidence = []
    for model in MODELS:
        terms[model.code] = model.aliases
        evidence.append(Evidence("合成目录", date(2026, 1, 1), "星舟工坊", "星舟",
                                 model.name, model.kind, "标准色", "",
                                 frozenset(("星舟", model.code)), model.code,
                                 retain=True, verified=True))
    result = Catalog(terms, terms).search(query, lambda _: (evidence, ""))
    return [m for m, e in zip(MODELS, evidence) if e.target in result.candidates]


def split_post(text):
    # 逗号或句号前后的交易意图可能共用，不据此拆件。
    return [line.strip() for line in re.split(r"[\r\n;；]+", text) if line.strip()]


def parse_line(line):
    """只接纳演示界面列明的窄语法。含混的金额、数量和描述不猜测。"""
    body = normalize("NFKC", line).strip()
    intent = re.match(r"^(求购|求收|展示不出|展示|出售|出)", body)
    if intent:
        body = body[intent.end():].lstrip()
    subject = SUBJECT.match(body)
    if not subject:
        return None, REVIEW, "无法确认交易对象"
    name = NAMES[subject[0].upper()]
    suffix = body[subject.end():]
    if re.search(r"\d\s+\d", suffix):
        return name, REVIEW, "金额之间存在空白"
    rest = re.sub(r"\s+", "", suffix).lstrip(":")
    if intent and intent[0] not in ("出售", "出"):
        return name, REJECT, "求购或展示，不是出售"
    if rest.startswith(("空盒", "仅包装", "单卖配件")):
        return name, REJECT, "仅包装或配件"
    if rest in ("已出", "已售", "已售出", "已下架"):
        return name, REJECT, "原帖明确标注" + rest
    grade = next((g for g in GRADES if rest.startswith(g)), "")
    rest = rest[len(grade):]
    price = PRICE.fullmatch(rest.removeprefix("现货"))
    transfer = TRANSFER.fullmatch(rest)
    if price:
        amount = int(price[1].replace(",", ""))
        quote = baseline(Listing(name, amount, name + grade + "现货" + str(amount)))
        return name, quote, "现货整件价"
    if transfer:
        pay, balance = (int(s.replace(",", "")) for s in transfer.groups())
        quote = baseline(Listing(name, pay, name + grade + f"转单只收{pay}尾款{balance}"))
        return name, quote, f"转单 {pay:,} + {balance:,}"
    return name, REVIEW, "金额或交易描述不明确"


def inspect_post(post, text, paths, target, new, used):
    entries = [(line, *parse_line(line)) for line in split_post(text)]
    counts = Counter(name for _, name, _, _ in entries)
    for line, name, quote, reason in entries:
        key = None
        if name and name != target.name:
            status = "excluded"
            reason = "单卖配件" if name == PART else "非所选款式"
        elif not name:
            status = "review"
        else:
            offer = Offer(post, target.code)
            key = json.dumps(["local", offer.listing, offer.lot])
            if counts[None]:
                quote, reason = REVIEW, "有未归属的说明，需复核整帖"
            elif counts[name] > 1:
                quote, reason = REVIEW, "同帖有多个相同对象，无法唯一对应"
            ok = qualifies(quote, new, used)
            if quote == REJECT:
                status = "excluded"
            elif ok is None:
                status = "review"
                if quote.price is not None:
                    reason += "，成色未确认"
            else:
                status = "match" if ok else "over"
                cap = used if quote.condition == "used" else new
                reason += f" · 预算 ¥{cap:,}"
        yield key, quote, dict(post=post, line=line, name=name or "未识别对象",
                               paths=paths, status=status, reason=reason,
                               price=quote.price, grade=quote.condition, kind=quote.kind)


def market(stage, text, known):
    """模拟分入口返回。A01 第二幕退出新搜，只能通过旧帖复查找回。"""
    if stage in (2, 3):
        return {}, {}, "failed" if stage == 2 else "complete"
    posts = {
        "A01": text,
        "B02": "星舟推进套装 拆摆 8500元\n星舟机体 二手 6500元",
        "C03": "求购星舟套装 6300元",
        "D04": "星舟推进套装 转单只收800尾款7900元",
    }
    search = ["B02", "C03"] if stage == 1 else ["A01", "C03"]
    # 用首条关键词命中作模拟起点，推荐不包含起点本身。
    related = ["D04", "C03"] if stage == 1 else ["B02", "D04", "C03"]
    paths = {}
    for path, ids in [("关键词", search), (f"{search[0]} 推荐", related), ("旧帖复查", sorted(known))]:
        for post in ids:
            paths.setdefault(post, []).append(path)
    return posts, paths, "complete"


def simulate(code, new, used, actions):
    """每次从同一合成市场重放本标签页的操作，历史不落盘，不跨用户共享。"""
    model = next((m for m in MODELS if m.code == code), None)
    if not model or any(type(n) is not int or not 1 <= n <= 9999999 for n in (new, used)):
        raise ValueError("请选择目录中的款式并填写 1 至 9999999 元的整数上限")
    if not isinstance(actions, list) or len(actions) > MAX_ACTIONS:
        raise ValueError("本次演示已到轮数上限，请重置")
    stage, text = 0, START
    known, history, inbox, latest = set(), [], [], {}
    with closing(Monitor(":memory:")) as monitor:
        monitor.add(code, "player", ceiling=new, used=used, mail=False)
        for seq, action in enumerate(["start", *actions], 1):
            if action == "next" and stage < len(STAGES) - 1:
                stage += 1
                if stage == 1:
                    text = DROP
            elif action == "repeat":
                pass
            elif isinstance(action, dict) and set(action) == {"text"} and stage not in (2, 3):
                text = action["text"]
                if not isinstance(text, str) or len(text) > 500 or not 1 <= len(split_post(text)) <= 12:
                    raise ValueError("请填写 1 至 12 条报价，共不超过 500 字")
            elif seq != 1:
                raise ValueError("该场景下无法执行此操作")
            title = "编辑原帖" if isinstance(action, dict) else (
                "重复检查" if action == "repeat" else STAGES[stage])
            posts, paths, state = market(stage, text, known)
            rows, observations, indexed = [], [], {}
            for post, sources in paths.items():
                for key, quote, row in inspect_post(post, posts[post], sources, model, new, used):
                    rows.append(row)
                    if key is not None:
                        known.add(post)
                        observations.append((key, quote))
                        indexed[key] = row
                        row["model"] = model.code
                        if key in latest:
                            row["previous"] = latest[key]["price"]
                            row["previousLine"] = latest[key]["line"]
                            row["previousSeq"] = latest[key]["seq"]
                        if quote.price is not None:
                            latest[key] = dict(post=post, seq=seq, price=quote.price, line=row["line"])
            monitor.start(code, seq, str(seq))
            monitor.finish(code, seq, observations, status=state)
            events = monitor.db.execute(
                "SELECT offer FROM event JOIN inbox ON event.id=inbox.event WHERE task=? AND seq=?",
                (code, seq))
            added = 0
            for event in events:
                row = indexed[event["offer"]]
                row["alert"] = True
                inbox.append(dict(row, seq=seq))
                added += 1
            history.append(dict(seq=seq, title=title, state=state, posts=len(paths), added=added,
                                units=sum(len(p) for p in paths.values()),
                                hits=sum(r["status"] == "match" for r in rows)))
        rows.sort(key=lambda r: ("match", "over", "review", "excluded").index(r["status"]))
        return dict(stage=stage, originals={p: posts[p] for p in paths}, rows=rows, inbox=inbox, history=history,
                    lastSuccess=monitor.task(code)["last_success"], latest=list(latest.values()),
                    editable=text if "A01" in paths else None, stages=STAGES)
