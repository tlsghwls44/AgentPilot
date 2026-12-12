# AgentPilot

여러 프로젝트에서 개발 역할, 구독 가용성, 승인과 인계를 관리하는 Windows용 로컬 도구입니다.
P02는 로컬 프로젝트 관리와 모의 Agent 조회를 제공합니다. 실제 AI나 GitHub에 연결하지 않습니다.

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
P02는 정책을 저장하고 표시하는 단계입니다. 명령 실행, 역할 배정과 승인 통제는 후속 단계입니다.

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
