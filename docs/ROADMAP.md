# 단계별 계획

| 단계 | 범위 | 완료 기준 |
| --- | --- | --- |
| P01 | 개발 기반 | CLI, Mock, 테스트, Windows 패키징 검증 |
| P02 | 로컬 프로젝트 관리 | SQLite 마이그레이션, 중복 경로 방지, 등록 전후 파일 무변경 |
| P03 | Workflow | 작업과 결정 영속화, 사용자 승인 및 무효화 |
| P04 | Herdr | Mock 계약 일치, 승인된 실환경에서 조회 및 제어 검증 |
| P05 | 전역 Pool | 역할 배정과 동시성, 장기 대기 방지 |
| P06 | Context | Clear, Compact, 신규 세션 및 중단 복구 |
| P07 | Quota | 소진과 장애 구분, 안전한 역할 인계 |
| P08 | Git | 기능별 Worktree와 승인된 Commit |
| P09 | GitHub | Private Repo, PR, CI와 원격 승인 |
| P10 | Dashboard | CLI 및 TUI에서 프로젝트별 대기 원인 확인 |
| P11 | 기업 환경 | 외부 차단, Local LLM, Profile 격리 검증 |
| P12 | 배포 | Python 미설치 Windows에서 실행, 서명 및 배포 절차 검증 |
