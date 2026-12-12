# AgentPilot

여러 프로젝트에서 개발 역할, 구독 가용성, 승인과 인계를 관리하는 Windows용 로컬 도구입니다.
P05-3은 작업별 추천·제외 사유를 보여줍니다. 배정과 해제는 수동이며 Agent를 실행하지 않습니다.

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
추천은 기존 스키마 4 DB만 읽습니다. `recommended`와 `excluded`의 `reasons`에서 프로젝트와 Agent의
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

프로젝트 명령은 `%LOCALAPPDATA%\AgentPilot\data\agentpilot.db`에 등록 정보를 저장합니다.
프로젝트가 이동하거나 오프라인이어도 저장된 정보는 조회할 수 있습니다.
로컬 고정 드라이브만 지원하며 심볼릭 링크, 정션 및 일부 클라우드 동기화 폴더는 거절될 수 있습니다.

`--settings`는 [TOML 예시](examples/project.toml) 형식의 정책 전체를 가져와 교체합니다.
지정하지 않으면 기존 설정을 유지합니다. 자격 증명은 넣지 마세요. 설정은 로컬 DB에 평문으로 저장됩니다.
workflow와 git_policy는 상태 전이에, roles는 후보 조회와 배정에 적용됩니다. 등록한 빌드·테스트 명령은 실행하지 않습니다.

## 작업과 승인 기록

기존 P02~P05-1 DB는 첫 프로젝트·작업·Pool 명령에서 스키마 4로 자동 전환됩니다.
전환 전 앱을 종료하고 DB 폴더를 별도 보관하세요. 이전 버전은 스키마 4를 읽지 못합니다.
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

이 도구는 단일 사용자용 기록 기능입니다. 입력한 사용자 신원, 산출물, Git 상태를 직접 확인하지 않습니다.
아래 [보안 문서](docs/SECURITY.md)와 [전이 규칙](docs/FDS.md)을 참고하세요.

## 개발 및 빌드

Windows x64에서 Python 3.13과 uv 0.11.6으로 검증합니다. uv가 PATH에 없으면 실행 파일의 전체 경로를 사용합니다.

```powershell
uv sync --locked --python 3.13 --group bundle
.venv/Scripts/agentpilot.exe demo
.venv/Scripts/ruff.exe check .
.venv/Scripts/ruff.exe format --check .
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m PyInstaller --noconfirm --clean --log-level WARN --onefile --name AgentPilot --specpath build src/agentpilot/__main__.py
.venv/Scripts/python.exe packaging/smoke.py
```

빌드 결과물은 개발 검증용이며 서명되지 않았습니다. 단일 파일 실행 시 PyInstaller가 임시 디렉터리를 사용합니다.

[제품 범위](docs/PRD.md) · [기능 명세](docs/FDS.md) · [구조](docs/ARCHITECTURE.md) · [보안](docs/SECURITY.md) · [개발 계획](docs/ROADMAP.md) · [검증](docs/TEST_STRATEGY.md)
