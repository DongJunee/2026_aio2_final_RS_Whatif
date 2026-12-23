# 데이터베이스 스키마 설계서

**스마트팩토리 What-if 에이전트**

| 항목 | 내용 |
|---|---|
| 팀 | RS (박동준, 백승주) |
| 작성자 | 박동준 |
| 작성일 | 2026-12-23 |
| 버전 | v1.0 |
| 대상 DBMS | Supabase (PostgreSQL) |
| 관련 문서 | 기획안 v2.0, API 설계 문서 v1.0 |

| 버전 | 일자 | 내용 | 작성자 |
|---|---|---|---|
| v1.0 | 2026-12-23 | 최초 작성 | 박동준 |

## 1. 개요

### 1.1 목적과 범위

What-if 에이전트는 공장 관리자의 요청을 받아 가상 생산 라인에서 개선안을 실험하고, 검증된 안을 작업 지시로 전달하는 서비스다. 이 문서는 서비스가 저장하는 데이터의 구조와 규칙을 정의한다. 저장 대상은 다음 다섯 가지다.

- 계정과 권한
- 가상 라인과 공정 설정
- 장애 상황, 에이전트 실행, 실험 결과
- 작업 지시의 승인과 발송 기록
- AI 단독 제안, 규칙 기반, 에이전트를 비교한 평가 결과

### 1.2 설계 원칙

| 원칙 | 적용 |
|---|---|
| 실험을 다시 돌려도 같은 결과가 나와야 한다 | 상황마다 라인 설정 사본(`line_snapshot`)과 난수 시드(`seed`)를 저장한다. 나중에 라인 설정이 바뀌어도 과거 실험은 영향을 받지 않는다 |
| 비교하는 안은 같은 형식으로 저장한다 | 장애 전, 장애 방치, 사용자 조정, AI 단독, 에이전트 결과를 모두 `experiments` 한 테이블에 두고 `source`로 구분한다 |
| 잘못된 상태는 DB에서도 막는다 | 상태값은 열거형으로, 값의 범위와 상태 조합은 CHECK 제약으로, 중복은 유일 인덱스로 막는다 |
| 기록은 지우지 않는다 | 라인과 계정은 삭제 대신 `is_active`를 끈다 |

### 1.3 표기 규칙

- 테이블은 영문 소문자 복수형, 컬럼은 snake_case를 쓴다.
- 기본키는 UUID를 쓴다. 순서대로 쌓이기만 하는 기록 테이블은 자동 증가 정수를 쓴다.
- 시각은 `timestamptz`로 UTC 기준으로 저장하고, 화면에서 한국 시간으로 바꾼다.
- 처리량은 개/h, 시간은 초, 비율은 0~1, 변화율은 % 단위다.

## 2. 데이터 모델

### 2.1 ERD

#### 전체 구조

전체 테이블은 14개다. 라인에 장애를 반영해 상황을 만들고, 상황에서 에이전트를 실행해 실험 결과를 쌓고, 고른 결과로 작업 지시를 보낸다.

![전체 테이블 관계도](images/erd_overview.png)

이어지는 그림은 영역별로 주요 컬럼을 보여 준다. PK는 기본키, FK는 다른 테이블을 가리키는 외래키다. 전체 컬럼은 3장에 있다.

#### 라인과 상황

라인 하나는 여러 공정으로 이뤄지고, 같은 라인으로 상황을 여러 번 만들 수 있다.

![라인과 상황 ERD](images/erd_line_scenario.png)

#### 에이전트 실행과 실험 결과

에이전트를 한 번 실행하면 실험 결과가 여러 건 쌓인다. 장애 전, 장애 방치, 직접 조정한 결과는 에이전트 실행 없이 상황에 바로 연결된다.

![에이전트 실행과 실험 결과 ERD](images/erd_agent_experiment.png)

#### 작업 지시

실험 결과 하나를 골라 작업 지시를 만들고, 발송하면 수신자마다 기록이 남는다.

![작업 지시 ERD](images/erd_work_order.png)

#### 평가

평가 문제 하나를 여러 방식으로 풀어 결과를 비교한다.

![평가 ERD](images/erd_eval.png)

`profiles`는 Supabase Auth의 `auth.users`와 1:1로 연결된다. 작성자를 가리키는 `created_by` 선은 `scenarios`에만 표시했다.

### 2.2 테이블 목록

