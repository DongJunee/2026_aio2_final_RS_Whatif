"""실험 결과에 대한 대화. 질문이면 새 실험 없이 실험 기록만 근거로 답한다.

실험 루프(agent.py)와 평가 코드는 이 파일을 쓰지 않는다. 화면에서만 부른다.
"""
from __future__ import annotations

import json
import re

from .constraints import describe_changes
from .llm import MODEL, line_text
from .tools import NOISE_PCT, ExperimentSession, Run, explain

ROUTE_SYSTEM = """너는 생산 라인 개선 챗봇의 접수 담당이다. 사용자의 마지막 말이 둘 중 무엇인지 고른다.
- experiment: 라인을 개선하거나 바꿔 보라는 요청. 새 시뮬레이션이 필요하다.
  예: "처리량 올려줘", "용접 담당은 그대로 두고 생산량을 늘려줘", "P2 버퍼를 늘려서 다시 해봐", "용접을 3명으로 올려줘"
- talk: 이미 나온 결과·판정·제약·현재 라인에 대한 질문, 이의, 설명 요청, 인사, 사용법 질문. 새 시뮬레이션이 필요 없다.
  예: "왜 9번이 최종이야? 16번도 있잖아", "4번은 왜 폐기됐어?", "지금 병목이 어디야?", "16번이 더 좋은데?", "결과 요약해줘"
실험 번호를 들어 이유를 묻거나 따지는 말은 talk이다.
생산량을 올려 달라거나 개선안을 달라는 말이 들어 있으면, 현장 사정이나 조건 설명이 길게 붙어 있어도 experiment다.
"더 올릴 수 없어?"처럼 묻는 꼴이어도 더 나은 안을 바라는 말이면 experiment다."""

ROUTE_SPEC = {"type": "function", "function": {
    "name": "route", "strict": True, "description": "사용자의 마지막 말을 분류한다.",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["intent"],
                   "properties": {"intent": {"type": "string", "enum": ["experiment", "talk"]}}}}}

TALK_SYSTEM = f"""너는 스마트팩토리 What-if 에이전트다. 지금은 실험을 하지 않고 사용자와 대화한다.
- 아래 [기록]에 있는 사실과 숫자만 근거로 답한다. 기록에 없으면 없다고 말하고, 어떤 요청을 하면 실험해 볼 수 있는지 한 문장으로 알려 준다.
- 묻는 것에 바로 답한다. 실험 번호를 물으면 그 번호의 변경 내용, 처리량, 판정 이유를 구체적으로 말한다.
- 폐기 이유는 그 실험의 '이유'에 적힌 것만 말한다. 적히지 않은 이유(예: 납기 미달, 인원 증원)를 붙이지 않는다.
- 사용자가 요청한 변경을 왜 안 했냐고 물으면 '실험 뒤 보고'를 근거로 답한다. 시험한 것을 안 했다고 말하지 않는다.
- 하지 않은 실험을 왜 안 했냐고 물으면 안 했다고 먼저 말하고, 보내는 공정의 작업자 수 같은 라인 표의 사실로 가능한지 설명한다.
- 두 실험을 비교해 물으면 각각의 판정 이유를 모두 말한다. 처리량이 더 높은 안이 있었다면 숨기지 말고 인정한다.
- 판정 규칙: 제약이나 요청 조건을 어기면 폐기. 통과한 안은 그때까지의 채택안보다 처리량이 {NOISE_PCT:g}% 넘게 높아야 새로 채택되어 다음 실험의 출발점이 된다. 최종안은 통과한 모든 실험 중 처리량이 가장 높은 안이다(0.1% 이내로 같으면 덜 바꾸는 안). 단, 채택된 안이 하나도 없으면 현재 상태를 유지한다.
- '요청에서 등록한 조건'은 AI가 요청 문장을 읽고 등록한 것이라 잘못 읽었을 수 있다. 사용자의 원래 요청과 뜻이 다르면 잘못 읽었다고 인정하고, 조건을 분명하게 적어 다시 요청해 달라고 한다.
- 버퍼 한도, 인원 증원 불가, 납기 유지, 실험 예산은 화면 왼쪽 '제약'에서 사용자가 바꿀 수 있다. 네가 대신 바꾸거나 최종안을 바꿨다고 말하지 않는다.
- 한국어 존댓말로 2~5문장. 기록의 문장을 그대로 나열하지 말고 자연스럽게 설명한다."""


