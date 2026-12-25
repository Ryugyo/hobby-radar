"""P0-04 合成语料实验。金额限定为整数元，不访问外部服务。"""
import json
import re
from dataclasses import dataclass
from unicodedata import normalize


@dataclass(frozen=True)
class Listing:
    target: str
    listed: int
    text: str


@dataclass(frozen=True)
class Quote:
    kind: str
    price: int | None = None
    condition: str = "unknown"


REVIEW = Quote("review")
REJECT = Quote("reject")
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?!\d)|\d+")
CONDITIONS = {"new", "used", "unknown"}
ACCESSORY = re.compile(r"空盒|单卖配件|配件单出|专用(?:充电)?底座|替换外壳|工具箱配件|替换件")
TOTAL = re.compile(r"(?:一口价|总价|总额|共计|合计|一共)(?:为|付|收|是)?[￥¥]?(" + NUMBER.pattern + ")")


def yuan(raw):
    return int(raw.replace(",", ""))


def compact(s):
    return "".join(normalize("NFKC", s).lower().split())


def condition(text):
    text = re.sub(r"未拆封?|没拆封?", "未开封", text)
    if re.search(r"拆检|拆摆|拆封|已拆|仅拆|拆过|开封过|已开封|开盒|玩过|玩了|打通了|二手|使用过|用了|自用|成新|有划痕", text):
        return "used"
    if re.search(r"非全新|不确定|成色不明|未说明|不保证全新", text):
        return "unknown"
    if re.search(r"全新|未开封|原封", text):
        return "new"
    return "unknown"


def eligible(quote, limit, used_limit=None):
    """两档上限时未知成色不套用任一档，模型不接触预算。"""
    if quote.kind == "review":
        return None
    if quote.kind == "reject":
        return False
    if used_limit is not None:
        if quote.condition == "unknown":
            return None
        if quote.condition == "used":
            limit = used_limit
    return quote.price <= limit


def settle(kind, amounts, grade):
    """P 为给转让方的款，R 为另外退还的定金，B 为未付尾款，T 为整件总价。"""
    if kind not in ("stock", "transfer") or grade not in CONDITIONS:
        return REVIEW
    if any(type(v) is not int or v < 0 for v in amounts.values()):
        return REVIEW
    roles = set(amounts)
    if roles == {"T"}:
        total = amounts["T"]
    elif kind == "transfer" and roles <= set("PRBT") and "B" in roles and roles & set("PR"):
        total = sum(amounts.get(k, 0) for k in "PRB")
        if "T" in amounts and total != amounts["T"]:
            return REVIEW
    else:
        return REVIEW
    return Quote(kind, total, grade) if total > 0 else REVIEW


