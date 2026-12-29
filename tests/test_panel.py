"""실험 패널 조작 요소 회귀 테스트(오프라인 모드)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).parents[1] / "app.py")


def pick(items, label):
    return next(x for x in items if label in x.label)


@pytest.fixture
def at(monkeypatch):
    import ui.state
    monkeypatch.setenv("OPENAI_API_KEY", "")   # 실제 AI를 부르지 않는다
    ui.state.client.clear()
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception
    yield app
    ui.state.client.clear()


def slider_values(at):
    return (pick(at.slider, "처리시간").value, pick(at.slider, "작업자").value,
            pick(at.slider, "앞 버퍼").value, pick(at.slider, "고장률").value)


def station_values(at, name):
    s = at.session_state["cur_line"].station(name)
    return s.proc_time, s.workers, s.buffer, pytest.approx(s.fail_rate * 100)


def inject(at, kind, station):
    pick(at.selectbox, "종류").set_value(kind).run()
    pick(at.selectbox, "대상").set_value(station).run()
    pick(at.button, "장애 주입").click().run()


def test_constraint_widgets_apply_every_time(at):
    for label, attr in [("증원", "no_headcount_increase"), ("납기", "keep_delivery")]:
        for want in (False, True, False, True):
            pick(at.checkbox, label).set_value(want).run()
            assert getattr(at.session_state["cons"], attr) is want
    for want in (6, 8, 3, 9):
        pick(at.slider, "버퍼 추가").set_value(want).run()
        assert at.session_state["cons"].max_extra_buffer == want
    for want in (10, 15, 25, 30):
        pick(at.slider, "예산").set_value(want).run()
        assert at.session_state["budget"] == want


def test_sliders_follow_line_after_seed_change(at):
    for seed in (2, 3, 5):
        pick(at.number_input, "시드").set_value(seed).run()
        pick(at.button, "불러오기").click().run()
        assert at.session_state["line_seed"] == seed
        assert slider_values(at) == station_values(at, at.radio[0].value)


def test_seed_number_alone_keeps_everything(at):
    inject(at, "slowdown", "P3")
    at.chat_input[0].set_value("처리량을 올려줘").run()
    keep = {k: at.session_state[k] for k in ("line_seed", "cur_line", "disruption", "scenario")}
    chat = list(at.session_state["chat"])
    for seed in (2, 3):
        pick(at.number_input, "시드").set_value(seed).run()
        assert all(at.session_state[k] is v or at.session_state[k] == v for k, v in keep.items())
        assert at.session_state["chat"] == chat
    pick(at.button, "불러오기").click().run()
    assert at.session_state["line_seed"] == 3 and at.session_state["scenario"] is None


@pytest.mark.parametrize("kind", ["absence", "slowdown", "stoppage"])
def test_running_untouched_keeps_disruption(at, kind):
    inject(at, kind, "P3")
    assert slider_values(at) == station_values(at, at.radio[0].value)
    pick(at.button, "시뮬레이션 실행").click().run()
    assert at.session_state["manual_line"].to_dict() == at.session_state["cur_line"].to_dict()


def test_sliders_follow_line_after_reset(at):
    at.radio[0].set_value("P2").run()
    pick(at.slider, "작업자").set_value(3).run()
    pick(at.button, "시뮬레이션 실행").click().run()
    assert at.session_state["manual_line"].station("P2").workers == 3
    pick(at.button, "초기화").click().run()
    at.radio[0].set_value("P2").run()
    assert slider_values(at) == station_values(at, "P2")


def test_absence_blocked_on_single_worker_station(at):
    pick(at.selectbox, "대상").set_value("P5").run()   # 시드 1의 P5는 작업자 1명
    assert pick(at.button, "장애 주입").disabled
    pick(at.selectbox, "종류").set_value("stoppage").run()
    assert not pick(at.button, "장애 주입").disabled
