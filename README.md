# InstallONE

오픈소스SW의 이해 기말 대체 프로젝트 — 실습실 개발환경 설치 서비스.
팀원: 소선웅, 강건우, 지재헌, 신정빈.

Windows 관리 PC에서 실습실 PC의 프로그램 설치와 작업 이력을 관리합니다. 배포를 준비하는 팀원은 [배포 전 점검표](docs/RELEASE.md)를 확인하세요.

- [기능 상세·프로토타입 리빌딩·Git 협업·시연 대본](docs/presentation/DEMO_GUIDE.md)
- [사용 서비스와 기술 스택](docs/presentation/TECH_STACK.md)
- [최종 검증 결과·실행 파일 식별·발표 전 확인](docs/presentation/RELEASE_CHECK.md)

발표 자료에는 자동 검증에서 캡처한 화면 4개를 포함했습니다. 체험 화면, 실제 AI 테스트, 실제 VM 시험의 근거를 구분합니다. 발표 당시의 검증 범위는 위 기록에서 확인할 수 있습니다.

## 다운로드하고 시작하기

정식 Windows 배포판을 준비 중입니다. 게시 후 [GitHub Releases](https://github.com/ssw12099/openSW_InstallONE_1team/releases)에서 `InstallONE-Windows.zip`을 받을 수 있습니다. 현재 팀 테스트에는 [테스트 브랜치 ZIP](https://github.com/ssw12099/openSW_InstallONE_1team/archive/refs/heads/test.zip)을 사용하세요.

1. 테스트 ZIP 전체를 풀고 저장소 폴더 안의 `InstallONE-테스트` 폴더를 엽니다. `InstallONE.exe`와 `_internal` 폴더를 함께 두세요.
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

**상태 확인:** 설정 → 개인 정보 및 보안 → Windows 보안 → 앱 및 브라우저 컨트롤 → 스마트 앱 컨트롤 설정.

스마트 앱 컨트롤은 앱의 평판과 서명 등을 판단합니다. 서명되지 않은 모든 앱이 항상 차단되는 것은 아니며, 평가 상태의 동작이나 다른 보안 정책도 구분해야 합니다. [Microsoft 안내](https://support.microsoft.com/en-gb/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)를 참고하세요.

1. 발표 전 관리 PC와 대상 PC에서 각각 실행을 확인합니다. `InstallONE-PC-Setup.exe`도 아직 서명되지 않았습니다.
2. 차단되면 학교 담당자의 정책 확인을 받거나 실행이 허용된 별도 테스트 PC를 사용합니다.
3. 개발자는 [소스에서 시작](development/README.md#소스에서-시작)을 사용할 수 있지만, Python·네이티브 모듈도 정책 영향을 받을 수 있어 실행을 보장하지 않습니다.

보안 기능 끄기를 기본 해결책으로 안내하지 않습니다. 재활성화 조건은 Windows 버전에 따라 다릅니다. PR #19 / 이슈 #17은 **차단 안내 추가**를 완료한 것이며 코드 서명을 적용한 것은 아닙니다. 정식 배포 전 서명·학교 정책 검증이 남아 있습니다.


## 사용법과 테스트 안내

| 필요한 내용 | 문서 |
| --- | --- |
| 첫 실행·실제 PC 연결·접근키·백업·업데이트 | [사용·운영 안내](development/OPERATIONS.md) |
| 기능 설명·개발 환경·테스트 명령과 결과 | [개발 README](development/README.md) |
| 실제 VM 검증 범위·학교 PC 시험 조건 | [VM 테스트 기록](development/VM_TEST.md) |
| 실제 화면 모니터링 사용법·검증 범위 | [모니터링 연동 안내](development/MONITORING.md) |

기능 검증 결과와 날짜는 [개발 README](development/README.md#로컬-검증)에 기록합니다. 최신 통합 실행 빌드는 VM·학교 PC에서 재검증하지 않았습니다. 기존 배포판과 별도로 feat/monitoring에서 실제 화면 전송 및 자동 배포를 구현하고 VM에서 검증했습니다. 최신 기능 브랜치의 결과는 아래 안내를 참고하세요. EXE는 아직 발행자 코드 서명되지 않았습니다.

## 화면 모니터링 (feat/monitoring, 2026-12-07)

승인된 테스트 PC에서 실제 화면을 조회하는 기능을 구현했습니다. 최신 기능 브랜치에서 검증한 내용이며, 기존 `test` 다운로드에 반영되었다는 의미는 아닙니다.

1. 관리 EXE에서 실제 운영, VM 화면 모니터링 활성화 및 대상과 통신 가능한 관리 PC IP를 선택합니다.
2. 연결 준비·접근키에서 키와 동일한 관리 PC 주소를 선택하고 **화면 모니터링 에이전트 포함**을 체크하여 준비 ZIP을 저장합니다.
3. 승인된 대상 PC에서 ZIP을 풀고 InstallONE-PC-Setup.exe를 실행하여 준비 및 에이전트 설치에 동의합니다. 생성된 pc-번호.json을 관리 화면에 등록하고 연결을 확인합니다.
4. 대상 PC에서 **화면 공유 프로그램 열기** 또는 설치된 바탕화면 바로가기를 사용하고 화면 공유에 동의합니다. 관리 화면에서 해당 PC의 화면 공유를 요청합니다.
5. 자동 장치 인증 후 화면을 확인합니다. 대상 PC 또는 관리 화면에서 공유를 종료할 수 있습니다.

대상 PC에 Python, 가상환경, pip 설치 또는 토큰 복사가 필요하지 않습니다. 기존 설치를 다시 열 때 SSH 준비를 반복할 필요가 없습니다. 자세한 내용은 [모니터링 안내](development/MONITORING.md)를 참고하세요.

## 팀원이 소스를 수정하려면

통합 코드는 **[`main`](https://github.com/ssw12099/openSW_InstallONE_1team/tree/main)** 브랜치에 있습니다. GitHub 소스를 받은 팀원은 [개발 환경 준비](development/README.md#소스에서-시작) → [테스트](development/README.md#로컬-검증) → [브랜치의 EXE 갱신](development/OPERATIONS.md#브랜치의-테스트-exe-갱신) 순서를 따르세요. 개인 설정·접속 키·실제 DB·VM은 저장소와 테스트 ZIP에 포함하지 않습니다.

팀원은 본인 Windows 계정의 작업 폴더에 새로 clone하거나 ZIP을 풉니다. GitHub 다운로드에는 다른 PC의 Windows 폴더 권한이 따라오지 않습니다. 개발 환경인 `.venv`와 `node_modules`는 각 PC에서 새로 준비합니다.

## 개발은 각자, 협업 기록은 공통
- `development/`: 통합 앱의 소스·테스트·빌드 도구입니다. 기능 브랜치에서 수정하고 PR로 검토합니다.
- [test 브랜치의 InstallONE-테스트 폴더](https://github.com/ssw12099/openSW_InstallONE_1team/tree/test/InstallONE-테스트)에 Windows 테스트 실행 파일과 필수 런타임을 보관합니다. 소스 수정은 `development/`에서 하고 EXE는 빌드 후 갱신합니다.
- `docs/`: 일정, 개인별 개발 기록, 회의, 결정, 비교 결과를 함께 관리합니다.
- `.github/`: 이슈·PR 작성 양식입니다.
- 루트 README는 사용자 다운로드·빠른 시작과 협업 안내를 제공합니다. 상세 기능·개발·테스트 안내는 `development/README.md`에서 관리합니다.

## 진행 방식

개인별 `prototype/*` 브랜치에서 프로토타입을 만든 뒤 `integration/fr01`에서 공통 흐름을 리빌딩하고, 기능 브랜치와 PR로 좌석 배치·연결·설치·채팅을 통합했습니다. 현재는 `main`과 `test`에 개발 변경과 발표·배포 준비를 함께 반영합니다. 과거 비교표의 빈 항목은 선정 근거로 간주하지 않습니다.

12/8 1차 발표, 12/15 최종 발표 계획입니다. 구현은 Python/FastAPI·SQLite·React/Vite이며 HaiGPT의 구조화 응답을 서버가 검증한 뒤, 사용자가 확인한 계획만 OpenSSH/PowerShell로 실행합니다.

## 바로가기
- [협업·브랜치·병합 규칙](CONTRIBUTING.md)
- [팀 전체 현황](docs/progress.md)
- [개발 로그 작성 안내](docs/devlogs/README.md)
- [회의록 양식](docs/meetings/TEMPLATE.md)
- [프로토타입 비교·선정](docs/prototype-review.md)
- [결정 기록](docs/decisions.md)
- [문서 관리 안내](docs/README.md)
