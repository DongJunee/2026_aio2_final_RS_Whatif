import json
import random
from types import SimpleNamespace as NS

from agent import Constraints, ExperimentSession, apply_changes, run_agent
from agent.agent import SYSTEM
from agent.conditions import RequestConditions as RC
from agent.tools import SET_CONDITIONS_SPEC, TOOL_SPECS
from evaluation.cond_eval import gold_conditions, same_meaning
from evaluation.cond_problems import gold_violations, problems
from sim import generate_line

LINE = generate_line(1)
W = lambda st, d: {"station": st, "param": "workers", "delta": d}
B = lambda st, d: {"station": st, "param": "buffer", "delta": d}
FIX = lambda st: {"type": "station_workers_fixed", "stations": [st]}
MAX = lambda n: {"type": "max_workers_moved", "limit": n}
NOWRK, NOBUF = {"type": "all_workers_fixed"}, {"type": "all_buffers_fixed"}


def viol(cond, *changes):
    return cond.check(LINE, apply_changes(LINE, list(changes))[0])


def test_each_condition():
    two = next(s.name for s in LINE.stations if s.workers >= 2)
    other = next(s.name for s in LINE.stations if s.name != two)
    move = (W(two, -1), W(other, 1))
    assert viol(RC(frozenset([two])), *move) and viol(RC(frozenset([other])), *move)
    assert not viol(RC(frozenset([two])), B("P2", 1))
    assert viol(RC(allow_worker_change=False), *move) and not viol(RC(allow_worker_change=False), B("P2", 1))
    assert viol(RC(allow_buffer_change=False), B("P2", -1)) and not viol(RC(allow_buffer_change=False), *move)
    assert not viol(RC(max_workers_moved=1), *move) and viol(RC(max_workers_moved=0), *move)
    assert not viol(RC(max_buffer_increase=2), B("P2", 1), B("P3", 1))
    assert viol(RC(max_buffer_increase=2), B("P2", 3), B("P3", -1))   # 줄인 만큼 빼 주지 않는다


def test_conditions_only_tighten():
    s = ExperimentSession(LINE, Constraints())
    s.set_conditions([FIX("P1"), NOBUF, MAX(1)])
    s.set_conditions([MAX(5)])
    s.set_conditions([])
    assert s.conditions == RC(frozenset(["P1"]), True, False, 1, None)


def test_unknown_station_registers_nothing():
    s = ExperimentSession(LINE, Constraints())
    assert "error" in s.set_conditions([NOBUF, FIX("P99")])
    assert not s.conditions


def test_overlapping_conditions_are_reread_then_applied_strictly():
    s = ExperimentSession(LINE, Constraints())
    assert "error" in s.set_conditions([NOWRK, NOBUF])
    assert "error" in s.set_conditions([NOWRK, FIX("P1")]) and not s.conditions
    c = FakeClient(("set_conditions", {"conditions": [NOWRK, MAX(1)]}), ("set_conditions", {"conditions": [MAX(1)]}),
                   ("finish", {"run_id": 0, "report": "r"}))
    run_agent(s, "g", c)
    assert s.conditions == RC(max_workers_moved=1)
    s = ExperimentSession(LINE, Constraints())
    assert s.set_conditions([NOWRK, MAX(1)], strict=False)["ok"] and not s.conditions.allow_worker_change


def test_limit_needs_a_real_number():
    s = ExperimentSession(LINE, Constraints())
    assert "error" in s.set_conditions([MAX(None)]) and "error" in s.set_conditions([MAX(0)]) and not s.conditions


def test_registering_rejudges_past_runs():
    s = ExperimentSession(LINE, Constraints(), budget=20)
    out = run_agent(s, "", None)
    assert out["run_id"] != 0
    s.set_conditions([NOWRK, NOBUF], strict=False)
    assert s.best_id == 0 and all(r.violations for r in s.runs.values() if r.run_id)


def test_agent_checker_agrees_with_grader():
    rng = random.Random(0)
    for p in problems("dev") + problems("holdout"):
        for _ in range(100):
            ch = [rng.choice([W, B])(rng.choice(p["cur"].stations).name, rng.choice([-1, 1, 2])) for _ in range(rng.randint(0, 3))]
            new = apply_changes(p["cur"], ch)[0]
            assert bool(gold_violations(p["cur"], new, p["gold"])) == bool(gold_conditions(p["gold"]).check(p["cur"], new))


def test_problem_sets_are_fixed_and_separate():
    dev, hold = problems("dev"), problems("holdout")
    assert (len(dev), len(hold)) == (10, 20)
    assert not {p["goal"] for p in dev} & {p["goal"] for p in hold}
    assert [p["goal"] for p in hold] == [p["goal"] for p in problems("holdout")]
    for p in dev + hold:
        assert "{" not in p["goal"]
        assert all(p["cur"].station(n).workers >= 2 and n in p["goal"] for n in p["gold"].get("fixed", []))


def test_same_meaning_ignores_redundant_fields():
    assert same_meaning(RC(allow_worker_change=False), RC(frozenset(["P1"]), False, True, 0))
    assert not same_meaning(RC(max_workers_moved=1), RC())