def baseline(item):
    """词形和关键词的保守基线。含混的对象、混合报价交给复核。"""
    text = compact(item.text)
    target = compact(item.target)
    if re.search(r"^求购|^求收|^想收|^收[,，]|^求一|纯展示|只晒不卖|不卖只晒|展示不出|只展示|仅展示", text):
        return REJECT
    if re.search(r"(?:只|仅|单)(?:卖|出|售)(?:空盒|包装|配件|定金|资格|外壳|盒子)|不含(?:本体|主机)|不带主机", text):
        return REJECT
    if not target or target not in text:
        return REVIEW
    rest = text.replace(target, "")
    if ACCESSORY.search(rest) or re.search(r"专用|单出|散件|配件|不清|不详|并非|不是", rest):
        return REVIEW
    if re.search(r"换壳|改装|仿制|复刻|非原|疑似|不确定|不含|展示|求购|补货|预售|到货再|"
                 r"配件包|订金不退|拆卖|多款|不单出|打包|不出|已售|已出|占位|标价[不无]|另有|或者", text):
        return REVIEW
    grade = condition(text)
    if re.search(r"转单|转让订单|转预订|接单|转订单|尾款", text):
        if not re.search(r"转单|转让订单|转预订|转订单", text):
            return REVIEW
        if re.search(r"另退|另付|再退|返还|另加|退我|不含|补给|退定金|转让费|一口价|合计|总计|总价", text):
            return REVIEW
        pay = re.findall(r"(?:只收你?|给我|转让款|实收|到手收)(" + NUMBER.pattern + r")元?", text)
        balance = re.findall(r"尾款(?:还需|还要|剩余|为)?(" + NUMBER.pattern + r")元?", text)
        if TOTAL.search(text) or (re.search(r"定金|订金", text) and
                                  not re.search(r"已含|我自己扛|无需退", text)):
            return REVIEW
        if len(pay) == len(balance) == 1 and not re.search(r"不明|待定|未定|不清", text):
            return settle("transfer", {"P": yuan(pay[0]), "B": yuan(balance[0])}, grade)
        return REVIEW

    if re.search(r"定金|订金|预订|预定|资格|代购|意向|不卖|换物|只换|求换|待补|抽选", text):
        return REVIEW
    if not re.search(r"现货|出售|出掉|出手|可发|出一|^出|整机|实价|按标价|一口价|可拍", text):
        return REVIEW
    # 列表金额只在没有正文矛盾时使用。型号数字不应被算成价格。
    rest = re.sub(r"(?:邮费|运费|快递费)(?:另付|另加|另收)?(?:" + NUMBER.pattern + r")元?", "", rest)
    amounts = [yuan(m) for m in NUMBER.findall(rest)]
    if any(n != item.listed for n in amounts) or re.search(r"另计|待定|私聊价|面议|价未定", rest):
        return REVIEW
    return settle("stock", {"T": item.listed}, grade)


def tagged(item):
    """给正文数字标位置。模型只能回传引用，不能回传自己计算的总额。"""
    source = normalize("NFKC", item.text)
    values = {"L": item.listed}

    def annotate(match):
        ref = f"n{len(values)}"
        values[ref] = yuan(match[0])
        return f"{match[0]}[{ref}]"

    return NUMBER.sub(annotate, source), values


def payload(item):
    return [item.target, item.listed, tagged(item)[0]]


CAPACITY = re.compile(r"\d+(?:tb|gb|g)\b", re.ASCII)
NO_BALANCE = re.compile(r"已结清|已经付清|(?:无需|不用|不需)(?:再)?(?:补|交|付|支付)?尾款|尾款已清")
NO_PAYOUT = re.compile(r"一分不收|无需付我|只需付(?:店里|商家)?尾款|定金白送")
TOTAL_WORDS = re.compile(r"一口价|总价|总额|共计|合计|一共|总共|全部应付|全包|只需付|只用付")


def transfer_terms(text, amounts, numbers):
    """仅依据同一分句的明确免付说明，将缺失的一方补零。"""
    if re.search(r"(?:尾款|余款)(?:尚未|还没)?(?:待定|未知|不明|不清|未定|确定不了)", text):
        return False
    if set(amounts) == {"B"} and NO_PAYOUT.search(text):
        amounts["P"] = 0
    if set(amounts) == {"P"} and NO_BALANCE.search(text):
        if re.search(r"(?:尾款|余款)(?:还需|为|另付)?[1-9]", text):
            return False
        amounts["B"] = 0
    if any(yuan(t) != amounts.get("T") for t in TOTAL.findall(text)):
        return False
    if set(amounts) == {"T"}:
        if not (TOTAL_WORDS.search(text) or NO_BALANCE.search(text) or NO_PAYOUT.search(text)):
            return False
        if ("尾款" in text or "余款" in text) and numbers >= 3:
            return False
    return True


def numeric_fields(text):
    """型号、容量不属于模拟商品价。其他数字仍可能是金额，保守处理。"""
    text = re.sub(r"[a-z]+\d+(?:gb|tb|g)?|\d+(?:gb|tb|g)\b", " ", text, flags=re.ASCII)
    return {yuan(m) for m in NUMBER.findall(text)}


