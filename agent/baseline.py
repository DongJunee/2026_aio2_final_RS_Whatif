"""조건 A: LLM 단독. 라인 설정만 보고 개선안을 1회 제안(시뮬레이션 없이)."""
from __future__ import annotations

import json

from sim.model import Line
from .constraints import Constraints
from .llm import MODEL, line_text

SYSTEM = (
    "너는 제조 라인 개선 전문가다. 주어진 직렬 생산 라인의 처리량을 높이는 변경안을 한 번에 제안한다. "
    "바꿀 수 있는 변수는 공정별 작업자 수(workers)와 앞 버퍼 크기(buffer)뿐이다. "
    "반드시 JSON으로만 답한다: "
    '{"reasoning": "근거 2~3문장", "changes": [{"station": "P3", "param": "workers", "delta": 1}]}'
)


def llm_only(client, line: Line, goal: str, cons: Constraints, disruption: str | None = None) -> dict:
    if client is None:
        return mock_llm_only(line)
    user = (f"{line_text(line, disruption)}\n\n요청: {goal}\n제약:\n- " + "\n- ".join(cons.describe()))
    resp = client.chat.completions.create(
        model=MODEL, temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
    )
    try:
        data = json.loads(resp.choices[0].message.content)
    except json.JSONDecodeError:
        data = {"reasoning": "응답 파싱 실패", "changes": []}
    data.setdefault("changes", [])
    data["usage"] = getattr(resp, "usage", None) and resp.usage.total_tokens
    return data


def mock_llm_only(line: Line) -> dict:
    """오프라인 대용: 설정표만 보고 '처리시간/작업자'가 가장 큰 공정에 인원을 옮기고 버퍼를 늘린다.
    고장·블로킹은 고려하지 않는다(시뮬레이션 없이 추측하는 방식의 단순 모사)."""
    load = {s.name: s.proc_time / s.workers for s in line.stations}
    tgt = max(load, key=load.get)
    donors = [s for s in line.stations if s.workers > 1 and s.name != tgt]
    changes = []
    if donors:
        d = min(donors, key=lambda s: load[s.name])
        changes += [{"station": d.name, "param": "workers", "delta": -1},
                    {"station": tgt, "param": "workers", "delta": 1}]
    else:
        changes.append({"station": tgt, "param": "workers", "delta": 1})
    if tgt != line.stations[0].name:
        changes.append({"station": tgt, "param": "buffer", "delta": 3})
    return {"reasoning": f"(오프라인 규칙) 작업자당 처리시간이 가장 긴 {tgt}에 인원과 버퍼를 보강", "changes": changes}