| 영역 | 테이블 | 설명 | 주요 API |
|---|---|---|---|
| 계정 | `profiles` | 사용자 프로필과 권한 | `/me`, `/users` |
| 라인 | `lines` | 가상 생산 라인 | `/lines` |
| 라인 | `stations` | 라인을 구성하는 공정 | `/lines` |
| 실험 | `scenarios` | 라인과 장애를 묶은 상황 | `/disruption`, `/scenarios` |
| 실험 | `disruptions` | 상황에 반영한 장애 | `/disruption` |
| 실험 | `agent_runs` | 에이전트 실행 1회 | `/agent/run` |
| 실험 | `agent_messages` | 에이전트 대화와 도구 호출 기록 | `/agent/runs` |
| 실험 | `experiments` | 시뮬레이션 1회의 결과 | `/simulate`, `/compare` |
| 실험 | `experiment_station_kpis` | 실험별 공정 지표 | `/experiments` |
| 작업 지시 | `work_orders` | 작업 지시 초안과 승인 상태 | `/notify` |
| 작업 지시 | `work_order_deliveries` | 수신자별 발송 기록 | `/notify/send` |
| 평가 | `eval_runs` | 평가 실행 조건 | `/eval/summary` |
| 평가 | `eval_cases` | 평가 문제 | `/eval/cases` |
| 평가 | `eval_results` | 문제별, 비교 방식별 결과 | `/eval/cases` |

### 2.3 데이터가 쌓이는 순서

"용접 공정 1명 결원" 상황을 예로 들면 다음 순서로 저장된다.

1. 장애를 반영하면 `scenarios` 1행과 `disruptions` 1행이 생기고, 장애 전(`normal`)과 장애 방치(`disrupted`) 결과가 `experiments`에 1행씩 저장된다.
2. 에이전트를 실행하면 `agent_runs` 1행이 생긴다. AI 단독 제안 1행(`llm_only`)과 에이전트 실험(`agent`)이 `experiments`에 쌓이고, 대화는 `agent_messages`에 쌓인다.
3. 실행이 끝나면 추천안을 `agent_runs.final_experiment_id`에 기록한다.
4. 사용자가 안을 골라 작업 지시를 만들면 `work_orders` 1행이 생기고, 관리자가 발송하면 수신자마다 `work_order_deliveries` 1행이 쌓인다.

## 3. 테이블 정의

키 표기는 PK(기본키), FK(외래키), UK(유일)이다. 값의 범위와 상태 조합 규칙은 5장에 정리했다.

### 3.1 profiles

사용자 프로필과 권한.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O |  | PK, FK → auth.users | Supabase Auth 사용자 ID |
| `email` | text | O |  | UK | 로그인 이메일 (auth.users에서 복사) |
| `display_name` | text | O |  |  | 화면에 표시할 이름 |
| `role` | user_role | O | `'user'` |  | 권한. user=기본 계정, admin=공장 관리자 |
| `is_active` | boolean | O | `true` |  | false면 로그인해도 API 사용 불가 (삭제 대신 사용) |
| `created_at` | timestamptz | O | `now()` |  | 가입 시각 |
| `updated_at` | timestamptz | O | `now()` |  | 마지막 수정 시각 |

### 3.2 lines

가상 생산 라인.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 라인 ID |
| `line_code` | text | O |  | UK | 라인 코드. 예: L006 |
| `name` | text | O |  |  | 라인 이름 |
| `source` | line_source | O | `'generated'` |  | 만든 방법. generated=시드로 자동 생성, manual=직접 입력 |
| `seed` | integer |  |  |  | 생성 시드. 같은 시드는 같은 라인을 만든다 |
| `is_active` | boolean | O | `true` |  | false면 목록에서 숨김 (과거 실험 보존을 위해 삭제하지 않음) |
| `created_by` | uuid |  |  | FK → profiles | 만든 사용자. 시스템이 만든 라인은 비어 있음 |
| `created_at` | timestamptz | O | `now()` |  | 생성 시각 |
| `updated_at` | timestamptz | O | `now()` |  | 마지막 수정 시각 |

### 3.3 stations

