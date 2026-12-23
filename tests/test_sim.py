from agent import Constraints, ExperimentSession, apply_changes
from agent.tools import TOOL_SPECS
from sim import apply_disruption, generate_line, simulate


def test_same_seed_same_line_and_result():
    a, b = generate_line(7), generate_line(7)
    assert a.to_dict() == b.to_dict()
    assert simulate(a, seed=3) == simulate(b, seed=3)


def test_disruption_lowers_throughput():
    line = generate_line(1)
    bn = simulate(line)["bottleneck"]
    assert simulate(apply_disruption(line, "slowdown", bn, factor=1.5))["throughput"] < simulate(line)["throughput"]


def test_headcount_constraint_blocks_adding_worker():
    line = generate_line(2)
    s = ExperimentSession(line, Constraints(keep_delivery=False), budget=3)
    r = s.evaluate([{"station": "P1", "param": "workers", "delta": 1}], "증원")
    assert any("인원 증원" in v for v in r.violations)
    assert r.verdict.startswith("폐기")


def test_uncontrollable_param_is_rejected():
    _, problems = apply_changes(generate_line(3), [{"station": "P2", "param": "proc_time", "delta": -5}])
    assert problems


def _session(budget=5):
    line = generate_line(2)
    donor = next(s.name for s in line.stations if s.workers >= 2)
    to = next(s.name for s in line.stations if s.name != donor)
    return ExperimentSession(line, Constraints(), budget=budget), donor, to


def test_move_worker_keeps_headcount_and_matches_run_simulation():
    s, a, b = _session()
    r = s.call("move_worker", {"from_station": a, "to_station": b, "base_run_id": 0, "hypothesis": "이동"})
    moved = s.runs[r["run_id"]].line
    assert moved.total_workers() == s.line.total_workers()
    assert moved.station(a).workers == s.line.station(a).workers - 1
    assert moved.station(b).workers == s.line.station(b).workers + 1
    assert s.used == 1
    s2, _, _ = _session()
    same = s2.call("run_simulation", {"hypothesis": "이동", "changes": [
        {"station": a, "param": "workers", "delta": -1}, {"station": b, "param": "workers", "delta": 1}]})
    assert r == same


def test_move_worker_stacks_on_base_run():
    s, a, b = _session()
    buf = s.run_simulation([{"station": "P2", "param": "buffer", "delta": 1}])
    r = s.move_worker(a, b, base_run_id=buf["run_id"])
    line = s.runs[r["run_id"]].line
    assert line.station("P2").buffer == s.line.station("P2").buffer + 1
    assert line.station(b).workers == s.line.station(b).workers + 1


def test_move_worker_bad_input_uses_no_budget():
    s, a, _ = _session()
    assert "error" in s.move_worker(a, "P99")
    assert "error" in s.move_worker(a, a)
    assert "error" in s.move_worker(a, "P1" if a != "P1" else "P2", base_run_id=9)
    assert s.used == 0


def test_duplicate_experiment_returns_old_result_without_budget():
    s, a, b = _session(budget=1)
    first = s.move_worker(a, b)
    again = s.run_simulation([{"station": b, "param": "workers", "delta": 2},
                              {"station": a, "param": "workers", "delta": -1},
                              {"station": b, "param": "workers", "delta": -1}])
    assert again["duplicate"] and again["run_id"] == first["run_id"]
    assert again["throughput"] == first["throughput"]
    assert s.used == 1
    assert s.run_simulation([])["run_id"] == 0          # 변경 없음 = 현재 상태
    assert "error" in s.run_simulation([{"station": "P2", "param": "buffer", "delta": 1}])  # 예산 소진


def test_every_tool_spec_is_callable():
    s, _, _ = _session()
    for t in TOOL_SPECS:
        name = t["function"]["name"]
        if name != "finish":
            assert "알 수 없는 도구" not in s.call(name, {}).get("error", "")
