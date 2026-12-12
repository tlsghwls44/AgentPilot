# AgentPilot

여러 프로젝트에서 개발 역할, 구독 가용성, 승인과 인계를 관리하는 Windows용 로컬 도구입니다.
P04는 로컬 프로젝트와 승인 기록을 관리하고, 요청 시 Herdr 목록을 읽습니다. AI에 프롬프트를 보내거나 GitHub에 연결하지 않습니다.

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
P03은 workflow와 git_policy를 상태 전이에 적용합니다. 역할과 명령 설정은 실행하지 않습니다.

## 작업과 승인 기록

기존 P02 DB는 첫 프로젝트 또는 작업 명령에서 스키마 2로 자동 전환됩니다.
전환 전 앱을 종료하고 DB 폴더를 별도 보관하세요. P02는 스키마 2를 읽지 못합니다.
위 예시의 `$ap`, `$project`를 사용합니다. 모든 task 명령의 결과는 JSON입니다.

```powershell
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

승인 후 실제 작업 시작과 검토 결과를 수동으로 기록하는 예시입니다.
예시 참조값은 실제 변경을 구분할 수 있는 불변 식별자로 교체합니다.

```powershell
& $ap task record $request.id
& $ap task submit $task.id "artifact-v1"
& $ap task review $task.id mock-b "artifact-v1" pass "빈 결과 테스트 확인"
& $ap task finish $task.id
& $ap task audit $project.id
```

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
