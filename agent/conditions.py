"""요청에서 읽어 등록한 조건. 등록된 조건은 모든 실험에서 코드가 검사한다.

판정은 변경 목록의 표기가 아니라 '현재 라인과 변경 후 라인의 차이'로 한다.
"""
from __future__ import annotations

from dataclasses import dataclass

from sim.model import Line


@dataclass(frozen=True)
class RequestConditions:
    fixed_worker_stations: frozenset = frozenset()   # 작업자 수를 바꾸면 안 되는 공정
    allow_worker_change: bool = True                 # False면 모든 공정의 작업자 수 고정
    allow_buffer_change: bool = True                 # False면 모든 버퍼 고정
    max_workers_moved: int | None = None             # 자리를 옮기는 작업자 수 상한
    max_buffer_increase: int | None = None           # 버퍼 증가분 합계 상한(칸)
    other: tuple = ()                                # 코드로 검사할 수 없는 조건(문장 그대로)

    def __bool__(self) -> bool:
        return self != RequestConditions()

    def tighten(self, new: "RequestConditions") -> "RequestConditions":
        """두 조건을 모두 만족하는 쪽으로만 합친다. 기존 조건은 절대 느슨해지지 않는다."""
        low = lambda a, b: b if a is None else a if b is None else min(a, b)
        return RequestConditions(
            self.fixed_worker_stations | new.fixed_worker_stations,
            self.allow_worker_change and new.allow_worker_change,
            self.allow_buffer_change and new.allow_buffer_change,
            low(self.max_workers_moved, new.max_workers_moved),
            low(self.max_buffer_increase, new.max_buffer_increase),
            tuple(dict.fromkeys(self.other + new.other)),
        )

    def check(self, base: Line, new: Line) -> list[str]:
        """위반 사유 목록. 빈 리스트면 통과."""
        dw = {s.name: new.station(s.name).workers - s.workers for s in base.stations}
        db = {s.name: new.station(s.name).buffer - s.buffer for s in base.stations[1:]}
        v = []
        touched = [n for n in dw if dw[n] and n in self.fixed_worker_stations]
        if touched:
            v.append(f"요청 조건: {', '.join(touched)} 작업자 변경 금지")
        if not self.allow_worker_change and any(dw.values()):
            v.append("요청 조건: 작업자 변경 금지")
        if not self.allow_buffer_change and any(db.values()):
            v.append("요청 조건: 버퍼 변경 금지")
        moved = max(sum(d for d in dw.values() if d > 0), -sum(d for d in dw.values() if d < 0))
        if self.max_workers_moved is not None and moved > self.max_workers_moved:
            v.append(f"요청 조건: 작업자 이동 {self.max_workers_moved}명 이내 ({moved}명 이동)")
        added = sum(d for d in db.values() if d > 0)
        if self.max_buffer_increase is not None and added > self.max_buffer_increase:
            v.append(f"요청 조건: 버퍼 증가 합계 {self.max_buffer_increase}칸 이내 (+{added}칸)")
        return v

    def describe(self) -> list[str]:
        out = []
        if self.fixed_worker_stations:
            out.append(f"{', '.join(sorted(self.fixed_worker_stations))} 작업자 수 변경 금지(빼기·더하기 모두)")
        if not self.allow_worker_change:
            out.append("모든 공정의 작업자 수 변경 금지(버퍼만 조정)")
        if not self.allow_buffer_change:
            out.append("버퍼 변경 금지(인원 이동만)")
        if self.max_workers_moved is not None:
            out.append(f"옮기는 작업자 합계 {self.max_workers_moved}명 이내")
        if self.max_buffer_increase is not None:
            out.append(f"버퍼 증가 합계 {self.max_buffer_increase}칸 이내")
        return out + [f"{t} (코드로 검사하지 못함)" for t in self.other]
