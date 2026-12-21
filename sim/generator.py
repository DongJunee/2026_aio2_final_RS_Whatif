"""시드 고정 라인 생성기. 같은 seed → 같은 라인 (합성 데이터)."""
from __future__ import annotations

import random

from .model import Line, Station

KINDS = ["절단", "가공", "용접", "조립", "도장", "검사", "포장"]


def generate_line(seed: int, n_min: int = 5, n_max: int = 7) -> Line:
    rng = random.Random(seed)
    n = rng.randint(n_min, n_max)
    kinds = sorted(rng.sample(KINDS, n), key=KINDS.index)
    # 목표 처리능력 근처에서 공정별 능력을 흔들어 병목이 생기게 한다.
    target_cycle = rng.uniform(24, 34)  # 라인 평균 사이클(초/개)
    stations = []
    for i, kind in enumerate(kinds):
        workers = rng.choice([1, 1, 2, 2, 2, 3])
        proc = round(target_cycle * workers * rng.uniform(0.75, 1.2))
        stations.append(Station(
            name=f"P{i + 1}",
            kind=kind,
            proc_time=float(proc),
            workers=workers,
            buffer=rng.randint(2, 8),
            fail_rate=round(rng.choice([0.0, 0.01, 0.02, 0.03, 0.05]), 3),
            mttr=float(rng.choice([60, 120, 180, 300])),
        ))
    return Line(line_id=f"L{seed:03d}", stations=stations)


def generate_lines(n: int = 50, start_seed: int = 1) -> list[Line]:
    return [generate_line(start_seed + k) for k in range(n)]