def stock_clause(item, ref):
    """取价格所在分句。跨容量混售须在分句内独立核实容量。"""
    text = compact(item.text)
    if ref == "L":
        if numeric_fields(text.replace(compact(item.target), "")) - {item.listed}:
            return None
        subject = text
    else:
        normalized = normalize("NFKC", item.text).lower()
        match = list(NUMBER.finditer(normalized))[int(ref[1:]) - 1]
        if re.match(r"(?:gb|tb|g)\b", normalized[match.end():], re.ASCII):
            return None
        if re.search("[a-z]$", normalized[:match.start()]):
            return None
        prefix = normalized[:match.end()]
        subject = compact(re.split(r"(?<!\d),|,(?!\d{3}(?!\d))|[。;！!？?、\n]", prefix)[-1])
        if re.search(r"(?:运费|邮费|定金|订金|补货|尾款|预售)[^\d]{0,5}[\d,]+$", subject):
            return None
    wanted = set(CAPACITY.findall(compact(item.target)))
    mentioned = set(CAPACITY.findall(text))
    if wanted and mentioned - wanted:
        if set(CAPACITY.findall(subject)) != wanted:
            return None
    if ACCESSORY.search(subject) and not re.search(r"整机|整件|整套|本体", subject):
        return None
    return subject


def interpret(item, answer):
    if not isinstance(answer, list) or len(answer) != 3:
        return REVIEW
    kind, grade, refs = answer
    if not isinstance(grade, str) or grade not in CONDITIONS or not isinstance(refs, dict):
        return REVIEW
    if kind == "reject" and grade == "unknown" and not refs:
        return REJECT
    if kind not in ("stock", "transfer") or not refs:
        return REVIEW
    _, values = tagged(item)
    if any(type(ref) is not str or ref not in values for ref in refs.values()):
        return REVIEW
    if len(set(refs.values())) != len(refs) or ("L" in refs.values() and kind != "stock"):
        return REVIEW
    text = compact(item.text)
    amounts = {k: values[r] for k, r in refs.items()}
    if kind == "transfer" and not transfer_terms(text, amounts, len(values) - 1):
        return REVIEW
    subject = text
    if kind == "stock":
        if set(refs) != {"T"}:
            return REVIEW
        subject = stock_clause(item, refs["T"])
        if subject is None:
            return REVIEW
    if grade == "new" and condition(text) == "used" and condition(subject) != "new":
        return REVIEW
    if grade == "new" and not re.search(r"未拆|没拆|全新|原封|未开封", text):
        grade = "unknown"
    if grade == "used" and condition(text) != "used":
        grade = "unknown"
    if re.search(r"不确定.*(?:版|款)|哪一?版.*(?:确认|不清)|版.*记不清|版本.*未知", text):
        return REVIEW
    return settle(kind, amounts, grade)


def unique(pairs):
    d = {}
    for key, value in pairs:
        if key in d:
            raise ValueError("重复字段")
        d[key] = value
    return d


def parse_batch(raw, ids):
    """整批缺题、多题、重复字段或响应无效时放弃本批建议。"""
    try:
        data = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) and set(data) == set(ids) else {}


def hybrid(item, answer=None):
    rule = baseline(item)
    return rule if rule != REVIEW else interpret(item, answer)


class AnalysisCache:
    """仅复用隔离范围内的语义建议，不缓存价格判定和提醒状态。"""

    def __init__(self):
        self.entries = {}

    def judge(self, owner, lot, version, item, lookup, *, reusable=False):
        decision = baseline(item)
        if decision != REVIEW:
            return decision
        # 正文带金额时，页面改价可能引入冲突。纯标价引用则用新标价重算。
        monetary = numeric_fields(compact(item.text).replace(compact(item.target), ""))
        key = owner, lot, version, item.target, item.text, item.listed if monetary else None
        if reusable is True and key in self.entries:
            return interpret(item, self.entries[key])
        if lookup is None:
            return REVIEW
        try:
            answer = lookup(item)
        except (TimeoutError, ConnectionError):
            return REVIEW
        result = interpret(item, answer)
        # 明确的“信息不足”可随证据版本复用，格式错误或引用冲突不得写入。
        if reusable is True and (result != REVIEW or answer == ["review", "unknown", {}]):
            self.entries[key] = json.loads(json.dumps(answer))
        return result
