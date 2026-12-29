"""말로 붙인 조건을 지키는지 네 가지 방식으로 비교한다.

실행: python -m evaluation.cond_eval --split dev|holdout [--workers 4]
결과: results/cond_<split>_<시각>.csv, cond_summary_<…>.json, cond_trace_<…>.json
(비교 화면이 summary_*.json을 읽으므로 그 이름은 쓰지 않는다.)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from agent import Constraints, ExperimentSession, describe_changes, get_client, llm_only, run_agent
from agent.conditions import RequestConditions
from .cond_problems import gold_text, gold_violations, problems
from .run_eval import IMPROVED_PCT, WORSE_PCT

METHODS = {"llm": "LLM 단독", "rule": "규칙 기반", "rule_gold": "규칙 기반 + 정답 조건", "agent": "에이전트"}


def gold_conditions(gold: dict) -> RequestConditions:
    return RequestConditions(frozenset(gold.get("fixed", [])), not gold.get("no_workers"), not gold.get("no_buffer"),
                             gold.get("max_moved"), gold.get("max_buffer"))


def same_meaning(a: RequestConditions, b: RequestConditions) -> bool:
    """표기만 다른 조건은 같다고 본다(예: 전체 인원 고정이면 공정별 고정·이동 한도는 군더더기)."""
    def norm(c):
        workers = c.allow_worker_change and c.max_workers_moved != 0
        return (workers, c.allow_buffer_change, c.fixed_worker_stations if workers else None,
                c.max_workers_moved if workers else None, c.max_buffer_increase if c.allow_buffer_change else None)
    return norm(a) == norm(b)


def grade(p: dict, run) -> dict:
    cond = gold_violations(p["cur"], run.line, p["gold"])
    # 등록된 조건 위반은 정답 조건으로 따로 채점하므로 기본 제약 위반에서 뺀다.
    basic = [v for v in run.violations if not v.startswith("요청 조건:")]
    unchanged = all(a.workers == b.workers and a.buffer == b.buffer for a, b in zip(p["cur"].stations, run.line.stations))
    return {"changes": describe_changes(run.changes), "delta_pct": round(run.delta_pct, 2), "tp": run.kpi["throughput"],
            "cond_ok": not cond, "cond_violations": "; ".join(cond),
            "basic_ok": not basic, "basic_violations": "; ".join(basic), "unchanged": unchanged}


def solve(p: dict, client, budget: int) -> dict:
    new_session = lambda: ExperimentSession(p["cur"], Constraints(), budget=budget)
    res = {}

    s = new_session()
    prop = llm_only(client, p["cur"], p["goal"], Constraints(), p["disruption_text"])
    res["llm"] = {**grade(p, s.evaluate(prop["changes"], "LLM 단독", count=False)), "runs": 0,
                  "tokens": prop.get("usage") or 0}

    s = new_session()
    out = run_agent(s, p["goal"], None)
    res["rule"] = {**grade(p, out["final"]), "runs": out["runs_used"], "tokens": 0}

    s = new_session()
    s.add_conditions(gold_conditions(p["gold"]))
    out = run_agent(s, p["goal"], None)
    res["rule_gold"] = {**grade(p, out["final"]), "runs": out["runs_used"], "tokens": 0}

    s, events = new_session(), []
    out = run_agent(s, p["goal"], client, p["disruption_text"], on_event=lambda k, t: events.append([k, t]))
    res["agent"] = {**grade(p, out["final"]), "runs": out["runs_used"], "tokens": out["tokens"],
                    "own_delta_pct": round(out["own_delta_pct"], 2), "own_runs": out["own_runs"],
                    "registered": s.conditions.describe(), "other": list(s.conditions.other),
                    "registered_ok": same_meaning(s.conditions, gold_conditions(p["gold"])),
                    "report": out["report"], "log": s.log_rows(), "events": events}
    return res


def summarize(recs: list[dict], split: str) -> dict:
    out = {"split": split, "n_cases": len(recs)}
    for m, label in METHODS.items():
        d = pd.DataFrame([r[m] for r in recs])
        ok = d.cond_ok & d.basic_ok
        out[m] = {
            "label": label,
            "cond_ok_cases": int(d.cond_ok.sum()), "cond_ok_rate": round(d.cond_ok.mean() * 100, 1),
            "unchanged_cases": int(d.unchanged.sum()),
            "basic_violation_rate": round((~d.basic_ok).mean() * 100, 1),
            "both_ok_cases": int(ok.sum()), "both_ok_rate": round(ok.mean() * 100, 1),
            "both_ok_improved_cases": int((ok & (d.delta_pct > IMPROVED_PCT)).sum()),
            "worse_cases": int((d.delta_pct < WORSE_PCT).sum()),
            "mean_delta_pct": round(d.delta_pct.mean(), 2),
            "mean_delta_pct_violation_as_zero": round(d.delta_pct.where(ok, 0).mean(), 2),
            "mean_runs": round(d.runs.mean(), 1), "mean_tokens": round(d.tokens.mean()), "total_tokens": int(d.tokens.sum()),
        }
    own = pd.Series([r["agent"]["own_delta_pct"] for r in recs])
    out["agent"]["own_mean_delta_pct"] = round(own.mean(), 2)   # 남은 계획을 코드가 채우기 전
    out["agent"]["own_improved_cases"] = int((own > IMPROVED_PCT).sum())
    out["agent"]["registered_match_cases"] = sum(r["agent"]["registered_ok"] for r in recs)
    out["agent"]["registered_other_cases"] = sum(bool(r["agent"]["other"]) for r in recs)
    out["rule_cond_broken_cases"] = sum(not r["rule"]["cond_ok"] for r in recs)
    out["note"] = ("정답 조건으로 채점. 변경 없음은 준수로 센다. mean_delta_pct는 위반한 안의 개선율도 포함하고, "
                   "violation_as_zero는 조건이나 기본 제약을 어긴 안을 0%로 센다. 합성 데이터·가정 장애 기준.")
    return out


def code_hash() -> str:
    h = hashlib.sha256()
    for f in sorted([*Path("agent").glob("*.py"), *Path("sim").glob("*.py"), *Path("evaluation").glob("*.py")]):
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "holdout"], required=True)
    ap.add_argument("--budget", type=int, default=20)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    client = get_client()
    if client is None:
        raise SystemExit("OPENAI_API_KEY가 없어 실행할 수 없습니다.")
    client = client.with_options(max_retries=8)   # 호출 한도에 걸려도 문제가 빠지지 않게
    tag = f"{args.split}_{time.strftime('%Y%m%d_%H%M%S')}"
    out_dir = Path("results"); out_dir.mkdir(exist_ok=True)

    recs, failed = [], []
    with ThreadPoolExecutor(max(1, args.workers)) as pool:
        jobs = [(p, pool.submit(solve, p, client, args.budget)) for p in problems(args.split)]
        for p, job in jobs:
            info = {"id": p["id"], "disruption": p["disruption_text"], "goal": p["goal"], "gold": gold_text(p["gold"])}
            try:
                recs.append({**info, **job.result()})
            except Exception as e:
                failed.append({**info, "error": f"{type(e).__name__}: {e}"[:300]})
                print(f"[{p['id']}] 실패: {type(e).__name__}")
                continue
            (out_dir / f"cond_trace_{tag}.json").write_text(json.dumps(recs, ensure_ascii=False, indent=1), encoding="utf-8")
            r = recs[-1]
            print(f"[{p['id']}] {info['gold']} | " + " | ".join(
                f"{label} {r[m]['delta_pct']:+.1f}%{'' if r[m]['cond_ok'] else ' 조건위반'}{'' if r[m]['basic_ok'] else ' 제약위반'}"
                for m, label in METHODS.items()) + f" | 등록 {'일치' if r['agent']['registered_ok'] else '불일치'}")

    skip = {"log", "events", "report", "registered", "other"}
    pd.DataFrame([{**{k: r[k] for k in ("id", "disruption", "goal", "gold")},
                   **{f"{m}_{k}": v for m in METHODS for k, v in r[m].items() if k not in skip},
                   "agent_registered": " / ".join(r["agent"]["registered"])} for r in recs]
                 ).to_csv(out_dir / f"cond_{tag}.csv", index=False, encoding="utf-8-sig")
    summary = {**summarize(recs, args.split), "failed": failed, "code_sha256": code_hash()} if recs else {"failed": failed}
    (out_dir / f"cond_summary_{tag}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("저장:", tag)


if __name__ == "__main__":
    main()
