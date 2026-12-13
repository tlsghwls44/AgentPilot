# AgentPilot

여러 프로젝트에서 개발 역할, 구독 가용성, 승인과 인계를 관리하는 Windows용 로컬 도구입니다.
체크포인트와 역할별 인수인계를 로컬에 저장하고, 중단이 의심되는 구현 작업을 조회할 수 있습니다.

## Windows에서 실행

빌드한 파일은 `dist\AgentPilot.exe`입니다. 터미널에서 실행합니다.

```powershell
.\dist\AgentPilot.exe --help
.\dist\AgentPilot.exe --version
.\dist\AgentPilot.exe status
.\dist\AgentPilot.exe status --json
.\dist\AgentPilot.exe demo
```

`status`는 저장 예정 경로와 현재 비활성화된 기능을 보여 줍니다. 경로를 생성하지 않습니다.
`demo`에 표시되는 세 Agent와 사용량은 합성 데이터입니다.

## 개인·회사 프로필과 오프라인 사용 (P11)

프로필을 지정하지 않으면 기존 개인 저장소를 사용합니다. **회사 작업은 명령마다 실행 파일 바로 뒤에
`--profile company`를 지정하세요.** 선택은 다음 실행에 저장되지 않습니다. 작업을 시작하기 전에
`status`에서 프로필과 저장 위치를 확인하세요.

```powershell
$ap = ".\dist\AgentPilot.exe"
& $ap --profile company status --json
& $ap --profile company project list --json
& $ap --profile company dashboard
& $ap --profile company local-model --mock
```

| 프로필 | 로컬 DB | 실행 범위 |
| --- | --- | --- |
| `personal` | `%LOCALAPPDATA%\AgentPilot\data\agentpilot.db` | 기존 로컬 기능. 명시적인 Herdr 조회와 승인된 Git 작업은 아래 절차 적용 |
| `company` | `%LOCALAPPDATA%\AgentPilot\profiles\company\data\agentpilot.db` | 로컬 관리와 모의 조회. 실제 Herdr 및 Git 프로세스 호출 차단 |

실행 환경에서 `AGENTPILOT_PROFILE`을 지정했다면 같은 값만 허용합니다. 오타, 경로, 중복 옵션,
환경값과 충돌하는 선택은 거절합니다. 두 프로필의 프로젝트 ID·작업·승인·배정·체크포인트와 Pool은
별개입니다. 프로필을 바꾸기 위해 DB 파일을 이동하거나 복사하지 마세요.

회사 프로젝트는 기본 설정 또는 `workflow = "local"`, `git_policy = "read-only"`로 등록합니다.
프로젝트 등록, 작업 계획과 구현 승인 기록, 인수인계, 상태판을 오프라인에서 사용할 수 있습니다.
실제 Herdr 확인이 필요한 Pool 배정과 Git 기준 저장은 지원하지 않습니다. 실제 에이전트가 없는
로컬 수동 기록은 역할을 특정 에이전트로 제한하지 않은 프로젝트에서 기존 P03 절차를 사용합니다.

`local-model`은 기본적으로 미연결입니다. `--mock`은 메모리 내 모의 인터페이스만 확인하며
모델 로드, 추론, 프롬프트 입력, 외부 전송, 유료 API 전환이 없습니다. 이 제한은 앱에 적용되며
OS 방화벽이나 계정별 파일 접근 권한을 설정하지 않습니다. 자세한 경계는 [보안 문서](docs/SECURITY.md)를 참고하세요.

## 로컬 상태판 (P10)

```powershell
$ap = ".\dist\AgentPilot.exe"
& $ap dashboard
& $ap dashboard --json
& $ap dashboard --project $projectId
& $ap dashboard --project $projectId --tui
```

기본 화면은 활성 프로젝트와 높은 우선순위를 먼저 표시합니다. 프로젝트별 완료 건수, 승인·검토 대기,
확인 필요 건수와 역할 배정 수를 집계합니다. 확인할 작업을 먼저 보여주며, 세부 사유에는 오래된 배정,
승인 근거 불일치, 커밋 결과 대조 필요 등이 포함됩니다. 하나의 작업이 여러 집계에 포함될 수 있습니다.

터미널에서는 UUID 앞 8자리로 구분합니다. `--json`에서 전체 UUID를 확인하고 `--project`에는
정확한 프로젝트 UUID를 지정하세요. 이름·작업 본문·경로·사용자 메모·에이전트 별칭은 표시하지 않습니다.
배정은 로컬 예약 기록입니다. 실제 실행, 구독 잔량, 원격 상태는 조회하지 않으며 미확인으로 표시합니다.

