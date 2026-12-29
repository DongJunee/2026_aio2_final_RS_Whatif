"""실험 전 보고(복명복창)와 실험 뒤 요청 결과 보고. 화면에서만 켠다(run_agent의 brief=True).

의도 한 문장과 '요청한 변경'만 LLM이 읽고, 지킬 조건과 실험 계획은 실제 등록된 조건과 라인 상태로 코드가 적는다.
그래서 요청을 잘못 읽었으면 보고에 그대로 드러난다.
"""
from __future__ import annotations

import json
import re
from dataclasses import replace

from sim.generator import KINDS
from .constraints import describe_changes
from .llm import MODEL
from .tools import TIE_PCT, ExperimentSession, explain

INTENT_SYSTEM = """생산 라인 개선 요청을 읽고, 사용자가 원하는 것을 존댓말 한 문장으로 되짚는다. "~하는 요청으로 이해했습니다."로 끝낸다.
- 목표와 지키라고 한 조건을 모두 말한다. 요청에 없는 목표, 숫자, 조건을 더하지 않는다.
- 조건이나 상황 설명에 나온 공정을 목표의 대상으로 바꾸지 않는다. 대상을 말하지 않은 생산량·처리량은 라인 전체의 것이다.
예: "조립 담당은 그대로 두고 생산량을 늘려줘" → "조립 담당 인원은 그대로 두고 라인 전체 생산량을 늘리는 요청으로 이해했습니다."
예: "P2에 한 명이 빠졌어. 회복할 방법 찾아줘" → "P2에 결원이 생긴 상황에서 라인 전체 생산량을 회복할 방법을 찾는 요청으로 이해했습니다."
예: "납기 80개 맞춰야 하는데 P2가 너무 느려졌어" → "P2가 느려진 상황에서 납기 80개를 맞출 방법을 찾는 요청으로 이해했습니다."
"""

TARGET_SYSTEM = """생산 라인 요청에서 사용자가 직접 지시한 변경을 뽑아 report_targets를 호출한다.
- targets: 특정 공정의 인원이나 버퍼를 늘리거나 줄이거나 몇으로 맞추라는 말마다 적는다.
  공정을 종류로 부르면 공정 목록에서 이름을 찾는다. "조립을 2명으로 늘려줘", "조립 쪽 사람을 두 명으로 해줘"는 조립 공정의 workers to 2다.
  mode는 "3명으로"처럼 목표값이면 to, "1명 더"처럼 증감이면 by(줄이면 음수). 숫자를 말하지 않았으면 by로 늘리면 1, 줄이면 -1.
  "A에서 한 명 빼서 B로"는 A by -1과 B by 1 두 항목이다.
  quote에는 그 말이 적힌 구절을 그대로 옮긴다.
- "그대로 두라", "건드리지 마라", "몇 명/몇 칸까지만" 같은 제한, "P2에 한 명이 빠졌어"처럼 이미 일어난 일, "처리량을 올려줘" 같은 목표는 적지 않는다. 지시한 변경이 없으면 빈 배열.
- missing: 사용자가 말한 공정 중 공정 목록에 없는 것의 이름. 없으면 빈 배열."""

TARGET_SPEC = {"type": "function", "function": {
    "name": "report_targets", "strict": True, "description": "사용자가 직접 지시한 변경을 적는다.",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["targets", "missing"], "properties": {
        "targets": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["quote", "station", "param", "mode", "value"], "properties": {
                "quote": {"type": "string", "description": "변경을 지시한 구절을 요청에서 그대로 옮긴다"},
                "station": {"type": "string", "description": "공정 이름, 예: P3"},
                "param": {"type": "string", "enum": ["workers", "buffer"]},
                "mode": {"type": "string", "enum": ["to", "by"]},
                "value": {"type": "integer"}}}},
        "missing": {"type": "array", "items": {"type": "string"}}}}}}


