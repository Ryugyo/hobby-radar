"""按各环节就绪时间模拟有限并发。时间单位统一为非负整数毫秒。"""
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from math import ceil


@dataclass(frozen=True)
class Job:
    due: int
    stages: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Stage:
    resource: str
    ready: int
    start: int
    finish: int


@dataclass(frozen=True)
class Trace:
    due: int
    start: int
    finish: int
    waiting: int
    stages: tuple[Stage, ...]

    @property
    def elapsed(self):
        return self.finish - self.due


def simulate(jobs, workers):
    """非抢占 FIFO。同时就绪时，首步按输入顺序，其余按前序步骤派发顺序。"""
    if any(type(n) is not int or n < 1 for n in workers.values()):
        raise ValueError("并发数必须为正整数")
    free = {key: [0] * count for key, count in workers.items()}
    jobs = list(jobs)
    for j in jobs:
        if type(j.due) is not int or j.due < 0 or not j.stages:
            raise ValueError("无效到期时间或任务缺少步骤")
        if any(k not in free or type(ms) is not int or ms < 0 for k, ms in j.stages):
            raise ValueError("未配置资源或耗时无效")
    ready = [(j.due, i, i, 0) for i, j in enumerate(jobs)]
    heapify(ready)
    sequence = len(ready)
    result = [None] * len(jobs)
    spans = [[] for _ in jobs]
    wait = [0] * len(jobs)
    while ready:
        at, _, idx, stage = heappop(ready)
        job = jobs[idx]
        resource, duration = job.stages[stage]
        pool = free[resource]
        start = max(at, heappop(pool))
        finish = start + duration
        wait[idx] += start - at
        heappush(pool, finish)
        spans[idx].append(Stage(resource, at, start, finish))
        if stage + 1 < len(job.stages):
            heappush(ready, (finish, sequence, idx, stage + 1))
            sequence += 1
        else:
            result[idx] = Trace(job.due, spans[idx][0].start, finish, wait[idx], tuple(spans[idx]))
    return result


def p95(values):
    """最近秩，输入为空时不报百分位。"""
    data = sorted(values)
    return data[ceil(95 * len(data) / 100) - 1] if data else None