def record_text(session: ExperimentSession, final_id: int | None, goal: str = "", disruption: str | None = None,
                outcome: str = "") -> str:
    """대화의 근거로 쓰는 기록. 판정 이유는 LLM이 아니라 코드가 적는다."""
    k = session.base_kpi
    out = [line_text(session.line, disruption),
           f"현재 상태(실험 전): 처리량 {session.ref_tp}개/h, 병목 {k['bottleneck']}, 가동률 "
           + ", ".join(f"{s['name']} {s['utilization']:.0%}" for s in k["stations"]),
           "제약: " + " / ".join(session.constraints.describe()),
           "작업자가 1명뿐이라 다른 공정으로 보낼 수 없는 공정: "
           + (", ".join(s.name for s in session.line.stations if s.workers <= 1) or "없음")]
    if final_id is None:
        return "\n".join(out + ["아직 실험하지 않았다."])
    out.append(f"사용자의 원래 요청: {goal}")
    out.append("요청에서 등록한 조건: " + (" / ".join(session.conditions.describe()) or "없음"))
    out.append(f"실험 {session.used}회 (예산 {session.budget}회):")
    for r in session.runs.values():
        if r.run_id:
            out.append(f"- 실험 #{r.run_id}: {describe_changes(r.changes)} = {r.kpi['throughput']}개/h "
                       f"(현재 대비 {r.delta_pct:+.1f}%), 병목 {r.kpi['bottleneck']}, 판정 {r.verdict.split('(')[0]}. 이유: {explain(session, r)}")
    final = session.runs[final_id]
    out.append(_final_line(session, final))
    if outcome:
        out.append(f"실험 뒤 보고: {outcome}")
    higher = _higher(session, final)
    out.append("최종안보다 처리량이 높았지만 선택되지 않은 실험: "
               + (", ".join(f"#{r.run_id}({r.delta_pct:+.1f}%, {explain(session, r)})" for r in higher) or "없음"))
    return "\n".join(out)


def _final_line(session: ExperimentSession, final: Run) -> str:
    if not final.run_id:
        return f"최종안: 없음. 제약을 통과하면서 현재보다 {NOISE_PCT:g}% 넘게 좋아진 실험이 없어 현재 상태를 유지한다."
    why = ("제약을 통과한 실험 중 처리량이 가장 높아서(거의 같으면 덜 바꾸는 안)" if final is session.final_best()
           else "에이전트가 요청 조건을 보고 골라서")
    return (f"최종안: 실험 #{final.run_id} {describe_changes(final.changes)}, {final.kpi['throughput']}개/h "
            f"({final.delta_pct:+.1f}%). 고른 이유: {why}")


def _higher(session: ExperimentSession, final: Run) -> list[Run]:
    return sorted((r for r in session.runs.values() if r.kpi["throughput"] > final.kpi["throughput"]),
                  key=lambda r: -r.kpi["throughput"])


def wants_talk(text: str, client, history: list[tuple[str, str]] = (), has_result: bool = False) -> bool:
    """마지막 말이 질문·대화면 True, 새 실험 요청이면 False."""
    if client is None:   # 오프라인: 결과가 있을 때 묻는 말투만 대화로 본다
        return has_result and bool(re.search(r"왜|이유|\?|뭐야|어디|설명|요약|잖아|인데", text))
    msgs = [{"role": "system", "content": ROUTE_SYSTEM + ("" if has_result else "\n아직 실험 결과가 없다.")},
            *_history(history), {"role": "user", "content": text}]
    resp = client.chat.completions.create(
        model=MODEL, temperature=0, messages=msgs, tools=[ROUTE_SPEC], parallel_tool_calls=False,
        tool_choice={"type": "function", "function": {"name": "route"}})
    calls = resp.choices[0].message.tool_calls
    try:
        return json.loads(calls[0].function.arguments)["intent"] == "talk"
    except (TypeError, IndexError, KeyError, ValueError):
        return False