def read_intent(session: ExperimentSession, goal: str, client, is_change=None) -> tuple[str, list[dict], int]:
    """(의도 한 문장, 요청한 변경 목록, 쓴 토큰). is_change는 '그대로 두고' 같은 제한을 변경으로 뽑았는지 거르는 검사.
    읽지 못하면 요청 문장을 그대로 되짚고 실험은 계속한다."""
    intent, targets, tokens = f"'{goal}' 요청을 받았습니다.", [], 0
    if client is None:
        return intent, targets, tokens
    stations = ", ".join(f"{s.name}({s.kind}, 작업자 {s.workers}명, 앞 버퍼 {s.buffer}칸)" for s in session.line.stations)

    def ask(system, **kw):
        nonlocal tokens
        resp = client.chat.completions.create(model=MODEL, temperature=0, messages=[
            {"role": "system", "content": system}, {"role": "user", "content": f"공정 목록: {stations}\n요청: {goal}"}], **kw)
        tokens += resp.usage.total_tokens if resp.usage else 0
        return resp.choices[0].message

    try:
        intent = ask(INTENT_SYSTEM).content or intent
        got = json.loads(ask(TARGET_SYSTEM, tools=[TARGET_SPEC], parallel_tool_calls=False, tool_choice={
            "type": "function", "function": {"name": "report_targets"}}).tool_calls[0].function.arguments)
        lines = {s.name: s for s in session.line.stations}
        for t in got["targets"]:
            st = lines.get(t["station"])
            if st is None or (t["param"] == "buffer" and st is session.line.stations[0]):
                continue
            if st.name not in t["quote"] and st.kind not in t["quote"]:
                continue   # "버퍼만 조정해서"처럼 공정을 짚지 않은 말은 직접 지시로 보지 않는다
            if re.search(r"빠졌|빠져서|결원|고장|멈췄|멈춰", t["quote"]):
                continue   # 이미 일어난 일
            delta = int(t["value"]) - (getattr(st, t["param"]) if t["mode"] == "to" else 0)
            if not delta:
                continue
            if is_change:
                change, used = is_change(t["quote"], client)
                tokens += used
                if not change:
                    continue
            targets.append({"station": st.name, "param": t["param"], "delta": delta})
        kinds = {s.kind for s in session.line.stations}
        gone = [m for m in got["missing"] if m in KINDS and m not in kinds and m in goal]
        if gone:
            intent += f" 이 라인에는 {', '.join(gone)} 공정이 없어 그 부분은 실험할 수 없습니다."
    except Exception:  # 보고가 온전하지 않아도 실험은 한다
        pass
    return intent, targets, tokens


def _label(session, name: str) -> str:
    return f"{session.line.station(name).kind}({name})"


def _targets_text(session, targets: list[dict]) -> str:
    out = []
    for t in targets:
        now = getattr(session.line.station(t["station"]), t["param"])
        what, unit = ("작업자", "명") if t["param"] == "workers" else ("앞 버퍼", "칸")
        out.append(f"{_label(session, t['station'])} {what} {now}→{now + t['delta']}{unit}")
    return ", ".join(out)


def _blocked(session, t: dict) -> bool:
    c = session.conditions
    if t["param"] == "buffer":
        return not c.allow_buffer_change
    return not c.allow_worker_change or t["station"] in c.fixed_worker_stations


def plan_lines(session: ExperimentSession, targets: list[dict]) -> list[str]:
    """등록된 조건 안에서 실제로 시험할 순서."""
    c, stations = session.conditions, session.line.stations
    bn = session.base_kpi["bottleneck"]
    out = []
    todo = [t for t in targets if not _blocked(session, t)]
    if todo:
        out.append(f"말씀하신 변경({_targets_text(session, todo)})부터 시험합니다.")
        if session.constraints.no_headcount_increase and sum(t["delta"] for t in todo if t["param"] == "workers") > 0:
            out[-1] += " 총인원은 늘릴 수 없으니 다른 공정에서 옮겨 오는 방식으로 합니다."
    if c.allow_worker_change:
        free = [s for s in stations if s.name != bn and s.name not in c.fixed_worker_stations]
        donors = [s.name for s in free if s.workers >= 2]
        single = [s.name for s in free if s.workers < 2]
        if bn in c.fixed_worker_stations:
            out.append(f"병목인 {_label(session, bn)}의 인원은 고정이라 나머지 공정끼리의 인원 이동을 시험합니다.")
        elif donors:
            out.append(f"병목인 {_label(session, bn)}에 작업자를 1명씩 옮겨 봅니다. 보낼 수 있는 공정은 {', '.join(donors)}입니다."
                       + (f" 1명뿐인 공정({', '.join(single)})에서는 뺄 수 없습니다." if single else ""))
    if c.allow_buffer_change:
        out.append(f"{'그다음 ' if out else ''}{_label(session, bn)} 앞뒤 버퍼를 조정해 봅니다.")
    return out


