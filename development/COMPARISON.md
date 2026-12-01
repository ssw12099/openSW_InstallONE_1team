# 세 프로토타입 비교와 채택 근거

2026-11-28 KST에 원격 저장소를 새로 복제해 코드를 읽었습니다. 기존 개발자의 시험 보고와 이번 통합판 검증을 구분합니다.

| 후보 | 확인한 원격 HEAD |
|---|---|
| 선웅 | `d0daeff84791356423496066cebcebe28fbb0a70` |
| 건우 | `22d1427e3e98808717ad61c2dd73718e0bb3bee3` |
| 재헌 | `e1a0818ed92298cbe7fb3c9ddade288ad89a78ba` |
| main / 통합 브랜치 출발점 | `66c8afe9b1bace88651a1cbe403e34fc35ae8c63` |

## 실제 코드에서 확인한 사실

| 후보 | 장점 | 이번에 보완한 경계 |
|---|---|---|
| 선웅 | Flask, 서버 DB의 계획만 실행, BEGIN IMMEDIATE 중복 방지, 설정 지문, SSH stdin=DEVNULL, 타임아웃 후 별도 검증 | 좌석 1~4와 Python/전용 경로 고정, 관리 계정 전용 범위, clarify를 일반 오류로 처리하는 흐름. 기존 summarize는 모의/실제 성공을 한 집합에 넣음 |
| 건우 | FastAPI, AI/installer/verification/storage 모듈, YAML 프로필, Ansible 구조화 이벤트와 좌석별 단계 | `interpret()`는 AI 예외 시 규칙 결과로 대체. LLM 변환이 미등록 좌석을 제외. `submit_job()`은 request_id 존재만 확인하고 클라이언트 seats/profiles로 별도 계획 구성. `_busy`는 프로세스 메모리이며 재시작 문구는 재실행 안내 |
| 재헌 | React 대시보드와 FastAPI, 복수 도구 요청, HaiGPT 예외 시 모의로 전환하지 않음, pywinrm/Ansible 경계 | 실행 API가 클라이언트 pc_ids/profiles/approved를 받음. 실제 대상 PC-01 제한. 요청 처리 중 좌석을 순차 실행. Ansible stdout의 버전/recap 정규식과 changed/skipped에 의존 |

코드 근거: 선웅의 `development/installone/{web_jobs,executors,haigpt}.py`, `scripts/install_python.ps1`; 건우의 `src/app/{main,jobs}.py`, `src/ai/{__init__,llm,providers}.py`, `src/installer/events.py`, `profiles/python-basic.yml`; 재헌의 `backend/{main,ai_service,install_service,ansible_service}.py`, `frontend/src/{App.jsx,App.css}`, Python playbook. 각 파일은 위 SHA의 저장소 스냅샷을 읽었습니다.

## 개발자가 남긴 시험 기록

- **선웅:** 11/28 인수인계와 로그에는 SSH DEVNULL 수정 후 네 대 재사용 성공이 기록되어 있습니다. 최종 수정 후 네 대 신규 설치 전체 재시험은 남아 있습니다. 네 대 시험은 모의 해석+실제 VM 실행이며, 실제 HaiGPT까지 포함한 종단간 네 대 성공이 아닙니다.
- **건우:** 11/27 개인 로그(실행 코드 `54f75d4`)는 실제 PC01+모의 PC02~04를 명확히 구분합니다. PC01 Python 3.12.10 신규/재사용, 실제 HaiGPT+Java 설치 기록이 있습니다. 별도의 선웅 11/28 인계 문서에는 실제 네 대 WinRM 연결 성공, Python 설치는 Chocolatey 의존 다운로드 HTTP 429 실패로 기록되어 있습니다. 이를 실제 네 대 설치 성공으로 합산하지 않습니다.
- **재헌:** 11/27 로그에는 PC01의 pywinrm Python 3.11.9/Java/Git, Ansible 기존 설치 검증, 실제 HaiGPT+Git 신규 설치, 연결 실패/복구 기록이 있습니다. Ansible Python/Java 신규 설치와 다중 PC 설치는 추가 검증 대상으로 남아 있습니다.

이 기록들은 개발자 보고이며 이번 작업자가 VM에서 재현한 결과가 아닙니다. 인수인계 문서의 과거 기준 SHA `8b6c3ed`를 최신 HEAD로 오인하지 않고 위의 실제 원격 HEAD와 대조했습니다.

## 채택 구조

FastAPI+React+SQLite의 단일 앱으로 구성했습니다. 재헌의 React 진입점·Vite/잠금 파일·대시보드 CSS를 가져오고 화면 코드는 Conversation/Seats/History/Admin으로 분리했습니다. 건우의 업무별 모듈 경계와 단계별 이벤트 모델을 채택했습니다. 선웅의 서버 계획·SQLite 트랜잭션·설정 지문·DEVNULL·공식 서명 설치·별도 검증 원칙을 통합 계약에 맞게 다시 구현했습니다. 세 서버나 DB 모델을 그대로 합치지 않았습니다.

첫 원격 경로는 **Windows 호스트 → SSH → 고정 PowerShell**입니다. 선웅의 현재 네 VM 접속 준비와 재사용 기록, Windows에서 추가 WSL 없이 시험 가능한 경로가 근거입니다. Chocolatey 429를 Ansible 자체의 결함으로 해석하지 않았습니다. Ansible/WinRM은 나중에 동일 `run/readiness/reconcile` 경계로 대체할 수 있습니다.

프로필은 별도 YAML 의존성 대신 SQLite JSON과 엄격한 입력 모델로 관리합니다. 웹 관리자 설정과 리비전 관리가 필요하고 첫 프로필이 하나이므로 이 구조가 더 작습니다. Python **3.14.7**은 최신 버전을 추측한 선택이 아니라 기존 네 대 재사용 환경과 직접 비교하기 위한 이번 통합 시험 기준입니다. 모든 사용자 설치 경로는 추가 구현이며 기존 계정 전용 시험 성공을 이어받지 않습니다.

## 추가 확인이 필요한 부분

실제 HaiGPT의 다양한 표현·제외 조건·대화 수정 해석, 현 계정에서 모델/JSON Schema 지원, SSH 압축 전달과 PowerShell 실행, 네 대의 고유 UUID·호스트 키, 공식 설치 파일 다운로드/서명, 머신 범위 권한과 학생 계정 실행은 통합판 VM 검수가 필요합니다. 자동 모의 테스트는 이 근거를 대신하지 않습니다.

루트 `CONTRIBUTING.md`, 선웅 브랜치의 루트/development AGENTS.md와 CONTEXT.md를 읽었습니다. 개인 브랜치·Flask·과거 노트북 환경 지시는 당시 프로토타입 문맥이며, 이번 사용자의 integration/fr01·FastAPI·로컬 작업 제한을 우선합니다. main 출발점에는 AGENTS.md가 없으므로 다른 브랜치의 개인 작업 규칙을 임의로 복사하지 않았습니다. 공통 문서와 다른 사람의 로그는 수정하지 않았습니다. 커밋 권한이 없으므로 stage·Hook 설치·커밋·push·PR·병합을 하지 않았습니다.
