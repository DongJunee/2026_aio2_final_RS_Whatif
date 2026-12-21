"""LLM 클라이언트. OPENAI_API_KEY가 없으면 None → 오프라인(규칙 기반) 모드."""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()

MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")


def get_client():
    if not os.getenv("OPENAI_API_KEY"):
        return None
    from openai import OpenAI
    return OpenAI()


def mode_label(client) -> str:
    return f"OpenAI {MODEL}" if client else "오프라인 모드(규칙 기반, LLM 미사용)"


def line_text(line, disruption: str | None = None) -> str:
    rows = ["공정 | 종류 | 처리시간(초/개, 작업자 1명 기준) | 작업자 수 | 앞 버퍼 | 고장 확률(건당) | 평균 수리(초)"]
    for i, s in enumerate(line.stations):
        rows.append(f"{s.name} | {s.kind} | {s.proc_time:g} | {s.workers} | {s.buffer if i else '-'} | {s.fail_rate:.0%} | {s.mttr:g}")
    txt = "직렬 라인(왼쪽→오른쪽, 첫 공정은 원자재 무한 공급):\n" + "\n".join(rows)
    if disruption:
        txt += f"\n\n현재 발생한 장애(이미 위 표에 반영됨): {disruption}"
    return txt
