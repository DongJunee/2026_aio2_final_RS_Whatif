# API 설계 문서

**스마트팩토리 What-if 에이전트**

| 항목 | 내용 |
|---|---|
| 팀 | RS (박동준, 백승주) |
| 작성자 | 박동준 |
| 작성일 | 2026-12-23 |
| 버전 | v1.0 |
| 대상 시스템 | FastAPI 백엔드 |
| 관련 문서 | 기획안 v2.0, 데이터베이스 스키마 설계서 v1.0 |

| 버전 | 일자 | 내용 | 작성자 |
|---|---|---|---|
| v1.0 | 2026-12-23 | 최초 작성 | 박동준 |

## 1. 개요

### 1.1 목적과 범위

What-if 에이전트는 공장 관리자의 요청을 받아 가상 생산 라인에서 개선안을 실험하고, 검증된 안을 작업 지시로 전달하는 서비스다. 이 문서는 화면(Streamlit)과 백엔드(FastAPI)가 주고받는 요청과 응답을 정의한다.

### 1.2 시스템 구성

![시스템 구성도](images/api_system.png)

### 1.3 사용 흐름

![사용 흐름도](images/api_flow.png)

## 2. 공통 규칙

### 2.1 기본 사항

| 항목 | 규칙 |
|---|---|
| 기본 주소 | `/api/v1` (이 문서의 경로는 모두 이 주소 뒤에 붙는다) |
| 형식 | JSON, UTF-8. 에이전트 실행만 SSE(`text/event-stream`) |
| 필드 이름 | snake_case |
| 식별자 | UUID. 화면에는 라인 코드(예: `L006`)를 표시 |
| 시각 | ISO 8601, UTC. 예: `2026-12-23T00:50:00Z` |
| 단위 | 처리량 개/h, 시간 초, 가동률 0~1, 변화율 % |
| 목록 | `limit`(기본 20, 최대 100), `offset`(기본 0). 응답은 `{"items": [...], "total": 50}` |

처리량은 1교대 8시간 중 준비 구간 30분을 뺀 시간의 시간당 평균이다. 하루 목표 수량은 8로 나눠 처리량으로 바꾼다. 예를 들어 500개는 62.5개/h다.

### 2.2 인증과 권한

로그인은 Supabase Auth가 처리한다. 화면은 발급받은 액세스 토큰을 모든 요청의 헤더에 넣는다.

```http
Authorization: Bearer <access_token>
```

