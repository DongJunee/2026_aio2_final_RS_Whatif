"""결과를 묻는 말은 새 실험 없이 기록으로 답하고, 폐기 이유를 구체적으로 보여 준다."""
import json
from types import SimpleNamespace as NS

from agent import Constraints, ExperimentSession, run_agent
from agent.briefing import brief_text, closing_text, first_targets, outcome_text, read_goal_tp
from agent.chat import answer, facts_for, record_text, wants_talk
from agent.conditions import RequestConditions as RC
from agent.tools import explain, verdict_text
from sim import generate_line
from test_panel import at, pick  # noqa: F401  (at은 fixture)

B = lambda st, d: {"station": st, "param": "buffer", "delta": d}
W = lambda st, d: {"station": st, "param": "workers", "delta": d}


def user_case():
    """사용자가 겪은 상황: 라인 시드 1, 9번(+1.1%) 채택 뒤 15번(+1.7%)은 효과 미미, 16번(+2.0%)은 한도 초과."""
    s = ExperimentSession(generate_line(1), Constraints())
    s.add_conditions(RC(frozenset(["P3"])))
    runs = [s.evaluate(c) for c in ([W("P5", -1), W("P3", 1)], [B("P3", 2)], [B("P3", 4)], [B("P3", 6)])]
    return s, runs


def test_reasons_name_the_broken_constraint():
    s, (move, adopted, small, over) = user_case()
    assert explain(s, move) == ("P5 작업자가 0명이 되어 실행할 수 없는 안(공정마다 1~5명), 처리량은 참고값; "
                                "요청 조건: P3 작업자 변경 금지")
    assert adopted.verdict == "채택" and s.best_id == adopted.run_id
    assert small.verdict == "효과 미미" and f"채택안 #{adopted.run_id}보다" in explain(s, small)
    assert explain(s, over) == "버퍼 한도 초과 (+6칸, 한도 +4칸)"
    assert verdict_text(s, over) == "폐기(버퍼 한도 초과 (+6칸, 한도 +4칸))"


def test_tool_results_for_the_agent_are_unchanged():
    s, runs = user_case()
    assert runs[3].summary()["verdict"] == "폐기(제약 위반)" and runs[3].summary()["violations"] == ["버퍼 한도 초과 (+6칸)"]


def test_record_admits_better_runs_that_were_not_chosen():
    s, runs = user_case()
    last = record_text(s, s.best_id, "용접을 3명으로 올려줘").splitlines()[-1]
    assert all(f"#{r.run_id}(" in last for r in (runs[0], runs[2], runs[3]))


class Fake:
    def __init__(self, *msgs):
        self.msgs, self.seen = list(msgs), []
        self.chat = NS(completions=NS(create=self.create))

    def create(self, **kw):
        self.seen.append(kw)
        m = self.msgs.pop(0)
        if isinstance(m, Exception):
            raise m
        calls = [NS(function=NS(arguments=json.dumps(m)))] if isinstance(m, dict) else None
        return NS(choices=[NS(message=NS(content=None if calls else m, tool_calls=calls))])


def test_question_is_answered_without_tools():
    s, _ = user_case()
    c = Fake({"intent": "talk"}, "답")
    assert wants_talk("왜 9번이 최종이야?", c, has_result=True)
    assert answer("왜 9번이 최종이야?", c, record_text(s, s.best_id)) == "답"
    assert "tools" not in c.seen[1] and "버퍼 한도 초과" in c.seen[1]["messages"][0]["content"]


def test_panel_question_keeps_results(at):  # noqa: F811
    at.chat_input[0].set_value("처리량을 올려줘").run()
    before = at.session_state["scenario"]
    assert "실험 계획" in at.session_state["chat"][1][1]   # 실험보다 보고가 먼저
    n = len(at.session_state["chat"])
    at.chat_input[0].set_value("왜 이게 최종이야? 다른 것도 있잖아").run()
    assert not at.exception
    assert at.session_state["scenario"] is before and len(at.session_state["chat"]) == n + 2
    assert "최종안" in at.session_state["chat"][-1][1]
    at.chat_input[0].set_value("처리량을 더 올려줘").run()   # 요청은 여전히 새 실험
    assert at.session_state["scenario"] is not before


def test_panel_survives_api_error(at, monkeypatch):  # noqa: F811
    import ui.state
    monkeypatch.setattr(ui.state, "get_client", lambda: Fake(TimeoutError("x")))
    ui.state.client.clear()
    at.chat_input[0].set_value("지금 병목이 어디야?").run()
    assert not at.exception and "받지 못했어요" in at.session_state["chat"][-1][1]


