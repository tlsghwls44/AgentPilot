# 기능 명세

## P01 구현 계약

| 입력 | 결과 | 검증 |
| --- | --- | --- |
| --version | 배포 메타데이터와 일치하는 버전 | test_version |
| status --json | data_root 문자열, telemetry, external_transmission, live_agents_enabled 모두 false | test_local_defaults |
| LOCALAPPDATA 누락, 상대 경로, UNC 경로 | 오류 출력과 종료 코드 2, 현재 폴더 대체 금지 | test_invalid_storage |
| demo | 합성 데이터 표시, 상태와 사용량을 별도로 표현 | test_pool, test_offline |

## P02 구현 계약

| 입력 | 결과 | 검증 |
| --- | --- | --- |
| project add PATH | 등록 시점의 .git 표식, 절대 경로와 UUID 저장. Git 명령 실행 없음 | test_preserve_project |
| project list / show ID | 우선순위 내림차순 목록과 저장 시점의 상세 정보 | test_git_boundary |
| project update ID | 표시명, 우선순위, 선택적 TOML 전체 교체. 오류 시 이전 값 유지 | test_settings_and_order |
| project deactivate / activate ID | 데이터 보존, 기본 목록 포함 여부만 변경 | test_preserve_project |
| 스키마 초기화 | 실패 시 롤백, 미래 버전과 다른 DB 거절 | test_schema_and_rollback, test_foreign_database |

## 전체 기능과 수용 조건

| 식별자 | 요구사항 | 수용 기준 |
| --- | --- | --- |
| FR-001~004 | 로컬 초기화, 경로 등록, 원본 보호, 정책 | 비Git 폴더와 Git 루트 등록 전후 원본 및 Remote 동일 |
| FR-005~009 | 전역 Pool, 역할, 재배정, Quota, 공정 배분 | 자격 필터 후 대기 시간과 우선순위를 적용하고 같은 자원에 동시 쓰기 금지 |
| FR-010~013 | 영속 작업, 결정, 승인, Checkpoint, 복원 | 재시작 후 미완료 작업과 승인 범위 대조, 변경된 대상 승인 무효화 |
| FR-014~018 | Herdr CLI와 Socket, Worktree, PR, 독립 Review | Timeout 후 중복 전송 금지, 구현 참여자 검증 제외, Git 작업별 승인 |
| FR-019~021 | CLI, TUI, Mock | 실제 Provider 없이 정책 및 실패 시나리오 재현 |
| FR-022~025 | Local LLM, Pi, OpenCode, 오프라인, Portable | 외부 통신 차단 및 Python 없는 PC에서 로컬 작업 유지 |

프로젝트 설정은 역할 후보, Workflow, 승인 단계, Build/Test 허용 명령, Git 정책을 포함한다.
승인 요청은 프로젝트, 작업, 행위, 기준 Commit, 변경 해시와 정책 버전을 묶는다.
승인 거절 시 실행을 중단하고 계획 수정 또는 취소로 전환한다.
