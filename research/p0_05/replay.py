"""从仓库根目录运行 python -B -m research.p0_05.replay。仅用临时文件和模拟接收方。"""
from collections import Counter
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from research.p0_04.quotes import Quote, REVIEW
from research.p0_05.monitor import Monitor


def replay(path, seed=731, rounds=48, count=12, lots=5):
    """独立按每笔交易的已知历史计算预期，逐项核对站内记录和模拟受理。"""
    rnd = Random(seed)
    m = Monitor(path)
    counts = Counter()
    owners = {f"task-{i}": f"reader-{i % 3}" for i in range(count)}
    expected, received = Counter(), Counter()
    last = {}
    accepted = Counter()

    def transport(owner, message, groups):
        # 预约好的确定性失败，不调用任何真实服务。
        counts["attempts"] += 1
        if counts["attempts"] % 7 == 0:
            counts["explicit_failures"] += 1
            return "failed"
        for task, rows in groups.items():
            if owners[task] != owner:
                raise AssertionError("跨收件人")
            received.update(event for event, _, _ in rows)
        accepted[message] += 1
        return "accepted"

    try:
        for task, owner in owners.items():
            m.add(task, owner)
        for n in range(1, rounds + 1):
            for task in owners:
                m.start(task, n, str(n), next_due=n+1)
            if n % 5 == 0:
                m.close()
                m = Monitor(path)
                counts["restarts"] += 1
                if len(m.unfinished()) != count:
                    raise AssertionError("工作恢复不全")
            for task in owners:
                status = rnd.choice(["complete"]*7 + ["partial"]*2 + ["failed"])
                counts[status] += 1
                rows = []
                for i in range(lots):
                    offer = f"post-{i//2}/lot-{i}"
                    key = task, offer
                    if status == "failed" or (status == "partial" and rnd.random() < .5):
                        counts["unobserved"] += 1
                        continue
                    price = rnd.choice([None, 4800, 5000, 5200, 5600])
                    if price is None:
                        counts["unknown"] += 1
                    else:
                        if price <= 5000 and last.get(key, 5001) > 5000:
                            expected[task, offer, n, price] += 1
                        last[key] = price
                    rows.append((offer, REVIEW if price is None else Quote("stock", price)))
                    if rnd.random() < .25:
                        counts["duplicate_rows"] += 1
                        rows.append(rows[-1])
                m.finish(task, n, rows, status=status)
                # 即使相同响应再投递，也不应产生第二条。
                if m.finish(task, n, rows, status=status):
                    raise AssertionError("重放产生额外事件")
                counts["replayed_runs"] += 1

            for env in m.db.execute("SELECT id FROM envelope WHERE batch=?", (str(n),)).fetchall():
                message = env[0]
                if m.deliver(message, transport) == "failed":
                    m.deliver(message, transport)
                m.deliver(message, transport)

        records = m.db.execute("SELECT id,task,offer,seq,price FROM event").fetchall()
        actual = Counter(tuple(row)[1:] for row in records)
        ids = Counter(row[0] for row in records)
        station = Counter(row[0] for row in m.db.execute("SELECT event FROM inbox"))
        planned = Counter(row[0] for row in m.db.execute("SELECT id FROM envelope"))
        required = {(owners[task], str(seq)) for task, _, seq, _ in expected}
        actual_batches = set(map(tuple, m.db.execute("SELECT recipient,batch FROM envelope")))
        counts.update(expected=expected.total(), events=actual.total(), inbox=station.total(),
                      missing=(expected - actual).total(), extra=(actual - expected).total(),
                      duplicates=sum(n-1 for n in actual.values()), accepted=accepted.total(),
                      accepted_lines=received.total(), slots=rounds*count*lots)
        if (expected != actual or station != ids or received != ids or accepted != planned
                or required != actual_batches or len(required) != len(planned)):
            raise AssertionError(dict(counts))
        return dict(counts)
    finally:
        m.close()


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        for seed in (731, 1709, 6029):
            print(seed, replay(Path(temp) / f"{seed}.db", seed=seed))