def test_briefing_reports_what_was_really_registered():
    s = ExperimentSession(generate_line(1), Constraints())
    t = [{"station": "P3", "param": "workers", "delta": 1}]
    text = brief_text(s, "용접을 3명으로 늘리는 요청으로 이해했습니다.", t)
    assert "용접(P3) 작업자 2→3명)부터" in text and "1명뿐인 공정(P5)" in text and "⚠" not in text
    s.add_conditions(RC(frozenset(["P3"])))   # 요청을 거꾸로 읽었다면 보고에 드러난다
    text = brief_text(s, "용접을 3명으로 늘리는 요청으로 이해했습니다.", t)
    assert "P3 작업자 수 변경 금지" in text and "부딪쳐" in text and not first_targets(s, t)


def test_outcome_says_why_the_requested_change_was_dropped():
    s = ExperimentSession(generate_line(1), Constraints())
    t = [{"station": "P3", "param": "workers", "delta": 1}]
    s.evaluate([W("P5", -1), W("P3", 1)])
    s.evaluate([W("P2", -1), W("P3", 1)])
    text = outcome_text(s, t, s.runs[0])
    assert "2번 시험" in text and "#2" in text and "납기 미달" in text   # 실행할 수 없는 #1의 숫자를 앞세우지 않는다


def test_evaluation_path_has_no_briefing():
    seen = []
    run_agent(ExperimentSession(generate_line(1), Constraints(), budget=5), "g", None, on_event=lambda k, t: seen.append(t))
    assert not any("이해한 요청" in t for t in seen)


def test_rest_of_announced_plan_is_run_when_the_llm_stops_early():
    from sim import apply_disruption
    from test_conditions import FakeClient
    line = apply_disruption(generate_line(105), "absence", "P7")
    stop = lambda: FakeClient(("set_conditions", {"conditions": [{"type": "station_workers_fixed", "stations": ["P3"]}]}),
                              ("finish", {"run_id": 0, "report": "r"}))
    s = ExperimentSession(line, Constraints())
    out = run_agent(s, "용접 공정(P3) 담당은 그대로 두고 처리량을 올려줘", stop())
    assert out["own_delta_pct"] == 0 and out["final"].delta_pct > 60 and not out["final"].violations
    assert not any(r.violations for r in s.runs.values() if any(c["station"] == "P3" for c in r.changes))
    s = ExperimentSession(line, Constraints(), budget=2)
    run_agent(s, "g", stop())
    assert s.used == 2   # 예산은 넘지 않는다


def test_facts_quote_the_right_run():
    s, runs = user_case()
    assert "#1에서 시험함" in facts_for("P5에서 P3로 옮긴 건 왜 폐기야?", s)
    assert "#1에서 시험함" in facts_for("검사에서 용접으로 옮긴 건 왜 폐기야?", s)
    assert "따로 시험하지 않았다" in facts_for("P5에서 P1로는 왜 안 옮겼어?", s)
    assert "한도 +4칸" in facts_for("4번이 더 좋은데?", s) and facts_for("왜 이게 최종이야?", s) == ""
    assert "실험 #" not in facts_for("왜 4번만 하고 끝났어?", s)


def test_goal_throughput_is_read_only_when_it_is_one():
    for text, want in [("납기 60개 맞춰야하는데 p1 시간이 너무올래걸려진다", 60), ("시간당 85.5개 이상 나오게 해줘", 85.5),
                       ("처리량 올려줘. 버퍼는 3개까지", None), ("하루 생산량 500개로 맞춰줘", None),
                       ("P3 버퍼를 5개로 늘려줘", None), ("처리량을 10% 올려줘", None)]:
        assert read_goal_tp(text) == want


def test_closing_explains_stop_goal_and_tie():
    s = ExperimentSession(generate_line(1), Constraints())
    s.line.station("P1").proc_time *= 2          # 사용자가 겪은 상황: P1 처리 속도 저하 ×2.0
    s = ExperimentSession(s.line, Constraints())
    move = [W("P4", -1), W("P1", 1)]
    s.evaluate(move)
    s.evaluate(move + [B("P2", 2)])
    final = s.final_best()
    assert final.run_id == 1 and "처리량이 같아" in explain(s, s.runs[2])
    text = closing_text(s, final, "납기 60개 맞춰야 해", "멈춘 이유.", 1, "")
    assert "60개/h 달성" in text and "최대 횟수" in text and "#2도 처리량이 사실상 같지만" in text
    assert "80개/h 미달" in closing_text(s, final, "납기 80개 맞춰야 해", "", 0, "")


def test_situation_words_are_not_listed_as_rules():
    s = ExperimentSession(generate_line(1), Constraints())
    s.add_conditions(RC(other=("p1 시간이 너무 오래 걸린다",)))
    rules = next(x for x in brief_text(s, "", []).split("\n\n") if "지킬 조건" in x)
    assert "오래" not in rules and "참고할 말씀" in brief_text(s, "", [])