대화형 터미널에서 `--tui`를 사용하면 한 번에 작업 하나가 보입니다. `p/n`은 이전·다음 프로젝트,
`k/j`는 이전·다음 작업, `r`은 로컬 기록 다시 읽기, `q`는 종료입니다. 자동 갱신은 없습니다.
상단 UTC는 DB를 읽은 시각입니다. DB가 없으면 빈 화면을 표시하고 DB 생성·업그레이드는 하지 않습니다.

## Agent Pool

```powershell
$ap = ".\dist\AgentPilot.exe"
& $ap pool providers
& $ap pool add-provider codex
& $ap pool add planner claude --role pm --role reviewer --alias mock-a
& $ap pool list
& $ap pool candidates pm --source mock
& $ap pool candidates reviewer --source herdr
```

Provider는 claude, codex, agy이며 Agent 등록 시 함께 등록됩니다. 역할은 pm, coder, reviewer입니다.
위 예시의 mock-a는 모의 별칭입니다. 실사용 시 이미 존재하는 Herdr 별칭을 지정하세요.
로컬 ID와 별칭은 각각 고유해야 하며 등록 정보는 AppData에 유지됩니다. 세션 ID를 별칭으로 쓰지 마세요.
`--project 프로젝트UUID`를 candidates에 추가하면 활성 프로젝트의 비어 있지 않은 [roles] 표에 지정된
역할과 로컬 Agent ID로 제한됩니다. 역할 후보는 구현 참여 이력까지 확인한 독립 검토자 판정이 아닙니다.

기본 offline은 조회 전(not_checked), 별칭 없음은 unlinked입니다. herdr 조회 실패는 disconnected,
일치하는 별칭 없음은 unobserved, 중복 또는 Provider 불일치는 ambiguous입니다.
유일한 일치, idle, 명시적 입력 준비, 소진 미감지가 모두 충족될 때만 available입니다.
이는 현재 입력 가능 여부이며 구독 잔량은 별도입니다. 실시간 관측값과 세션 ID는 저장하지 않습니다.

## 작업별 배정 추천

작업 UUID와 역할(pm, coder, reviewer)을 선택합니다. 아래 예시에서 `$task.id`는 기존 작업의 UUID입니다.

```powershell
& $ap pool recommend $task.id pm --source mock
& $ap pool recommend $task.id coder --source herdr
& $ap pool recommend $task.id reviewer --source herdr
```

기본 offline은 상태를 확인하지 않아 추천하지 않습니다. mock은 합성 응답, herdr는 읽기 전용 실시간 조회입니다.
추천은 기존 스키마 7 DB만 읽습니다. `recommended`와 `excluded`의 `reasons`에서 프로젝트와 Agent의
허용 역할, 작업 단계와 승인 대상, 현재 점유, 과거 구현 참여 및 입력 준비 상태를 확인할 수 있습니다.
조건을 통과한 후보 중 구독 가용성이 확인된 Agent를 먼저 표시하고 동률은 로컬 ID 오름차순입니다.
구독량 unknown은 잔량이 보장되지 않는다는 뜻이며 별도로 표시합니다. 프로젝트 우선순위는 사용하지 않습니다.
조회로 승인이나 배정이 발생하지 않습니다. 추천은 배정을 보장하지 않으며 직접 선택한 뒤
`pool assign`을 실행하면 최신 관측값과 DB 상태로 다시 검사합니다.

## Herdr 읽기 전용 조회

Windows PATH에 신뢰할 수 있는 Herdr 0.9.5가 있을 때 사용합니다. 목록은 JSON으로 출력합니다.

```powershell
.\dist\AgentPilot.exe herdr check
.\dist\AgentPilot.exe herdr workspaces
.\dist\AgentPilot.exe herdr panes --timeout 5
.\dist\AgentPilot.exe herdr agents
.\dist\AgentPilot.exe herdr agents --mock
```

`check`는 설치된 CLI와 내장 스키마(Protocol 22, Schema 1)를 검사합니다. 서버 연결은 목록 명령에서 확인합니다.
각 목록에 `--mock`을 붙이면 Herdr 없이 합성 데이터를 사용합니다. 시간 제한은 하위 명령당 1~60초이며 기본은 5초입니다.
오류는 표준 오류에 코드로 반환하며 종료 코드는 2입니다. 권한 거부 시 재시도나 권한 변경을 하지 않습니다.
실제 Agent가 없으면 빈 배열을 반환합니다. Quota는 unknown으로 유지합니다.
세션 ID는 메모리에서만 사용하며 출력에는 존재 여부만 표시합니다. 조회 결과는 DB에 저장하지 않습니다.

