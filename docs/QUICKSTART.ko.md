# AgentPilot · Windows x64 빠른 시작

코드 서명을 하지 않은 로컬 검증용 빌드입니다. 설치 프로그램이 없습니다. 조직의 실행 정책을 따르세요.
서명이 필요하거나 출처가 불명확하면 실행을 중지하세요.

## 1. 파일 확인

압축을 풀기 전에 PowerShell에서 ZIP의 SHA-256을 계산하고 신뢰할 수 있는 경로로 받은 값과 대조하세요.
압축을 새 폴더에 풀고 그 폴더에서 EXE와 안내서도 확인합니다.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\AgentPilot.exe
Get-FileHash -Algorithm SHA256 -LiteralPath .\QUICKSTART.ko.md
Get-Content -LiteralPath .\SHA256SUMS.txt
```

값이 다르면 실행하지 마세요. ZIP 안의 해시 목록만으로는 배포자의 신원을 확인할 수 없습니다.

## 2. 읽기 전용으로 시작

```powershell
.\AgentPilot.exe --version
.\AgentPilot.exe --help
.\AgentPilot.exe status --json
.\AgentPilot.exe demo
.\AgentPilot.exe dashboard
```

실행 파일에는 Python 런타임이 포함되어 있습니다. 실행 시 임시 폴더를 사용합니다.
`demo`는 합성 예시입니다. 상태판은 로컬 기록만 읽습니다. 새 환경에서는 빈 화면이 정상입니다.

## 3. PM 보기와 인계 확인

개인 프로필 예시입니다. `--pm`은 프로젝트명과 작업 제목을 표시합니다. 지정 프로젝트의
상세에는 범위, 다음 행동, 인계 메모와 최근 결정이 포함되므로 화면 공유에 주의하세요.

```powershell
.\AgentPilot.exe dashboard --pm
.\AgentPilot.exe dashboard --pm --tui
.\AgentPilot.exe dashboard --roles
```

전체 ID는 `dashboard --pm --json`에서 확인합니다. `dashboard --pm --project ID`에서 ID를
해당 프로젝트 UUID로 바꾸세요. 다음 행동의 ‘제안’은 단계에서 유도한 안내입니다.
프로젝트 결정은 프로젝트 전체 기록이며 작업별 승인 효력이 없습니다. u/d로 화면을 스크롤합니다.
역할 보기는 로컬 배정 기록만 사용하며 실시간 가용성은 미확인입니다.

`pool claude-usage 관측시각`은 표준 입력의 Claude 상태 JSON 한 건에서 5시간·7일 창만
요약합니다. 관측시각은 실제 관측 당시의 Unix 초입니다. 사용률 100%만으로는 소진을 확정하지 않습니다.
`pool pm-plan 프로젝트ID 작업ID 인계ID`는 기본 차단 상태입니다. `--source mock`은 합성 연습용입니다.
자동 인계, 기존 승인 승계, 유료 API 전환, 세션 훅 설정은 수행하지 않습니다.

## 4. 프로필 선택

개인 프로필이 기본입니다. 회사 자료는 개인 프로필에 등록하지 마세요.
회사 작업은 매번 `--profile company`를 명령 앞에 붙이고 저장 위치를 먼저 확인하세요.

```powershell
.\AgentPilot.exe --profile company status --json
.\AgentPilot.exe --profile company dashboard --tui
.\AgentPilot.exe --profile company local-model --mock
```

상태판에서 p/n은 프로젝트, k/j는 작업 이동, r은 다시 읽기, q는 종료입니다.
회사 프로필은 Herdr와 Git 외부 실행을 차단합니다. 로컬 모델은 모의 확인만 지원합니다.
개인 프로필의 선택 기능은 별도의 Git이나 Herdr 설치가 필요합니다. 실제 원격 작업은 지원하지 않습니다.

## 5. 저장과 교체

실행 파일을 옮겨도 상태는 이 PC의 사용자별 AppData에 남습니다.

- 개인 DB는 `%LOCALAPPDATA%\AgentPilot\data\agentpilot.db`에 있습니다.
- 회사 DB는 `%LOCALAPPDATA%\AgentPilot\profiles\company\data\agentpilot.db`에 있습니다.

기존 설치를 교체하기 전 모든 AgentPilot 프로세스를 종료하고 각 프로필의 DB 폴더를 별도로 백업하세요.
일반 프로젝트·작업 명령은 구버전 DB를 스키마 7로 전환할 수 있습니다. 이전 버전으로 돌아갈 때는
해당 버전과 호환되는 같은 프로필의 백업을 사용하세요. 상태 폴더를 실행 파일과 함께 배포하지 마세요.
