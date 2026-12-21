"""S4 비교 결과: 같은 시나리오에서 기준 / 장애 방치 / 내 안 / 에이전트 / LLM 단독."""
from __future__ import annotations

import glob
import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ui.state import header, init, manual_violations

init()
ss = st.session_state
header("비교 결과", f"라인 {ss.base_line.line_id} · 같은 시나리오(같은 시드)에서 안별 시뮬레이션")
st.page_link("views/panel.py", label="← 실험 패널", icon="🧪")

sc = ss.scenario
if not sc:
    st.info("실험 패널에서 요구사항을 입력해 에이전트를 먼저 실행하세요.")
else:
    rows = list(sc["rows"])
    if ss.manual_kpi:
        v = manual_violations()
        tp = ss.manual_kpi["throughput"]
        rows.insert(2, {"안": "내가 직접 조정한 안", "처리량": tp,
                        "개선율(%)": round((tp / sc["disrupted_tp"] - 1) * 100, 1),
                        "제약": "통과" if not v else "위반: " + "; ".join(v), "실험 횟수": ss.manual_runs, "변경": "슬라이더 조정"})
    df = pd.DataFrame(rows)

    def color(v):
        if isinstance(v, (int, float)):
            return "color:#16a34a;font-weight:600" if v > 0.5 else ("color:#ea580c;font-weight:600" if v < -0.5 else "")
        if isinstance(v, str) and v.startswith("위반"):
            return "color:#ea580c;font-weight:600"
        if v == "통과":
            return "color:#16a34a"
        return ""

    with st.container(border=True):
        st.dataframe(df.style.map(color, subset=["개선율(%)", "제약"]).format({"처리량": "{:.1f}", "개선율(%)": "{:+.1f}"}),
                     hide_index=True, use_container_width=True)
        st.caption("개선율은 '장애 방치(이대로 두면)' 대비. LLM 단독 안은 실험 없이 제안된 뒤 같은 시뮬레이터로 사후 채점했어요.")

    with st.container(border=True):
        palette = {"기준": "#94a3b8", "장애": "#cbd5e1", "내가": "#60a5fa", "에이전트": "#16a34a", "LLM": "#ea580c"}
        colors = [next((c for k, c in palette.items() if r["안"].startswith(k)), "#94a3b8") for r in rows]
        fig = go.Figure(go.Bar(x=df["처리량"], y=df["안"], orientation="h", marker_color=colors,
                               text=[f"{x:.1f}" for x in df["처리량"]], textposition="outside"))
        fig.add_vline(x=sc["disrupted_tp"], line_dash="dash", line_color="#334155",
                      annotation_text=f"장애 방치 {sc['disrupted_tp']:.1f}")
        fig.update_layout(title="처리량 비교 (개/h, 점선 = 장애 방치)", height=360, yaxis=dict(autorange="reversed"),
                          margin=dict(l=10, r=30, t=50, b=10), plot_bgcolor="white")
        st.plotly_chart(fig, use_container_width=True)

        a, l = sc["agent"], sc["llm_only"]
        llm_txt = (f"LLM 단독 제안은 시뮬레이션에서 처리량이 {l['delta_pct']:+.1f}% 변했고"
                   + (f" 제약을 위반했습니다({'; '.join(l['violations'])})." if l["violations"] else " 제약은 지켰습니다."))
        ag_txt = f"에이전트 안은 {a['runs_used']}회 실험 끝에 {a['delta_pct']:+.1f}%를 달성했습니다."
        st.warning(f"**요약** · {llm_txt} {ag_txt}")

    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        st.markdown("**에이전트 리포트**")
        st.write(a["report"] or "-")
    with c2, st.container(border=True):
        st.markdown("**LLM 단독 제안 근거**")
        st.write(l["reasoning"] or "-")

# ---- 평가 시험지 요약(있으면) ----
files = sorted(glob.glob("results/summary_*.json"))
if files:
    st.divider()
    s = json.loads(open(files[-1], encoding="utf-8").read())
    st.markdown(f"**평가 시험지 요약** · 라인 {s['n_cases']}개 · 모드 {s['mode']} · `{files[-1]}`")
    m = st.columns(4)
    m[0].metric("LLM 단독 악화 비율", f"{s['llm_only']['worse_rate']}%")
    m[1].metric("LLM 단독 제약 위반률", f"{s['llm_only']['violation_rate']}%")
    m[2].metric("에이전트 평균 개선율", f"{s['agent']['mean_delta_pct']:+.1f}%")
    m[3].metric("에이전트 악화·위반", f"{s['agent']['worse_rate']}% · {s['agent']['violation_rate']}%")
    st.caption(s.get("note", ""))
