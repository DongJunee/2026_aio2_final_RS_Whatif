"""한 시나리오(라인+장애)에서 3조건을 같은 시드로 비교한다.
기준(정상) / 장애 방치 / LLM 단독(미검증) / 에이전트(시뮬레이션 검증)."""
from __future__ import annotations

from agent import Constraints, ExperimentSession, llm_only, run_agent, describe_changes
from sim import Line, apply_disruption, describe, simulate


def run_scenario(line: Line, disruption: dict | None, goal: str, cons: Constraints, client,
                 budget: int = 20, seed: int = 0, on_event=None, brief: bool = False) -> dict:
    normal = simulate(line, seed=seed)
    if disruption:
        cur = apply_disruption(line, disruption["kind"], disruption["station"], **disruption.get("params", {}))
        d_text = describe(disruption["kind"], disruption["station"], **disruption.get("params", {}))
    else:
        cur, d_text = line, None
    session = ExperimentSession(cur, cons, budget=budget, seed=seed)

    # 조건 A: LLM 단독(시뮬레이션 없이 1회 제안) → 사후에 같은 시뮬레이터로 채점(실험 횟수에 포함 안 함)
    base = llm_only(client, cur, goal, cons, d_text)
    a_run = session.evaluate(base.get("changes", []), "LLM 단독 제안", count=False)

    # 조건 C+D: 에이전트
    ag = run_agent(session, goal, client, d_text, on_event=on_event, brief=brief)
    final = ag["final"]

    ref = session.ref_tp
    pct = lambda tp: (tp / ref - 1) * 100 if ref else 0.0
    rows = [
        {"안": "기준 (장애 전, 변경 없음)", "처리량": normal["throughput"], "개선율(%)": round(pct(normal["throughput"]), 1),
         "제약": "-", "실험 횟수": "-", "변경": "-"},
        {"안": "장애 방치 (이대로 두면)", "처리량": ref, "개선율(%)": 0.0, "제약": "-", "실험 횟수": "-",
         "변경": d_text or "장애 없음"},
        {"안": "LLM 단독 제안 (미검증)", "처리량": a_run.kpi["throughput"], "개선율(%)": round(a_run.delta_pct, 1),
         "제약": "통과" if not a_run.violations else "위반: " + "; ".join(a_run.violations), "실험 횟수": 0,
         "변경": describe_changes(base.get("changes", []))},
        {"안": "에이전트 안 (시뮬레이션 검증)", "처리량": final.kpi["throughput"], "개선율(%)": round(final.delta_pct, 1),
         "제약": "통과" if not final.violations else "위반: " + "; ".join(final.violations),
         "실험 횟수": session.used, "변경": describe_changes(final.changes)},
    ]
    return {
        "line_id": line.line_id, "disruption": d_text, "rows": rows,
        "normal_tp": normal["throughput"], "disrupted_tp": ref,
        "llm_only": {"tp": a_run.kpi["throughput"], "delta_pct": a_run.delta_pct, "violations": a_run.violations,
                     "changes": base.get("changes", []), "reasoning": base.get("reasoning", "")},
        "agent": {"run_id": final.run_id, "tp": final.kpi["throughput"], "delta_pct": final.delta_pct, "violations": final.violations,
                  "changes": final.changes, "runs_used": session.used, "report": ag.get("report", ""), "closing": ag.get("closing", ""),
                  "tokens": ag.get("tokens", 0), "own_delta_pct": ag["own_delta_pct"], "own_runs": ag["own_runs"], "seconds": ag.get("seconds")},
        "session": session,
    }