## Herdr와 함께 쓰는 AgentPilot 공용 스킬 (P14)

[공용 SKILL.md](skills/agentpilot/SKILL.md)를 사용 중인 에이전트에 읽히세요. 공용 스킬은
등록 경로와 작업 제목으로 기존 CLI에서 UUID를 조회하고, 승인·제출·독립 리뷰 상태를 이어가는 방법을
정의합니다. 에이전트 실행과 메시지 전달은 Herdr 공식 스킬의 역할입니다.

처음에는 개인 임시 프로젝트에서 PM에게 “AgentPilot 공용 스킬을 읽고 이 작업의 저장 상태를 확인해줘”라고
요청하세요. 이 파일은 레포에만 제공되며 각 CLI에 자동 설치되지 않습니다. 승인·폴더 신뢰·로그인은
자동화하지 않으며 P14에서는 체크포인트 자동 저장이나 역할 자동 전환을 추가하지 않습니다.

## 프로젝트 등록과 관리

기존 로컬 폴더 또는 Git 체크아웃 루트를 지정합니다. 아래 경로는 실제 프로젝트 경로로 바꿉니다.

```powershell
$ap = ".\dist\AgentPilot.exe"
$project = & $ap project add "D:\개발\예제" --priority 80 --json | ConvertFrom-Json
& $ap project list
& $ap project show $project.id
& $ap project update $project.id --name "예제" --priority 90 --settings .\examples\project.toml
& $ap project deactivate $project.id
& $ap project list --all
& $ap project activate $project.id
```

모든 프로젝트 명령은 `--json`을 지원합니다. 우선순위는 0~100이며 기본값은 50입니다.
ID는 전체 UUID를 사용합니다. 비활성화하면 기본 목록에서만 숨겨지며 경로 중복 등록은 계속 차단됩니다.

프로젝트 명령은 위에서 선택한 프로필의 AppData DB에 등록 정보를 저장합니다.
프로젝트가 이동하거나 오프라인이어도 저장된 정보는 조회할 수 있습니다.
로컬 고정 드라이브만 지원하며 심볼릭 링크, 정션 및 일부 클라우드 동기화 폴더는 거절될 수 있습니다.

`--settings`는 [TOML 예시](examples/project.toml) 형식의 정책 전체를 가져와 교체합니다.
지정하지 않으면 기존 설정을 유지합니다. 자격 증명은 넣지 마세요. 설정은 로컬 DB에 평문으로 저장됩니다.
workflow와 git_policy는 상태 전이에, roles는 후보 조회와 배정에 적용됩니다. 등록한 빌드·테스트 명령은 실행하지 않습니다.

## 작업과 승인 기록

P06-4까지의 DB는 일반 프로젝트·작업·Pool 명령, 체크포인트 저장 또는 인수인계 생성 시 스키마 7로 전환됩니다.
전환 전 앱을 종료하고 DB 폴더를 별도 보관하세요. 이전 버전은 스키마 7을 읽지 못합니다.
조회 전용 복원·비교 명령은 DB를 업그레이드하지 않습니다. 전환 후 기존 체크포인트도 복원할 수 있습니다.
배정 추천과 체크포인트·인수인계 읽기 명령은 DB를 생성하거나 업그레이드하지 않습니다.
위 예시의 `$ap`, `$project`를 사용합니다. 모든 task 명령의 결과는 JSON입니다.

아래 mock-a와 mock-b는 예시 프로젝트 정책의 로컬 ID입니다. 실제 사용 시 두 별칭을
현재 실행 중인 서로 다른 Herdr Agent의 별칭으로 바꾸고 Provider도 일치시킵니다.
이미 등록한 경우 add를 생략합니다. PM은 초안 단계에서만 배정할 수 있습니다.

```powershell
& $ap pool add mock-a claude --role coder --alias dev-alias
& $ap pool add mock-b codex --role reviewer --alias review-alias
& $ap task decision $project.id "로컬 전용" "외부 전송 금지"
$task = & $ap task create $project.id "검색 개선" "빈 결과 안내와 테스트 추가" | ConvertFrom-Json
$request = & $ap task request $task.id implementation mock-a | ConvertFrom-Json
$request | ConvertTo-Json -Depth 10
```

Owner가 대상, 범위와 정책을 확인한 후 다음 중 하나를 직접 선택합니다.

```powershell
& $ap task approve $request.id $request.fingerprint "범위 확인"
# 거절할 때는 위 명령 대신 다음을 사용합니다.
# & $ap task reject $request.id "요구사항 보완 필요"
```

