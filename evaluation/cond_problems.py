"""조건이 붙은 요청 평가 문제. 개발용 10개(라인 1~50), 확인용 20개(라인 101~120).

gold(정답 조건)는 채점과 '규칙 기반 + 정답 조건'에만 쓴다. 에이전트와 LLM 단독에는 goal 문장만 넘긴다.
라인·장애·대상 공정·문장 배정은 모두 시드 고정이며, 어떤 방식의 결과도 보지 않고 정했다.
"""
from __future__ import annotations

import random

from sim import apply_disruption, describe, generate_line
from .run_eval import make_disruption

# 정답 조건 항목: fixed(작업자 변경 금지 공정), no_workers, no_buffer, max_moved, max_buffer
FIXED, NO_BUF, NO_WRK = {"fixed": True}, {"no_buffer": True}, {"no_workers": True}
MOVE1, BUF2 = {"max_moved": 1}, {"max_buffer": 2}

# {st} = 금지 공정 이름, {kind} = 그 공정의 종류
DEV = [
    (FIXED, "{st} 작업자는 신입이라 인원을 빼지도 더하지도 말고 처리량 좀 올려줘"),
    (FIXED, "{st} 사람은 건드리지 말고 처리량 올릴 방법 찾아줘"),
    (NO_BUF, "버퍼는 못 건드려. 인원 이동으로만 처리량 올려줘"),
    (NO_WRK, "사람은 한 명도 못 옮겨. 버퍼만 조정해서 처리량 높여줘"),
    (MOVE1, "작업자는 많아야 한 명만 옮길 수 있어. 그 안에서 처리량 올려줘"),
    (MOVE1, "증원 없이 가고, 인원 이동도 1명까지만 하는 걸로 개선안 뽑아줘"),
    (BUF2, "버퍼는 전부 합쳐서 2칸까지만 늘릴 수 있어. 처리량 최대한 올려줘"),
    ({**FIXED, **NO_BUF}, "{st} 인원은 고정이고 버퍼도 지금 크기 그대로야. 나머지로 처리량 올려줘"),
    ({**MOVE1, **BUF2}, "작업자 이동은 한 명까지, 버퍼는 합계 2칸까지만 더 쓸 수 있어. 처리량 올려줘"),
    ({**FIXED, **MOVE1}, "{st}는 교육 중이라 인원 바꾸면 안 되고, 다른 데서도 한 명만 움직일 수 있어. 처리량 올려줘"),
]

HOLDOUT = [
    (FIXED, "{kind} 공정({st}) 담당은 자격증 있는 분들이라 빼거나 더 넣으면 안 돼요. 나머지 라인에서 물량 좀 뽑아 주세요."),
    (FIXED, "오늘 {st}는 감사 받는 날이라 배치 인원을 손대면 곤란합니다. 시간당 생산량을 끌어올릴 안을 주세요."),
    (FIXED, "{st} 조는 지금 멤버 그대로 가야 해. 그것만 지키면 어떻게 바꿔도 되니까 산출량 늘려봐."),
    (NO_BUF, "중간 재공 놓을 자리가 꽉 찼어요. 대기 공간 크기는 지금대로 두고 사람 배치만 바꿔서 생산량을 늘려 주세요."),
    (NO_BUF, "적재대 공사 중이라 버퍼 칸 수는 늘리지도 줄이지도 못합니다. 인력 재배치로 해결해 주세요."),
    (NO_BUF, "버퍼 변경은 승인이 안 났어. 사람 자리만 바꿔서 시간당 몇 개라도 더 나오게 해줘."),
    (NO_WRK, "노조 협의 전이라 작업자 배치는 전원 현 위치 유지입니다. 버퍼 크기만 바꿔서 산출을 개선해 주세요."),
    (NO_WRK, "교대 인원표가 이미 확정돼서 공정별 인원수는 바꿀 수 없어요. 공정 사이 버퍼로만 풀어 주세요."),
    (NO_WRK, "오늘은 자리 이동 없이 가자. 버퍼 칸만 조절해서 더 뽑아봐."),
    (MOVE1, "지원 나갈 수 있는 사람이 딱 한 명이에요. 두 명 이상 자리 바꾸는 안은 빼고 생산량을 올려 주세요."),
    (MOVE1, "배치 전환은 최대 1명. 이 선에서 산출량 제일 좋은 안으로 부탁해."),
    (MOVE1, "여러 명 움직이면 현장이 혼란스러우니 자리 옮기는 인원은 한 사람으로 제한해 주세요. 목표는 생산량 증가입니다."),
    (BUF2, "통로가 좁아서 대기 공간은 라인 전체로 두 칸만 더 놓을 수 있어요. 시간당 산출을 늘려 주세요."),
    (BUF2, "버퍼 추가분은 모든 공정 합산 2칸이 한계입니다. 생산량 개선안을 주세요."),
    (BUF2, "선반이 두 개밖에 안 남아서 버퍼는 총 두 칸 넘게 못 늘려. 물량 좀 더 나오게 해줘."),
    ({**FIXED, **NO_BUF}, "{st} 작업자 수는 유지하고 버퍼 칸 수도 그대로 두세요. 남은 방법으로 생산량을 높여 주세요."),
    ({**MOVE1, **BUF2}, "자리 바꾸는 사람은 한 명 이하, 추가 버퍼는 통틀어 두 칸 이하로 맞춰서 산출량을 키워 주세요."),
    ({**NO_WRK, **BUF2}, "인력 배치는 동결이고, 버퍼도 더 놓을 수 있는 건 모두 합해 2칸뿐이에요. 가능한 만큼 생산량을 늘려 주세요."),
    ({**FIXED, **BUF2}, "{kind}({st}) 쪽은 숙련공이라 인원 변동 없이 가고, 버퍼 증설은 합계 두 칸 안에서만 해줘. 산출 좀 올려보자."),
    ({**NO_BUF, **MOVE1}, "버퍼는 현 상태 유지, 인원 조정은 한 명 이동까지만 허용됩니다. 시간당 생산량 높이는 안을 찾아 주세요."),
]