라인을 구성하는 공정의 기본 설정.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 공정 ID |
| `line_id` | uuid | O |  | FK → lines | 소속 라인 |
| `seq` | smallint | O |  |  | 라인 안의 순서 (1부터, 최대 20) |
| `name` | text | O |  |  | 공정 이름. 예: P3 |
| `kind` | text | O |  |  | 공정 종류. 예: 용접, 검사, 포장 |
| `proc_time` | numeric(6,1) | O |  |  | 평균 처리시간 (초/개, 작업자 1명 기준) |
| `workers` | smallint | O |  |  | 작업자 수 (명) = 동시에 처리하는 개수 |
| `buffer` | smallint | O |  |  | 공정 앞 버퍼 크기 (개). 첫 공정은 원자재 무한 공급이라 계산에 쓰지 않음 |
| `fail_rate` | numeric(4,3) | O | `0` |  | 작업 1건당 고장 확률 (0~1) |
| `mttr` | numeric(6,1) | O | `120` |  | 평균 수리시간 (초) |

유일 조건: (`line_id`, `seq`), (`line_id`, `name`)

### 3.4 scenarios

실험의 출발점이 되는 상황 (라인 + 장애).

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 상황 ID |
| `line_id` | uuid | O |  | FK → lines | 대상 라인 |
| `line_snapshot` | jsonb | O |  |  | 상황을 만든 시점의 라인 설정 사본 (장애 반영 전). 형식은 4.2 |
| `seed` | integer | O | `0` |  | 시뮬레이션 난수 시드. 한 상황의 모든 실험이 같은 값을 쓴다 |
| `created_by` | uuid | O |  | FK → profiles | 만든 사용자 |
| `created_at` | timestamptz | O | `now()` |  | 생성 시각 |

### 3.5 disruptions

상황에 반영한 장애. 행이 없으면 정상 상태.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 장애 ID |
| `scenario_id` | uuid | O |  | FK → scenarios | 소속 상황 |
| `seq` | smallint | O | `1` |  | 반영 순서 (1부터, 최대 3건) |
| `kind` | disruption_kind | O |  |  | 장애 종류. absence=결원, slowdown=속도 저하, stoppage=설비 정지 |
| `station_name` | text | O |  |  | 대상 공정 이름. 예: P3 |
| `params` | jsonb | O | `'{}'` |  | 장애별 값. 결원 {n}, 속도 저하 {factor}, 설비 정지 {start_min, minutes} |
| `description` | text | O |  |  | 화면 표시 문구. 예: P3 작업자 1명 결원 |

유일 조건: (`scenario_id`, `seq`)

### 3.6 agent_runs

AI 에이전트 실행 1회 (요청, 제약, 결과).

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 실행 ID |
| `scenario_id` | uuid | O |  | FK → scenarios | 대상 상황 |
| `goal` | text | O |  |  | 사용자가 입력한 요청 문장 |
| `no_headcount_increase` | boolean | O | `true` |  | 제약: 인원 증원 불가 |
| `keep_delivery` | boolean | O | `true` |  | 제약: 납기 유지 |
| `min_throughput` | numeric(8,2) |  |  |  | 납기 기준 처리량 (개/h). 비어 있으면 장애 방치 상태의 처리량 |
| `max_extra_buffer` | smallint | O | `4` |  | 제약: 전체 버퍼 증가 한도 (칸) |
| `request_conditions` | jsonb | O | `'[]'` |  | 요청 문장에서 읽은 조건 목록. 형식은 4.2 |
| `budget` | smallint | O | `20` |  | 실험 예산 (회) |
| `mode` | llm_mode | O |  |  | openai=실제 LLM, offline=규칙 기반 대용 |
| `model` | text |  |  |  | LLM 모델 이름. 예: gpt-4o-mini |
| `status` | run_status | O | `'running'` |  | 실행 상태 |
| `final_experiment_id` | uuid |  |  | FK → experiments | 최종 추천안. 개선안이 없으면 장애 방치 실험을 가리킴 |
| `report` | text |  |  |  | 근거 리포트 |
| `runs_used` | smallint | O | `0` |  | 사용한 실험 횟수 |
| `tokens` | integer | O | `0` |  | 사용한 LLM 토큰 수 |
| `seconds` | numeric(7,1) |  |  |  | 소요 시간 (초) |
| `error_message` | text |  |  |  | 실패 사유 (status=failed) |
| `created_by` | uuid | O |  | FK → profiles | 실행한 사용자 |
| `started_at` | timestamptz | O | `now()` |  | 시작 시각 |
| `finished_at` | timestamptz |  |  |  | 종료 시각 |