승인 후 다음 명령을 순서대로 하나씩 실행합니다. 배정 실패 시 중단합니다.
assign은 Herdr를 조회해 현재 입력 가능한 Agent를 예약합니다. 모의 조회 결과로 실배정할 수 없습니다.
배정 자체로 승인을 소비하지 않습니다. 실제 구현이 시작됐을 때 record를 사용합니다.
예시 참조값은 실제 변경을 구분할 수 있는 불변 식별자로 교체합니다.

```powershell
$dev = & $ap pool assign $task.id coder mock-a | ConvertFrom-Json
& $ap pool assignments --task $task.id
& $ap task record $request.id
& $ap task submit $task.id "artifact-v1"
& $ap pool release $dev.id
$review = & $ap pool assign $task.id reviewer mock-b | ConvertFrom-Json
& $ap task review $task.id mock-b "artifact-v1" pass "빈 결과 테스트 확인"
& $ap pool release $review.id
& $ap pool assignments --history --task $task.id
& $ap task finish $task.id
& $ap task audit $project.id
```

동일 Agent는 전역에서 한 번, 각 작업의 역할도 하나씩만 점유할 수 있습니다.
등록된 Agent의 시작·제출·검토 기록은 현재 작업 버전의 활성 배정과 일치해야 합니다.
Pool을 쓰지 않고 역할 제한도 없는 기존 작업은 P03 방식으로 수동 기록할 수 있습니다.
기존 구현자는 해제하거나 작업을 수정해도 같은 작업의 독립 검토자가 될 수 없습니다.
단계 종료·범위 수정·프로젝트 비활성화 후에도 점유는 자동으로 풀리지 않습니다.
실제 작업이 중지됐는지 확인하고 `pool release 배정UUID`로 해제하세요. 해제는 프로세스를 종료하지 않습니다.
진행 중인 구현을 재개할 때는 기록된 구현자만 다시 배정할 수 있습니다.

재시작 후 `task list`, `task approvals`, `task decisions`, `task audit`에 프로젝트 UUID를 전달해
저장된 상태를 확인합니다. `task show`는 작업 UUID를 받습니다.
범위를 수정할 때는 `task revise TASK_ID "새 범위"`로 다시 승인을 요청할 준비를 합니다.
정책 변경이나 비활성화는 미완료 작업을 초안으로 되돌리므로 먼저 실제 진행 상태를 확인하세요.

task 명령은 단일 사용자의 수동 기록입니다. 입력한 신원을 인증하지 않습니다.
실제 로컬 커밋은 아래 P08 절차에서만 실행합니다.
아래 [보안 문서](docs/SECURITY.md)와 [전이 규칙](docs/FDS.md)을 참고하세요.

## 체크포인트 저장과 새 세션에서 조회

### P15 공용 스킬로 저장하고 이어받기

공용 스킬을 읽은 에이전트는 작업에 중요한 변화가 있으면 계획된 세션 정리나 인계 전에
완료 내용과 다음 행동을 저장합니다. 담당 역할이 바뀌면 결정 이유와 검증 결과를 인계에 남깁니다.
새 세션에서는 “AgentPilot 공용 스킬을 읽고 이 프로젝트의 [작업 제목]을 이어받아.
먼저 현재 상태, 저장된 결정, 다음 할 일만 알려줘”라고 요청하세요.
현재 상태나 승인과 저장 기록이 다르면 먼저 대조하고, 과거 승인으로 작업을 실행하지 않습니다.
이 방식은 스킬을 읽은 에이전트의 절차이며 모든 CLI에 자동 설치되는 훅은 아닙니다.
예고 없는 강제 종료 직전의 기록이나 CLI 대화 전체를 자동 복구하지 않습니다.

기존 프로젝트와 작업의 UUID를 사용합니다. 새 터미널에서도 같은 두 UUID를 지정하세요.
저장은 매번 새 기록을 추가합니다. 목표와 범위는 해당 작업의 제목과 범위에서 가져옵니다.

```powershell
$ap = ".\dist\AgentPilot.exe"
$projectId = "<프로젝트 UUID>"
$taskId = "<작업 UUID>"
$cp = & $ap checkpoint save $projectId $taskId --completed "초안 작성" --next "테스트 결과 검토" | ConvertFrom-Json
& $ap checkpoint list $projectId $taskId
& $ap checkpoint show $projectId $taskId $cp.id
& $ap checkpoint restore $projectId $taskId
& $ap checkpoint restore $projectId $taskId --checkpoint $cp.id
```

