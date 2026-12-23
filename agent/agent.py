"""가설-검증 에이전트 루프 (조건 C+D: 시뮬레이션 도구 + 가설-검증 반복 + 제약 필터)."""
from __future__ import annotations

import json
import time
from typing import Callable

from .constraints import describe_changes
from .llm import MODEL, line_text
from .tools import SET_CONDITIONS_SPEC, TOOL_SPECS, ExperimentSession, to_json

MAX_STALLED = 3  # 새 실험 없이 이만큼 연속으로 실험을 요청하면(중복·오류) 끝낸다

SYSTEM = """너는 스마트팩토리 What-if 에이전트다. 추측하지 말고 가상 라인(시뮬레이터)에서 실험해 검증된 안만 보고한다.

절차:
1. get_bottleneck(0)으로 현재 병목과 가동률, 블로킹/기아를 본다.
2. 개선 가설을 세우고 실험한다. 한 번에 한 가지 생각을 시험한다.
   - 인원 이동을 먼저 시험한다: move_worker로 가동률이 낮고 작업자가 2명 이상인 공정에서 병목 공정으로 1명을 옮긴다. 효과가 없으면 보내는 공정을 바꿔 본다.
   - 버퍼 조정은 그다음에 run_simulation으로 시험한다: 병목 앞/뒤 버퍼 증감 (병목 앞 버퍼는 병목 공정의 buffer, 병목 뒤 버퍼는 다음 공정의 buffer)
3. 결과를 보고 채택/폐기를 판단해 다음 가설을 정한다. 채택된 안이 나오면 그 run_id로 get_bottleneck을 불러 새 병목을 보고, move_worker의 base_run_id에 그 run_id를 넣어 이어서 개선한다.
4. run_simulation의 changes는 항상 '현재 상태(run 0)' 대비 전체 변경을 적는다. 좋은 안에 추가 변경을 얹을 땐 이전 변경을 포함해서 적는다. 이미 한 실험은 반복하지 않는다.
5. 제약을 어긴 안은 고를 수 없다. 개선이 더 나오지 않거나 예산이 2회 이하로 남으면 finish를 호출한다.
바꿀 수 있는 변수는 작업자 수와 버퍼뿐이다. 모든 답은 한국어로, 짧게."""

READ_SYSTEM = """너는 생산 라인 개선 요청을 읽고, 요청한 사람이 지키라고 한 조건을 set_conditions로 등록한다.
- 요청에 실제로 적힌 조건만 등록한다. 짐작으로 더하지 않는다.
- 처리량(생산량) 개선, 납기 유지, 인원 증원 금지(총원 유지)는 시스템이 늘 검사하는 기본 사항이라 등록하지 않는다. '증원 금지'는 '이동 금지'가 아니다.
- 목표를 말한 부분("처리량을 올려 달라" 등)은 조건이 아니다.
- 한 요청에 조건이 여러 개면 모두 등록하되, 구절 하나는 가장 잘 맞는 종류 하나로만 등록한다.
- 공정을 종류로 부르면 공정 목록에서 이름을 찾아 적는다."""


def run_agent(session: ExperimentSession, goal: str, client, disruption: str | None = None,
              on_event: Callable[[str, str], None] | None = None, max_steps: int = 45) -> dict:
    emit = on_event or (lambda kind, text: None)
    t0 = time.time()
    if client is None:
        out = _mock_agent(session, emit)
    else:
        out = _llm_agent(session, goal, client, disruption, emit, max_steps)
    # 제약 필터: 고른 안이 위반이거나 더 좋은 안이 있으면, 제약과 등록된 조건을 통과한 안 중 최고로 바꾼다.
    # 코드로 검사하지 못하는 조건이 있으면 처리량만 보고 바꾸지 않고 에이전트의 선택을 따른다.
    chosen = session.runs.get(out.get("run_id", 0)) or session.runs[0]
    better = chosen.kpi["throughput"] < session.best().kpi["throughput"] and not session.conditions.other
    if chosen.violations or better:
        if chosen.run_id != session.best_id:
            emit("system", f"제약 필터: 실험 #{chosen.run_id} 대신 제약을 통과한 최고안 #{session.best_id}을 최종안으로 바꿨습니다.")
        chosen = session.best()
    out.update(final=chosen, run_id=chosen.run_id, runs_used=session.used, seconds=round(time.time() - t0, 1))
    return out