### 3.7 agent_messages

에이전트 대화와 도구 호출 기록.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | bigint | O | 자동 증가 | PK | 메시지 ID |
| `agent_run_id` | uuid | O |  | FK → agent_runs | 소속 실행 |
| `seq` | integer | O |  |  | 실행 안의 순서 |
| `role` | message_role | O |  |  | 보낸 쪽. tool=실험 도구, system=제약 필터 등 시스템 안내 |
| `content` | text | O |  |  | 메시지 내용 |
| `created_at` | timestamptz | O | `now()` |  | 기록 시각 |

유일 조건: (`agent_run_id`, `seq`)

### 3.8 experiments

시뮬레이션 1회의 변경 내용과 결과 지표.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 실험 ID |
| `scenario_id` | uuid | O |  | FK → scenarios | 소속 상황 |
| `agent_run_id` | uuid |  |  | FK → agent_runs | 소속 에이전트 실행. source가 agent, llm_only일 때만 값이 있음 |
| `source` | experiment_source | O |  |  | 실험 출처. normal=장애 전, disrupted=장애 방치, manual=사용자 조정, llm_only=AI 단독 제안, agent=에이전트 실험 |
| `run_no` | smallint |  |  |  | 에이전트 실험 번호 (1부터). source=agent일 때만 |
| `hypothesis` | text |  |  |  | 실험 가설 한 줄 |
| `changes` | jsonb | O | `'[]'` |  | 변경 목록 [{station, param, delta 또는 value}]. 장애 방치 상태 대비 전체 변경 |
| `throughput` | numeric(8,2) | O |  |  | 처리량 (개/h) |
| `delta_pct` | numeric(7,2) | O | `0` |  | 장애 방치 대비 처리량 변화율 (%) |
| `avg_wait` | numeric(9,1) | O |  |  | 제품 1개의 평균 대기시간 (초) |
| `avg_flow` | numeric(9,1) | O |  |  | 제품 1개가 라인을 통과하는 평균 시간 (초) |
| `bottleneck` | text | O |  |  | 병목 공정 이름 (가동률이 가장 높은 공정) |
| `bottleneck_util` | numeric(4,3) | O |  |  | 병목 공정 가동률 (0~1) |
| `total_workers` | smallint | O |  |  | 총 작업자 수 (명) |
| `total_buffer` | smallint | O |  |  | 총 버퍼 (개, 첫 공정 제외) |
| `violations` | text[] | O | `'{}'` |  | 제약과 요청 조건을 어긴 사유 목록 |
| `constraint_ok` | boolean |  | 자동 계산 |  | 제약과 요청 조건 통과 여부 (violations가 비어 있으면 true, 자동 계산) |
| `verdict` | experiment_verdict |  |  |  | 판정. baseline=기준, accepted=채택, rejected=폐기, violation=폐기(제약 위반), negligible=효과 미미 |
| `created_by` | uuid | O |  | FK → profiles | 실행한 사용자 |
| `created_at` | timestamptz | O | `now()` |  | 실행 시각 |

유일 조건: (`agent_run_id`, `run_no`)

### 3.9 experiment_station_kpis

실험별 공정 지표 (공정마다 1행).

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `experiment_id` | uuid | O |  | PK, FK → experiments | 소속 실험 |
| `seq` | smallint | O |  | PK | 공정 순서 |
| `name` | text | O |  |  | 공정 이름 |
| `kind` | text | O |  |  | 공정 종류 |
| `proc_time` | numeric(6,1) | O |  |  | 실험에 적용한 처리시간 (초/개) |
| `workers` | smallint | O |  |  | 실험에 적용한 작업자 수 (명) |
| `buffer` | smallint |  |  |  | 실험에 적용한 앞 버퍼 (개). 첫 공정은 비어 있음 |
| `fail_rate` | numeric(4,3) | O |  |  | 실험에 적용한 고장 확률 (0~1) |
| `utilization` | numeric(4,3) | O |  |  | 가동률 (0~1) |
| `blocked` | numeric(4,3) | O |  |  | 블로킹 비율. 다음 버퍼가 가득 차 멈춘 시간 (0~1) |
| `starved` | numeric(4,3) | O |  |  | 기아 비율. 앞에서 올 작업물이 없어 기다린 시간 (0~1) |
| `capacity_per_h` | numeric(7,1) | O |  |  | 이론 처리능력 (개/h, 고장 수리시간 포함) |