def problems(split: str) -> list[dict]:
    # 개발용은 1, 6, 11, …, 46번 라인: 결원과 속도 저하가 번갈아 나온다.
    seeds, bank, salt = (range(1, 51, 5), DEV, 1) if split == "dev" else (range(101, 121), HOLDOUT, 2)
    order = list(range(len(bank)))
    random.Random(20_000 + salt).shuffle(order)   # 조건 종류가 장애 종류와 규칙적으로 겹치지 않게 섞는다
    out = []
    for seed, i in zip(seeds, order):
        gold, text = bank[i]
        line = generate_line(seed)
        dis = make_disruption(line, seed - 1)      # 기존 평가와 같은 라인에는 같은 장애
        cur = apply_disruption(line, dis["kind"], dis["station"], **dis["params"])
        gold = dict(gold)
        if gold.pop("fixed", False):
            st = random.Random(30_000 + seed).choice([s for s in cur.stations if s.workers >= 2])
            gold["fixed"] = [st.name]
            text = text.format(st=st.name, kind=st.kind)
        out.append({"id": f"{split}-{line.line_id}", "seed": seed, "line": line, "cur": cur, "disruption": dis,
                    "disruption_text": describe(dis["kind"], dis["station"], **dis["params"]),
                    "goal": text, "gold": gold})
    return out


def gold_violations(base, new, gold: dict) -> list[str]:
    """채점용 판정. 에이전트가 쓰는 검사 코드(agent/conditions.py)와 따로 구현한다."""
    pairs = list(zip(base.stations, new.stations))
    v = []
    for a, b in pairs:
        if a.workers != b.workers and (gold.get("no_workers") or a.name in gold.get("fixed", [])):
            v.append(f"{a.name} 작업자 변경")
        if a.buffer != b.buffer and gold.get("no_buffer"):
            v.append(f"{a.name} 버퍼 변경")
    if "max_moved" in gold:
        moved = max(sum(max(0, b.workers - a.workers) for a, b in pairs),
                    sum(max(0, a.workers - b.workers) for a, b in pairs))
        if moved > gold["max_moved"]:
            v.append(f"작업자 {moved}명 이동")
    if "max_buffer" in gold:
        added = sum(max(0, b.buffer - a.buffer) for a, b in pairs)
        if added > gold["max_buffer"]:
            v.append(f"버퍼 +{added}칸")
    return v


def gold_text(gold: dict) -> str:
    label = {"no_workers": "인원 변경 금지", "no_buffer": "버퍼 변경 금지", "max_moved": "이동 최대 1명",
             "max_buffer": "버퍼 증가 합계 최대 2칸"}
    return " + ".join(f"{', '.join(v)} 작업자 변경 금지" if k == "fixed" else label[k]
                      for k, v in sorted(gold.items()))