def _read_conditions(session, goal, client, emit, tries: int = 3) -> int:
    """요청에서 조건을 읽어 등록한다(실험 전 1회). 쓴 토큰 수를 돌려준다."""
    stations = ", ".join(f"{s.name}({s.kind})" for s in session.line.stations)
    msgs = [{"role": "system", "content": READ_SYSTEM},
            {"role": "user", "content": f"공정 목록: {stations}\n요청: {goal}"}]
    tokens = 0
    for k in range(tries):
        resp = client.chat.completions.create(
            model=MODEL, temperature=0, messages=msgs, tools=[SET_CONDITIONS_SPEC], parallel_tool_calls=False,
            tool_choice={"type": "function", "function": {"name": "set_conditions"}})
        tokens += resp.usage.total_tokens if resp.usage else 0
        m = resp.choices[0].message
        if not m.tool_calls:
            continue
        tc = m.tool_calls[0]
        try:
            # 겹치는 조건은 다시 읽게 하고, 마지막까지 겹치면 가장 엄격하게 적용한다.
            result = session.set_conditions(json.loads(tc.function.arguments)["conditions"], strict=k < tries - 1)
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            result = {"error": f"형식 오류: {e}"}
        if result.get("ok"):
            if session.conditions:
                emit("tool", "요청 조건 등록: " + " / ".join(session.conditions.describe()))
            return tokens
        msgs += [m.model_dump(exclude_none=True),
                 {"role": "tool", "tool_call_id": tc.id, "content": to_json(result)}]
    emit("system", "요청에서 조건을 읽지 못했습니다. 기본 제약만 검사하므로 결과가 요청과 맞는지 확인하세요.")
    return tokens


def _llm_agent(session, goal, client, disruption, emit, max_steps) -> dict:
    tokens = _read_conditions(session, goal, client, emit)
    user = (f"{line_text(session.line, disruption)}\n\n현재 처리량(run 0): {session.ref_tp}개/h, "
            f"병목: {session.base_kpi['bottleneck']}\n요청: {goal}\n제약:\n- "
            + "\n- ".join(session.constraints.describe())
            + ("\n요청에서 등록한 조건(어긴 실험은 폐기된다. 이 조건 안에서만 가설을 세운다):\n- "
               + "\n- ".join(session.conditions.describe()) if session.conditions else "")
            + f"\n실험 예산: {session.budget}회")
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    report = ""
    finish_id = None
    stalled = 0
    for _ in range(max_steps):
        resp = client.chat.completions.create(model=MODEL, temperature=0.2, messages=msgs,
                                              tools=TOOL_SPECS, parallel_tool_calls=False)
        tokens += resp.usage.total_tokens if resp.usage else 0
        m = resp.choices[0].message
        msgs.append(m.model_dump(exclude_none=True))
        if m.content:
            emit("assistant", m.content)
        if not m.tool_calls:
            if session.remaining > 0 and finish_id is None:
                msgs.append({"role": "user", "content": "실험을 계속하거나 finish 도구로 최종안을 골라 주세요."})
                continue
            break
        for tc in m.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            name = tc.function.name
            if name == "finish":
                finish_id = int(args.get("run_id", 0))
                report = args.get("report", "")
                result = {"ok": True}
            else:
                result = session.call(name, args)
                if name in ("run_simulation", "move_worker"):
                    stalled = stalled + 1 if result.get("duplicate") or "error" in result else 0
                if result.get("duplicate"):
                    emit("tool", f"이미 한 실험 #{result['run_id']}: {result['changes']} (예산 미사용)")
                elif name in ("run_simulation", "move_worker") and "run_id" in result:
                    emit("tool", f"실험 {result['run_id']}/{session.budget}: {args.get('hypothesis', '')} → "
                                 f"{result['changes']} = {result['throughput']}개/h ({result['delta_pct_vs_current']:+.1f}%) · {result['verdict']}")
                else:
                    emit("tool", f"{name}({to_json(args)})")
            msgs.append({"role": "tool", "tool_call_id": tc.id, "content": to_json(result)})
        if finish_id is not None:
            break
        if stalled >= MAX_STALLED:
            emit("system", f"새 실험 없이 {stalled}회 연속 요청해 실험을 끝냅니다.")
            break
    if finish_id is None:
        b = session.best()
        finish_id = b.run_id
        report = (f"{session.used}회 실험에서 제약을 통과한 안 중 '{describe_changes(b.changes)}'이 처리량 "
                  f"{b.kpi['throughput']}개/h({b.delta_pct:+.1f}%)로 가장 좋았습니다." if b.run_id
                  else f"{session.used}회 실험에서 제약 안에서 현재보다 나은 안을 찾지 못했습니다.")
    if report:
        emit("assistant", report)
    return {"run_id": finish_id, "report": report, "tokens": tokens}


