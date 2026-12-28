"""仓库根目录执行 python -B -m research.p0_06.local_probe。

复用已有内存查询和单机数据库实验。计时不含网络、页面渲染或真实外发。
"""
import json
from datetime import date
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from research.p0_02.catalog import Catalog, Evidence
from research.p0_04.quotes import Quote
from research.p0_05.monitor import Monitor
from research.p0_06.queueing import p95


def measure(samples):
    return {"n": len(samples), "median_ms": round(median(samples), 4),
            "p95_ms": round(p95(samples), 4), "max_ms": round(max(samples), 4)}


def elapsed(since):
    return (perf_counter_ns() - since) / 1_000_000


def lookup_indices(size, repeats):
    """将词表等分，取各段中点并打散访问顺序。"""
    if not 0 < repeats <= size:
        raise ValueError("样本量必须在词表范围内")
    indices = [(2*i+1) * size // (2*repeats) for i in range(repeats)]
    Random(1249).shuffle(indices)
    return indices


def lookup_probe(size, repeats=100):
    term = "样本系列"
    keys = [f"款{i:05d}" for i in range(size)]
    library = Catalog({term: [], **{k: [] for k in keys}}, {term})
    library.records.update(
        Evidence("fixture", date(2001, 1, 1), "样本厂", term, name, "整件",
                 "标准", "", frozenset({term, name}), name, retain=True, verified=True)
        for name in keys
    )

    def offline(_):
        raise AssertionError("库内命中不得访问外部")

    times = []
    for i in lookup_indices(size, repeats):
        start = perf_counter_ns()
        hit = library.search(term + keys[i], offline)
        times.append(elapsed(start))
        if hit.consulted or len(hit.candidates) != 1:
            raise AssertionError("非预期候选")
    return measure(times)


def database_probe(path, count, rounds=10, per_task=10):
    """单个用户，同一时刻到期，单线程串行服务。每轮翻转达标状态以覆盖重复读写。"""
    if count <= 0 or rounds <= 0 or per_task <= 0 or per_task % 2:
        raise ValueError("负载须为正且每任务报价数为偶数")
    m = Monitor(path)
    try:
        tasks = [str(i) for i in range(count)]
        metrics = {key: [] for key in ("save", "start", "wait", "commit", "inbox",
                                      "read_task", "read_prices", "finish_batch")}
        for task in tasks:
            t = perf_counter_ns()
            m.add(task, "reader")
            metrics["save"].append(elapsed(t))
        for seq in range(1, rounds + 1):
            due = perf_counter_ns()
            for task in tasks:
                start = perf_counter_ns()
                metrics["wait"].append((start - due) / 1_000_000)
                m.start(task, seq, str(seq), next_due=seq + 1)
                metrics["start"].append(elapsed(start))
            for task in tasks:
                rows = [(str(i), Quote("stock", 4800 if (seq+i) % 2 else 5200, "new"))
                        for i in range(per_task)]
                start = perf_counter_ns()
                n = m.finish(task, seq, rows)
                metrics["commit"].append(elapsed(start))
                metrics["inbox"].append(elapsed(due))
                if n != per_task // 2:
                    raise AssertionError("事件数不符")
            metrics["finish_batch"].append(elapsed(due))
            for task in tasks:
                start = perf_counter_ns()
                m.task(task)
                metrics["read_task"].append(elapsed(start))
                start = perf_counter_ns()
                prices = m.current(task)
                metrics["read_prices"].append(elapsed(start))
                if len(prices) != per_task:
                    raise AssertionError("报价数不符")
            m.deliver(seq, lambda *_: "accepted")
        expected = rounds * count * (per_task // 2)
        if m.db.execute("SELECT count(*) FROM inbox").fetchone()[0] != expected:
            raise AssertionError("站内记录不符")
        return {name: measure(samples) for name, samples in metrics.items()}
    finally:
        m.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        results = {"lookup": {str(n): lookup_probe(n) for n in (100, 1000, 5000)},
                   "database": {str(n): database_probe(Path(folder) / f"{n}.db", n)
                                for n in (10, 20, 50, 100)}}
        print(json.dumps(results))