### 3.10 work_orders

작업 지시 메일의 초안, 승인, 발송 상태.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 작업 지시 ID |
| `scenario_id` | uuid | O |  | FK → scenarios | 대상 상황 |
| `experiment_id` | uuid | O |  | FK → experiments | 현장에 적용할 안 (선택한 실험) |
| `subject` | text | O |  |  | 메일 제목 |
| `body` | text | O |  |  | 메일 본문 |
| `recipients` | text[] | O |  |  | 수신자 이메일 목록 (1~20명) |
| `status` | work_order_status | O | `'draft'` |  | 상태. draft=초안, pending=승인 대기, sending=발송 중, sent=발송 완료, rejected=반려, failed=발송 실패 |
| `created_by` | uuid | O |  | FK → profiles | 초안을 만든 사용자 |
| `requested_at` | timestamptz |  |  |  | 승인을 요청한 시각 |
| `decided_by` | uuid |  |  | FK → profiles | 승인 또는 반려한 관리자 |
| `decided_at` | timestamptz |  |  |  | 승인 또는 반려한 시각 |
| `reject_reason` | text |  |  |  | 반려 사유 |
| `sent_at` | timestamptz |  |  |  | 발송 완료 시각 |
| `created_at` | timestamptz | O | `now()` |  | 생성 시각 |
| `updated_at` | timestamptz | O | `now()` |  | 마지막 수정 시각 |

### 3.11 work_order_deliveries

수신자별 메일 발송 기록.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | bigint | O | 자동 증가 | PK | 발송 기록 ID |
| `work_order_id` | uuid | O |  | FK → work_orders | 소속 작업 지시 |
| `recipient` | text | O |  |  | 수신자 이메일 |
| `status` | delivery_status | O |  |  | 결과. sent=발송됨, failed=실패, dry_run=시험 모드라 실제로 보내지 않음 |
| `error_message` | text |  |  |  | 실패 사유 |
| `created_at` | timestamptz | O | `now()` |  | 시도 시각 |

### 3.12 eval_runs

평가 1회의 실행 조건.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 평가 실행 ID |
| `mode` | llm_mode | O |  |  | openai=실제 LLM, offline=규칙 기반 대용 |
| `model` | text |  |  |  | LLM 모델 이름. 모델을 비교할 때는 모델만 바꿔 여러 번 실행한다 |
| `budget` | smallint | O | `20` |  | 문제당 실험 예산 (회) |
| `start_seed` | integer | O | `1` |  | 시험지 라인의 첫 시드 |
| `n_cases` | smallint | O |  |  | 문제 수 |
| `created_at` | timestamptz | O | `now()` |  | 실행 시각 |

### 3.13 eval_cases

평가 문제 (라인 + 장애 + 요청).

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | uuid | O | `gen_random_uuid()` | PK | 문제 ID |
| `eval_run_id` | uuid | O |  | FK → eval_runs | 소속 평가 실행 |
| `case_no` | smallint | O |  |  | 문제 번호 (1부터) |
| `line_code` | text | O |  |  | 라인 코드. 시드로 만들어 lines에 없을 수 있으므로 외래키를 두지 않음 |
| `n_stations` | smallint | O |  |  | 공정 수 |
| `disruption_kind` | disruption_kind |  |  |  | 장애 종류 |
| `station_name` | text |  |  |  | 장애 대상 공정 |
| `disruption_params` | jsonb | O | `'{}'` |  | 장애별 값 |
| `goal` | text | O |  |  | 문제로 준 요청 문장 |
| `expected_conditions` | jsonb | O | `'[]'` |  | 요청에 담긴 조건의 정답. 채점에 쓰고 에이전트에는 알려 주지 않음. 형식은 4.2 |
| `normal_tp` | numeric(8,2) | O |  |  | 장애 전 처리량 (개/h) |
| `disrupted_tp` | numeric(8,2) | O |  |  | 장애 방치 처리량 (개/h) |

유일 조건: (`eval_run_id`, `case_no`)

### 3.14 eval_results

문제별, 비교 방식별 평가 결과.

