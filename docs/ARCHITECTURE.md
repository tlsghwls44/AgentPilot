# 아키텍처 결정

Windows 로컬 단일 애플리케이션으로 시작한다. CLI와 향후 TUI는 동일한 서비스에 의존한다.
P01의 agents 모듈은 불변 상태와 AgentReader 계약을 정의한다. mock이 이를 구현하며 CLI가 조립한다.
실행 제어는 별도의 인터페이스로 추가하여 조회 권한과 분리한다.

## P02 영속화

project_cli는 입력과 오류 출력을 처리하고 projects가 등록 규칙과 설정 검증을 수행한다.
storage는 경로 검증, DB 식별과 버전 검사, 트랜잭션을 담당한다. 첫 프로젝트 명령에서
application_id가 APLT인 SQLite DB를 만들고 user_version을 1로 설정한다.
projects 테이블에서 경로 키의 UNIQUE 제약과 BEGIN IMMEDIATE로 동시 등록을 직렬화한다.
TOML의 검증된 값은 JSON으로 같은 행에 저장한다. 관리 대상의 파일이나 Git 설정은 복사하지 않는다.
Git 표식은 .git 파일 또는 디렉터리의 존재만 나타낸다. 실제 저장소 유효성과 Remote는 조사하지 않는다.

## 후속 영속화 계획

%LOCALAPPDATA% 아래 AgentPilot에 설정(TOML), 상태(SQLite), 프로젝트 UUID별 요약과 인계(Markdown)를 둔다.
보안 Profile별 DB를 분리한다. 전역 Pool은 구독 단위의 가용성과 익명 점유 정보만 공유한다.

- projects → tasks → task_attempts 순으로 실행 이력을 연결한다.
- decisions, approvals, audit_events는 대상 버전과 상태 전이를 기록한다.
- role_assignments, resource_leases는 활성 Agent와 Worktree 중복 점유를 방지한다.
- agent_sessions는 Herdr 세션, Pane, Provider의 Native Session ID를 분리한다.
- quota_observations는 근거와 관측 시각, 신뢰도, 회복 예상 시각을 기록한다.

## 실행과 복구

계획 → 구현 승인 → 배정 → 구현 → 독립 검토 → Commit 승인 → Push 승인 → PR 승인 → Merge 승인 순으로 진행한다.
로컬 전용 정책은 원격 단계를 생략한다. 승인과 상태 변경은 감사 이력과 함께 트랜잭션으로 저장한다.

Herdr 0.9.5 CLI부터 연결하고 Protocol 22 Named Pipe 이벤트 구독을 후속 검증한다.
터미널 완료 신호는 후보로 취급하고 Attempt ID, Git 변경, 테스트로 결과를 확인한다.
중단 시 마지막 Checkpoint의 기준 Commit과 실제 작업 상태를 대조한다.
기존 Writer 종료가 불확실하면 자동 재배정을 차단한다. 새 세션에는 승인된 최소 요약만 전달한다.
