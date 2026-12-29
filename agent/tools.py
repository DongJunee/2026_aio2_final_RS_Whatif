"""에이전트 도구 6종: set_conditions, run_simulation, move_worker, get_kpi, get_bottleneck, compare.

ExperimentSession 하나가 '현재 라인(장애 반영 상태) + 제약 + 실험 예산'을 들고 있고,
모든 실험은 같은 시드(공통 난수)로 돌려 안끼리 공정하게 비교한다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from sim.model import Line, simulate
from .conditions import RequestConditions
from .constraints import Constraints, apply_changes, check, describe_changes

NOISE_PCT = 1.0  # 이 이하 변화는 '효과 미미'
TIE_PCT = 0.1    # 최종안을 고를 때 처리량이 이만큼 이내로 같으면 덜 바꾸는 안을 고른다


def merge_changes(changes: list[dict]) -> list[dict]:
    """같은 공정·변수의 증감을 합치고 0이 된 항목을 뺀다. delta가 없는 항목은 그대로 둔다."""
    acc: dict[tuple, int] = {}
    rest = []
    for c in changes or []:
        if c.get("delta") is None:
            rest.append(c)
            continue
        k = (c.get("station"), c.get("param"))
        acc[k] = acc.get(k, 0) + int(c["delta"])
    return [{"station": s, "param": p, "delta": d} for (s, p), d in acc.items() if d] + rest


def changes_key(changes: list[dict]) -> tuple:
    """순서와 표기에 상관없이 같은 변경안이면 같은 값."""
    return tuple(sorted(json.dumps(c, sort_keys=True, ensure_ascii=False) for c in merge_changes(changes)))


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


def explain(session: "ExperimentSession", run: Run) -> str:
    """화면에 보여 줄 판정 이유. 에이전트에게 돌려주는 도구 결과에는 넣지 않는다."""
    if run.violations:
        out = []
        for v in run.violations:
            m = re.match(r"(\S+) (workers|buffer)=(-?\d+): 허용 범위 (\d+)~(\d+) 밖", v)
            if m:   # 범위 밖 값은 한계값으로 바꿔 돌렸으므로 그 처리량은 실제로 얻을 수 있는 값이 아니다
                what, unit = ("작업자", "명") if m[2] == "workers" else ("앞 버퍼", "칸")
                out.append(f"{m[1]} {what}가 {m[3]}{unit}이 되어 실행할 수 없는 안(공정마다 {m[4]}~{m[5]}{unit}), 처리량은 참고값")
            elif v.startswith("버퍼 한도 초과"):
                out.append(v.replace("칸)", f"칸, 한도 +{session.constraints.max_extra_buffer}칸)"))
            elif v.startswith("인원 증원") and sum(c.get("delta") or 0 for c in run.changes if c.get("param") == "workers") <= 0 \
                    and any("workers=" in p for p in run.violations):
                continue   # 0명을 1명으로 되돌려 계산하느라 생긴 증원이라 이유로 보여 주지 않는다
            else:
                out.append(v)
        return "; ".join(out)
    if run.run_id == 0:
        return "기준"
    # 판정할 때의 최고안 = 이 실험 직전에 마지막으로 채택된 안
    prev = session.runs[max((r.run_id for r in session.runs.values()
                             if r.run_id < run.run_id and r.verdict == "채택"), default=0)]
    diff = (run.kpi["throughput"] / prev.kpi["throughput"] - 1) * 100 if prev.kpi["throughput"] else 0.0
    name = f"채택안 #{prev.run_id}" if prev.run_id else "현재 상태"
    if run.verdict == "채택":
        return f"제약 통과, {name}보다 {diff:+.1f}%"
    if run.verdict == "효과 미미" and abs(diff) <= TIE_PCT:
        return f"제약은 통과, {name}과 처리량이 같아 더 바꿀 이유가 없음"
    if run.verdict == "효과 미미":
        return f"제약은 통과, {name}보다 {diff:+.1f}% ({NOISE_PCT:g}% 넘게 높아야 채택)"
    return f"{name}보다 {diff:+.1f}%"


def verdict_text(session: "ExperimentSession", run: Run) -> str:
    return run.verdict if run.verdict == "채택" else f"{run.verdict.split('(')[0]}({explain(session, run)})"


@dataclass
class ExperimentSession:
    line: Line                     # 실험 출발점(장애 반영된 현재 라인)
    constraints: Constraints
    budget: int = 20
    seed: int = 0
    runs: dict = field(default_factory=dict)
    best_id: int = 0
    conditions: RequestConditions = field(default_factory=RequestConditions)  # 요청에서 읽은 조건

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

    def final_best(self) -> Run:
        """최종안: 채택된 안이 있으면, 제약과 조건을 통과한 모든 실험 중 처리량이 가장 높은 안(TIE_PCT 이내로 같으면 덜 바꾸는 안).
        1% 기준은 탐색 중 새 출발점을 정할 때만 쓴다. 채택이 하나도 없으면 현재 상태(1% 이내 차이는 개선으로 보지 않는다)."""
        if not self.best_id:
            return self.runs[0]
        ok = [r for r in self.runs.values() if not r.violations]
        top = max(r.kpi["throughput"] for r in ok)
        size = lambda r: sum(abs(b.workers - a.workers) + abs(b.buffer - a.buffer)
                             for a, b in zip(self.line.stations, r.line.stations))
        return min((r for r in ok if r.kpi["throughput"] >= top * (1 - TIE_PCT / 100)),
                   key=lambda r: (size(r), -r.kpi["throughput"]))

    def evaluate(self, changes: list[dict], hypothesis: str = "", count: bool = True) -> Run:
        new, problems = apply_changes(self.line, changes)
        kpi = simulate(new, seed=self.seed)
        viol = check(self.line, new, kpi, self.constraints, self.ref_tp, problems) + self.conditions.check(self.line, new)
        delta = (kpi["throughput"] / self.ref_tp - 1) * 100 if self.ref_tp else 0.0
        rid = len(self.runs) if count else -1
        run = Run(rid, changes, hypothesis, new, kpi, viol, delta)
        run.verdict = self._judge(run)
        if count:
            self.runs[rid] = run
            if run.verdict == "채택":
                self.best_id = rid
        return run

    def _judge(self, run: Run) -> str:
        best_tp, tp = self.best().kpi["throughput"], run.kpi["throughput"]
        if run.violations:
            return "폐기(제약 위반)"
        if tp > best_tp * (1 + NOISE_PCT / 100):
            return "채택"
        return "폐기" if tp < best_tp * (1 - NOISE_PCT / 100) else "효과 미미"

    def add_conditions(self, new: RequestConditions) -> None:
        """조건을 더한다(조이기만 가능). 이미 한 실험도 새 조건으로 다시 판정한다."""
        self.conditions = self.conditions.tighten(new)
        self.best_id = 0
        for r in self.runs.values():
            if r.run_id == 0:
                continue
            r.violations += [v for v in self.conditions.check(self.line, r.line) if v not in r.violations]
            r.verdict = self._judge(r)
            if r.verdict == "채택":
                self.best_id = r.run_id

    # ---- 도구 ----
    def set_conditions(self, conditions=None, strict: bool = True) -> dict:
        """요청에서 읽은 조건 목록을 등록한다. 잘못됐으면 아무것도 등록하지 않고 오류를 돌려준다.
        strict=False면 서로 겹치는 조건도 받아 가장 엄격한 쪽으로 적용한다."""
        names = [s.name for s in self.line.stations]
        new = RequestConditions()
        for c in conditions or []:
            kind, limit = c.get("type"), c.get("limit")
            if kind == "station_workers_fixed":
                st = c.get("stations") or []
                if not st or any(n not in names for n in st):
                    return {"error": f"{kind}: stations에 공정 이름이 필요합니다. 쓸 수 있는 이름: {', '.join(names)}"}
                one = RequestConditions(fixed_worker_stations=frozenset(st))
            elif kind == "all_workers_fixed":
                one = RequestConditions(allow_worker_change=False)
            elif kind == "all_buffers_fixed":
                one = RequestConditions(allow_buffer_change=False)
            elif kind in ("max_workers_moved", "max_buffer_increase"):
                if limit is None or int(limit) < (1 if strict else 0):
                    return {"error": f"{kind}: 한도를 숫자로 말한 구절일 때만 쓰고 limit에 1 이상을 적습니다. "
                                     "한도를 말하지 않았으면 이 항목을 빼고, 전혀 바꾸지 말라는 뜻이면 all_…_fixed를 쓰세요."}
                one = RequestConditions(**{kind: int(limit)})
            elif kind == "other":
                one = RequestConditions(other=(str(c.get("quote", "")),))
            else:
                return {"error": f"알 수 없는 조건 종류 {kind}"}
            new = new.tighten(one)
        if strict:
            if not new.allow_worker_change and not new.allow_buffer_change:
                return {"error": "all_workers_fixed와 all_buffers_fixed를 함께 넣으면 바꿀 수 있는 것이 없습니다. "
                                 "'~만 바꿔서'라고 한 쪽은 바꿔도 되는 쪽입니다. 요청을 다시 읽고 고치세요."}
            if not new.allow_worker_change and (new.fixed_worker_stations or new.max_workers_moved):
                return {"error": "all_workers_fixed가 공정별 고정이나 이동 한도와 함께 있습니다. 전체 고정이면 나머지가 필요 없고, "
                                 "일부 공정이나 인원수 한도만 말한 요청이면 all_workers_fixed가 아닙니다. 요청을 다시 읽고 하나만 남기세요."}
            if not new.allow_buffer_change and new.max_buffer_increase:
                return {"error": "all_buffers_fixed와 max_buffer_increase가 함께 있습니다. 한도만 말한 요청이면 "
                                 "all_buffers_fixed가 아닙니다. 요청을 다시 읽고 하나만 남기세요."}
        self.add_conditions(new)
        return {"ok": True, "conditions": self.conditions.describe()}

    def find_same(self, changes: list[dict]) -> Run | None:
        key = changes_key(changes)
        return next((r for r in self.runs.values() if changes_key(r.changes) == key), None)

    def run_simulation(self, changes: list[dict], hypothesis: str = "") -> dict:
        changes = merge_changes(changes)
        same = self.find_same(changes)
        if same:
            return {**same.summary(), "remaining_budget": self.remaining, "duplicate": True,
                    "note": f"이미 실험함(run {same.run_id}). 예산은 쓰지 않았습니다. 다른 안을 시험하세요."}
        if self.remaining <= 0:
            return {"error": "실험 예산을 모두 사용했습니다. finish를 호출하세요."}
        run = self.evaluate(changes, hypothesis)
        return {**run.summary(), "remaining_budget": self.remaining}

    def move_worker(self, from_station: str, to_station: str, hypothesis: str = "", base_run_id: int = 0) -> dict:
        """작업자 1명을 옮긴다. base_run_id 실험의 변경 위에 얹는다(0이면 현재 상태에서 시작)."""
        names = [s.name for s in self.line.stations]
        for n in (from_station, to_station):
            if n not in names:
                return {"error": f"없는 공정 {n}"}
        if from_station == to_station:
            return {"error": "보내는 공정과 받는 공정이 같습니다."}
        base = self.runs.get(int(base_run_id))
        if not base:
            return {"error": f"run {base_run_id} 없음"}
        move = [{"station": from_station, "param": "workers", "delta": -1},
                {"station": to_station, "param": "workers", "delta": 1}]
        return self.run_simulation(base.changes + move, hypothesis)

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
        if name == "set_conditions":
            return self.set_conditions(**args)
        if name == "run_simulation":
            return self.run_simulation(args.get("changes", []), args.get("hypothesis", ""))
        if name == "move_worker":
            return self.move_worker(args.get("from_station"), args.get("to_station"),
                                    args.get("hypothesis", ""), args.get("base_run_id", 0))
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

SET_CONDITIONS_SPEC = {"type": "function", "function": {
    "name": "set_conditions",
    "description": "요청에 적힌 조건을 등록한다. 등록한 조건은 코드가 모든 실험에서 검사하고, 나중에 느슨하게 바꿀 수 없다.",
    "strict": True,
    "parameters": {"type": "object", "additionalProperties": False, "required": ["conditions"], "properties": {
        "conditions": {
            "type": "array",
            "description": "요청에 적힌 조건마다 한 항목. 조건이 없으면 빈 배열",
            "items": {"type": "object", "additionalProperties": False, "required": ["quote", "type", "stations", "limit"],
                      "properties": {
                "quote": {"type": "string", "description": "이 조건이 적힌 구절을 요청에서 그대로 옮긴다"},
                "type": {"type": "string",
                         "enum": ["station_workers_fixed", "all_workers_fixed", "all_buffers_fixed",
                                  "max_workers_moved", "max_buffer_increase", "other"],
                         "description": "station_workers_fixed: 특정 공정의 작업자만 그대로. "
                                        "all_workers_fixed: 라인 전체에서 아무도 옮기지 않음. "
                                        "all_buffers_fixed: 버퍼를 전혀 바꾸지 않음. "
                                        "max_workers_moved: 옮기는 작업자 수에 한도. "
                                        "max_buffer_increase: 늘리는 버퍼 칸 수 합계에 한도. "
                                        "other: 위로 나타낼 수 없는 조건"},
                "stations": {"type": "array", "items": {"type": "string"},
                             "description": "station_workers_fixed일 때 공정 이름(예: P1). 그 밖에는 빈 배열"},
                "limit": {"type": ["integer", "null"], "description": "max_로 시작하는 종류일 때 한도 숫자. 그 밖에는 null"}}}}}}}}

# 조건 등록은 실험 전에 한 번만 한다. 실험 단계의 도구 목록(TOOL_SPECS)에는 넣지 않는다.
TOOL_SPECS = [
    {"type": "function", "function": {
        "name": "run_simulation",
        "description": "변경안을 현재 라인에 적용해 시뮬레이션한다(실험 예산 1 소모). 처리량, 현재 대비 변화율, 병목, 제약 통과 여부를 돌려준다.",
        "parameters": {"type": "object", "properties": {
            "hypothesis": {"type": "string", "description": "이 실험의 가설 한 줄"},
            "changes": CHANGE_SCHEMA}, "required": ["hypothesis", "changes"]}}},
    {"type": "function", "function": {
        "name": "move_worker",
        "description": "작업자 1명을 한 공정에서 다른 공정으로 옮겨 시뮬레이션한다(총 인원 유지, 실험 예산 1 소모). 결과 형식은 run_simulation과 같다.",
        "parameters": {"type": "object", "properties": {
            "hypothesis": {"type": "string", "description": "이 실험의 가설 한 줄"},
            "from_station": {"type": "string", "description": "작업자를 보내는 공정(작업자 2명 이상), 예: P3"},
            "to_station": {"type": "string", "description": "작업자를 받는 공정, 예: P3"},
            "base_run_id": {"type": "integer", "description": "이 실험의 변경 위에 이동을 얹는다. 0이면 현재 상태에서 시작"}},
            "required": ["hypothesis", "from_station", "to_station", "base_run_id"]}}},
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
