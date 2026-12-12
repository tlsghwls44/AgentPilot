# AgentPilot

여러 프로젝트에서 개발 역할, 구독 가용성, 승인과 인계를 관리하는 Windows용 로컬 도구입니다.
현재 P01은 설정 조회와 모의 Agent 목록을 제공합니다. 실제 AI나 GitHub에 연결하지 않습니다.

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