class FakeClient:
    """정해 둔 도구 호출을 차례로 돌려주고, 받은 요청을 기록한다."""
    def __init__(self, *calls):
        self.calls, self.seen = list(calls), []
        self.chat = NS(completions=NS(create=self.create))

    def create(self, **kw):
        self.seen.append({**kw, "messages": list(kw["messages"])})
        name, args = self.calls.pop(0) if len(self.calls) > 1 else self.calls[0]
        tc = NS(id="c", function=NS(name=name, arguments=json.dumps(args)))
        msg = NS(content=None, tool_calls=[tc], model_dump=lambda **_: {"role": "assistant"})
        return NS(choices=[NS(message=msg)], usage=NS(total_tokens=1))


NONE = {"conditions": []}


def _best_move():
    """기존 규칙 탐색이 찾는 개선안(인원 이동)을 빌려 쓴다."""
    p = next(p for p in problems("dev") if p["seed"] == 1)
    s = ExperimentSession(p["cur"], Constraints())
    final = run_agent(s, "", None)["final"]
    assert final.delta_pct > 1
    return p["cur"], [c for c in final.changes]


def test_final_plan_never_breaks_registered_condition():
    cur, good = _best_move()
    exp = ("run_simulation", {"hypothesis": "", "changes": good})
    finish = ("finish", {"run_id": 1, "report": "r"})
    free = run_agent(ExperimentSession(cur, Constraints()), "g", FakeClient(("set_conditions", NONE), exp, finish))
    assert free["run_id"] == 1
    s = ExperimentSession(cur, Constraints())
    bound = run_agent(s, "g", FakeClient(
        ("set_conditions", {"conditions": [NOWRK]}), exp, finish))
    assert bound["run_id"] == 0 and s.runs[1].violations


def test_unverifiable_condition_keeps_agents_choice():
    cur, good = _best_move()
    calls = [("run_simulation", {"hypothesis": "", "changes": good}), ("finish", {"run_id": 0, "report": "r"})]
    out = run_agent(ExperimentSession(cur, Constraints()), "g",
                    FakeClient(("set_conditions", {"conditions": [{"type": "other", "quote": "변경을 최소로"}]}), *calls))
    assert out["run_id"] == 0
    out = run_agent(ExperimentSession(cur, Constraints()), "g", FakeClient(("set_conditions", NONE), *calls))
    assert out["run_id"] == 1   # 조건이 없으면 기존처럼 최고안


def test_change_request_is_not_registered_as_fixed():
    c = lambda kind: FakeClient(("set_conditions", {"conditions": [{**FIX("P3"), "quote": "용접을 3명으로 올려줘"}]}),
                                ("judge", {"kind": kind}), ("finish", {"run_id": 0, "report": "r"}))
    s = ExperimentSession(LINE, Constraints())
    run_agent(s, "용접을 3명으로 올려줘", c("change"))
    assert not s.conditions
    run_agent(s, "용접은 그대로", c("limit"))
    assert s.conditions.fixed_worker_stations == {"P3"}


def test_final_plan_is_the_highest_passing_run():
    # +2칸이 채택되고 +4칸은 1% 미만 차이라 '효과 미미', +6칸은 한도 초과
    s = ExperimentSession(LINE, Constraints())
    sims = [("run_simulation", {"hypothesis": "", "changes": [B("P3", n)]}) for n in (2, 4, 6)]
    out = run_agent(s, "g", FakeClient(("set_conditions", NONE), *sims, ("finish", {"run_id": 1, "report": "r"})))
    assert s.runs[2].verdict == "효과 미미" and out["run_id"] == 2 and "#2" in out["report"]
    # 채택이 하나도 없으면 1% 이내 차이로 현재 상태를 바꾸지 않는다
    s = ExperimentSession(LINE, Constraints())
    out = run_agent(s, "g", FakeClient(("set_conditions", NONE), ("run_simulation", {"hypothesis": "", "changes": [B("P3", 1)]}),
                                       ("finish", {"run_id": 0, "report": "r"})), rest_of_plan=False)
    assert out["run_id"] == 0


def test_no_condition_request_gets_same_conversation_as_before():
    c = FakeClient(("set_conditions", NONE), ("finish", {"run_id": 0, "report": "r"}))
    run_agent(ExperimentSession(LINE, Constraints()), "처리량 올려줘", c)
    first = c.seen[1]
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    assert first["messages"][0]["content"] == SYSTEM and "등록한 조건" not in first["messages"][1]["content"]
    assert first["tools"] == TOOL_SPECS and SET_CONDITIONS_SPEC not in TOOL_SPECS


def test_repeated_duplicates_stop_the_loop():
    c = FakeClient(("set_conditions", NONE), ("run_simulation", {"hypothesis": "", "changes": [B("P2", 1)]}))
    s = ExperimentSession(LINE, Constraints())
    out = run_agent(s, "g", c, rest_of_plan=False)
    assert s.used == 1 and len(c.seen) == 1 + 1 + 3 and out["report"]


def test_gold_is_never_sent_to_the_llm(monkeypatch):
    import evaluation.cond_eval as ce
    p = problems("dev")[0]
    seen = []
    monkeypatch.setattr(ce, "llm_only", lambda client, line, goal, cons, d: seen.append(
        (goal, cons.describe(), d)) or {"changes": []})
    c = FakeClient(("set_conditions", NONE), ("finish", {"run_id": 0, "report": ""}))
    ce.solve(p, c, 5)
    assert seen == [(p["goal"], Constraints().describe(), p["disruption_text"])]
    assert "등록한 조건" not in str([m for k in c.seen for m in k["messages"]])
