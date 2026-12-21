"""Streamlit 공용 상태·컴포넌트."""
from __future__ import annotations

import json

import streamlit as st

from agent import Constraints, check, get_client, mode_label
from sim import Line, generate_line, simulate

BADGE = ("<span style='background:#fff7ed;color:#c2410c;border:1px solid #fdba74;border-radius:999px;"
         "padding:4px 12px;font-size:0.85rem'>합성 데이터 · 시뮬레이션 결과 · 가정 장애 시나리오</span>")


@st.cache_data(show_spinner=False, max_entries=500)
def _sim_cached(line_json: str, seed: int) -> dict:
    return simulate(Line.from_dict(json.loads(line_json)), seed=seed)


def sim(line: Line, seed: int = 0) -> dict:
    return _sim_cached(json.dumps(line.to_dict(), sort_keys=True), seed)


@st.cache_resource
def client():
    return get_client()


def init(seed: int = 1):
    ss = st.session_state
    if "base_line" not in ss:
        load_line(seed)
    ss.setdefault("cons", Constraints())
    ss.setdefault("budget", 20)


def load_line(seed: int):
    ss = st.session_state
    ss.line_seed = seed
    ss.base_line = generate_line(seed)
    ss.cur_line = ss.base_line.copy()          # 장애 반영 상태
    ss.manual_line = ss.base_line.copy()       # 내가 조정한 안
    ss.manual_runs = 0
    ss.manual_kpi = None
    ss.disruption = None
    ss.chat = []
    ss.scenario = None


def manual_violations() -> list[str]:
    ss = st.session_state
    if ss.manual_kpi is None:
        return []
    ref = sim(ss.cur_line)["throughput"]
    v = check(ss.cur_line, ss.manual_line, ss.manual_kpi, ss.cons, ref)
    for a, b in zip(ss.cur_line.stations, ss.manual_line.stations):
        if a.proc_time != b.proc_time or a.fail_rate != b.fail_rate:
            v.append(f"{a.name} 처리시간/고장률 변경(공정 개선 투자 필요, 에이전트는 못 바꾸는 변수)")
    return v


def header(title: str, subtitle: str):
    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown(f"## {title} <span style='font-size:1rem;color:#6b7280;font-weight:400'>{subtitle}</span>",
                    unsafe_allow_html=True)
    with c2:
        st.markdown(f"<div style='text-align:right;padding-top:14px'>{BADGE}<br>"
                    f"<span style='font-size:0.8rem;color:#6b7280'>LLM: {mode_label(client())}</span></div>",
                    unsafe_allow_html=True)


def line_diagram(line: Line, kpi: dict, selected: str | None = None) -> str:
    """공정 박스 + 가동률 막대 + 버퍼 칸 HTML."""
    parts = []
    n = len(line.stations)
    for i, (s, k) in enumerate(zip(line.stations, kpi["stations"])):
        if i > 0:
            # 버퍼 칸: 크기만큼 칸, 평균 적재량은 측정하지 않으므로 크기만 표시
            cells = "".join("<div style='width:9px;height:9px;background:#64748b;border-radius:2px;margin:1px'></div>"
                            for _ in range(min(s.buffer, 20)))
            parts.append(f"<div style='display:flex;flex-direction:column;align-items:center;justify-content:center;width:34px'>"
                         f"<div style='display:flex;flex-wrap:wrap;width:24px'>{cells}</div>"
                         f"<div style='font-size:0.7rem;color:#6b7280'>버퍼 {s.buffer}</div></div>")
        u = k["utilization"]
        is_bn = s.name == kpi["bottleneck"]
        color = "#dc2626" if is_bn else ("#f59e0b" if u > 0.85 else "#16a34a")
        border = "#dc2626" if is_bn else ("#2563eb" if s.name == selected else "#cbd5e1")
        bg = "#fef2f2" if is_bn else "#ffffff"
        down = " ⛔" if s.down_windows else ""
        parts.append(
            f"<div style='flex:1;min-width:84px;border:2px solid {border};background:{bg};border-radius:10px;padding:8px;text-align:center'>"
            f"<div style='font-weight:700'>{s.name}{down}</div>"
            f"<div style='font-size:0.75rem;color:#6b7280'>{s.kind} · {s.proc_time:g}초 · {s.workers}명</div>"
            f"<div style='background:#e5e7eb;border-radius:4px;height:8px;margin:6px 0'>"
            f"<div style='width:{min(u, 1) * 100:.0f}%;background:{color};height:8px;border-radius:4px'></div></div>"
            f"<div style='font-size:0.8rem'>{u:.0%}</div></div>")
    return f"<div style='display:flex;gap:4px;align-items:stretch'>{''.join(parts)}</div>"
