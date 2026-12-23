-- What-if 팩토리 데이터베이스 스키마 v1.0 (Supabase / PostgreSQL)
-- Supabase SQL Editor에서 위에서부터 한 번에 실행한다. auth.users는 Supabase Auth가 이미 만들어 둔 테이블이다.

-- 1. 열거형 -------------------------------------------------------------
create type user_role         as enum ('user', 'admin');
create type line_source       as enum ('generated', 'manual');
create type disruption_kind   as enum ('absence', 'slowdown', 'stoppage');
create type run_status        as enum ('running', 'completed', 'failed');
create type llm_mode          as enum ('openai', 'offline');
create type message_role      as enum ('user', 'assistant', 'tool', 'system');
create type experiment_source as enum ('normal', 'disrupted', 'manual', 'llm_only', 'agent');
create type experiment_verdict as enum ('baseline', 'accepted', 'rejected', 'violation', 'negligible');
create type work_order_status as enum ('draft', 'pending', 'sending', 'sent', 'rejected', 'failed');
create type delivery_status   as enum ('sent', 'failed', 'dry_run');
create type eval_condition    as enum ('llm_only', 'llm_tool', 'agent_loop', 'agent_full', 'rule_based', 'rule_with_conditions', 'random', 'grid');

-- 2. 계정 ---------------------------------------------------------------
create table profiles (
  id           uuid primary key references auth.users (id) on delete restrict,
  email        text not null unique,
  display_name text not null,
  role         user_role not null default 'user',
  is_active    boolean not null default true,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);
comment on table  profiles is '사용자 프로필과 권한';
comment on column profiles.id is 'Supabase Auth 사용자 ID';
comment on column profiles.email is '로그인 이메일 (auth.users에서 복사)';
comment on column profiles.display_name is '화면에 표시할 이름';
comment on column profiles.role is '권한. user=기본 계정, admin=공장 관리자';
comment on column profiles.is_active is 'false면 로그인해도 API 사용 불가 (삭제 대신 사용)';
comment on column profiles.created_at is '가입 시각';
comment on column profiles.updated_at is '마지막 수정 시각';