| 컬럼 | 타입 | 필수 | 기본값 | 키 | 설명 |
|---|---|---|---|---|---|
| `id` | bigint | O | 자동 증가 | PK | 결과 ID |
| `eval_case_id` | uuid | O |  | FK → eval_cases | 소속 문제 |
| `condition` | eval_condition | O |  |  | 비교 방식. 값의 의미는 4.1 |
| `throughput` | numeric(8,2) | O |  |  | 처리량 (개/h) |
| `delta_pct` | numeric(7,2) | O |  |  | 장애 방치 대비 처리량 변화율 (%). -1% 미만이면 악화로 센다 |
| `violations` | text[] | O | `'{}'` |  | 기본 제약 위반 사유 목록 |
| `condition_violations` | text[] | O | `'{}'` |  | 정답 조건으로 채점한 요청 조건 위반 사유 목록 |
| `request_conditions` | jsonb |  |  |  | 에이전트가 요청에서 읽은 조건. 조건을 읽지 않는 방식은 비어 있음 |
| `changes` | jsonb | O | `'[]'` |  | 최종 변경 목록 |
| `runs_used` | smallint | O | `0` |  | 사용한 실험 횟수 |
| `tokens` | integer | O | `0` |  | 사용한 LLM 토큰 수 |
| `seconds` | numeric(7,1) |  |  |  | 소요 시간 (초) |

유일 조건: (`eval_case_id`, `condition`)

## 4. 코드값과 JSON 형식

### 4.1 열거형

| 타입 | 값 | 사용하는 컬럼 |
|---|---|---|
| `user_role` | user, admin | `profiles.role` |
| `line_source` | generated, manual | `lines.source` |
| `disruption_kind` | absence, slowdown, stoppage | `disruptions.kind`, `eval_cases.disruption_kind` |
| `run_status` | running, completed, failed | `agent_runs.status` |
| `llm_mode` | openai, offline | `agent_runs.mode`, `eval_runs.mode` |
| `message_role` | user, assistant, tool, system | `agent_messages.role` |
| `experiment_source` | normal, disrupted, manual, llm_only, agent | `experiments.source` |
| `experiment_verdict` | baseline, accepted, rejected, violation, negligible | `experiments.verdict` |
| `work_order_status` | draft, pending, sending, sent, rejected, failed | `work_orders.status` |
| `delivery_status` | sent, failed, dry_run | `work_order_deliveries.status` |
| `eval_condition` | llm_only, llm_tool, agent_loop, agent_full, rule_based, rule_with_conditions, random, grid | `eval_results.condition` |

`eval_condition`은 평가에서 비교하는 방식이다.

| 값 | 방식 |
|---|---|
| `llm_only` | AI 단독. 라인 정보만 보고 한 번 제안 |
| `llm_tool` | AI 단독에 실험 도구를 추가 |
| `agent_loop` | 실험 결과를 보고 가설을 고쳐 가며 반복 |
| `agent_full` | 반복 실험에 제약 검사까지 갖춘 에이전트 |
| `rule_based` | AI 없이 정해진 규칙으로 탐색 |
| `rule_with_conditions` | 규칙 기반에 요청 조건을 사람이 입력 |
| `random`, `grid` | 무작위 탐색, 격자 탐색 |

### 4.2 JSON 컬럼

**`disruptions.params`**: 장애 종류마다 필요한 값만 저장한다.

| 장애 | 형식 | 의미 |
|---|---|---|
| absence | `{"n": 1}` | 빠진 작업자 수 (명) |
| slowdown | `{"factor": 1.3}` | 처리시간 배율 |
| stoppage | `{"start_min": 0, "minutes": 60}` | 집계 시작 후 정지 시점과 정지 시간 (분) |

**`experiments.changes`**: 장애 방치 상태를 기준으로 한 전체 변경 목록이다. 에이전트와 AI 단독 제안은 증감(`delta`)을, 사용자가 슬라이더로 조정한 안은 최종값(`value`)을 쓴다.

```json
[
  {"station": "P4", "param": "workers", "delta": -1},
  {"station": "P3", "param": "workers", "delta": 1}
]
```

`param`은 `workers`, `buffer`, `proc_time`, `fail_rate` 중 하나다. 처리시간과 고장률은 설비 투자가 필요한 값이므로 사용자 조정에서만 쓴다.

**`agent_runs.request_conditions`**: 요청 문장에서 읽은 조건이다. `eval_cases.expected_conditions`와 `eval_results.request_conditions`도 같은 형식을 쓴다. 다음은 "검사(P6) 인원은 그대로 두고 버퍼는 합계 두 칸까지만"이라는 요청의 예시다.

