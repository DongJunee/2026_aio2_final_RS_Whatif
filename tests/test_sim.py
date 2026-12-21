from agent import Constraints, ExperimentSession, apply_changes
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