def _donors(session, to: str) -> list[str]:
    fixed = session.conditions.fixed_worker_stations
    return [s.name for s in session.line.stations if s.name != to and s.name not in fixed and s.workers >= 2]


def run_rest_of_plan(session: ExperimentSession, targets: list[dict], on_run) -> int:
    """보고한 계획(plan_lines) 중 에이전트가 빼먹은 실험을 남은 예산 안에서 마저 한다. 한 실험 수를 돌려준다."""
    c, names, bn = session.conditions, [s.name for s in session.line.stations], session.base_kpi["bottleneck"]
    before = session.used

    def run(changes, why):
        if session.remaining > 0 and not session.find_same(changes):
            session.run_simulation(changes, why)
            on_run(session.runs[session.used])

    move = lambda a, b: [{"station": a, "param": "workers", "delta": -1}, {"station": b, "param": "workers", "delta": 1}]
    todo = [t for t in targets if not _blocked(session, t)]
    if len(todo) == 1 and todo[0]["param"] == "workers" and todo[0]["delta"] == 1 and session.constraints.no_headcount_increase:
        for d in _donors(session, todo[0]["station"]):
            run(move(d, todo[0]["station"]), "요청한 변경")
    elif todo:
        run(todo, "요청한 변경")
    if c.allow_worker_change and bn not in c.fixed_worker_stations:
        for d in _donors(session, bn):
            run(move(d, bn), f"병목 {bn}에 인원 이동")
    if c.allow_buffer_change:
        base = session.final_best()
        used = sum(max(0, b.buffer - a.buffer) for a, b in zip(session.line.stations, base.line.stations))
        room = min(x for x in (session.constraints.max_extra_buffer, c.max_buffer_increase) if x is not None) - used
        i = names.index(bn)
        for st in ([bn] if i else []) + names[i + 1:i + 2]:
            for n in sorted({min(2, room), room}):
                if n > 0:
                    run(base.changes + [{"station": st, "param": "buffer", "delta": n}], f"병목 {bn} 앞뒤 버퍼")
    return session.used - before


def read_goal_tp(goal: str) -> float | None:
    """'납기 60개', '시간당 60개'처럼 말한 목표 처리량(개/h). 하루·교대 단위로 말했으면 읽지 않는다. 안내에만 쓰고 판정에는 쓰지 않는다."""
    if re.search(r"하루|일일|오늘\s*안|교대|주당|한\s*달|월", goal):
        return None
    for m in re.finditer(r"(납기|처리량|생산량|산출량|목표|시간당)([^\d.!?\n]{0,12}?)(\d+(?:\.\d+)?)\s*(?:개|대)", goal):
        if not re.search(r"버퍼|작업자|인원|공정|칸", m[2]):
            return float(m[3])
    return None


def _goal_line(session, goal_tp: float, tp: float) -> str:
    gap = tp - goal_tp
    return (f"{goal_tp:g}개/h 달성 ({tp}개/h, {gap:.1f}개 여유)" if gap >= 0
            else f"{goal_tp:g}개/h 미달 ({tp}개/h, {-gap:.1f}개 부족)")


def closing_text(session: ExperimentSession, final, goal: str, stop: str, extra: int, outcome: str) -> str:
    """마지막에 한 번 보여 주는 정리: 끝난 이유, 최종안, 목표 달성 여부, 고른 이유."""
    if session.remaining <= 0:
        why = f"실험 예산 {session.budget}회를 모두 썼습니다."
    else:
        why = stop + (f" 그래서 계획에 남아 있던 {extra}개를 마저 시험하고 마쳤습니다." if extra else "")
        why += f" {session.budget}회는 꼭 채우는 횟수가 아니라 최대 횟수입니다."
    out = [f"**실험을 마쳤습니다** ({session.used}회 / 최대 {session.budget}회)", f"**끝난 이유:** {why}"]
    tp = final.kpi["throughput"]
    if final.run_id:
        out.append(f"**최종안:** #{final.run_id} {describe_changes(final.changes)} → {tp}개/h (현재보다 {final.delta_pct:+.1f}%)")
    else:
        out.append(f"**최종안:** 없음. 제약 안에서 현재({tp}개/h)보다 1% 넘게 좋아진 안을 찾지 못해 현재 상태를 유지합니다.")
    goal_tp = read_goal_tp(goal)
    if goal_tp:
        out.append(f"**목표:** {_goal_line(session, goal_tp, tp)}")
    if final.run_id:
        best = final is session.final_best()
        reason = "제약을 통과한 실험 중 처리량이 가장 높습니다." if best else "코드로 검사하지 못하는 말씀이 있어 에이전트가 고른 안을 그대로 따랐습니다."
        same = [f"#{r.run_id}" for r in session.runs.values() if r.run_id and r is not final and not r.violations
                and abs(r.kpi["throughput"] / tp - 1) * 100 <= TIE_PCT]
        if best and same:
            reason = (f"제약을 통과한 실험 중 처리량이 가장 높습니다. {', '.join(same)}도 처리량이 사실상 같지만, "
                      f"같은 결과라면 바꾸는 것이 적은 #{final.run_id}이 낫습니다.")
        out.append(f"**고른 이유:** {reason}")
    return "\n\n".join(out + ([outcome] if outcome else []))


