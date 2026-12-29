"""평가 시험지: 라인 N개 × 장애 1건씩, 3조건 비교.

실행: python -m evaluation.run_eval --n 50
결과: results/eval_<모드>_<시각>.csv, results/summary_<...>.json
"""
from __future__ import annotations

import argparse
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from agent import Constraints, ExperimentSession, get_client, mode_label, run_agent
from sim import apply_disruption, generate_line
from .compare import run_scenario

GOAL = "납기는 유지하고 인원 증원 없이 처리량을 올려줘"
WORSE_PCT = -1.0   # 이보다 나쁘면 '악화'
IMPROVED_PCT = 1.0  # 제약을 지키며 이보다 좋으면 '개선'


def make_disruption(line, k: int) -> dict:
    rng = random.Random(10_000 + k)
    kind = ["absence", "slowdown"][k % 2]
    cands = [s.name for s in line.stations if kind != "absence" or s.workers >= 2] or [line.stations[0].name]
    return {"kind": kind, "station": rng.choice(cands), "params": {}}


def rule_search(line, dis: dict, budget: int) -> dict:
    """비교 기준: LLM 없이 병목 기준 탐욕 탐색(오프라인 모드와 같은 코드)을 같은 문제에 돌린다."""
    cur = apply_disruption(line, dis["kind"], dis["station"], **dis["params"])
    return run_agent(ExperimentSession(cur, Constraints(), budget=budget), GOAL, None)


def run_case(line, dis: dict, client, budget: int) -> tuple[dict, dict]:
    return run_scenario(line, dis, GOAL, Constraints(), client, budget=budget), rule_search(line, dis, budget)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--budget", type=int, default=20)
    ap.add_argument("--offline", action="store_true", help="LLM 없이 규칙 기반으로 실행")
    ap.add_argument("--workers", type=int, default=1, help="동시에 풀 문제 수(문제와 장애 배정은 그대로)")
    args = ap.parse_args()

    client = None if args.offline else get_client()
    mode = "openai" if client else "offline"
    print("모드:", mode_label(client))
    out_dir = Path("results"); out_dir.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    recs = []
    pool = ThreadPoolExecutor(max(1, args.workers))
    jobs = []
    for k in range(args.n):
        line = generate_line(args.start + k)
        jobs.append((line, pool.submit(run_case, line, make_disruption(line, k), client, args.budget)))
    for line, job in jobs:
        try:
            r, rule = job.result()
        except Exception as e:  # 한 건 실패가 전체를 멈추지 않게
            print(f"[{line.line_id}] 실패: {e}")
            continue
        rec = {
            "line_id": r["line_id"], "n_stations": len(line.stations), "disruption": r["disruption"],
            "normal_tp": r["normal_tp"], "disrupted_tp": r["disrupted_tp"],
            "llm_tp": r["llm_only"]["tp"], "llm_delta_pct": round(r["llm_only"]["delta_pct"], 2),
            "llm_violation": bool(r["llm_only"]["violations"]), "llm_violations": "; ".join(r["llm_only"]["violations"]),
            "agent_tp": r["agent"]["tp"], "agent_delta_pct": round(r["agent"]["delta_pct"], 2),
            "agent_violation": bool(r["agent"]["violations"]), "agent_runs": r["agent"]["runs_used"],
            "agent_tokens": r["agent"]["tokens"], "agent_sec": r["agent"]["seconds"],
            "agent_own_delta_pct": round(r["agent"]["own_delta_pct"], 2), "agent_own_runs": r["agent"]["own_runs"],
            "rule_tp": rule["final"].kpi["throughput"], "rule_delta_pct": round(rule["final"].delta_pct, 2),
            "rule_violation": bool(rule["final"].violations), "rule_runs": rule["runs_used"],
        }
        recs.append(rec)
        print(f"[{rec['line_id']}] {rec['disruption']}: 방치 {rec['disrupted_tp']:.1f} | "
              f"LLM {rec['llm_delta_pct']:+.1f}%{' 위반' if rec['llm_violation'] else ''} | "
              f"에이전트 {rec['agent_delta_pct']:+.1f}% ({rec['agent_runs']}회) | "
              f"규칙 {rec['rule_delta_pct']:+.1f}% ({rec['rule_runs']}회)")

    df = pd.DataFrame(recs)
    csv = out_dir / f"eval_{mode}_{stamp}.csv"
    df.to_csv(csv, index=False, encoding="utf-8-sig")
    summary = summarize(df, mode)
    (out_dir / f"summary_{mode}_{stamp}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("저장:", csv)


def summarize(df: pd.DataFrame, mode: str) -> dict:
    n = len(df)
    if not n:
        return {"mode": mode, "n": 0}
    llm_bad = (df.llm_delta_pct < WORSE_PCT)
    improved = lambda p: int(((df[f"{p}_delta_pct"] > IMPROVED_PCT) & ~df[f"{p}_violation"]).sum())
    return {
        "mode": mode, "n_cases": n,
        "llm_only": {
            "worse_rate": round(llm_bad.mean() * 100, 1),
            "violation_rate": round(df.llm_violation.mean() * 100, 1),
            "worse_or_violation_rate": round((llm_bad | df.llm_violation).mean() * 100, 1),
            "mean_delta_pct": round(df.llm_delta_pct.mean(), 2),
            "improved_cases": improved("llm"),
        },
        "agent": {
            "worse_rate": round((df.agent_delta_pct < WORSE_PCT).mean() * 100, 1),
            "violation_rate": round(df.agent_violation.mean() * 100, 1),
            "mean_delta_pct": round(df.agent_delta_pct.mean(), 2),
            "mean_runs": round(df.agent_runs.mean(), 1),
            "mean_tokens": round(df.agent_tokens.mean(), 0),
            "improved_cases": improved("agent"),
            "own_mean_delta_pct": round(df.agent_own_delta_pct.mean(), 2),   # 남은 계획을 코드가 채우기 전
            "own_improved_cases": int((df.agent_own_delta_pct > IMPROVED_PCT).sum()),
            "own_mean_runs": round(df.agent_own_runs.mean(), 1),
        },
        "rule_based": {
            "worse_rate": round((df.rule_delta_pct < WORSE_PCT).mean() * 100, 1),
            "violation_rate": round(df.rule_violation.mean() * 100, 1),
            "mean_delta_pct": round(df.rule_delta_pct.mean(), 2),
            "mean_runs": round(df.rule_runs.mean(), 1),
            "improved_cases": improved("rule"),
        },
        "note": f"악화 = 장애 방치 대비 처리량 {WORSE_PCT}% 미만. 개선(improved_cases) = 제약을 지키며 {IMPROVED_PCT}% 초과. 합성 데이터·가정 장애 시나리오 기준.",
    }


if __name__ == "__main__":
    main()
