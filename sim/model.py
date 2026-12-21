"""SimPy 직렬 생산 라인 모델.

- 공정(Station)이 직렬로 연결되고, 각 공정 앞에 유한 버퍼가 있다(첫 공정은 원자재 무한 공급).
- 작업자 수 = 병렬 처리 슬롯 수. 처리 후 다음 버퍼가 가득 차면 블로킹된다.
- 고장: 작업 1건마다 fail_rate 확률로 고장 → mttr 동안 수리 후 작업.
- 설비 정지 장애: down_windows 구간에는 작업을 시작하지 않는다.

데이터는 모두 합성(가정)이며 실제 공장 데이터가 아니다.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field, asdict

import simpy

SHIFT_SEC = 8 * 3600      # 시뮬레이션 길이(1교대)
WARMUP_SEC = 1800         # 워밍업(통계 제외)
DEFAULT_REPS = 3          # 반복 횟수(공통 난수 시드)


@dataclass
class Station:
    name: str                 # 예: "P3"
    kind: str                 # 예: "조립"
    proc_time: float          # 평균 처리시간(초)
    workers: int              # 작업자 수(병렬 슬롯)
    buffer: int               # 앞 버퍼 크기(첫 공정은 무시)
    fail_rate: float          # 작업 1건당 고장 확률(0~1)
    mttr: float = 120.0       # 평균 수리시간(초)
    down_windows: list = field(default_factory=list)  # [(start, end)] 설비 정지 구간


@dataclass
class Line:
    line_id: str
    stations: list[Station]

    def copy(self) -> "Line":
        return copy.deepcopy(self)

    def station(self, name: str) -> Station:
        for s in self.stations:
            if s.name == name:
                return s
        raise KeyError(f"공정 {name} 없음")

    def total_workers(self) -> int:
        return sum(s.workers for s in self.stations)

    def total_buffer(self) -> int:
        return sum(s.buffer for s in self.stations[1:])

    def to_dict(self) -> dict:
        return {"line_id": self.line_id, "stations": [asdict(s) for s in self.stations]}

    @staticmethod
    def from_dict(d: dict) -> "Line":
        return Line(d["line_id"], [Station(**s) for s in d["stations"]])


def capacity_per_h(s: Station) -> float:
    """고장 수리시간을 포함한 이론 처리능력(개/h). 설비 정지 구간은 반영하지 않는다."""
    return 3600 * s.workers / (s.proc_time + s.fail_rate * s.mttr)


def _proc_sample(rng: random.Random, mean: float) -> float:
    # 평균 주변 ±25% 삼각분포
    return rng.triangular(mean * 0.75, mean * 1.25, mean)


def _simulate_once(line: Line, seed: int, horizon: float) -> dict:
    env = simpy.Environment()
    rng = random.Random(seed)
    n = len(line.stations)
    # stores[i] = 공정 i 앞 버퍼 (i>=1)
    stores = [None] + [simpy.Store(env, capacity=max(1, s.buffer)) for s in line.stations[1:]]
    busy = [0.0] * n          # 처리+수리 시간 합
    blocked = [0.0] * n
    starved = [0.0] * n
    done = {"count": 0, "wait_sum": 0.0, "flow_sum": 0.0}

    def in_down(st: Station, t: float):
        for a, b in st.down_windows:
            if a <= t < b:
                return b
        return None

    def worker(i: int, wrng: random.Random):
        st = line.stations[i]
        while True:
            t0 = env.now
            if i == 0:
                item = {"start": env.now, "wait": 0.0}
            else:
                item = yield stores[i].get()
                item["wait"] += env.now - item.pop("enq")
            if env.now > WARMUP_SEC:
                starved[i] += env.now - max(t0, WARMUP_SEC)
            end = in_down(st, env.now)
            if end is not None:
                yield env.timeout(end - env.now)
            t1 = env.now
            if wrng.random() < st.fail_rate:
                yield env.timeout(wrng.expovariate(1.0 / st.mttr))
            yield env.timeout(_proc_sample(wrng, st.proc_time))
            if env.now > WARMUP_SEC:
                busy[i] += env.now - max(t1, WARMUP_SEC)
            t2 = env.now
            if i == n - 1:
                if env.now > WARMUP_SEC:
                    done["count"] += 1
                    done["wait_sum"] += item["wait"]
                    done["flow_sum"] += env.now - item["start"]
            else:
                item["enq"] = env.now
                yield stores[i + 1].put(item)
                if env.now > WARMUP_SEC:
                    blocked[i] += env.now - max(t2, WARMUP_SEC)

    for i, st in enumerate(line.stations):
        for w in range(max(1, st.workers)):
            env.process(worker(i, random.Random(rng.random())))
    env.run(until=horizon)

    span = horizon - WARMUP_SEC
    hours = span / 3600
    cnt = max(done["count"], 1)
    return {
        "throughput": done["count"] / hours,
        "avg_wait": done["wait_sum"] / cnt,
        "avg_flow": done["flow_sum"] / cnt,
        "util": [busy[i] / (span * max(1, s.workers)) for i, s in enumerate(line.stations)],
        "blocked": [blocked[i] / (span * max(1, s.workers)) for i, s in enumerate(line.stations)],
        "starved": [starved[i] / (span * max(1, s.workers)) for i, s in enumerate(line.stations)],
    }


def simulate(line: Line, seed: int = 0, reps: int = DEFAULT_REPS, horizon: float = SHIFT_SEC) -> dict:
    """같은 시드 → 같은 결과. reps번 반복해 평균한 KPI를 돌려준다."""
    runs = [_simulate_once(line, seed * 1000 + r, horizon) for r in range(reps)]
    n = len(line.stations)
    avg = lambda key: sum(r[key] for r in runs) / reps
    vec = lambda key: [sum(r[key][i] for r in runs) / reps for i in range(n)]
    util = vec("util")
    stations = []
    for i, s in enumerate(line.stations):
        stations.append({
            "name": s.name, "kind": s.kind, "proc_time": s.proc_time, "workers": s.workers,
            "buffer": s.buffer if i > 0 else None, "fail_rate": s.fail_rate,
            "utilization": round(util[i], 3),
            "blocked": round(vec("blocked")[i], 3),
            "starved": round(vec("starved")[i], 3),
            "capacity_per_h": round(capacity_per_h(s), 1),
        })
    bn = max(range(n), key=lambda i: util[i])
    return {
        "throughput": round(avg("throughput"), 2),
        "avg_wait": round(avg("avg_wait"), 1),
        "avg_flow": round(avg("avg_flow"), 1),
        "bottleneck": line.stations[bn].name,
        "bottleneck_util": round(util[bn], 3),
        "stations": stations,
        "total_workers": line.total_workers(),
        "total_buffer": line.total_buffer(),
    }