`list`는 최신순이며 `restore`는 기본적으로 최신 기록과 현재 상태를 JSON으로 비교합니다.
`saved`는 참고용 과거 기록이고 `current`는 현재 작업 버전과 그 버전의 마지막 승인 요청입니다.
승인 요청 ID나 상태가 달라지면 `approval_changed`와 `warning`이 표시됩니다.
`saved_approval_status_now`는 저장 당시 요청의 현재 상태입니다. 과거 승인으로 작업을 시작할 수 없습니다.
읽기는 현재 작업·승인·배정을 변경하지 않으며 Agent 세션을 재개하지 않습니다.

완료 지점과 다음 행동은 각각 1~1,000자의 짧은 한 줄 메모입니다. 자동 실행하거나 전송하지 않습니다.
제목·범위와 메모는 로컬 DB에 평문으로 남고 명령행 인자는 셸 기록에도 남을 수 있습니다.
인증정보, 세션·로그 원문, 소스 코드를 입력하지 마세요.

## 체크포인트에서 인수인계 만들기

위 예시의 프로젝트·작업·체크포인트 UUID를 사용합니다. 받는 역할은 `pm`, `coder`, `reviewer` 중 선택합니다.

```powershell
$h = & $ap handoff create $projectId $taskId $cp.id reviewer --changes "검색 조건 수정" --limitations "실환경 미검증" --review-request "빈 결과 처리 확인" --prohibited "외부 전송 금지" | ConvertFrom-Json
& $ap handoff list $projectId $taskId
& $ap handoff show $projectId $taskId $h.id
```

`user_notes.role_focus`에는 PM용 남은 일과 결정, Coder용 변경과 다음 작업, Reviewer용 검토 요청과 검증 한계가 먼저 나옵니다.
`--decision`과 `--verification`으로 해당 작업의 결정과 검증 결과를 직접 요약할 수 있습니다.
누락된 메모는 null입니다. 모든 메모는 한 줄 1~1,000자의 평문 데이터입니다. 원문 로그·인증정보·세션 기록을 넣지 마세요.

`checkpoint`, `at_creation`, `current`에서 저장·생성·조회 시점의 승인을 구분합니다.
등록된 작업 범위와 승인 근거가 확인된 구현 범위는 별도입니다. 이전 승인은 실행 권한을 부여하지 않습니다.
`warning`과 `current.pending_request`를 확인하세요. 조회는 읽기 전용이며 배정·전송·실행·세션 재개를 하지 않습니다.

## 중단이 의심되는 구현 작업 조회 (P06-4)

```powershell
.\dist\AgentPilot.exe recovery inspect <project-id> <task-id>
.\dist\AgentPilot.exe recovery inspect <project-id> <task-id> --source mock
.\dist\AgentPilot.exe recovery inspect <project-id> <task-id> --source herdr
```

기본값은 오프라인입니다. `mock`은 예시 목록, `herdr`는 읽기 전용 에이전트 목록을 조회합니다.
`observation`은 미조회·실패·미지원·증거 없음 등을 구분하며 `reasons`에 판단 근거가 나옵니다.
Herdr 0.9.5에서 `agent_working`은 해당 에이전트가 바쁘다는 뜻입니다. 대상 작업의 실행 여부는 알 수 없습니다.
목록 누락이나 idle·done도 중단 증거가 아니므로 현재 CLI에서는 사용자 확인이 필요합니다.

실행 단위 관찰은 현재 모의 테스트에서만 검증합니다. 실행 중이면 `do_not_resume`, 중단이 확인되고
최신 체크포인트·작업 버전·구현 시작 승인·당시부터 유지된 배정이 일치할 때만 `manual_resume_review`가 됩니다.
증거가 부족하거나 충돌하면 `user_confirmation_required`입니다. 조회는 승인이나 배정을 바꾸지 않으며
어떤 결과도 재개를 허가하지 않습니다(`execution_authorized=false`).

## 체크포인트와 Git 상태 비교 (P06-5)

Git이 PATH에 있어야 합니다. 아래 변수에는 등록된 프로젝트와 그 작업의 ID, 등록 당시의 로컬
checkout 루트 절대 경로를 넣습니다. 별도 linked worktree는 그 루트 자체가 등록돼 있어야 합니다.

```powershell
$ap = ".\dist\AgentPilot.exe"
$root = "<등록한 로컬 checkout 절대 경로>"
$cp = & $ap checkpoint save $projectId $taskId --completed "구현" --next "검증" --worktree $root | ConvertFrom-Json
& $ap checkpoint compare-git $projectId $taskId $cp.id --worktree $root
```

