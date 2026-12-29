"""S2 실험 패널 + S3 에이전트 대화/실험 로그. 실행: streamlit run app.py"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from agent import Constraints, ExperimentSession
from agent.chat import answer, record_text, wants_talk
from agent.tools import explain
from evaluation.compare import run_scenario
from sim import DISRUPTIONS, apply_disruption, describe
from ui.state import clickable_diagram, client, header, init, line_diagram, load_line, manual_violations, reset_sliders, sim

init()
ss = st.session_state

# ---------------- 사이드바: 라인 선택·제약 ----------------
with st.sidebar:
    st.subheader("S1 라인 선택·생성")
    ss.setdefault("w_seed", ss.line_seed)
    seed = st.number_input("라인 시드 (같은 시드 = 같은 라인)", 1, 999, key="w_seed")
    if seed != ss.line_seed:   # 숫자만 바꿔서는 지금 라인과 실험 기록을 지우지 않는다
        st.caption(f"지금 라인은 {ss.line_seed}번이에요. '라인 불러오기'를 누르면 {seed}번으로 바뀌어요.")
    if st.button("라인 불러오기", use_container_width=True):
        load_line(int(seed))
        st.rerun()
    if st.button("초기화", use_container_width=True):
        load_line(ss.line_seed)
        st.rerun()
    st.divider()
    st.subheader("제약")
    # 값은 key로만 관리한다. 기본값 인자를 매번 바꾸면 위젯이 새로 만들어져 다음 조작이 무시된다.
    # (다른 화면에 다녀오면 key가 지워지므로 저장해 둔 값으로 다시 채운다)
    for key, saved in {"w_no_hc": ss.cons.no_headcount_increase, "w_keep": ss.cons.keep_delivery,
                       "w_extra": ss.cons.max_extra_buffer, "w_budget": ss.budget}.items():
        ss.setdefault(key, saved)
    no_hc = st.checkbox("인원 증원 불가", key="w_no_hc")
    keep = st.checkbox("납기 유지 (현재 처리량 이상)", key="w_keep")
    extra = st.slider("버퍼 추가 한도(칸)", 0, 10, key="w_extra")
    ss.cons = Constraints(no_headcount_increase=no_hc, keep_delivery=keep, max_extra_buffer=extra)
    ss.budget = st.slider("실험 예산(회)", 5, 30, key="w_budget")

base_kpi = sim(ss.base_line)
cur_kpi = sim(ss.cur_line)
header("What-if 팩토리",
       f"라인 {ss.base_line.line_id} · 공정 {len(ss.base_line.stations)}개 · 기준 처리량 {base_kpi['throughput']:.0f}개/h")

left, right = st.columns([3, 2], gap="large")

# ---------------- 좌: 라인 구조 + 슬라이더 + 장애 주입 ----------------
with left:
    show_line = ss.manual_line if ss.manual_kpi else ss.cur_line
    show_kpi = ss.manual_kpi or cur_kpi
    with st.container(border=True):
        st.markdown("**라인 구조** (좌→우 흐름) · 카드를 누르면 공정 선택 · 가동률 막대 · 공정 사이 칸은 버퍼 크기 · 빨강 = 병목")
        names = [s.name for s in ss.manual_line.stations]
        # 병목이나 공정 수가 바뀌면 key가 달라져 새 병목이 선택된다. 그 밖에는 고른 공정이 유지된다.
        sel_key = f"sel_{len(names)}_{show_kpi['bottleneck']}"
        ss.setdefault(sel_key, show_kpi["bottleneck"])
        sel = st.radio("공정 선택", names, horizontal=True, key=sel_key, label_visibility="collapsed")
        clickable_diagram(line_diagram(show_line, show_kpi, sel), sel_key)

        st.markdown(f"**선택한 공정: {sel} {ss.manual_line.station(sel).kind}**"
                    + (" · <span style='color:#dc2626'>현재 병목</span>" if sel == show_kpi["bottleneck"] else ""),
                    unsafe_allow_html=True)
        st_m = ss.manual_line.station(sel)
        ver = ss.slider_ver
        c1, c2 = st.columns(2)
        pt = c1.slider("처리시간(초)", 5.0, 200.0, float(st_m.proc_time), 1.0, key=f"pt_{ver}_{sel}")
        wk = c2.slider("작업자 수(명)", 1, 5, int(st_m.workers), key=f"wk_{ver}_{sel}")
        bf = c1.slider("앞 버퍼 크기(개)", 1, 20, int(st_m.buffer), key=f"bf_{ver}_{sel}",
                       disabled=sel == names[0], help="첫 공정은 원자재 무한 공급이라 앞 버퍼가 없어요")
        fr = c2.slider("고장률(건당 %)", 0.0, 10.0, float(st_m.fail_rate * 100), 0.5, key=f"fr_{ver}_{sel}")
        if st.button("▶ 시뮬레이션 실행", type="primary"):
            st_m.proc_time, st_m.workers, st_m.buffer, st_m.fail_rate = pt, wk, bf, fr / 100
            ss.manual_kpi = sim(ss.manual_line)
            ss.manual_runs += 1
            st.rerun()

    with st.container(border=True):
        st.markdown("**장애 주입** (가정 시나리오: 실제 설비 알림 대신 사용자가 주입)")
        d1, d2, d3 = st.columns([2, 1, 1])
        kind = d1.selectbox("장애 종류", list(DISRUPTIONS), format_func=DISRUPTIONS.get)
        target = d2.selectbox("대상 공정", names)
        params = {}
        if kind == "stoppage":
            params["minutes"] = d3.number_input("정지(분)", 10, 240, 60, 10)
        elif kind == "slowdown":
            params["factor"] = d3.number_input("처리시간 배율", 1.1, 3.0, 1.3, 0.1)
        one_left = kind == "absence" and ss.base_line.station(target).workers <= 1
        if one_left:
            st.caption(f"{target}은 작업자가 1명뿐이라 결원을 넣을 수 없어요. 작업자가 2명 이상인 공정을 고르거나 '설비 정지'를 쓰세요.")
        if st.button("⚠ 장애 주입", disabled=one_left):
            ss.cur_line = apply_disruption(ss.base_line, kind, target, **params)
            ss.disruption = {"kind": kind, "station": target, "params": params}
            ss.manual_line = ss.cur_line.copy()
            reset_sliders()
            ss.manual_kpi, ss.manual_runs, ss.scenario = None, 0, None
            after = sim(ss.cur_line)["throughput"]
            msg = (f"🚨 장애 알림: {describe(kind, target, **params)}. "
                   f"이대로 두면 처리량 {base_kpi['throughput']:.1f} → {after:.1f}개/h "
                   f"({(after / base_kpi['throughput'] - 1) * 100:+.1f}%)")
            ss.chat.append(("assistant", msg))
            st.rerun()
        if ss.disruption:
            d = ss.disruption
            st.warning(f"현재 장애: {describe(d['kind'], d['station'], **d['params'])} · "
                       f"이대로 두면 {base_kpi['throughput']:.1f} → {cur_kpi['throughput']:.1f}개/h")

# ---------------- 우: 에이전트 대화 + 실험 로그 ----------------
with right:
    with st.container(border=True, height=520):
        st.markdown("**에이전트 대화**")
        for role, text in ss.chat:
            with st.chat_message(role, avatar="🧑" if role == "user" else ("🔧" if role == "tool" else "🤖")):
                st.markdown(text)
        live = st.container()
    goal = st.chat_input("요구사항을 입력하세요… 예: 납기는 유지하고 인원 증원 없이 처리량을 올려줘")
    if goal:
        history = [(r, t) for r, t in ss.chat if r != "tool"]
        ss.chat.append(("user", goal))
        with live:
            with st.chat_message("user", avatar="🧑"):
                st.markdown(goal)
            try:
                with st.spinner("요청을 읽는 중…"):
                    talk = wants_talk(goal, client(), history, has_result=bool(ss.scenario))
                    if talk:   # 질문이면 실험 기록만 보고 답한다. 시뮬레이션과 실험 로그는 그대로 둔다.
                        sess = ss.scenario["session"] if ss.scenario else ExperimentSession(ss.cur_line, ss.cons)
                        final_id = ss.scenario["agent"]["run_id"] if ss.scenario else None
                        d = ss.disruption
                        outcome = ss.scenario["agent"].get("closing", "") if ss.scenario else ""
                        record = record_text(sess, final_id, ss.scenario.get("goal", "") if ss.scenario else "",
                                             describe(d["kind"], d["station"], **d["params"]) if d else None,
                                             outcome)
                        reply = answer(goal, client(), record, history, sess, final_id, outcome)
            except Exception as e:  # 통신 오류로 화면 전체가 멈추지 않게
                talk, reply = True, f"AI 응답을 받지 못했어요({type(e).__name__}). 잠시 뒤 다시 보내 주세요."
            if talk:
                ss.chat.append(("assistant", reply))
                st.rerun()
            box = st.status("에이전트가 실험 중…", expanded=True)

            def on_event(kind, text):
                role = "tool" if kind == "tool" else "assistant"
                ss.chat.append((role, text))
                box.write(("🔧 " if kind == "tool" else "🤖 ") + text)

            ss.scenario = {**run_scenario(ss.base_line, ss.disruption, goal, ss.cons, client(),
                                          budget=ss.budget, on_event=on_event, brief=True), "goal": goal}
            box.update(label="실험 완료", state="complete")
        st.rerun()

    st.markdown("**실험 로그**")
    if ss.scenario:
        sess = ss.scenario["session"]
        log = pd.DataFrame(sess.log_rows())
        if len(log):
            log["판정"] = log["판정"].str.split("(").str[0]
            log.loc[log["#"] == ss.scenario["agent"]["run_id"], "판정"] = "최종안"
            log["이유"] = [explain(sess, sess.runs[i]) for i in log["#"]]
            st.dataframe(log[["#", "변경", "결과", "판정", "이유"]], hide_index=True, use_container_width=True, height=220)
        st.caption(f"남은 실험 {sess.remaining}/{sess.budget}회 · 최종안 #{ss.scenario['agent']['run_id']}")
        st.page_link("views/compare.py", label="비교 결과 보기 →", icon="📊")
    else:
        st.caption("요구사항을 입력하면 에이전트가 가설을 세우고 시뮬레이터로 실험한 기록이 여기에 쌓여요.")

# ---------------- 하단 결과 바 ----------------
k = ss.manual_kpi or cur_kpi
ref = cur_kpi["throughput"]
viol = manual_violations()
m1, m2, m3, m4 = st.columns(4)
m1.metric("처리량", f"{k['throughput']:.1f} 개/h",
          f"{(k['throughput'] / ref - 1) * 100:+.1f}%" if ss.manual_kpi else None)
m2.metric("평균 대기시간", f"{k['avg_wait']:.0f} 초")
m3.metric("병목 공정", f"{k['bottleneck']} {ss.manual_line.station(k['bottleneck']).kind}")
m4.metric("제약 (" + " · ".join(c.split(" (")[0] for c in ss.cons.describe()[:2]) + ")",
          "통과 ✔" if not viol else "위반 ✘", ", ".join(viol)[:60] if viol else None,
          delta_color="inverse" if viol else "off")
if ss.manual_kpi:
    st.caption(f"내가 직접 조정한 안: {ss.manual_runs}회 실행 · 장애 반영 상태 대비 변화율")
