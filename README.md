# InstallONE · 1팀 협업 공간

오픈소스SW의 이해 기말 대체 프로젝트 — 실습실 개발환경 설치 서비스.
팀원: 소선웅, 강건우, 지재헌, 신정빈.

## 다운로드하고 시작하기

**[EXE 포함 테스트 ZIP 다운로드](https://github.com/ssw12099/openSW_InstallONE_1team/archive/refs/heads/integration/fr01.zip)**

> 현재는 정식 Release가 아닌 팀 개발·노트북 테스트용 준비판입니다. **`integration/fr01` 브랜치 → Code → Download ZIP**에도 소스와 실행 파일이 함께 들어 있습니다. 기본 `main` 브랜치 대신 이 브랜치를 선택하세요.

1. 위 ZIP을 받아 **전체 압축을 풀고 `InstallONE-테스트` 폴더를 엽니다**. `InstallONE.exe`와 `_internal` 폴더를 함께 두세요.
2. 관리 PC에서 **InstallONE.exe**를 실행합니다. Python·Node·Git을 별도로 설치할 필요가 없습니다.
3. 첫 화면에서 **체험 → 준비하고 시작**을 선택합니다. 열린 브라우저에서 담당자 비밀번호를 설정합니다. 다음 실행부터는 실행 창에서 체험·실제 운영을 확인하고 **서버 시작**을 누릅니다. 실행 창을 닫으면 서버도 종료됩니다.
4. **프로그램 설치**에서 `1~4번 PC에 Git 설치해 줘`를 입력해 흐름을 확인합니다. 체험 모드는 API 키와 실제 대상 PC 없이 사용할 수 있습니다.
5. 실제 사용은 [운영 안내](development/OPERATIONS.md)에 따라 AI 설정·OpenSSH 클라이언트를 준비하고, 승인된 별도 대상 PC를 연결합니다. **PC 연결**에서 받은 ZIP의 **InstallONE-PC-Setup.exe**를 대상 PC에서 실행하고, 생성된 `pc-번호.json`을 관리 PC에 등록합니다.

관리 화면은 관리 PC의 `http://127.0.0.1:8765`에서만 엽니다. 기록·설정·키는 `%LOCALAPPDATA%/InstallONE`에 저장합니다. 종료할 때는 실행 창의 **서버 종료**를 사용합니다. 압축을 푼 폴더에도 `README.md`와 운영 안내가 들어 있습니다.

### 실행이 차단될 때 (스마트 앱 컨트롤)

`InstallONE.exe`는 아직 발행자 코드 서명이 되어 있지 않습니다. 그래서 Windows 11의 **스마트 앱 컨트롤**이 켜져 있는 PC에서는 실행이 막힐 수 있습니다.

**증상**
- EXE를 더블클릭해도 실행되지 않고 "스마트 앱 컨트롤이 안전하지 않을 수 있는 앱을 차단했습니다" 알림이 뜹니다.
- PowerShell에서 실행하면 `An Application Control policy has blocked this file.` 오류가 나옵니다.

**상태 확인:** 설정 → 개인 정보 및 보안 → Windows 보안 → 앱 및 브라우저 컨트롤 → 스마트 앱 컨트롤 설정
- **켜기**: 서명되지 않은 EXE를 차단합니다. 아래 방법 중 하나를 사용하세요.
- **평가**: 대부분 실행됩니다. 팀 VM에서 이 상태로 `--self-check`를 통과했습니다.
- **끄기**: 차단하지 않습니다.

**해결 방법**
1. **스마트 앱 컨트롤이 꺼져 있거나 평가 상태인 다른 PC를 관리 PC로 사용합니다.** 가장 간단한 방법입니다.
2. **소스에서 실행합니다.** Python 3.11 이상(검증 버전 3.14.10)과 Node.js를 설치하고 [소스에서 시작](development/README.md#소스에서-시작) 순서를 따릅니다. 실행 창은 `development` 폴더에서 `.venv/Scripts/python.exe -X utf8 desktop.py`로 엽니다. 서명된 Python으로 실행하므로 차단되지 않습니다.
3. **스마트 앱 컨트롤을 끄는 방법은 권장하지 않습니다.** 끄면 Windows를 다시 설치하거나 초기화하기 전에는 다시 켤 수 없을 수 있습니다. 학교·공용 PC에서는 절대 끄지 마세요.

> 대상 PC에서 실행하는 `InstallONE-PC-Setup.exe`도 서명되지 않았습니다. 따라서 스마트 앱 컨트롤이 켜진 대상 PC에서는 같은 방식으로 막힐 수 있습니다(미확인). 코드 서명 적용 여부는 이슈 #17에서 정합니다.


## 사용법과 테스트 안내

| 필요한 내용 | 문서 |
| --- | --- |
| 첫 실행·실제 PC 연결·접근키·백업·업데이트 | [사용·운영 안내](development/OPERATIONS.md) |
| 기능 설명·개발 환경·테스트 명령과 결과 | [개발 README](development/README.md) |
| 실제 VM 검증 범위·학교 PC 시험 조건 | [VM 테스트 기록](development/VM_TEST.md) |
| 자체 화면 전송 담당자 연동 위치 | [모니터링 연동 안내](development/MONITORING.md) |

기능 검증 결과와 날짜는 [개발 README](development/README.md#로컬-검증)에 기록합니다. 최신 통합 실행 빌드는 VM·학교 PC에서 재검증하지 않았습니다. 모니터링은 화면 틀까지 제공하며 실제 화면 전송은 별도 구현 중입니다. EXE는 아직 발행자 코드 서명되지 않았습니다.

## 팀원이 소스를 수정하려면

통합 코드는 **[`integration/fr01`](https://github.com/ssw12099/openSW_InstallONE_1team/tree/integration/fr01)** 브랜치에 있습니다. GitHub 소스를 받은 팀원은 [개발 환경 준비](development/README.md#소스에서-시작) → [테스트](development/README.md#로컬-검증) → [브랜치의 EXE 갱신](development/OPERATIONS.md#브랜치의-테스트-exe-갱신) 순서를 따르세요. 개인 설정·접속 키·실제 DB·VM은 저장소와 테스트 ZIP에 포함하지 않습니다.

팀원은 본인 Windows 계정의 작업 폴더에 새로 clone하거나 ZIP을 풉니다. GitHub 다운로드에는 다른 PC의 Windows 폴더 권한이 따라오지 않습니다. 개발 환경인 `.venv`와 `node_modules`는 각 PC에서 새로 준비합니다.

## 개발은 각자, 협업 기록은 공통
- `development/`: 각자 자기 프로토타입 브랜치에서 자유롭게 구성합니다. 내부 폴더·파일·실행 방법은 개발자가 정합니다.
- `InstallONE-테스트/`: Windows 테스트 실행 파일과 필수 런타임입니다. 소스 수정은 `development/`에서 하고 EXE는 빌드 후 갱신합니다.
- `docs/`: 일정, 개인별 개발 기록, 회의, 결정, 비교 결과를 함께 관리합니다.
- `.github/`: 이슈·PR 작성 양식입니다.
- 루트 README는 사용자 다운로드·빠른 시작과 협업 안내를 제공합니다. 상세 기능·개발·테스트 안내는 `development/README.md`에서 관리합니다.

## 진행 방식
1. 11/29(일)까지 각자 필수 기능 프로토타입 개발 및 Windows VM 테스트
2. 동일 기준으로 비교 후 기반 프로토타입 선정
3. 선정한 코드 중심으로 개발 3명·통합 및 관리 1명 체제로 공동 개발
4. 12/8 1차 발표, 12/15 최종 발표

이번 주 프로토타입 참여자와 이름별 역할 배정은 팀에서 확인합니다.
기술 방향은 HaiGPT·Python·SQL 사용. 세부 스택 및 개발 폴더 구조는 여기서 지정하지 않습니다.

## 바로가기
- [협업·브랜치·병합 규칙](CONTRIBUTING.md)
- [팀 전체 현황](docs/progress.md)
- [개발 로그 작성 안내](docs/devlogs/README.md)
- [회의록 양식](docs/meetings/TEMPLATE.md)
- [프로토타입 비교·선정](docs/prototype-review.md)
- [결정 기록](docs/decisions.md)
- [문서 관리 안내](docs/README.md)