- 저장 시 `--worktree`를 생략하면 Git을 읽지 않습니다. 명시한 경우 관찰 실패 시 저장 전체를 취소합니다.
  이전 체크포인트에 기준을 소급 생성하지 않습니다.
- `baseline`과 `current`는 브랜치 이름의 해시(`branch_id`, detached HEAD는 null), HEAD 커밋,
  staged·unstaged·untracked 경로 수입니다. 개수가 같아도 경로나 내용이 바뀌면 `changed`에 표시합니다.
  파일명·내용·원격 주소는 출력하거나 DB에 저장하지 않습니다.
- Git 구성과 필터를 실행하지 않고 HEAD 트리, 인덱스, 일반 파일의 원시 바이트를 대조합니다.
  줄바꿈 변환이나 LFS 필터가 있으면 Git 상태와 다를 수 있습니다. 미추적 파일에는 저장소의
  .gitignore와 info/exclude만 적용합니다. 전역 제외 규칙, 파일 시각, 작업 폴더의 실행 비트는 비교하지 않습니다.
- SHA-1 기반 일반 로컬 checkout을 대상으로 합니다. 초기 커밋이 없거나 링크·서브모듈·충돌·특수 설정이
  있으면 비교를 거부할 수 있습니다. 두 번 읽으므로 대형 저장소는 느릴 수 있습니다.
  관찰 도중 차이, 오래된 기준, 범위 불일치, Git 오류는 `unknown`과 사유로 표시합니다.
  두 관찰 사이에 변경 후 원상 복구한 경우와 마지막 관찰 이후의 변경은 검출을 보장하지 않습니다.
- `observed_match`는 관찰한 Git 항목만 일치한다는 뜻입니다. 미커밋 변경이 남아 있어도 가능합니다.
  승인·배정·중단 여부는 `recovery inspect`로 별도 확인하세요. 비교는 재개 권한을 부여하지 않습니다.

## 구독 소진 시 구현자 인계 계획 (P07)

현재 구현 중인 작업과 최신 체크포인트를 지정합니다. 스키마 7에서 읽기 전용으로 동작합니다.

```powershell
$ap = ".\dist\AgentPilot.exe"
& $ap pool handoff-plan $projectId $taskId $cp.id
& $ap pool handoff-plan $projectId $taskId $cp.id --source mock
& $ap pool handoff-plan $projectId $taskId $cp.id --source mock-failure
```

기본값은 오프라인입니다. Herdr 0.9.5는 구독 잔량을 확인할 수 없어 이 명령에 연결하지 않았습니다.
실제 계정 조회, 세션 조작, 프롬프트 전송, 유료 API 전환, 관찰 결과 저장은 없습니다.

| 관찰 근거 | 결과 |
| --- | --- |
| 미조회·미관측·모호한 식별자 | `unknown`으로 처리하고 후보를 보류합니다. |
| 조회 실패 또는 시간 초과 | `observation_failed`와 `quota=unknown`을 반환합니다. |
| 사용 가능 | 기존 구현자의 소진을 전제로 한 인계를 보류합니다. |
| 명시적 소진 | `exhausted`를 표시하고 정책·배정·체크포인트 조건을 검사합니다. |

`mock`은 Claude 별칭 `mock-a`와 AGY `mock-c`의 소진, Codex `mock-b`의 유휴·입력 준비·잔량
확인을 가정하는 **합성 데이터**입니다. `mock-failure`는 조회 실패를 재현합니다. 두 경우 모두
`simulated=true`입니다. 실제 구독 한도나 기존 작업자의 종료 여부를 확인해 주지 않습니다.

후보는 구현 시작 승인과 배정이 유효한 경우에만 표시합니다. 같은 공급자에서 소진 신호가 하나라도
있으면 해당 공급자 전체를 제외합니다. 다른 공급자도 잔량 미확인, 역할 제한, 중복 점유 또는 실행
식별자 충돌이 있으면 제외합니다. `blockers`와 `excluded`에서 사유를 확인할 수 있습니다.

`manual_review_only`는 검토용 후보 목록입니다. 기존 작업자 종료와 로컬 변경을 확인한 뒤 소유자의
해제 확인, 작업 버전 갱신, 새 구현자를 지정한 새 승인, 정책·잔량·점유 재확인과 수동 배정이 필요합니다.
이 명령은 위 절차를 실행하지 않으며 기존 승인을 이전하지 않습니다.

## 기능 Worktree에서 승인된 로컬 커밋 만들기 (P08)