-- 3. 가상 라인 ------------------------------------------------------------
create table lines (
  id         uuid primary key default gen_random_uuid(),
  line_code  text not null unique,
  name       text not null,
  source     line_source not null default 'generated',
  seed       integer,
  is_active  boolean not null default true,
  created_by uuid references profiles (id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (source <> 'generated' or seed is not null)
);
comment on table  lines is '가상 생산 라인';
comment on column lines.id is '라인 ID';
comment on column lines.line_code is '라인 코드. 예: L006';
comment on column lines.name is '라인 이름';
comment on column lines.source is '만든 방법. generated=시드로 자동 생성, manual=직접 입력';
comment on column lines.seed is '생성 시드. 같은 시드는 같은 라인을 만든다';
comment on column lines.is_active is 'false면 목록에서 숨김 (과거 실험 보존을 위해 삭제하지 않음)';
comment on column lines.created_by is '만든 사용자. 시스템이 만든 라인은 비어 있음';
comment on column lines.created_at is '생성 시각';
comment on column lines.updated_at is '마지막 수정 시각';

create table stations (
  id         uuid primary key default gen_random_uuid(),
  line_id    uuid not null references lines (id) on delete cascade,
  seq        smallint not null check (seq between 1 and 20),
  name       text not null,
  kind       text not null,
  proc_time  numeric(6,1) not null check (proc_time > 0),
  workers    smallint not null check (workers between 1 and 5),
  buffer     smallint not null check (buffer between 1 and 20),
  fail_rate  numeric(4,3) not null default 0 check (fail_rate between 0 and 1),
  mttr       numeric(6,1) not null default 120 check (mttr > 0),
  unique (line_id, seq),
  unique (line_id, name)
);
comment on table  stations is '라인을 구성하는 공정의 기본 설정';
comment on column stations.id is '공정 ID';
comment on column stations.line_id is '소속 라인';
comment on column stations.seq is '라인 안의 순서 (1부터, 최대 20)';
comment on column stations.name is '공정 이름. 예: P3';
comment on column stations.kind is '공정 종류. 예: 용접, 검사, 포장';
comment on column stations.proc_time is '평균 처리시간 (초/개, 작업자 1명 기준)';
comment on column stations.workers is '작업자 수 (명) = 동시에 처리하는 개수';
comment on column stations.buffer is '공정 앞 버퍼 크기 (개). 첫 공정은 원자재 무한 공급이라 계산에 쓰지 않음';
comment on column stations.fail_rate is '작업 1건당 고장 확률 (0~1)';
comment on column stations.mttr is '평균 수리시간 (초)';

-- 4. 상황과 장애 -----------------------------------------------------------
create table scenarios (
  id            uuid primary key default gen_random_uuid(),
  line_id       uuid not null references lines (id),
  line_snapshot jsonb not null,
  seed          integer not null default 0,
  created_by    uuid not null references profiles (id),
  created_at    timestamptz not null default now()
);
comment on table  scenarios is '실험의 출발점이 되는 상황 (라인 + 장애)';
comment on column scenarios.id is '상황 ID';
comment on column scenarios.line_id is '대상 라인';
comment on column scenarios.line_snapshot is '상황을 만든 시점의 라인 설정 사본 (장애 반영 전)';
comment on column scenarios.seed is '시뮬레이션 난수 시드. 한 상황의 모든 실험이 같은 값을 쓴다';
comment on column scenarios.created_by is '만든 사용자';
comment on column scenarios.created_at is '생성 시각';

create table disruptions (
  id           uuid primary key default gen_random_uuid(),
  scenario_id  uuid not null references scenarios (id) on delete cascade,
  seq          smallint not null default 1 check (seq between 1 and 3),
  kind         disruption_kind not null,
  station_name text not null,
  params       jsonb not null default '{}'::jsonb,
  description  text not null,
  unique (scenario_id, seq)
);
comment on table  disruptions is '상황에 반영한 장애. 행이 없으면 정상 상태';
comment on column disruptions.id is '장애 ID';
comment on column disruptions.scenario_id is '소속 상황';
comment on column disruptions.seq is '반영 순서 (1부터, 최대 3건)';
comment on column disruptions.kind is '장애 종류. absence=결원, slowdown=속도 저하, stoppage=설비 정지';
comment on column disruptions.station_name is '대상 공정 이름. 예: P3';
comment on column disruptions.params is '장애별 값. 결원 {n}, 속도 저하 {factor}, 설비 정지 {start_min, minutes}';
comment on column disruptions.description is '화면 표시 문구. 예: P3 작업자 1명 결원';

-- 5. 에이전트 실행과 실험 ----------------------------------------------------
create table agent_runs (
  id                    uuid primary key default gen_random_uuid(),
  scenario_id           uuid not null references scenarios (id) on delete cascade,
  goal                  text not null,
  no_headcount_increase boolean not null default true,
  keep_delivery         boolean not null default true,
  min_throughput        numeric(8,2) check (min_throughput > 0),
  max_extra_buffer      smallint not null default 4 check (max_extra_buffer between 0 and 10),
  request_conditions    jsonb not null default '[]'::jsonb check (jsonb_typeof(request_conditions) = 'array'),
  budget                smallint not null default 20 check (budget between 5 and 30),
  mode                  llm_mode not null,
  model                 text,
  status                run_status not null default 'running',
  final_experiment_id   uuid,
  report                text,
  runs_used             smallint not null default 0,
  tokens                integer not null default 0,
  seconds               numeric(7,1),
  error_message         text,
  created_by            uuid not null references profiles (id),
  started_at            timestamptz not null default now(),
  finished_at           timestamptz,
  unique (id, scenario_id),
  check (mode = 'offline' or model is not null),
  check (runs_used between 0 and budget),
  check (status <> 'completed' or final_experiment_id is not null)
);
comment on table  agent_runs is 'AI 에이전트 실행 1회 (요청, 제약, 결과)';
comment on column agent_runs.id is '실행 ID';
comment on column agent_runs.scenario_id is '대상 상황';
comment on column agent_runs.goal is '사용자가 입력한 요청 문장';
comment on column agent_runs.no_headcount_increase is '제약: 인원 증원 불가';
comment on column agent_runs.keep_delivery is '제약: 납기 유지';
comment on column agent_runs.min_throughput is '납기 기준 처리량 (개/h). 비어 있으면 장애 방치 상태의 처리량';
comment on column agent_runs.max_extra_buffer is '제약: 전체 버퍼 증가 한도 (칸)';
comment on column agent_runs.request_conditions is '요청 문장에서 읽은 조건 목록 [{quote, type, stations, limit}]';
comment on column agent_runs.budget is '실험 예산 (회)';
comment on column agent_runs.mode is 'openai=실제 LLM, offline=규칙 기반 대용';
comment on column agent_runs.model is 'LLM 모델 이름. 예: gpt-4o-mini';
comment on column agent_runs.status is '실행 상태';
comment on column agent_runs.final_experiment_id is '최종 추천안. 개선안이 없으면 장애 방치 실험을 가리킴';
comment on column agent_runs.report is '근거 리포트';
comment on column agent_runs.runs_used is '사용한 실험 횟수';
comment on column agent_runs.tokens is '사용한 LLM 토큰 수';
comment on column agent_runs.seconds is '소요 시간 (초)';
comment on column agent_runs.error_message is '실패 사유 (status=failed)';
comment on column agent_runs.created_by is '실행한 사용자';
comment on column agent_runs.started_at is '시작 시각';
comment on column agent_runs.finished_at is '종료 시각';

create table agent_messages (
  id           bigint generated always as identity primary key,
  agent_run_id uuid not null references agent_runs (id) on delete cascade,
  seq          integer not null,
  role         message_role not null,
  content      text not null,
  created_at   timestamptz not null default now(),
  unique (agent_run_id, seq)
);
comment on table  agent_messages is '에이전트 대화와 도구 호출 기록';
comment on column agent_messages.id is '메시지 ID';
comment on column agent_messages.agent_run_id is '소속 실행';
comment on column agent_messages.seq is '실행 안의 순서';
comment on column agent_messages.role is '보낸 쪽. tool=실험 도구, system=제약 필터 등 시스템 안내';
comment on column agent_messages.content is '메시지 내용';
comment on column agent_messages.created_at is '기록 시각';

create table experiments (
  id              uuid primary key default gen_random_uuid(),
  scenario_id     uuid not null references scenarios (id) on delete cascade,
  agent_run_id    uuid,
  source          experiment_source not null,
  run_no          smallint,
  hypothesis      text,
  changes         jsonb not null default '[]'::jsonb check (jsonb_typeof(changes) = 'array'),
  throughput      numeric(8,2) not null,
  delta_pct       numeric(7,2) not null default 0,
  avg_wait        numeric(9,1) not null,
  avg_flow        numeric(9,1) not null,
  bottleneck      text not null,
  bottleneck_util numeric(4,3) not null,
  total_workers   smallint not null,
  total_buffer    smallint not null,
  violations      text[] not null default '{}',
  constraint_ok   boolean generated always as (cardinality(violations) = 0) stored,
  verdict         experiment_verdict,
  created_by      uuid not null references profiles (id),
  created_at      timestamptz not null default now(),
  unique (id, scenario_id),
  unique (agent_run_id, run_no),
  foreign key (agent_run_id, scenario_id) references agent_runs (id, scenario_id) on delete cascade,
  check ((source in ('agent', 'llm_only')) = (agent_run_id is not null)),
  check ((source = 'agent') = (run_no is not null)),
  check (run_no >= 1)
);
comment on table  experiments is '시뮬레이션 1회의 변경 내용과 결과 지표';
comment on column experiments.id is '실험 ID';
comment on column experiments.scenario_id is '소속 상황';
comment on column experiments.agent_run_id is '소속 에이전트 실행. source가 agent, llm_only일 때만 값이 있음';
comment on column experiments.source is '실험 출처. normal=장애 전, disrupted=장애 방치, manual=사용자 조정, llm_only=AI 단독 제안, agent=에이전트 실험';
comment on column experiments.run_no is '에이전트 실험 번호 (1부터). source=agent일 때만';
comment on column experiments.hypothesis is '실험 가설 한 줄';
comment on column experiments.changes is '변경 목록 [{station, param, delta 또는 value}]. 장애 방치 상태 대비 전체 변경';
comment on column experiments.throughput is '처리량 (개/h)';
comment on column experiments.delta_pct is '장애 방치 대비 처리량 변화율 (%)';
comment on column experiments.avg_wait is '제품 1개의 평균 대기시간 (초)';
comment on column experiments.avg_flow is '제품 1개가 라인을 통과하는 평균 시간 (초)';
comment on column experiments.bottleneck is '병목 공정 이름 (가동률이 가장 높은 공정)';
comment on column experiments.bottleneck_util is '병목 공정 가동률 (0~1)';
comment on column experiments.total_workers is '총 작업자 수 (명)';
comment on column experiments.total_buffer is '총 버퍼 (개, 첫 공정 제외)';
comment on column experiments.violations is '제약과 요청 조건을 어긴 사유 목록';
comment on column experiments.constraint_ok is '제약과 요청 조건 통과 여부 (violations가 비어 있으면 true, 자동 계산)';
comment on column experiments.verdict is '판정. baseline=기준, accepted=채택, rejected=폐기, violation=폐기(제약 위반), negligible=효과 미미';
comment on column experiments.created_by is '실행한 사용자';
comment on column experiments.created_at is '실행 시각';

alter table agent_runs
  add constraint agent_runs_final_experiment_fk
  foreign key (final_experiment_id, scenario_id) references experiments (id, scenario_id)
  deferrable initially deferred;

create table experiment_station_kpis (
  experiment_id  uuid not null references experiments (id) on delete cascade,
  seq            smallint not null,
  name           text not null,
  kind           text not null,
  proc_time      numeric(6,1) not null,
  workers        smallint not null,
  buffer         smallint,
  fail_rate      numeric(4,3) not null,
  utilization    numeric(4,3) not null,
  blocked        numeric(4,3) not null,
  starved        numeric(4,3) not null,
  capacity_per_h numeric(7,1) not null,
  primary key (experiment_id, seq)
);
comment on table  experiment_station_kpis is '실험별 공정 지표 (공정마다 1행)';
comment on column experiment_station_kpis.experiment_id is '소속 실험';
comment on column experiment_station_kpis.seq is '공정 순서';
comment on column experiment_station_kpis.name is '공정 이름';
comment on column experiment_station_kpis.kind is '공정 종류';
comment on column experiment_station_kpis.proc_time is '실험에 적용한 처리시간 (초/개)';
comment on column experiment_station_kpis.workers is '실험에 적용한 작업자 수 (명)';
comment on column experiment_station_kpis.buffer is '실험에 적용한 앞 버퍼 (개). 첫 공정은 비어 있음';
comment on column experiment_station_kpis.fail_rate is '실험에 적용한 고장 확률 (0~1)';
comment on column experiment_station_kpis.utilization is '가동률 (0~1)';
comment on column experiment_station_kpis.blocked is '블로킹 비율. 다음 버퍼가 가득 차 멈춘 시간 (0~1)';
comment on column experiment_station_kpis.starved is '기아 비율. 앞에서 올 작업물이 없어 기다린 시간 (0~1)';
comment on column experiment_station_kpis.capacity_per_h is '이론 처리능력 (개/h, 고장 수리시간 포함)';

-- 6. 작업 지시 -------------------------------------------------------------
create table work_orders (
  id            uuid primary key default gen_random_uuid(),
  scenario_id   uuid not null references scenarios (id),
  experiment_id uuid not null,
  subject       text not null,
  body          text not null,
  recipients    text[] not null check (cardinality(recipients) between 1 and 20),
  status        work_order_status not null default 'draft',
  created_by    uuid not null references profiles (id),
  requested_at  timestamptz,
  decided_by    uuid references profiles (id),
  decided_at    timestamptz,
  reject_reason text,
  sent_at       timestamptz,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  foreign key (experiment_id, scenario_id) references experiments (id, scenario_id),
  check (status in ('draft', 'pending') or (decided_by is not null and decided_at is not null)),
  check (status <> 'rejected' or reject_reason is not null),
  check (status <> 'sent' or sent_at is not null)
);
comment on table  work_orders is '작업 지시 메일의 초안, 승인, 발송 상태';
comment on column work_orders.id is '작업 지시 ID';
comment on column work_orders.scenario_id is '대상 상황';
comment on column work_orders.experiment_id is '현장에 적용할 안 (선택한 실험)';
comment on column work_orders.subject is '메일 제목';
comment on column work_orders.body is '메일 본문';
comment on column work_orders.recipients is '수신자 이메일 목록 (1~20명)';
comment on column work_orders.status is '상태. draft=초안, pending=승인 대기, sending=발송 중, sent=발송 완료, rejected=반려, failed=발송 실패';
comment on column work_orders.created_by is '초안을 만든 사용자';
comment on column work_orders.requested_at is '승인을 요청한 시각';
comment on column work_orders.decided_by is '승인 또는 반려한 관리자';
comment on column work_orders.decided_at is '승인 또는 반려한 시각';
comment on column work_orders.reject_reason is '반려 사유';
comment on column work_orders.sent_at is '발송 완료 시각';
comment on column work_orders.created_at is '생성 시각';
comment on column work_orders.updated_at is '마지막 수정 시각';

create table work_order_deliveries (
  id            bigint generated always as identity primary key,
  work_order_id uuid not null references work_orders (id),
  recipient     text not null,
  status        delivery_status not null,
  error_message text,
  created_at    timestamptz not null default now()
);
comment on table  work_order_deliveries is '수신자별 메일 발송 기록';
comment on column work_order_deliveries.id is '발송 기록 ID';
comment on column work_order_deliveries.work_order_id is '소속 작업 지시';
comment on column work_order_deliveries.recipient is '수신자 이메일';
comment on column work_order_deliveries.status is '결과. sent=발송됨, failed=실패, dry_run=시험 모드라 실제로 보내지 않음';
comment on column work_order_deliveries.error_message is '실패 사유';
comment on column work_order_deliveries.created_at is '시도 시각';

-- 7. 평가 -----------------------------------------------------------------
create table eval_runs (
  id          uuid primary key default gen_random_uuid(),
  mode        llm_mode not null,
  model       text,
  budget      smallint not null default 20,
  start_seed  integer not null default 1,
  n_cases     smallint not null check (n_cases > 0),
  created_at  timestamptz not null default now(),
  check (mode = 'offline' or model is not null)
);
comment on table  eval_runs is '평가 1회의 실행 조건';
comment on column eval_runs.id is '평가 실행 ID';
comment on column eval_runs.mode is 'openai=실제 LLM, offline=규칙 기반 대용';
comment on column eval_runs.model is 'LLM 모델 이름. 모델을 비교할 때는 모델만 바꿔 여러 번 실행한다';
comment on column eval_runs.budget is '문제당 실험 예산 (회)';
comment on column eval_runs.start_seed is '시험지 라인의 첫 시드';
comment on column eval_runs.n_cases is '문제 수';
comment on column eval_runs.created_at is '실행 시각';

create table eval_cases (
  id                uuid primary key default gen_random_uuid(),
  eval_run_id       uuid not null references eval_runs (id) on delete cascade,
  case_no           smallint not null,
  line_code         text not null,
  n_stations        smallint not null,
  disruption_kind   disruption_kind,
  station_name      text,
  disruption_params jsonb not null default '{}'::jsonb,
  goal              text not null,
  expected_conditions jsonb not null default '[]'::jsonb check (jsonb_typeof(expected_conditions) = 'array'),
  normal_tp         numeric(8,2) not null,
  disrupted_tp      numeric(8,2) not null,
  unique (eval_run_id, case_no)
);
comment on table  eval_cases is '평가 문제 (라인 + 장애 + 요청)';
comment on column eval_cases.id is '문제 ID';
comment on column eval_cases.eval_run_id is '소속 평가 실행';
comment on column eval_cases.case_no is '문제 번호 (1부터)';
comment on column eval_cases.line_code is '라인 코드. 시드로 만들어 lines에 없을 수 있으므로 외래키를 두지 않음';
comment on column eval_cases.n_stations is '공정 수';
comment on column eval_cases.disruption_kind is '장애 종류';
comment on column eval_cases.station_name is '장애 대상 공정';
comment on column eval_cases.disruption_params is '장애별 값';
comment on column eval_cases.goal is '문제로 준 요청 문장';
comment on column eval_cases.expected_conditions is '요청에 담긴 조건의 정답. 채점에 쓰고 에이전트에는 알려 주지 않음';
comment on column eval_cases.normal_tp is '장애 전 처리량 (개/h)';
comment on column eval_cases.disrupted_tp is '장애 방치 처리량 (개/h)';

create table eval_results (
  id           bigint generated always as identity primary key,
  eval_case_id uuid not null references eval_cases (id) on delete cascade,
  condition    eval_condition not null,
  throughput   numeric(8,2) not null,
  delta_pct    numeric(7,2) not null,
  violations   text[] not null default '{}',
  condition_violations text[] not null default '{}',
  request_conditions   jsonb check (jsonb_typeof(request_conditions) = 'array'),
  changes      jsonb not null default '[]'::jsonb,
  runs_used    smallint not null default 0,
  tokens       integer not null default 0,
  seconds      numeric(7,1),
  unique (eval_case_id, condition)
);
comment on table  eval_results is '문제별, 비교 방식별 평가 결과';
comment on column eval_results.id is '결과 ID';
comment on column eval_results.eval_case_id is '소속 문제';
comment on column eval_results.condition is '비교 방식. llm_only=AI 단독, llm_tool=AI 단독에 실험 도구 추가, agent_loop=가설-검증 반복 추가, agent_full=제약 검사까지 갖춘 에이전트, rule_based=규칙 기반, rule_with_conditions=규칙 기반에 정답 조건 입력, random=무작위 탐색, grid=격자 탐색';
comment on column eval_results.throughput is '처리량 (개/h)';
comment on column eval_results.delta_pct is '장애 방치 대비 처리량 변화율 (%). -1% 미만이면 악화로 센다';
comment on column eval_results.violations is '기본 제약 위반 사유 목록';
comment on column eval_results.condition_violations is '정답 조건으로 채점한 요청 조건 위반 사유 목록';
comment on column eval_results.request_conditions is '에이전트가 요청에서 읽은 조건. 조건을 읽지 않는 방식은 비어 있음';
comment on column eval_results.changes is '최종 변경 목록';
comment on column eval_results.runs_used is '사용한 실험 횟수';
comment on column eval_results.tokens is '사용한 LLM 토큰 수';
comment on column eval_results.seconds is '소요 시간 (초)';

-- 8. 인덱스 ----------------------------------------------------------------
create index scenarios_line_idx            on scenarios (line_id, created_at desc);
create index scenarios_created_by_idx      on scenarios (created_by, created_at desc);
create index agent_runs_scenario_idx       on agent_runs (scenario_id, started_at desc);
create index experiments_scenario_idx      on experiments (scenario_id, created_at);
create index work_orders_status_idx        on work_orders (status, created_at desc);
create index work_orders_experiment_idx    on work_orders (experiment_id);
create index deliveries_work_order_idx     on work_order_deliveries (work_order_id);
create index eval_runs_created_idx         on eval_runs (created_at desc);
-- 한 상황에서 에이전트는 동시에 하나만 실행한다
create unique index agent_runs_one_running on agent_runs (scenario_id) where status = 'running';
-- 장애 전, 장애 방치 결과는 상황마다 하나씩만 둔다
create unique index experiments_one_reference on experiments (scenario_id, source) where source in ('normal', 'disrupted');
-- AI 단독 제안은 실행마다 하나만 둔다
create unique index experiments_one_llm_only on experiments (agent_run_id) where source = 'llm_only';
-- 같은 작업 지시를 같은 사람에게 두 번 보내지 않는다
create unique index deliveries_no_duplicate on work_order_deliveries (work_order_id, recipient) where status = 'sent';

-- 9. 트리거 ----------------------------------------------------------------
create function set_updated_at() returns trigger language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end $$;
create trigger profiles_updated    before update on profiles    for each row execute function set_updated_at();
create trigger lines_updated       before update on lines       for each row execute function set_updated_at();
create trigger work_orders_updated before update on work_orders for each row execute function set_updated_at();

-- 가입하면 기본 계정(user) 프로필을 자동으로 만든다. 권한은 가입 정보에서 받지 않는다.
create function handle_new_user() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, email, display_name)
  values (new.id, new.email,
          coalesce(nullif(new.raw_user_meta_data ->> 'display_name', ''), split_part(new.email, '@', 1)));
  return new;
end $$;
create trigger on_auth_user_created after insert on auth.users for each row execute function handle_new_user();

-- 10. 행 수준 보안(RLS): 켜고 정책을 두지 않아 브라우저 키의 직접 접근을 모두 막는다. 읽기와 쓰기는 FastAPI만 한다.
alter table profiles                enable row level security;
alter table lines                   enable row level security;
alter table stations                enable row level security;
alter table scenarios               enable row level security;
alter table disruptions             enable row level security;
alter table agent_runs              enable row level security;
alter table agent_messages          enable row level security;
alter table experiments             enable row level security;
alter table experiment_station_kpis enable row level security;
alter table work_orders             enable row level security;
alter table work_order_deliveries   enable row level security;
alter table eval_runs               enable row level security;
alter table eval_cases              enable row level security;
alter table eval_results            enable row level security;
