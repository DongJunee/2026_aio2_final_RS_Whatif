"""에이전트 도구 4종: run_simulation, get_kpi, get_bottleneck, compare.

ExperimentSession 하나가 '현재 라인(장애 반영 상태) + 제약 + 실험 예산'을 들고 있고,
모든 실험은 같은 시드(공통 난수)로 돌려 안끼리 공정하게 비교한다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from sim.model import Line, simulate
from .constraints import Constraints, apply_changes, check, describe_changes

NOISE_PCT = 1.0  # 이 이하 변화는 '효과 미미'


@dataclass
class Run:
    run_id: int
    changes: list
    hypothesis: str
    line: Line
    kpi: dict
    violations: list
    delta_pct: float
    verdict: str = ""

    def summary(self) -> dict:
        return {
            "run_id": self.run_id,
            "changes": describe_changes(self.changes),
            "throughput": self.kpi["throughput"],
            "delta_pct_vs_current": round(self.delta_pct, 2),
            "bottleneck": self.kpi["bottleneck"],
            "constraint_ok": not self.violations,
            "violations": self.violations,
            "verdict": self.verdict,
        }


@dataclass
class ExperimentSession:
    line: Line                     # 실험 출발점(장애 반영된 현재 라인)
    constraints: Constraints
    budget: int = 20
    seed: int = 0
    runs: dict = field(default_factory=dict)
    best_id: int = 0

    def __post_init__(self):
        kpi = simulate(self.line, seed=self.seed)
        self.base_kpi = kpi
        self.ref_tp = kpi["throughput"]
        r0 = Run(0, [], "현재 상태(변경 없음)", self.line, kpi, [], 0.0, "기준")
        self.runs[0] = r0

    # ---- 내부 ----
    @property
    def used(self) -> int:
        return len(self.runs) - 1

    @property
    def remaining(self) -> int:
        return self.budget - self.used

    def best(self) -> Run:
        return self.runs[self.best_id]

    def evaluate(self, changes: list[dict], hypothesis: str = "", count: bool = True) -> Run:
        new, problems = apply_changes(self.line, changes)
        kpi = simulate(new, seed=self.seed)
        viol = check(self.line, new, kpi, self.constraints, self.ref_tp, problems)
        delta = (kpi["throughput"] / self.ref_tp - 1) * 100 if self.ref_tp else 0.0
        rid = len(self.runs) if count else -1
        run = Run(rid, changes, hypothesis, new, kpi, viol, delta)
        best = self.best()
        if viol:
            run.verdict = "폐기(제약 위반)"
        elif kpi["throughput"] > best.kpi["throughput"] * (1 + NOISE_PCT / 100):
            run.verdict = "채택"
        elif kpi["throughput"] < best.kpi["throughput"] * (1 - NOISE_PCT / 100):
            run.verdict = "폐기"
        else:
            run.verdict = "효과 미미"
        if count:
            self.runs[rid] = run
            if run.verdict == "채택":
                self.best_id = rid
        return run

    # ---- 도구 ----
    def run_simulation(self, changes: list[dict], hypothesis: str = "") -> dict:
        if self.remaining <= 0:
            return {"error": "실험 예산을 모두 사용했습니다. finish를 호출하세요."}
        run = self.evaluate(changes, hypothesis)
        return {**run.summary(), "remaining_budget": self.remaining}

    def get_kpi(self, run_id: int = 0) -> dict:
        r = self.runs.get(int(run_id))
        if not r:
            return {"error": f"run {run_id} 없음"}
        k = r.kpi
        return {"run_id": r.run_id, "throughput": k["throughput"], "avg_wait_sec": k["avg_wait"],
                "total_workers": k["total_workers"], "total_buffer": k["total_buffer"],
                "stations": k["stations"]}

    def get_bottleneck(self, run_id: int = 0) -> dict:
        r = self.runs.get(int(run_id))
        if not r:
            return {"error": f"run {run_id} 없음"}
        ranked = sorted(r.kpi["stations"], key=lambda s: -s["utilization"])
        return {"run_id": r.run_id, "bottleneck": r.kpi["bottleneck"],
                "ranking": [{"station": s["name"], "utilization": s["utilization"],
                             "blocked": s["blocked"], "starved": s["starved"],
                             "workers": s["workers"], "capacity_per_h": s["capacity_per_h"]} for s in ranked]}

    def compare(self, run_a: int, run_b: int) -> dict:
        a, b = self.runs.get(int(run_a)), self.runs.get(int(run_b))
        if not a or not b:
            return {"error": "run 없음"}
        return {"a": a.summary(), "b": b.summary(),
                "throughput_diff": round(b.kpi["throughput"] - a.kpi["throughput"], 2),
                "throughput_diff_pct": round((b.kpi["throughput"] / a.kpi["throughput"] - 1) * 100, 2)}

    def call(self, name: str, args: dict) -> dict:
        if name == "run_simulation":
            return self.run_simulation(args.get("changes", []), args.get("hypothesis", ""))
        if name == "get_kpi":
            return self.get_kpi(args.get("run_id", 0))
        if name == "get_bottleneck":
            return self.get_bottleneck(args.get("run_id", 0))
        if name == "compare":
            return self.compare(args.get("run_a", 0), args.get("run_b", 0))
        return {"error": f"알 수 없는 도구 {name}"}

    def log_rows(self) -> list[dict]:
        rows = []
        for r in self.runs.values():
            if r.run_id == 0:
                continue
            rows.append({"#": r.run_id, "가설": r.hypothesis, "변경": describe_changes(r.changes),
                         "처리량": r.kpi["throughput"], "결과": f"{r.delta_pct:+.1f}%",
                         "판정": r.verdict, "위반": "; ".join(r.violations)})
        return rows


CHANGE_SCHEMA = {
    "type": "array",
    "description": "변경 목록. 인원 이동은 두 공정에 delta -1, +1을 함께 넣는다.",
    "items": {
        "type": "object",
        "properties": {
            "station": {"type": "string", "description": "공정 이름, 예: P3"},
            "param": {"type": "string", "enum": ["workers", "buffer"]},
            "delta": {"type": "integer", "description": "현재 값 대비 증감"},
        },
        "required": ["station", "param", "delta"],
    },
}

TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "run_simulation",
        "description": "변경안을 현재 라인에 적용해 시뮬레이션한다(실험 예산 1 소모). 처리량, 현재 대비 변화율, 병목, 제약 통과 여부를 돌려준다.",
        "parameters": {"type": "object", "properties": {
            "hypothesis": {"type": "string", "description": "이 실험의 가설 한 줄"},
            "changes": CHANGE_SCHEMA}, "required": ["hypothesis", "changes"]}}},
    {"type": "function", "function": {
        "name": "get_kpi",
        "description": "실험(run_id)의 공정별 KPI(가동률, 블로킹, 기아, 처리능력)를 본다. run_id 0은 현재 상태.",
        "parameters": {"type": "object", "properties": {"run_id": {"type": "integer"}}, "required": ["run_id"]}}},
    {"type": "function", "function": {
        "name": "get_bottleneck",
        "description": "실험(run_id)의 병목 공정과 가동률 순위를 본다.",
        "parameters": {"type": "object", "properties": {"run_id": {"type": "integer"}}, "required": ["run_id"]}}},
    {"type": "function", "function": {
        "name": "compare",
        "description": "두 실험의 처리량과 제약 통과 여부를 비교한다.",
        "parameters": {"type": "object", "properties": {"run_a": {"type": "integer"}, "run_b": {"type": "integer"}},
                       "required": ["run_a", "run_b"]}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "실험을 끝내고 최종안을 고른다. 제약을 통과한 실험 중 가장 좋은 run_id를 고른다(개선이 없으면 0).",
        "parameters": {"type": "object", "properties": {
            "run_id": {"type": "integer"}, "report": {"type": "string", "description": "사용자에게 보낼 근거 리포트(한국어, 3~5문장)"}},
            "required": ["run_id", "report"]}}},
]


def to_json(x) -> str:
    return json.dumps(x, ensure_ascii=False)