이미 만든 로컬 linked worktree를 별도 프로젝트로 등록하고 `git_policy = "write"`를 명시해야 합니다.
기본 checkout은 저장소 확인에만 사용합니다. 대상은 `feature/` 뒤에 영문 소문자·숫자·밑줄·하이픈을 쓰는
기능 브랜치입니다. SHA-1 기반 저장소와 기존 로컬 작성자 설정이 필요합니다. 서명·훅·설정 포함 등
지원하지 않는 정책이 있으면 명령을 중지합니다. 조직 설정을 해제하지 마세요.

1. 작업이 implementing일 때 사용자가 직접 스테이징하고 diff를 확인합니다. 스테이징하지 않은 변경이나
   무시되지 않은 미추적 파일이 남으면 차단됩니다. 변경한 모든 상대 경로를 `--file`로 각각 지정합니다.
2. 다음 예시에서 각 명령의 성공을 확인한 뒤 다음 단계로 진행합니다. 검토자는 실제 diff와 계획을
   독립 검증해야 합니다. 구현자가 검토 통과를 대신 기록하지 않습니다.

```powershell
$ap = ".\dist\AgentPilot.exe"
$scope = @($projectId, $taskId, $repoRoot, $worktreeRoot, "feature/search", "검색 기능 수정")
$plan = & $ap git plan @scope --file src/search.py --file tests/test_search.py | ConvertFrom-Json
& $ap task submit $taskId $plan.artifact
```

제출 후 실제 구현자 작업이 중지된 것을 확인하고 기존 Coder 배정을 수동 해제합니다. 등록된 검토자는
기존 Pool 절차로 배정합니다. 검토 통과가 기록된 verified 상태에서만 승인 요청을 만듭니다.

```powershell
$req = & $ap task request $taskId commit $plan.artifact | ConvertFrom-Json
```

소유자가 로컬 diff, 경로, 브랜치, 메시지, 승인 대상과 전체 지문을 대조하고 승인하는 경우에만 실행합니다.

```powershell
& $ap task approve $req.id $req.fingerprint "검토한 기능 범위 커밋 승인"
& $ap git commit @scope $req.id $req.fingerprint --file src/search.py --file tests/test_search.py
```

계획은 작업 버전, 저장소·Worktree 식별 정보, HEAD, 인덱스 바이트, 파일 범위, 메시지와 로컬 설정을
묶습니다. 변경되면 새 검토와 승인이 필요합니다. `task record`로 계획의 실행을 대체할 수 없습니다.
성공하면 기능 브랜치만 갱신하고 승인 소비와 결과 SHA를 기록합니다. 자동 스테이징·원격 작업은 없습니다.

`unresolved_commit_attempt` 오류는 Git과 DB의 결과를 대조해야 한다는 뜻입니다. 해당 프로젝트의
추가 커밋을 차단합니다. 로컬 브랜치 이력과 `task audit`의 시도·완료 기록을 확인하세요.
현재 자동 복구나 수동 차단 해제 명령은 없습니다. 자세한 한계는 [보안 문서](docs/SECURITY.md)에 있습니다.

## GitHub 대상과 PR·CI 확인 연습 (P09)

`github inspect`는 DB 없이 입력한 대상과 고정된 합성 응답을 비교합니다. URL 대신
`owner/repo`, 기능 브랜치, 전체 소문자 SHA-1을 사용합니다. 기본 브랜치는 main입니다.
실제 로그인, 네트워크 요청, Git 실행, 워크플로 실행은 없습니다.

```powershell
$ap = ".\dist\AgentPilot.exe"
$sha = "a" * 40
& $ap github inspect sample/agentpilot feature/demo $sha --base main --pr 17
& $ap github inspect sample/agentpilot feature/demo $sha --pr 17 --source mock
& $ap github inspect sample/agentpilot feature/demo $sha --pr 17 --source mock-failed
```

기본값은 `offline`입니다. `mock`은 위 예시에만 일치하는 비공개 저장소와 열린 PR, 두 Windows 검사
통과를 가정합니다. `mock-failed`, `mock-pending`, `mock-missing`, `mock-stale`, `mock-public`,
`mock-error`로 실패·진행·누락·오래된 응답·공개 저장소·조회 오류를 재현합니다. PR 없음은
`--pr`을 생략하고 `--source mock-no-pr`로 확인합니다. `evidence`는 모의 판정이고 실제 원격
상태인 `live_status`는 항상 unknown입니다. 실제 필수 검사 목록이나 브랜치 보호 정책은 조회하지 않습니다.