def brief_text(session: ExperimentSession, intent: str, targets: list[dict], goal: str = "") -> str:
    checked = replace(session.conditions, other=())   # 코드로 검사하지 못하는 말은 '지킬 조건'과 나눠 보여 준다
    rules = [d.split(" (")[0] for d in session.constraints.describe()[:-1]] + checked.describe()
    out = [f"**이해한 요청:** {intent}", f"**지킬 조건:** {' / '.join(rules)}"]
    goal_tp = read_goal_tp(goal)
    if goal_tp:
        out.insert(1, f"**목표:** 처리량 {goal_tp:g}개/h 이상 (현재 {session.ref_tp}개/h)")
    if session.conditions.other:
        out.append(f"**참고할 말씀** (코드로 검사하지는 못해요): {' / '.join(session.conditions.other)}")
    clash = [t for t in targets if _blocked(session, t)]
    if clash:
        out.append(f"⚠ 말씀하신 변경({_targets_text(session, clash)})이 위 조건과 부딪쳐 시험하지 못합니다. "
                   "조건을 제가 잘못 읽었다면 조건을 나눠서 다시 말씀해 주세요.")
    out.append("**실험 계획** (최대 " + f"{session.budget}회)\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(plan_lines(session, targets), 1)))
    return "\n\n".join(out + ["바로 시작하겠습니다."])


def first_targets(session: ExperimentSession, targets: list[dict]) -> str:
    """직접 요청한 변경이 있으면, 보고한 계획대로 움직이도록 계획을 실험 루프에도 넘긴다."""
    todo = [t for t in targets if not _blocked(session, t)]
    if not todo:
        return ""
    return ("\n사용자에게 이미 보고한 실험 계획(이 순서대로 시험한다. 앞 단계가 모두 폐기돼도 멈추지 말고 마지막 단계까지 시험한 뒤 finish한다):\n"
            + "\n".join(f"{i}. {t}" for i, t in enumerate(plan_lines(session, targets), 1)))


def outcome_text(session: ExperimentSession, targets: list[dict], final) -> str:
    """요청한 변경이 최종안에 들어갔는지, 아니면 왜 빠졌는지."""
    if not targets:
        return ""
    diff = lambda run, t: getattr(run.line.station(t["station"]), t["param"]) - getattr(session.line.station(t["station"]), t["param"])
    met = lambda run: all(diff(run, t) * (1 if t["delta"] > 0 else -1) >= abs(t["delta"]) for t in targets)
    what = _targets_text(session, targets)
    if met(final):
        return f"요청하신 변경({what})은 최종안에 들어 있습니다."
    tried = [r for r in session.runs.values() if r.run_id and met(r)]
    if not tried:
        return f"요청하신 변경({what})을 그대로 적용한 실험은 하지 못했습니다."
    top = max(tried, key=lambda r: (not r.violations, "실행할 수 없는" not in explain(session, r), r.kpi["throughput"]))
    return (f"요청하신 변경({what})은 {len(tried)}번 시험했지만 최종안에 넣지 못했습니다. 그중 가장 나은 #{top.run_id} "
            f"'{describe_changes(top.changes)}'의 처리량이 {top.kpi['throughput']}개/h({top.delta_pct:+.1f}%)였고, 이유는 다음과 같습니다: {explain(session, top)}")