```json
[
  {"quote": "검사(P6) 인원은 그대로 두고", "type": "station_workers_fixed", "stations": ["P6"], "limit": null},
  {"quote": "버퍼는 합계 두 칸까지만", "type": "max_buffer_increase", "stations": [], "limit": 2}
]
```

| `type` | 의미 | 함께 쓰는 값 |
|---|---|---|
| `station_workers_fixed` | 특정 공정의 작업자 수를 바꾸지 않는다 | `stations` |
| `all_workers_fixed` | 모든 공정의 작업자 수를 바꾸지 않는다 | - |
| `all_buffers_fixed` | 버퍼를 바꾸지 않는다 | - |
| `max_workers_moved` | 옮기는 작업자 수의 한도 | `limit` (명) |
| `max_buffer_increase` | 늘리는 버퍼 합계의 한도 | `limit` (칸) |
| `other` | 코드로 검사할 수 없는 조건 | - |

`quote`는 조건이 적힌 구절이다. `other`를 뺀 조건은 모든 실험에서 코드로 검사하고, 어기면 사유를 `experiments.violations`에 남긴다.

**`scenarios.line_snapshot`**: 장애를 반영하기 전의 라인 설정이다.

```json
{
  "line_id": "L006",
  "stations": [
    {"name": "P1", "kind": "절단", "proc_time": 73.0, "workers": 2,
     "buffer": 7, "fail_rate": 0.02, "mttr": 180.0, "down_windows": []}
  ]
}
```

`stations`에는 라인의 모든 공정이 들어간다. 위 예시는 첫 공정만 적었다.

## 5. 무결성 규칙

### 5.1 관계와 삭제 규칙

| 자식 → 부모 | 부모를 삭제할 때 |
|---|---|
| `profiles` → `auth.users` | 삭제 불가. 계정은 `is_active = false`로 정지 |
| `stations` → `lines` | 함께 삭제. 실험에 쓰인 라인은 삭제 불가 |
| `scenarios` → `lines` | 삭제 불가. 라인은 `is_active = false`로 숨김 |
| `disruptions`, `agent_runs`, `experiments` → `scenarios` | 함께 삭제 |
| `agent_messages`, `experiments` → `agent_runs` | 함께 삭제 |
| `experiment_station_kpis` → `experiments` | 함께 삭제 |
| `work_orders` → `scenarios`, `experiments` | 삭제 불가. 작업 지시가 있는 실험은 근거로 보존 |
| `work_order_deliveries` → `work_orders` | 삭제 불가 |
| `eval_cases` → `eval_runs`, `eval_results` → `eval_cases` | 함께 삭제 |

`agent_runs.final_experiment_id`와 `work_orders.experiment_id`는 `scenario_id`를 포함한 복합 외래키다. 따라서 다른 상황의 실험을 추천안이나 작업 지시로 연결할 수 없다.

### 5.2 업무 규칙

| 규칙 | 구현 |
|---|---|
| 자동 생성 라인은 시드가 반드시 있다 | `lines` CHECK |
| 작업자는 공정당 1~5명, 버퍼는 1~20개다 | `stations` CHECK |
| 한 상황에서 에이전트는 동시에 하나만 실행된다 | 부분 유일 인덱스 `agent_runs_one_running` |
| 실험 횟수는 예산을 넘지 않는다 | `agent_runs` CHECK |
| 완료된 실행에는 최종안이 있다 | `agent_runs` CHECK |
| 장애 전, 장애 방치 결과는 상황마다 하나다 | 부분 유일 인덱스 `experiments_one_reference` |
| AI 단독 제안은 실행마다 하나다 | 부분 유일 인덱스 `experiments_one_llm_only` |
| 에이전트 실험은 실행과 번호를 반드시 가진다 | `experiments` CHECK |
| 발송, 반려한 작업 지시에는 결정한 관리자와 시각이 남는다 | `work_orders` CHECK |
| 반려에는 사유가 있다 | `work_orders` CHECK |
| 같은 작업 지시를 같은 사람에게 두 번 보내지 않는다 | 부분 유일 인덱스 `deliveries_no_duplicate` |

## 6. 인덱스

기본키와 유일 제약이 만드는 인덱스를 제외하고 다음을 추가한다.

