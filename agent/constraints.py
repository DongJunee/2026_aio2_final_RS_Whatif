"""변경안 적용과 제약 검증(코드로 확인하는 단순 필터)."""
from __future__ import annotations

from dataclasses import dataclass, field

from sim.model import Line

ALLOWED_PARAMS = ("workers", "buffer")   # 에이전트·LLM이 바꿀 수 있는 변수
WORKER_RANGE = (1, 5)
BUFFER_RANGE = (1, 20)


@dataclass
class Constraints:
    no_headcount_increase: bool = True    # 인원 증원 불가: 총 작업자 수 ≤ 현재
    keep_delivery: bool = True            # 납기 유지: 처리량 ≥ min_throughput
    min_throughput: float | None = None   # 납기 기준 처리량(개/h). None이면 현재 상태 처리량
    max_extra_buffer: int = 4             # 버퍼 한도: 총 버퍼 증가 ≤ 이 값
    notes: list[str] = field(default_factory=list)

    def describe(self) -> list[str]:
        out = []
        if self.no_headcount_increase:
            out.append("인원 증원 불가 (총 작업자 수 유지 또는 감소)")
        if self.keep_delivery:
            tgt = f"{self.min_throughput:.1f}개/h" if self.min_throughput else "현재 처리량"
            out.append(f"납기 유지 (처리량 ≥ {tgt})")
        out.append(f"버퍼 한도 (총 버퍼 +{self.max_extra_buffer}칸 이내, 공정별 {BUFFER_RANGE[0]}~{BUFFER_RANGE[1]})")
        out.append(f"작업자 수 공정별 {WORKER_RANGE[0]}~{WORKER_RANGE[1]}명")
        return out + self.notes


def describe_changes(changes: list[dict]) -> str:
    if not changes:
        return "변경 없음"
    parts = []
    for c in changes:
        label = {"workers": "작업자", "buffer": "앞 버퍼"}.get(c.get("param"), c.get("param"))
        if "delta" in c and c["delta"] is not None:
            parts.append(f"{c.get('station')} {label} {int(c['delta']):+d}")
        else:
            parts.append(f"{c.get('station')} {label}={c.get('value')}")
    return ", ".join(parts)


def apply_changes(line: Line, changes: list[dict]) -> tuple[Line, list[str]]:
    """변경을 적용한 새 Line과, 적용 불가 사유(위반) 목록을 돌려준다.
    change 형식: {"station": "P3", "param": "workers"|"buffer", "value": 3} 또는 {"delta": +1}
    """
    out = line.copy()
    problems = []
    for c in changes or []:
        name, param = c.get("station"), c.get("param")
        try:
            st = out.station(name)
        except KeyError:
            problems.append(f"없는 공정 {name}")
            continue
        if param not in ALLOWED_PARAMS:
            problems.append(f"{name} {param}: 바꿀 수 없는 변수(작업자·버퍼만 가능)")
            continue
        cur = getattr(st, param)
        if c.get("delta") is not None:
            new = cur + int(c["delta"])
        elif c.get("value") is not None:
            new = int(c["value"])
        else:
            problems.append(f"{name} {param}: 값 없음")
            continue
        lo, hi = WORKER_RANGE if param == "workers" else BUFFER_RANGE
        if param == "buffer" and name == out.stations[0].name:
            problems.append(f"{name}: 첫 공정은 앞 버퍼가 없음")
            continue
        if not lo <= new <= hi:
            problems.append(f"{name} {param}={new}: 허용 범위 {lo}~{hi} 밖")
            new = max(lo, min(hi, new))
        setattr(st, param, new)
    return out, problems


def check(base: Line, new: Line, kpi: dict | None, cons: Constraints, ref_throughput: float,
          apply_problems: list[str] | None = None) -> list[str]:
    """위반 사유 목록. 빈 리스트면 통과."""
    v = list(apply_problems or [])
    if cons.no_headcount_increase and new.total_workers() > base.total_workers():
        v.append(f"인원 증원 ({base.total_workers()}→{new.total_workers()}명)")
    if new.total_buffer() - base.total_buffer() > cons.max_extra_buffer:
        v.append(f"버퍼 한도 초과 (+{new.total_buffer() - base.total_buffer()}칸)")
    if cons.keep_delivery and kpi is not None:
        tgt = cons.min_throughput or ref_throughput
        if kpi["throughput"] < tgt - 1e-9:
            v.append(f"납기 미달 ({kpi['throughput']:.1f} < {tgt:.1f}개/h)")
    return v