API 서버는 Supabase가 공개하는 [JWKS 공개 키](https://supabase.com/docs/guides/auth/jwts)로 토큰 서명을 검증하고, `profiles` 테이블에서 권한과 사용 가능 여부를 확인한다.

| 기능 | 기본 계정 (`user`) | 공장 관리자 (`admin`) |
|---|:---:|:---:|
| 라인 조회, 장애 반영, 실험, 비교 | O | O |
| 작업 지시 초안 작성, 승인 요청 | O | O |
| 작업 지시 발송, 반려 | X | O |
| 라인 생성, 기본 설정 변경 | X | O |
| 계정 조회, 권한 부여 | X | O |
| 평가 결과 조회 | O | O |

가입하면 기본 계정이 되고, 관리자가 권한을 올려 준다. 실험 기록은 공장의 자산이므로 로그인한 사용자가 모두 볼 수 있다. 작업 지시 초안은 작성자와 관리자만 볼 수 있다.

### 2.3 오류 응답

모든 오류는 같은 형식으로 응답한다. `details`는 원인을 더 알려 줄 수 있을 때만 값이 있다.

```json
{
  "error": {
    "code": "STATION_NOT_FOUND",
    "message": "공정 P9이 라인 L006에 없습니다.",
    "details": {"station": "P9"}
  }
}
```

| HTTP | 코드 | 상황 |
|---|---|---|
| 401 | `UNAUTHORIZED` | 토큰이 없거나 만료됨 |
| 403 | `FORBIDDEN` | 권한이 없거나 사용이 정지된 계정 |
| 404 | `NOT_FOUND` | 대상이 없음 |
| 409 | `AGENT_ALREADY_RUNNING` | 같은 상황에서 에이전트가 이미 실행 중 |
| 409 | `INVALID_STATUS` | 현재 상태에서 할 수 없는 작업 (예: 발송한 작업 지시 수정) |
| 409 | `LAST_ADMIN` | 마지막 관리자의 권한을 내리거나 정지하려 함 |
| 422 | `VALIDATION_ERROR` | 필수값 누락, 형식 오류, 범위 초과 |
| 422 | `STATION_NOT_FOUND` | 라인에 없는 공정을 지정함 |
| 422 | `NO_WORKER_LEFT` | 결원을 반영하면 공정 작업자가 0명이 됨. 설비 정지(`stoppage`)로 입력하도록 안내 |
| 422 | `CONSTRAINT_VIOLATED` | 제약을 어긴 안으로 작업 지시를 만들려 함 |
| 502 | `LLM_UNAVAILABLE` | LLM API 호출 실패 |
| 500 | `INTERNAL_ERROR` | 서버 내부 오류 |

401, 403, 422, 500은 모든 API에서 발생할 수 있으므로 각 API 설명에는 고유한 오류만 적는다.

## 3. API 목록

| 번호 | 메서드 | 경로 | 기능 | 권한 |
|---|---|---|---|---|
| 1 | GET | `/health` | 서버 상태 확인 | 공개 |
| 2 | GET | `/me` | 내 계정 조회 | 로그인 |
| 3 | GET | `/users` | 계정 목록 조회 | 관리자 |
| 4 | PATCH | `/users/{user_id}` | 권한 부여, 사용 정지 | 관리자 |
| 5 | GET | `/lines` | 라인 목록 조회 | 로그인 |
| 6 | GET | `/lines/{line_id}` | 라인 상세 조회 | 로그인 |
| 7 | POST | `/lines/generate` | 라인 자동 생성 | 관리자 |
| 8 | PATCH | `/lines/{line_id}` | 라인 기본 설정 변경 | 관리자 |
| 9 | POST | `/disruption/parse` | 자연어 요청을 장애와 제약으로 해석 | 로그인 |
| 10 | POST | `/disruption` | 장애 반영, 영향 측정 | 로그인 |
| 11 | GET | `/scenarios` | 실험 기록 목록 조회 | 로그인 |
| 12 | GET | `/scenarios/{scenario_id}` | 실험 기록 상세 조회 | 로그인 |
| 13 | POST | `/simulate` | 직접 조정한 안 시뮬레이션 | 로그인 |
| 14 | GET | `/experiments/{experiment_id}` | 실험 상세 지표 조회 | 로그인 |
| 15 | POST | `/agent/run` | 에이전트 실행 (스트리밍) | 로그인 |
| 16 | GET | `/agent/runs/{agent_run_id}` | 에이전트 실행 결과 조회 | 로그인 |
| 17 | POST | `/compare` | 안 비교 | 로그인 |
| 18 | POST | `/notify/draft` | 작업 지시 메일 초안 생성 | 로그인 |
| 19 | GET | `/notify` | 작업 지시 목록 조회 | 로그인 |
| 20 | PATCH | `/notify/{work_order_id}` | 초안 수정 | 작성자, 관리자 |
| 21 | POST | `/notify/{work_order_id}/request` | 발송 승인 요청 | 작성자 |
| 22 | POST | `/notify/{work_order_id}/reject` | 승인 요청 반려 | 관리자 |
| 23 | POST | `/notify/send` | 승인 및 발송 | 관리자 |
| 24 | GET | `/eval/summary` | 평가 요약 조회 | 로그인 |
| 25 | GET | `/eval/cases` | 평가 문제별 결과 조회 | 로그인 |

### 3.1 화면별 사용 API

| 화면 | 사용 API |
|---|---|
| S1 라인 선택·생성 | 5, 6, 7, 8 |
| S2 실험 패널 | 9, 10, 13 |
| S3 AI 대화·실험 기록 | 11, 12, 15, 16 |
| S4 비교 결과 | 14, 17 |
| 메일 초안 미리보기, 승인 | 18~23 |
| S5 평가 대시보드 | 24, 25 |
| S6 라인 재생 | 6, 14 |
| 로그인, 계정 관리 | 2, 3, 4 |

## 4. 계정

### 4.1 GET /health

서버가 살아 있는지 확인한다. 로그인이 필요 없다.

```json
{"status": "ok"}
```

### 4.2 GET /me

```json
{
  "id": "7b1f0c52-3d0e-4c55-9a53-0f0f4b6f2a11",
  "email": "leader@example.com",
  "display_name": "김반장",
  "role": "user",
  "is_active": true
}
```

### 4.3 GET /users

계정 목록을 조회한다. 응답의 `items`는 4.2의 응답과 같은 형식이다.

### 4.4 PATCH /users/{user_id}

바꿀 값만 보낸다. 응답은 변경된 계정이다.

| 필드 | 타입 | 필수 | 설명 |
|---|---|:---:|---|
| `role` | string | | `user` 또는 `admin` |
| `is_active` | boolean | | `false`면 사용 정지 |

고유 오류: `NOT_FOUND`, `LAST_ADMIN`

## 5. 라인

### 5.1 GET /lines

사용 중인 라인 목록을 라인 코드 순으로 조회한다.

```json
{
  "items": [
    {
      "id": "c0a4b7de-6f0b-4b0e-8f43-6d6b3f1f0006",
      "line_code": "L006",
      "name": "L006 라인",
      "source": "generated",
      "seed": 6,
      "n_stations": 7,
      "total_workers": 13
    }
  ],
  "total": 50
}
```

### 5.2 GET /lines/{line_id}

목록의 필드에 공정 설정 `stations`를 더해 돌려준다. `stations`는 `seq` 순서다.

```json
{
  "id": "c0a4b7de-6f0b-4b0e-8f43-6d6b3f1f0006",
  "line_code": "L006",
  "name": "L006 라인",
  "source": "generated",
  "seed": 6,
  "n_stations": 7,
  "total_workers": 13,
  "stations": [
    {"seq": 1, "name": "P1", "kind": "절단", "proc_time": 73.0, "workers": 2, "buffer": 7, "fail_rate": 0.02, "mttr": 180.0},
    {"seq": 2, "name": "P2", "kind": "가공", "proc_time": 27.0, "workers": 1, "buffer": 8, "fail_rate": 0.01, "mttr": 300.0},
    {"seq": 3, "name": "P3", "kind": "용접", "proc_time": 61.0, "workers": 2, "buffer": 2, "fail_rate": 0.01, "mttr": 180.0},
    {"seq": 4, "name": "P4", "kind": "조립", "proc_time": 102.0, "workers": 3, "buffer": 7, "fail_rate": 0.0, "mttr": 300.0},
    {"seq": 5, "name": "P5", "kind": "도장", "proc_time": 73.0, "workers": 2, "buffer": 4, "fail_rate": 0.03, "mttr": 180.0},
    {"seq": 6, "name": "P6", "kind": "검사", "proc_time": 65.0, "workers": 2, "buffer": 8, "fail_rate": 0.01, "mttr": 180.0},
    {"seq": 7, "name": "P7", "kind": "포장", "proc_time": 36.0, "workers": 1, "buffer": 6, "fail_rate": 0.01, "mttr": 180.0}
  ]
}
```

| 필드 | 설명 |
|---|---|
| `proc_time` | 평균 처리시간 (초/개, 작업자 1명 기준) |
| `workers` | 작업자 수. 동시에 처리하는 개수와 같다 |
| `buffer` | 공정 앞 버퍼 크기 (개). 첫 공정은 원자재 무한 공급이라 계산에 쓰지 않는다 |
| `fail_rate` | 작업 1건당 고장 확률 |
| `mttr` | 평균 수리시간 (초) |

고유 오류: `NOT_FOUND`

### 5.3 POST /lines/generate

시드로 가상 라인을 만든다. 같은 시드와 공정 수 범위는 항상 같은 라인을 만든다. 라인 코드는 `L`에 시드 세 자리를 붙인다.

| 필드 | 타입 | 필수 | 기본값 | 설명 |
|---|---|:---:|---|---|
| `count` | integer | | 1 | 만들 라인 수 (1~50) |
| `start_seed` | integer | O | | 첫 시드 (1~999). 라인마다 1씩 늘어난다 |
| `n_min` | integer | | 5 | 최소 공정 수 (5~20) |
| `n_max` | integer | | 7 | 최대 공정 수 (`n_min`~20) |

응답 `201 Created`: 새로 만든 라인과, 이미 있어서 건너뛴 라인 코드를 돌려준다. `created`는 5.1의 `items`와 같은 형식이다.

```json
{
  "created": [
    {"id": "c0a4b7de-6f0b-4b0e-8f43-6d6b3f1f0006", "line_code": "L006", "name": "L006 라인", "source": "generated", "seed": 6, "n_stations": 7, "total_workers": 13}
  ],
  "skipped": ["L007"]
}
```

### 5.4 PATCH /lines/{line_id}

라인 이름이나 공정의 기본 설정을 바꾼다. 과거 실험은 라인 설정 사본을 따로 저장하므로 영향을 받지 않는다.

| 필드 | 타입 | 필수 | 설명 |
|---|---|:---:|---|
| `name` | string | | 라인 이름 |
| `is_active` | boolean | | `false`면 목록에서 숨김 |
| `stations` | array | | 바꿀 공정만 보낸다. `name`(공정 이름)은 필수, 나머지는 바꿀 값만 |

```json
{
  "stations": [
    {"name": "P3", "workers": 3, "buffer": 4}
  ]
}
```

바꿀 수 있는 공정 값은 `proc_time`(5~200초), `workers`(1~5명), `buffer`(1~20개), `fail_rate`(0~0.10), `mttr`(0초 초과)이다. 자동 생성한 라인의 설정을 바꾸면 `source`가 `manual`로 바뀐다. 응답은 5.2와 같은 형식이다.

고유 오류: `NOT_FOUND`, `STATION_NOT_FOUND`

## 6. 장애와 상황

**상황(scenario)**은 라인 하나에 장애를 반영한 실험의 출발점이다. 시뮬레이션, 에이전트 실행, 비교는 모두 상황 하나를 기준으로 한다.

### 6.1 POST /disruption/parse

자연어 요청을 장애와 제약으로 해석한다. 저장하거나 실행하지 않는다. 화면은 해석 결과를 보여 주고, 사용자가 확인하거나 고친 값을 6.2와 8.1에 보낸다.

```json
{
  "line_id": "c0a4b7de-6f0b-4b0e-8f43-6d6b3f1f0006",
  "text": "오늘 용접 한 명 결근이야. 인원은 늘리지 말고 500개는 맞춰줘"
}
```

응답 `200 OK`

```json
{
  "disruptions": [
    {"kind": "absence", "station": "P3", "params": {"n": 1}, "description": "P3 작업자 1명 결원"}
  ],
  "goal": "인원을 늘리지 않고 하루 500개를 맞춘다",
  "constraints": {
    "no_headcount_increase": true,
    "keep_delivery": true,
    "min_throughput": 62.5,
    "max_extra_buffer": 4
  },
  "unresolved": []
}
```

`unresolved`에는 해석하지 못한 표현과 이유를 문장으로 담는다. 예: `"'3라인 기계'에 해당하는 공정을 찾지 못했습니다."`

고유 오류: `NOT_FOUND`, `LLM_UNAVAILABLE`

### 6.2 POST /disruption

라인에 장애를 반영해 상황을 만들고, 장애 전과 장애 방치 상태를 시뮬레이션한다.

| 필드 | 타입 | 필수 | 기본값 | 설명 |
|---|---|:---:|---|---|
| `line_id` | uuid | O | | 대상 라인 |
| `disruptions` | array | O | | 장애 목록 (0~3건). 순서대로 반영한다. 빈 배열은 장애가 없는 평상시 개선 탐색 |
| `seed` | integer | | 0 | 시뮬레이션 난수 시드 |

장애 항목은 `kind`, `station`, `params`로 이뤄진다.

| `kind` | 장애 | `params` | 기본값 | 범위 |
|---|---|---|---|---|
| `absence` | 인원 결원 | `n`: 빠진 작업자 수 | 1 | 1~4. 결원 후 1명 이상 남아야 함 |
| `slowdown` | 처리 속도 저하 | `factor`: 처리시간 배율 | 1.3 | 1.1~3.0 |
| `stoppage` | 설비 정지 | `minutes`: 정지 시간(분), `start_min`: 집계 시작 후 정지 시점(분) | 60, 0 | 10~240, 0~440 |

```json
{
  "line_id": "c0a4b7de-6f0b-4b0e-8f43-6d6b3f1f0006",
  "disruptions": [
    {"kind": "absence", "station": "P3", "params": {"n": 1}}
  ]
}
```

응답 `201 Created`

```json
{
  "scenario_id": "2f6d1f0a-0a55-4a8e-b0c4-9a3b9f6e1001",
  "line_code": "L006",
  "seed": 0,
  "disruptions": [
    {"kind": "absence", "station": "P3", "params": {"n": 1}, "description": "P3 작업자 1명 결원"}
  ],
  "normal": {
    "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2001",
    "throughput": 88.31, "avg_wait": 728.5, "avg_flow": 1184.0,
    "bottleneck": "P5", "bottleneck_util": 0.97,
    "total_workers": 13, "total_buffer": 35
  },
  "disrupted": {
    "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2002",
    "throughput": 57.47, "avg_wait": 772.2, "avg_flow": 1224.6,
    "bottleneck": "P3", "bottleneck_util": 0.99,
    "total_workers": 12, "total_buffer": 35
  },
  "impact_pct": -34.92
}
```

`impact_pct`는 장애 전 대비 장애 방치 처리량의 변화율이다. 화면은 이 값으로 "이대로 두면 처리량 88.3 → 57.5개/h (-34.9%)"를 표시한다.

고유 오류: `NOT_FOUND`, `STATION_NOT_FOUND`, `NO_WORKER_LEFT`

### 6.3 GET /scenarios

실험 기록을 최신순으로 조회한다.

| 쿼리 | 타입 | 설명 |
|---|---|---|
| `line_id` | uuid | 해당 라인만 조회 |
| `mine` | boolean | `true`면 내가 만든 기록만 조회 |

```json
{
  "items": [
    {
      "scenario_id": "2f6d1f0a-0a55-4a8e-b0c4-9a3b9f6e1001",
      "line_code": "L006",
      "disruptions": ["P3 작업자 1명 결원"],
      "normal_throughput": 88.31,
      "disrupted_throughput": 57.47,
      "best_throughput": 69.91,
      "created_by": "김반장",
      "created_at": "2026-12-23T00:50:00Z"
    }
  ],
  "total": 1
}
```

`best_throughput`은 제약을 통과한 에이전트 추천안 중 가장 높은 처리량이다. 추천안이 없으면 `null`이다.

### 6.4 GET /scenarios/{scenario_id}

6.2의 응답에 다음 필드를 더해 돌려준다. 화면을 다시 열었을 때 이전 상태를 복원하는 데 쓴다.

| 필드 | 설명 |
|---|---|
| `line_snapshot` | 상황을 만든 시점의 라인 설정 |
| `agent_runs` | 에이전트 실행 목록. `agent_run_id`, `goal`, `status`, `started_at` |
| `manual_experiments` | 직접 조정한 실험 목록. 7.1의 응답에서 `stations`를 뺀 형식 |

고유 오류: `NOT_FOUND`

## 7. 시뮬레이션

### 7.1 POST /simulate

사용자가 슬라이더로 조정한 안을 시뮬레이션하고 제약을 검사한다. 변경은 장애 방치 상태를 기준으로 하며, 바꾼 값만 보낸다. 에이전트의 실험 예산은 쓰지 않는다.

| 필드 | 타입 | 필수 | 설명 |
|---|---|:---:|---|
| `scenario_id` | uuid | O | 대상 상황 |
| `changes` | array | O | 변경 목록. `station`, `param`, `value` |
| `constraints` | object | | 검사할 제약. 생략하면 8.1의 기본값 |

| `param` | 의미 | 범위 |
|---|---|---|
| `workers` | 작업자 수 (명) | 1~5 |
| `buffer` | 앞 버퍼 크기 (개). 첫 공정은 불가 | 1~20 |
| `proc_time` | 처리시간 (초) | 5~200 |
| `fail_rate` | 고장 확률 | 0~0.10 |

```json
{
  "scenario_id": "2f6d1f0a-0a55-4a8e-b0c4-9a3b9f6e1001",
  "changes": [
    {"station": "P3", "param": "workers", "value": 2},
    {"station": "P3", "param": "buffer", "value": 8}
  ]
}
```

응답 `200 OK`. 제약을 어겨도 결과는 돌려주고, 어긴 이유를 `violations`에 담는다.

```json
{
  "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2003",
  "source": "manual",
  "changes": [
    {"station": "P3", "param": "workers", "value": 2},
    {"station": "P3", "param": "buffer", "value": 8}
  ],
  "throughput": 88.58,
  "delta_pct": 54.13,
  "avg_wait": 814.6,
  "avg_flow": 1270.1,
  "bottleneck": "P5",
  "bottleneck_util": 0.975,
  "total_workers": 13,
  "total_buffer": 41,
  "constraint_ok": false,
  "violations": ["인원 증원 (12→13명)", "버퍼 한도 초과 (+6칸)"],
  "stations": [
    {"seq": 1, "name": "P1", "kind": "절단", "proc_time": 73.0, "workers": 2, "buffer": null, "fail_rate": 0.02, "utilization": 0.963, "blocked": 0.036, "starved": 0.0, "capacity_per_h": 94.0},
    {"seq": 2, "name": "P2", "kind": "가공", "proc_time": 27.0, "workers": 1, "buffer": 8, "fail_rate": 0.01, "utilization": 0.735, "blocked": 0.116, "starved": 0.148, "capacity_per_h": 120.0},
    {"seq": 3, "name": "P3", "kind": "용접", "proc_time": 61.0, "workers": 2, "buffer": 8, "fail_rate": 0.01, "utilization": 0.795, "blocked": 0.142, "starved": 0.062, "capacity_per_h": 114.6},
    {"seq": 4, "name": "P4", "kind": "조립", "proc_time": 102.0, "workers": 3, "buffer": 7, "fail_rate": 0.0, "utilization": 0.85, "blocked": 0.132, "starved": 0.017, "capacity_per_h": 105.9},
    {"seq": 5, "name": "P5", "kind": "도장", "proc_time": 73.0, "workers": 2, "buffer": 4, "fail_rate": 0.03, "utilization": 0.975, "blocked": 0.014, "starved": 0.01, "capacity_per_h": 91.8},
    {"seq": 6, "name": "P6", "kind": "검사", "proc_time": 65.0, "workers": 2, "buffer": 8, "fail_rate": 0.01, "utilization": 0.84, "blocked": 0.038, "starved": 0.119, "capacity_per_h": 107.8},
    {"seq": 7, "name": "P7", "kind": "포장", "proc_time": 36.0, "workers": 1, "buffer": 6, "fail_rate": 0.01, "utilization": 0.94, "blocked": 0.0, "starved": 0.057, "capacity_per_h": 95.2}
  ]
}
```

| 필드 | 설명 |
|---|---|
| `delta_pct` | 장애 방치 대비 처리량 변화율 (%) |
| `avg_wait` | 제품 1개의 평균 대기시간 (초) |
| `avg_flow` | 제품 1개가 라인을 통과하는 평균 시간 (초) |
| `bottleneck` | 가동률이 가장 높은 공정 |
| `utilization` | 공정 가동률 |
| `blocked` | 다음 버퍼가 가득 차 멈춘 시간 비율 |
| `starved` | 앞에서 올 작업물이 없어 기다린 시간 비율 |
| `capacity_per_h` | 고장 수리시간을 포함한 이론 처리능력 (개/h) |

고유 오류: `NOT_FOUND`, `STATION_NOT_FOUND`

### 7.2 GET /experiments/{experiment_id}

저장된 실험의 상세 지표를 조회한다. 응답은 7.1과 같은 형식이며, 에이전트 실험은 `run_no`, `hypothesis`, `verdict`가 추가된다.

고유 오류: `NOT_FOUND`

## 8. 에이전트

### 8.1 POST /agent/run

에이전트가 가설을 세우고 가상 라인에서 실험해 추천안을 찾는다. 비교를 위해 AI 단독 제안도 함께 구해 같은 시뮬레이터로 채점한다. 진행 상황은 SSE로 보낸다.

| 필드 | 타입 | 필수 | 기본값 | 설명 |
|---|---|:---:|---|---|
| `scenario_id` | uuid | O | | 대상 상황 |
| `goal` | string | O | | 요청 문장 (1~500자) |
| `constraints` | object | | 아래 표 | 제약 |
| `budget` | integer | | 20 | 실험 예산 (5~30회) |

| `constraints` 필드 | 타입 | 기본값 | 설명 |
|---|---|---|---|
| `no_headcount_increase` | boolean | `true` | 총 작업자 수를 늘리지 않는다 |
| `keep_delivery` | boolean | `true` | 처리량이 `min_throughput` 이상이어야 한다 |
| `min_throughput` | number | `null` | 납기 기준 처리량 (개/h). `null`이면 장애 방치 상태의 처리량 |
| `max_extra_buffer` | integer | 4 | 전체 버퍼 증가 한도 (0~10칸) |

에이전트가 바꿀 수 있는 값은 작업자 수와 버퍼뿐이다. 제약은 LLM의 판단이 아니라 코드로 검사하며, 제약을 어긴 안은 추천안이 될 수 없다.

요청 문장에 "P3 작업자는 옮기지 마"처럼 조건이 있으면 에이전트가 실험 전에 읽어 등록한다. 등록한 조건은 제약과 똑같이 모든 실험에서 코드로 검사하고, 실행 중에 완화할 수 없다. 조건의 종류는 8.3에 있다.

```json
{
  "scenario_id": "2f6d1f0a-0a55-4a8e-b0c4-9a3b9f6e1001",
  "goal": "인원을 늘리지 않고 하루 500개를 맞춘다",
  "constraints": {"no_headcount_increase": true, "keep_delivery": true, "min_throughput": 62.5, "max_extra_buffer": 4},
  "budget": 20
}
```

응답 `200 OK`, `Content-Type: text/event-stream`

| 이벤트 | 시점 | 데이터 |
|---|---|---|
| `run_started` | 실행 시작 | `agent_run_id`, `mode`, `model`, `budget` |
| `message` | 에이전트의 설명, 시스템 안내 | `seq`, `role`, `content` |
| `experiment` | 실험 1회 완료 | 실험 결과 요약, `remaining_budget` |
| `completed` | 정상 종료 | 추천안, 리포트, 사용량 |
| `error` | 실패 | 2.3의 `error` 객체 |

```text
event: run_started
data: {"agent_run_id": "9c7a4e3b-51f2-4f0b-8d0d-7e6f5a4b3001", "mode": "offline", "model": null, "budget": 20}

event: experiment
data: {"experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2004", "run_no": 1, "hypothesis": "P6→P3 인원 1명 이동", "changes": [{"station": "P6", "param": "workers", "delta": -1}, {"station": "P3", "param": "workers", "delta": 1}], "throughput": 53.33, "delta_pct": -7.2, "bottleneck": "P6", "constraint_ok": false, "violations": ["납기 미달 (53.3 < 62.5개/h)"], "verdict": "violation", "remaining_budget": 19}

event: experiment
data: {"experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2005", "run_no": 2, "hypothesis": "P4→P3 인원 1명 이동", "changes": [{"station": "P4", "param": "workers", "delta": -1}, {"station": "P3", "param": "workers", "delta": 1}], "throughput": 69.91, "delta_pct": 21.65, "bottleneck": "P4", "constraint_ok": true, "violations": [], "verdict": "accepted", "remaining_budget": 18}

event: completed
data: {"agent_run_id": "9c7a4e3b-51f2-4f0b-8d0d-7e6f5a4b3001", "final_experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2005", "improved": true, "report": "조립(P4)에서 1명을 용접(P3)으로 옮기면 처리량이 69.91개/h로 오릅니다.", "runs_used": 4, "tokens": 0, "seconds": 0.4}
```

위 예시는 중간 이벤트를 줄여 적었다. `tokens`와 `seconds`는 실행마다 달라진다.

판정(`verdict`)은 지금까지 가장 좋은 안과 비교해 정한다.

| 값 | 화면 표시 | 기준 |
|---|---|---|
| `accepted` | 채택 | 가장 좋은 안보다 처리량이 1% 넘게 높음 |
| `negligible` | 효과 미미 | 차이가 1% 이내 |
| `rejected` | 폐기 | 1% 넘게 낮음 |
| `violation` | 폐기 (제약 위반) | 제약이나 요청 조건을 하나라도 어김 |

**처리 규칙**

- 조건을 만족하는 개선안이 없으면 `improved`는 `false`이고, `final_experiment_id`는 장애 방치 실험을 가리킨다. 화면은 "제약 안에서 나은 안을 찾지 못했습니다"를 표시한다.
- 연결이 끊겨도 서버는 실행을 계속하고 결과를 저장한다. 화면은 8.2로 결과를 가져온다.
- 서버가 중단되어 10분 넘게 진행이 없는 실행은 `failed`로 바꾸고, 같은 상황에서 다시 실행할 수 있게 한다.
- 이벤트가 15초 동안 없으면 연결을 유지하기 위해 주석 줄(`: ping`)을 보낸다.
- LLM API 키가 없으면 규칙 기반 모드로 실행하고 `mode`를 `offline`, `model`을 `null`로 표시한다.
- 스트리밍을 시작한 뒤 생긴 오류는 HTTP 상태 대신 `error` 이벤트로 알리고, 실행 상태를 `failed`로 저장한다.

고유 오류: `NOT_FOUND`, `AGENT_ALREADY_RUNNING`, `LLM_UNAVAILABLE`

### 8.2 GET /agent/runs/{agent_run_id}

실행 결과와 전체 기록을 조회한다.

| 필드 | 설명 |
|---|---|
| `agent_run_id`, `scenario_id` | 실행과 상황 ID |
| `goal`, `constraints`, `budget` | 요청 내용 |
| `request_conditions` | 요청 문장에서 읽은 조건 목록. 형식은 8.3 |
| `mode`, `model` | 실행 방식과 모델 |
| `status` | `running`, `completed`, `failed` |
| `final_experiment_id`, `improved`, `report` | 추천안과 근거. 실행 중이면 `null` |
| `runs_used`, `tokens`, `seconds` | 사용량 |
| `error_message` | 실패 사유 |
| `messages` | 대화 기록. `seq`, `role`, `content`, `created_at` |
| `experiments` | 실험 기록. `experiment` 이벤트에서 `remaining_budget`을 뺀 형식 |

고유 오류: `NOT_FOUND`

### 8.3 에이전트 내부 도구

에이전트가 실행 중에 스스로 호출하는 도구다. 외부에 공개하는 API가 아니다.

| 도구 | 입력 | 결과 | 예산 |
|---|---|---|:---:|
| `set_conditions` | `conditions` | 등록된 조건 목록 | - |
| `run_simulation` | `hypothesis`, `changes` | 처리량, 변화율, 병목, 제약 통과 여부, 판정 | 1회 |
| `move_worker` | `hypothesis`, `from_station`, `to_station`, `base_run_id` | `run_simulation`과 같음. 작업자 1명을 옮겨 실험한다 | 1회 |
| `get_kpi` | `run_id` | 공정별 지표 | - |
| `get_bottleneck` | `run_id` | 병목 공정과 가동률 순위 | - |
| `compare` | `run_a`, `run_b` | 두 실험의 처리량 차이 | - |
| `finish` | `run_id`, `report` | 최종안 선택 후 종료 | - |

`set_conditions`는 실험을 시작하기 전에 쓰며, 요청에서 읽은 조건을 등록한다. `conditions`의 항목은 `quote`(조건이 적힌 구절), `type`, `stations`, `limit`로 이뤄진다. 조건이 없는 요청이면 빈 배열을 넣는다. 서로 모순되는 조건이면 `error`를 돌려주고 다시 읽게 한다.

| `type` | 의미 | 함께 쓰는 값 |
|---|---|---|
| `station_workers_fixed` | 특정 공정의 작업자 수를 바꾸지 않는다 | `stations` |
| `all_workers_fixed` | 모든 공정의 작업자 수를 바꾸지 않는다 | - |
| `all_buffers_fixed` | 버퍼를 바꾸지 않는다 | - |
| `max_workers_moved` | 옮기는 작업자 수의 한도 | `limit` (명) |
| `max_buffer_increase` | 늘리는 버퍼 합계의 한도 | `limit` (칸) |
| `other` | 코드로 검사할 수 없는 조건 | - |

`other` 조건이 있으면 처리량이 더 높은 안이 있어도 에이전트가 고른 안을 바꾸지 않는다.

도구의 `run_id`는 한 실행 안의 실험 번호로, API의 `run_no`와 같다. 0은 장애 방치 상태를 뜻한다.

`move_worker`는 `base_run_id` 실험의 변경 위에 인원 이동을 더한다. 0이면 장애 방치 상태에서 시작한다.

이미 한 실험을 다시 요청하면 예산을 쓰지 않고 이전 결과를 `duplicate: true`와 함께 돌려준다. `move_worker`에 없는 공정이나 없는 `base_run_id`, 또는 같은 공정끼리의 이동을 넣으면 예산을 쓰지 않고 `error`를 돌려준다. 새 실험 없이 중복이나 오류 요청이 3번 이어지면 실행을 끝내고 그때까지 가장 좋은 안을 추천한다.

## 9. 비교

### 9.1 POST /compare

저장된 결과를 모아 안을 나란히 비교한다. 새로 시뮬레이션하지 않는다.

| 필드 | 타입 | 필수 | 설명 |
|---|---|:---:|---|
| `scenario_id` | uuid | O | 대상 상황 |
| `agent_run_id` | uuid | | 비교할 실행. 생략하면 가장 최근에 완료된 실행 |
| `manual_experiment_id` | uuid | | 함께 비교할 직접 조정안 |

응답 `200 OK`

```json
{
  "scenario_id": "2f6d1f0a-0a55-4a8e-b0c4-9a3b9f6e1001",
  "agent_run_id": "9c7a4e3b-51f2-4f0b-8d0d-7e6f5a4b3001",
  "rows": [
    {"source": "normal", "label": "기준 (장애 전)", "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2001", "throughput": 88.31, "delta_pct": 53.66, "constraint_ok": null, "violations": [], "changes": []},
    {"source": "disrupted", "label": "장애 방치", "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2002", "throughput": 57.47, "delta_pct": 0.0, "constraint_ok": null, "violations": [], "changes": []},
    {"source": "llm_only", "label": "AI 단독 제안 (미검증)", "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2008", "throughput": 53.33, "delta_pct": -7.2, "constraint_ok": false, "violations": ["납기 미달 (53.3 < 62.5개/h)"], "changes": [{"station": "P6", "param": "workers", "delta": -1}, {"station": "P3", "param": "workers", "delta": 1}, {"station": "P3", "param": "buffer", "delta": 3}]},
    {"source": "agent", "label": "에이전트 추천안 (검증됨)", "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2005", "throughput": 69.91, "delta_pct": 21.65, "constraint_ok": true, "violations": [], "changes": [{"station": "P4", "param": "workers", "delta": -1}, {"station": "P3", "param": "workers", "delta": 1}]}
  ]
}
```

- `normal`과 `disrupted`는 비교 기준이라 제약을 검사하지 않으므로 `constraint_ok`가 `null`이다.
- 직접 조정안을 지정하면 `source`가 `manual`인 행이 추가된다.
- 완료된 에이전트 실행이 없으면 `agent_run_id`는 `null`이고, `llm_only`와 `agent` 행은 나오지 않는다.

고유 오류: `NOT_FOUND`

## 10. 작업 지시

작업 지시 메일은 관리자가 승인해야만 발송된다. AI 에이전트는 이 API를 호출하지 않는다.

![작업 지시 상태도](images/api_work_order_status.png)

### 10.1 POST /notify/draft

선택한 안으로 메일 초안을 만든다. 장애 상황, 변경 배치, 예상 처리량을 본문에 채우고, 시뮬레이션 기준이라는 안내를 항상 넣는다.

| 필드 | 타입 | 필수 | 설명 |
|---|---|:---:|---|
| `experiment_id` | uuid | O | 적용할 안. `source`가 `agent` 또는 `manual`이고 제약을 통과한 실험 |
| `recipients` | array | O | 수신자 이메일 (1~20명) |

응답 `201 Created`

```json
{
  "work_order_id": "e1b2c3d4-0f1e-4d2c-8b3a-6a5b4c3d4001",
  "scenario_id": "2f6d1f0a-0a55-4a8e-b0c4-9a3b9f6e1001",
  "experiment_id": "5d3c1c1e-6b8f-4d57-9a0e-1f2b3c4d2005",
  "status": "draft",
  "subject": "[작업 지시] L006 라인 인원 배치 변경",
  "body": "상황: P3(용접) 작업자 1명 결원\n변경: P4(조립) 작업자 1명을 P3(용접)으로 이동\n예상 처리량: 57.5 → 69.9개/h (+21.6%)\n\n※ 가상 라인 시뮬레이션 기준 예측입니다.",
  "recipients": ["line-leader@example.com"],
  "created_by": "김반장",
  "requested_at": null,
  "decided_by": null,
  "decided_at": null,
  "reject_reason": null,
  "sent_at": null,
  "created_at": "2026-12-23T00:55:00Z"
}
```

고유 오류: `NOT_FOUND`, `CONSTRAINT_VIOLATED`

### 10.2 GET /notify

작업 지시를 최신순으로 조회한다. 기본 계정은 자신이 만든 것만, 관리자는 전체를 볼 수 있다. `status` 쿼리로 상태를 거를 수 있다. 관리자의 승인 대기함은 `GET /notify?status=pending`이다. `items`는 10.1의 응답과 같은 형식이다.

### 10.3 PATCH /notify/{work_order_id}

`subject`, `body`, `recipients` 중 바꿀 값만 보낸다. `draft`와 `rejected` 상태에서만 수정할 수 있고, 반려된 지시를 수정하면 반려 기록을 비우고 `draft`로 돌아간다. 승인 대기 중에는 수정할 수 없으므로 관리자가 본 내용 그대로 발송된다.

고유 오류: `NOT_FOUND`, `INVALID_STATUS`

### 10.4 POST /notify/{work_order_id}/request

초안을 관리자에게 승인 요청한다. 요청 본문은 없다. 상태가 `draft`에서 `pending`으로 바뀐다. 응답은 10.1과 같은 형식이다.

고유 오류: `NOT_FOUND`, `INVALID_STATUS`

### 10.5 POST /notify/{work_order_id}/reject

승인 요청을 반려한다. 상태가 `pending`에서 `rejected`로 바뀐다. 응답은 10.1과 같은 형식이다.

```json
{"reason": "P4 조립은 오늘 신입이라 이동이 어렵습니다."}
```

`reason`은 필수다 (1~500자).

고유 오류: `NOT_FOUND`, `INVALID_STATUS`

### 10.6 POST /notify/send

작업 지시를 승인하고 메일을 발송한다. 관리자가 직접 만든 초안은 승인 요청 없이 바로 발송할 수 있다.

```json
{"work_order_id": "e1b2c3d4-0f1e-4d2c-8b3a-6a5b4c3d4001"}
```

응답 `200 OK`

```json
{
  "work_order_id": "e1b2c3d4-0f1e-4d2c-8b3a-6a5b4c3d4001",
  "status": "sent",
  "dry_run": false,
  "sent_at": "2026-12-23T01:00:00Z",
  "deliveries": [
    {"recipient": "line-leader@example.com", "status": "sent", "error_message": null}
  ]
}
```

**처리 규칙**

- `draft`, `pending`, `failed` 상태에서만 발송할 수 있다. 상태를 `sending`으로 먼저 바꾼 요청 하나만 발송하므로, 버튼을 두 번 눌러도 메일은 한 번만 나간다.
- 재발송할 때는 아직 받지 못한 수신자에게만 보낸다.
- 시험 모드(`DRY_RUN=true`)에서는 메일을 보내지 않고 `dry_run` 기록만 남기며, 작업 지시 상태는 바뀌지 않는다. 평가와 개발 환경은 항상 시험 모드로 실행한다.
- 개발 환경에서는 환경변수로 허용한 주소에만 보낸다.
- `sending` 상태가 10분 넘게 이어지면 서버 중단으로 보고 `failed`로 바꾼다.

고유 오류: `NOT_FOUND`, `INVALID_STATUS`

## 11. 평가

평가는 서버에서 스크립트로 실행하고, API는 저장된 결과만 조회한다. 같은 문제를 여러 방식으로 풀어 AI 단독 제안, 규칙 기반, 에이전트를 비교한다. 모델을 비교할 때는 모델만 바꿔 실행한 평가끼리 비교한다.

| `condition` | 방식 |
|---|---|
| `llm_only` | AI 단독. 라인 정보만 보고 한 번 제안 |
| `llm_tool` | AI 단독에 실험 도구를 추가 |
| `agent_loop` | 실험 결과를 보고 가설을 고쳐 가며 반복 |
| `agent_full` | 반복 실험에 제약 검사까지 갖춘 에이전트 |
| `rule_based` | AI 없이 정해진 규칙으로 탐색 |
| `rule_with_conditions` | 규칙 기반에 요청 조건을 사람이 입력 |
| `random`, `grid` | 무작위 탐색, 격자 탐색 |

### 11.1 GET /eval/summary

| 쿼리 | 타입 | 설명 |
|---|---|---|
| `eval_run_id` | uuid | 조회할 평가. 생략하면 가장 최근 평가 |

```json
{
  "eval_run_id": "a7d6c5b4-3e2f-4a1b-9c8d-2b1a0f9e5001",
  "mode": "openai",
  "model": "gpt-4o-mini",
  "budget": 20,
  "n_cases": 20,
  "created_at": "2026-12-23T03:37:36Z",
  "conditions": [
    {"condition": "llm_only", "worse_rate": 15.0, "violation_rate": 85.0, "condition_violation_rate": 5.0, "mean_delta_pct": 6.46, "mean_runs": 0.0, "mean_tokens": 540},
    {"condition": "rule_based", "worse_rate": 0.0, "violation_rate": 0.0, "condition_violation_rate": 20.0, "mean_delta_pct": 12.18, "mean_runs": 4.4, "mean_tokens": 0},
    {"condition": "agent_full", "worse_rate": 0.0, "violation_rate": 0.0, "condition_violation_rate": 0.0, "mean_delta_pct": 9.08, "mean_runs": 12.8, "mean_tokens": 55633}
  ]
}
```

| 필드 | 설명 |
|---|---|
| `worse_rate` | 악화 비율 (%). 장애 방치보다 처리량이 1% 넘게 떨어진 문제의 비율 |
| `violation_rate` | 기본 제약 위반률 (%) |
| `condition_violation_rate` | 요청 조건 위반률 (%) |
| `mean_delta_pct` | 장애 방치 대비 평균 처리량 변화율 (%). 제약이나 조건을 어긴 안도 포함 |
| `mean_runs`, `mean_tokens` | 문제당 평균 실험 횟수와 토큰 수 |

고유 오류: `NOT_FOUND`

### 11.2 GET /eval/cases

문제별 결과를 문제 번호 순으로 조회한다.

| 쿼리 | 타입 | 설명 |
|---|---|---|
| `eval_run_id` | uuid | 조회할 평가. 생략하면 가장 최근 평가 |
| `worse_only` | boolean | `true`면 AI 단독 제안이 악화된 문제만 조회 |

```json
{
  "items": [
    {
      "case_no": 19,
      "line_code": "L119",
      "n_stations": 6,
      "disruption": "P5 작업자 1명 결원",
      "goal": "검사(P6) 쪽은 숙련공이라 인원 변동 없이 가고, 버퍼 증설은 합계 두 칸 안에서만 해줘. 산출 좀 올려보자.",
      "normal_tp": 67.33,
      "disrupted_tp": 41.02,
      "results": [
        {"condition": "rule_based", "throughput": 50.22, "delta_pct": 22.43, "violations": [], "condition_violations": ["P6 작업자 변경"], "runs_used": 6},
        {"condition": "agent_full", "throughput": 42.76, "delta_pct": 4.24, "violations": [], "condition_violations": [], "runs_used": 10}
      ]
    }
  ],
  "total": 20
}
```

위 예시는 문제 1건과 결과 2건만 적었다.

고유 오류: `NOT_FOUND`

## 12. 구현 구조

API 서버는 시뮬레이터와 에이전트 모듈을 불러 쓰고, 요청 검증, 권한 확인, 저장을 맡는다.

| API | 사용하는 모듈 | 저장 테이블 |
|---|---|---|
| `/lines/generate` | `sim.generate_line` | `lines`, `stations` |
| `/disruption/parse` | LLM API | 없음 |
| `/disruption` | `sim.apply_disruption`, `sim.simulate` | `scenarios`, `disruptions`, `experiments`, `experiment_station_kpis` |
| `/simulate` | `agent.apply_changes`, `agent.check`, `sim.simulate` | `experiments`, `experiment_station_kpis` |
| `/agent/run` | `agent.run_agent`, `agent.llm_only` | `agent_runs`, `agent_messages`, `experiments`, `experiment_station_kpis` |
| `/compare` | 없음 (저장 결과 조회) | 없음 |
| `/notify/*` | 메일 발송 모듈 | `work_orders`, `work_order_deliveries` |
| `/eval/*` | `evaluation` 실행 결과 조회 | 없음 (평가 스크립트가 `eval_*`에 저장) |

| 환경변수 | 용도 |
|---|---|
| `OPENAI_API_KEY`, `OPENAI_MODEL` | LLM 호출. 모델 기본값은 `gpt-4o-mini` |
| `SUPABASE_URL`, `SUPABASE_SECRET_KEY` | 토큰 검증, DB 접근 |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | 메일 발송 |
| `DRY_RUN` | `true`면 메일을 실제로 보내지 않음. 기본값 `true` |
| `MAIL_ALLOWLIST` | 개발 환경에서 허용할 수신자 주소 |