def facts_for(text: str, session: ExperimentSession, outcome: str = "", final_id: int | None = None) -> str:
    """질문에 나온 실험 번호와 공정 이동을 기록에서 찾아 질문 옆에 붙인다(엉뚱한 실험을 인용하지 않도록)."""
    names = {s.name: s for s in session.line.stations}
    for s in session.line.stations:
        text = re.sub(rf"{s.kind}(\s*공정)?(\s*\({s.name}\))?", s.name, text)
    out = [_final_line(session, session.runs[final_id])] if final_id is not None else []
    for n in dict.fromkeys(int(x) for m in re.findall(r"(?<!\d)(\d+)\s*번(?!\s*(?:만\s*(?:하|실험|돌)|밖에|하고))|#(\d+)", text) for x in m if x):
        r = session.runs.get(n)
        out.append(f"실험 #{n}: {describe_changes(r.changes)}, {r.kpi['throughput']}개/h({r.delta_pct:+.1f}%), {r.verdict.split('(')[0]}. {explain(session, r)}"
                   if r and n else f"실험 #{n}: 없음")
    for a, b in re.findall(r"(P\d)\s*에서\s*(P\d)", text):
        if a not in names or b not in names:
            continue
        hit = [r for r in session.runs.values() if {(c["station"], c["delta"]) for c in r.changes if c["param"] == "workers"} == {(a, -1), (b, 1)}]
        out += [f"{a}→{b} 1명 이동은 실험 #{r.run_id}에서 시험함: {r.delta_pct:+.1f}%, {r.verdict.split('(')[0]}. {explain(session, r)}" for r in hit]
        if not hit:
            out.append(f"{a}→{b} 1명 이동은 따로 시험하지 않았다. {a}의 작업자는 {names[a].workers}명"
                       + ("이라 뺄 수 없다." if names[a].workers <= 1 else "이다."))
    if outcome:
        out.append("실험 뒤 보고: " + outcome.replace("\n\n", " "))
    return "\n".join(f"- {x}" for x in out)


def answer(text: str, client, record: str, history: list[tuple[str, str]] = (),
           session: ExperimentSession | None = None, final_id: int | None = None, outcome: str = "") -> str:
    """기록만 보고 답한다. 도구를 주지 않으므로 시뮬레이션은 돌지 않는다."""
    if client is None:
        return _offline_answer(text, session, final_id)
    facts = facts_for(text, session, outcome, final_id) if session else ""
    msgs = [{"role": "system", "content": f"{TALK_SYSTEM}\n\n[기록]\n{record}"},
            *_history(history), {"role": "user", "content": text + (f"\n\n[이 질문에 해당하는 기록. 이 내용과 어긋나게 답하지 않는다]\n{facts}" if facts else "")}]
    resp = client.chat.completions.create(model=MODEL, temperature=0, messages=msgs)
    return resp.choices[0].message.content or "답을 만들지 못했어요. 다시 물어봐 주세요."


def _history(history, keep: int = 6) -> list[dict]:
    return [{"role": role, "content": t} for role, t in history if role in ("user", "assistant")][-keep:]


def _offline_answer(text: str, session: ExperimentSession, final_id: int) -> str:
    final = session.runs[final_id]
    ids = [int(n) for n in re.findall(r"(\d+)\s*번|#(\d+)", text) for n in n if n]
    runs = [session.runs[i] for i in dict.fromkeys(ids) if i in session.runs and i] or _higher(session, final)[:3]
    head = (f"최종안은 #{final_id} {describe_changes(final.changes)}({final.delta_pct:+.1f}%)입니다." if final_id
            else "제약 안에서 현재보다 나은 안을 찾지 못해 최종안이 없습니다.")
    return "\n\n".join(["(오프라인 모드) " + head]
                       + [f"#{r.run_id} {describe_changes(r.changes)} {r.delta_pct:+.1f}%: {r.verdict.split('(')[0]}. {explain(session, r)}"
                          for r in runs if r.run_id != final_id])
