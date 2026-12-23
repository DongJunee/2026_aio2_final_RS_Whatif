# What-if 팩토리 (2026_aio2_final_RS)

> AI가 제안하고, 가상 공장이 먼저 돌려본다

자연어 요청("납기는 유지하고 인원 증원 없이 처리량을 올려줘")을 받으면 에이전트가 개선 가설을 세우고,
**SimPy 가상 라인에서 직접 실험해 검증된 안만** 근거와 함께 보고합니다.
같은 상황에서 **LLM 단독 제안(시뮬레이션 없이 1회)** 과 비교해 "추측하는 AI"와 "실험하는 AI"의 차이를 숫자로 보여줍니다.

> ⚠️ 모든 데이터는 **합성 데이터**이고, 장애는 **가정 시나리오**입니다. 실제 공장 데이터·장애 분포가 아니며 결과는 시뮬레이션 기준입니다.

## 빠른 시작

```bash
pip install -r requirements.txt
cp .env.example .env        # OPENAI_API_KEY 입력 (없으면 오프라인 규칙 모드로 동작)
streamlit run app.py        # 실험 패널 + 비교 결과 화면
python -m evaluation.run_eval --n 50          # 평가 시험지 (gpt-4o-mini)
python -m evaluation.run_eval --n 50 --offline # LLM 없이 규칙 기반으로
python -m evaluation.cond_eval --split holdout
pytest -q
```

## 구성

| 폴더 | 내용 |
|---|---|
| `sim/` | SimPy 직렬 라인 모델(`model.py`), 시드 고정 라인 생성기(`generator.py`), 장애 주입 3종(`disruptions.py`) |
| `agent/` | 도구 6종과 실험 세션(`tools.py`), 가설-검증 루프(`agent.py`), LLM 단독 기준선(`baseline.py`), 제약 필터(`constraints.py`) |
| `evaluation/` | 3조건 비교(`compare.py`), 라인 N개 평가 시험지(`run_eval.py`) → `results/` |
| `views/`, `ui/`, `app.py` | Streamlit 화면: 실험 패널(S2·S3), 비교 결과(S4) |

### 시뮬레이터
- 공정 5~7개 직렬, 첫 공정은 원자재 무한 공급, 공정 앞 유한 버퍼(가득 차면 블로킹)
- 공정 변수: 처리시간(삼각분포 ±25%), 작업자 수(병렬 슬롯), 앞 버퍼 크기, 고장률(건당 확률)·수리시간
- 8시간 1교대, 워밍업 30분 제외, 공통 난수 시드로 3회 반복 평균 → **같은 시드는 같은 결과**
- KPI: 처리량(개/h), 평균 대기시간, 공정별 가동률·블로킹·기아, 병목(가동률 최대 공정)

### 장애 주입 (가정 시나리오)
인원 결원 · 처리 속도 저하 · 설비 정지. 장애는 말로만 전하지 않고 라인 상태에 실제로 반영한 뒤 "이대로 두면" 처리량을 먼저 측정합니다.

### 에이전트 도구
`set_conditions(conditions)` · `run_simulation(changes, hypothesis)` · `move_worker(from_station, to_station, base_run_id, hypothesis)` · `get_kpi(run_id)` · `get_bottleneck(run_id)` · `compare(run_a, run_b)` · `finish(run_id, report)`
- 바꿀 수 있는 변수: 공정별 작업자 수, 앞 버퍼 크기
- 실험 예산 기본 20회, 실험마다 채택/폐기/효과 미미 판정을 로그로 남김

### 제약 필터 (코드로 확인)
인원 증원 불가(총 작업자 ≤ 현재) · 납기 유지(처리량 ≥ 현재) · 버퍼 한도(총 +4칸) · 범위(작업자 1~5, 버퍼 1~20).
에이전트가 위반 안을 골라도 최종안은 제약을 통과한 최고안으로 바뀝니다.

## 평가 설계 (MVP 1차: 3조건)

| 조건 | 구성 |
|---|---|
| 장애 방치 | 장애 반영 후 아무 변경 없음 (비교 기준) |
| A. LLM 단독 | 라인 설정만 보고 1회 제안 → 같은 시뮬레이터로 사후 채점 |
| C+D. 에이전트 | 시뮬레이션 도구 + 가설-검증 루프 + 제약 필터 |

지표: **LLM 단독 악화 비율**(장애 방치 대비 처리량 -1% 미만), 제약 위반률, 에이전트 평균 개선율·실험 횟수·토큰.
시험지: 시드 1~50 라인, 라인마다 결원/속도 저하를 번갈아 주입.

### 결과
_(gpt-4o-mini로 측정 후 기입)_

## MVP에서 뺀 것 (1월 이후)
FastAPI 분리, Supabase 저장, 메일 초안·발송, 자연어 → 장애 조건 해석, 무작위·격자 탐색 비교, 모델 비교, 2D/3D 재생.

## 팀
RS: 박동준(에이전트·평가), 백승주(시뮬레이터·화면) · 발표 2027-02-01