def _mock_agent(session: ExperimentSession, emit) -> dict:
    """오프라인 대용: 병목 기준 탐욕 탐색(LLM 없이 같은 도구만 사용)."""
    emit("assistant", f"(오프라인 모드) 현재 병목은 {session.base_kpi['bottleneck']}입니다. 인원 재배치·버퍼 가설을 차례로 실험합니다.")
    names = [s.name for s in session.line.stations]
    tried: set = set()
    improved = True
    while improved and session.remaining > 0:
        improved = False
        best = session.best()
        base_changes = list(best.changes)
        bn = best.kpi["bottleneck"]
        i = names.index(bn)
        stations = {s["name"]: s for s in best.kpi["stations"]}
        cands = []
        donors = sorted([n for n in names if n != bn and best.line.station(n).workers > 1],
                        key=lambda n: stations[n]["utilization"])
        for d in donors[:2]:
            cands.append((f"{d}→{bn} 인원 1명 이동", [{"station": d, "param": "workers", "delta": -1},
                                                     {"station": bn, "param": "workers", "delta": 1}]))
        if i > 0:
            cands.append((f"{bn} 앞 버퍼 +2", [{"station": bn, "param": "buffer", "delta": 2}]))
        if i < len(names) - 1:
            cands.append((f"{bn} 뒤 버퍼 +2", [{"station": names[i + 1], "param": "buffer", "delta": 2}]))
        for hyp, ch in cands:
            if session.remaining <= 0:
                break
            merged = _merge(base_changes, ch)
            key = tuple(sorted((c["station"], c["param"], c["delta"]) for c in merged))
            if key in tried or not merged:
                continue
            tried.add(key)
            r = session.evaluate(merged, hyp)
            emit("tool", f"실험 {r.run_id}/{session.budget}: {hyp} → {describe_changes(r.changes)} = "
                         f"{r.kpi['throughput']}개/h ({r.delta_pct:+.1f}%) · {r.verdict}")
            if r.verdict == "채택":
                improved = True
                break
    b = session.best()
    report = (f"(오프라인 모드) {session.used}회 실험 끝에 '{describe_changes(b.changes)}' 안이 "
              f"처리량 {b.kpi['throughput']}개/h({b.delta_pct:+.1f}%)로 가장 좋았고 제약을 통과했습니다."
              if b.run_id else "(오프라인 모드) 제약 안에서 현재보다 나은 안을 찾지 못했습니다.")
    emit("assistant", report)
    return {"run_id": b.run_id, "report": report, "tokens": 0}


def _merge(base: list[dict], extra: list[dict]) -> list[dict]:
    acc: dict[tuple, int] = {}
    for c in base + extra:
        k = (c["station"], c["param"])
        acc[k] = acc.get(k, 0) + int(c.get("delta", 0))
    return [{"station": s, "param": p, "delta": d} for (s, p), d in acc.items() if d]