| 인덱스 | 대상 | 용도 |
|---|---|---|
| `scenarios_line_idx` | `scenarios (line_id, created_at desc)` | 라인별 실험 기록 목록 |
| `scenarios_created_by_idx` | `scenarios (created_by, created_at desc)` | 내 실험 기록 목록 |
| `agent_runs_scenario_idx` | `agent_runs (scenario_id, started_at desc)` | 상황의 최근 실행 조회 |
| `experiments_scenario_idx` | `experiments (scenario_id, created_at)` | 비교 화면, 실험 기록 |
| `work_orders_status_idx` | `work_orders (status, created_at desc)` | 관리자 승인 대기 목록 |
| `work_orders_experiment_idx` | `work_orders (experiment_id)` | 실험별 작업 지시 확인 |
| `deliveries_work_order_idx` | `work_order_deliveries (work_order_id)` | 발송 기록 조회 |
| `eval_runs_created_idx` | `eval_runs (created_at desc)` | 최근 평가 조회 |

## 7. 보안

| 구분 | 방식 |
|---|---|
| 비밀번호 | Supabase Auth가 관리한다. 서비스 테이블에는 저장하지 않는다 |
| DB 접근 | 모든 테이블에 행 수준 보안(RLS)을 켜고 정책을 두지 않는다. 브라우저에서 쓰는 공개 키로는 어떤 행도 읽거나 쓸 수 없고, 서버용 비밀 키를 가진 FastAPI만 접근한다 |
| 권한 검사 | FastAPI가 요청마다 `profiles.role`과 `is_active`를 확인한다 |
| 권한 부여 | 가입하면 트리거가 기본 계정(`user`)으로 프로필을 만든다. 가입할 때 보낸 정보로는 권한을 정할 수 없다. 첫 관리자는 DB에서 직접 지정하고, 이후에는 관리자가 화면에서 부여한다 |
| 비밀 정보 | DB 비밀 키와 메일 계정은 환경변수로만 관리한다 |

관련 문서: [Supabase Row Level Security](https://supabase.com/docs/guides/database/postgres/row-level-security), [Supabase User Management](https://supabase.com/docs/guides/auth/managing-user-data)

## 8. 주요 조회

### 8.1 비교 화면

한 번의 에이전트 실행에 대해 장애 전, 장애 방치, AI 단독, 에이전트 추천안을 나란히 가져온다.

```sql
select e.source, e.throughput, e.delta_pct, e.constraint_ok, e.changes
from experiments e
left join agent_runs r on r.id = :agent_run_id
where e.scenario_id = :scenario_id
  and (e.source in ('normal', 'disrupted')
       or (e.source = 'llm_only' and e.agent_run_id = r.id)
       or e.id = r.final_experiment_id)
order by e.source;
```

라인 L006에서 용접 공정(P3) 작업자 1명이 결원인 상황의 조회 결과 예시는 다음과 같다.

| source | throughput | delta_pct | constraint_ok |
|---|---|---|---|
| normal | 88.31 | 53.66 | true |
| disrupted | 57.47 | 0.00 | true |
| llm_only | 53.33 | -7.20 | false |
| agent | 69.91 | 21.65 | true |

### 8.2 승인 대기 목록

```sql
select w.id, w.subject, p.display_name as requested_by, w.requested_at
from work_orders w
join profiles p on p.id = w.created_by
where w.status = 'pending'
order by w.requested_at;
```

### 8.3 평가 요약

비교 방식별 악화 비율, 제약 위반률, 요청 조건 위반률을 계산한다. 악화는 장애 방치보다 처리량이 1% 넘게 떨어진 경우다.

```sql
select r.condition,
       count(*)                                                  as n_cases,
       round(avg((r.delta_pct < -1)::int) * 100, 1)              as worse_rate,
       round(avg((cardinality(r.violations) > 0)::int) * 100, 1) as violation_rate,
       round(avg((cardinality(r.condition_violations) > 0)::int) * 100, 1) as condition_violation_rate,
       round(avg(r.delta_pct), 2)                                as mean_delta_pct
from eval_results r
join eval_cases c on c.id = r.eval_case_id
where c.eval_run_id = :eval_run_id
group by r.condition
order by r.condition;
```

## 부록. 생성 스크립트

전체 테이블, 제약, 인덱스, 트리거를 만드는 SQL은 [schema.sql](schema.sql)에 있다. Supabase SQL Editor에서 한 번에 실행한다.