```powershell
& $ap github plan $projectId $taskId $ownerRepo $featureBranch $commitSha --base main --pr $prNumber
```

`github plan`은 현재 작업 버전의 P08 커밋 기록과 승인 지문을 확인합니다. 입력한 SHA와 기록이
일치해도 현재 로컬 HEAD, 브랜치와 원격 저장소의 연결은 미확인입니다. `next_gate`는 작업 상태상
다음 검토 단계입니다. 원격 정책·기록·PR·검사 관련 보류 사유는 `blockers`에서 확인합니다.
Push·PR·Merge마다 별도 소유자 승인이 필요하며 이 명령은 승인을 요청하거나 소비하지 않습니다.
모의 결과와 관계없이 모든 원격 작업은 차단됩니다.

## PM 인계 연습과 대시보드 (P16·P17)

```powershell
& $ap dashboard --pm
& $ap dashboard --pm --project $projectId
& $ap dashboard --pm --tui
& $ap dashboard --roles
& $ap pool pm-plan $projectId $taskId $handoffId
```

기본 대시보드는 요약만 표시합니다. `--pm`은 로컬 이름과 작업 제목을 노출하므로 공유에
주의하세요. 상세는 현재 범위·다음 행동과 프로젝트 결정 5건을 보여줍니다. 승인 목록은
현재 버전의 검증된 대기 요청만 포함합니다. 최신 체크포인트의 버전·단계·승인·범위가
달라지면 메모를 숨기고 상태 기반 제안을 표시합니다. `--roles`는 배정 기록만 보여줍니다.

`pool claude-usage OBSERVED_AT`에 [Claude Code 상태 줄](https://code.claude.com/docs/en/statusline#rate-limit-usage)
JSON 한 건을 표준 입력으로 전달합니다(최대 64 KiB). 관측 당시 Unix 초를 지정하세요.
앱은 5시간·7일 창의 사용률과 초기화 시각만 반환합니다. 두 창 중 하나라도 누락되거나
관측이 60초를 넘거나 미래이거나 초기화 시각이 지나면 소진 판단을 보류합니다.
60초는 이 앱의 보수적 기준입니다. 첫 응답 전에는 창 정보가 없을 수 있습니다.
100%도 단독 소진 증거로 쓰지 않습니다. 로그인 만료·차단·명시적 소진 신호는 합성 시험 전용입니다.

`pm-plan`은 기본 차단입니다. `--source mock`은 테스트용 별칭 mock-a(기존 Claude PM),
mock-b와 mock-c(후보)를 사용합니다. 승인 없는 초안에 활성 PM 배정, 최신 체크포인트와
PM 인계 기록이 있고 정책상 가능한 서로 다른 PM과 구현자가 확인돼야 수동 검토안을 표시합니다.
예제는 `tests/test_pm.py`에서 임시 DB로 재현합니다. 실제 전송·자동 전환은 없으며
이전 PM 중지 확인, 소유자 변경 확인, 역할·가용성 재검증과 새 구현 승인이 필요합니다.
상태 줄과 세션 훅은 설치하지 않습니다.

## 개발 및 빌드

Windows x64에서 Python 3.13과 uv 0.11.6으로 검증합니다. uv가 PATH에 없으면 실행 파일의 전체 경로를 사용합니다.

```powershell
uv sync --offline --locked --python 3.13 --group bundle
.venv/Scripts/agentpilot.exe demo
.venv/Scripts/ruff.exe check .
.venv/Scripts/ruff.exe format --check .
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -IB packaging/portable.py build
.venv/Scripts/python.exe -IB packaging/portable.py verify
.venv/Scripts/python.exe -IB packaging/smoke.py --from-zip
```

오프라인 빌드는 Python과 잠긴 패키지가 로컬에 준비되어 있어야 합니다.
`build`는 검증 후 `dist/`의 AgentPilot.exe, 버전별 Windows x64 ZIP과 SHA256SUMS.txt를 교체합니다.
`verify`는 파일 크기와 해시를 출력하고 ZIP 내용과 원본을 대조합니다.
ZIP에는 EXE와 [빠른 시작 안내서](docs/QUICKSTART.ko.md), 두 파일의 해시만 포함됩니다.
빌드는 서명되지 않았습니다. 실행 시 내장 Python과 임시 폴더를 사용합니다.

[제품 범위](docs/PRD.md) · [기능 명세](docs/FDS.md) · [구조](docs/ARCHITECTURE.md) · [보안](docs/SECURITY.md) · [개발 계획](docs/ROADMAP.md) · [검증](docs/TEST_STRATEGY.md)
