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

## P03 구현 계약

| 명령 | 전제와 결과 |
| --- | --- |
| task create / decision | 활성 프로젝트에 초안 또는 결정과 근거를 기록 |
| task request | 허용된 단계에서만 pending 요청 1건 생성. implementation의 대상은 구현자 ID |
| task approve / reject | 승인 시 요청 ID와 SHA-256 전체 일치 필요. ready로 이동하거나 거절 시 원래 단계 복귀 |
| task record | 승인 1회 소비. 구현 시작 또는 해당 Git 동작 완료를 수동 기록 |
| task submit | implementing에서 산출물 참조를 저장하고 waiting_review로 이동 |
| task review | 구현 이력이 없는 ID와 동일 산출물 참조 요구. pass는 verified, rework는 다음 초안 |
| task revise | 완료 전 범위 수정, 기존 요청 및 미사용 승인 무효화, revision 증가 |
| task finish | 로컬 작업이 verified 또는 committed이면 completed로 이동 |

Git 단계는 기본 차단한다. git_policy가 write인 경우 verified → commit → committed를 기록할 수 있다.
workflow가 remote인 경우에만 committed → push → pushed → pr → pr_open → merge → completed를 추가 허용한다.
각 화살표의 동작마다 별도 요청, 승인, 기록이 필요하다. 대상에는 사용자가 확인한 기준 Commit,
변경 해시, 대상 브랜치 등 동작을 구분할 정보를 입력한다. 실제 로컬 커밋은 P08 절차를 따른다.
기본 workflow는 local이다. 사용자 설정으로 필수 승인 단계를 생략할 수 없다.

## P04 Herdr 조회 계약

Windows CLI의 `--version`, `api schema --json`과 workspace, pane, agent의 list만 허용한다.
0.9.5 / Protocol 22 / Schema 1 조합이 다르면 목록 요청 전에 중단한다.
각 목록은 id와 result가 있는 응답에서 result.type과 대응하는 배열을 확인한다.
WorkspaceInfo, PaneInfo, AgentInfo 중 사용하는 필드의 형식을 검사한다.
agent_status의 idle, working, blocked, done, unknown을 보존하고 미지원 문자열은 unknown으로 처리한다.
AgentSessionInfo의 kind가 id인 경우에만 value를 ID로 사용하며 path를 열지 않는다.
세션 미보고는 ID 없음으로 표시한다. Agent 별칭이 없으면 표시용으로 pane_id를 사용한다.
실제 제어와 Socket 연결, 원격 머신 선택, 서버 버전 조회는 포함하지 않는다.

## P08 로컬 커밋 계약

| 명령 | 수용 조건 |
| --- | --- |
| git plan | 명시한 저장소와 등록된 기능 Worktree, 쓰기 정책, 전체 staged 경로와 동시 작업을 확인하고 검토할 산출물 해시를 반환한다. |
| task submit / review / request / approve | 동일 계획을 제출·독립 검토하고 해당 계획에 대한 별도 commit 승인과 지문을 확인한다. |
| git commit | 현재 상태 재검증, 기능 브랜치 조건부 갱신, 승인 1회 소비와 결과 기록을 수행한다. 중단 후 결과가 불명확하면 추가 실행을 차단한다. |

## P09 오프라인 GitHub 계약

| 명령 | 수용 조건 |
| --- | --- |
| github inspect | 명시한 소유자·저장소와 비공개 여부, PR 번호·브랜치·SHA를 합성 응답과 대조한다. 필수 검사 누락·중복·대상 불일치·미확인 결론은 통과로 판정하지 않는다. |
| github plan | 프로젝트 및 작업별 P08 승인·커밋 기록과 다음 검토 단계를 읽는다. 모의 상태와 실제 미확인을 구분하고 원격 작업은 차단한다. DB 변경, 자격정보 접근 및 원격 통신은 없다. |

## P10 로컬 상태판 계약

| 명령 | 수용 조건 |
| --- | --- |
| dashboard / --json | 읽기 전용 트랜잭션으로 완료·승인·검토·확인 필요·활성 배정을 집계한다. 실행·잔량·원격 상태는 미확인으로 표시한다. |
| dashboard --project UUID | 해당 프로젝트의 작업과 배정만 반환한다. 다른 프로젝트나 알 수 없는 ID로 범위를 확대하지 않는다. |
| dashboard --tui | 프로젝트·작업 이동과 수동 갱신만 제공한다. 조회 중 DB 생성·수정, 승인 소비, 외부 실행 및 네트워크 접근이 없다. |

## P11 프로필 및 오프라인 계약

| 명령 | 수용 조건 |
| --- | --- |
| --profile personal / company | 명령 단위로 저장소를 선택한다. 잘못된 값·중복·환경값 충돌은 DB 접근 전에 거절한다. 기존 개인 DB의 위치와 스키마 7을 유지한다. |
| --profile company | 로컬 프로젝트·작업·승인·상태판·인계는 해당 DB에 한정한다. Git 쓰기 정책과 원격 워크플로, Herdr·Git 프로세스 실행은 허용하지 않는다. |
| local-model / --mock | LocalModelAdapter의 기능 확인만 제공한다. 미연결과 모의를 구분하며 URL, 모델 입력, 자격정보를 받지 않는다. |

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
