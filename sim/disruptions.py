"""장애 주입. 장애는 말로만 전하지 않고 라인 상태(Line)에 실제로 반영한다.
장애 패턴은 임의로 정한 가정 시나리오이며 실제 공장 장애 분포가 아니다."""
from __future__ import annotations

from .model import Line, WARMUP_SEC

DISRUPTIONS = {
    "absence": "인원 결원",
    "slowdown": "처리 속도 저하",
    "stoppage": "설비 정지",
}


def apply_disruption(line: Line, kind: str, station: str, **kw) -> Line:
    """장애를 반영한 새 Line을 돌려준다(원본은 그대로).

    - absence: 작업자 n명(기본 1) 결원, 최소 0명이면 공정이 멈추므로 1명은 남긴다.
    - slowdown: 처리시간 factor배(기본 1.3).
    - stoppage: 워밍업 직후부터 minutes분(기본 60) 동안 정지.
    """
    out = line.copy()
    st = out.station(station)
    if kind == "absence":
        st.workers = max(1, st.workers - int(kw.get("n", 1)))
    elif kind == "slowdown":
        st.proc_time = round(st.proc_time * float(kw.get("factor", 1.3)), 1)
    elif kind == "stoppage":
        start = WARMUP_SEC + float(kw.get("start_min", 0)) * 60
        st.down_windows = st.down_windows + [(start, start + float(kw.get("minutes", 60)) * 60)]
    else:
        raise ValueError(f"알 수 없는 장애: {kind}")
    return out


def describe(kind: str, station: str, **kw) -> str:
    if kind == "absence":
        return f"{station} 작업자 {kw.get('n', 1)}명 결원"
    if kind == "slowdown":
        return f"{station} 처리 속도 저하 (처리시간 ×{kw.get('factor', 1.3)})"
    if kind == "stoppage":
        return f"{station} 설비 정지 {kw.get('minutes', 60)}분"
    return kind
