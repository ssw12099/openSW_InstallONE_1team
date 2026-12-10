# InstallONE

Windows 실습실에서 여러 PC에 개발 도구를 설치하고, 어느 좌석에서 설치가 끝났는지 확인하는 관리 앱입니다. **“1~4번 PC에 Git 설치해 줘”**라고 입력하면 실행할 계획을 먼저 보여줍니다. 담당자가 확인한 뒤 설치를 시작하고, 결과는 좌석별로 기록합니다.

**[Windows 정식 버전 다운로드](https://github.com/ssw12099/openSW_InstallONE_1team/releases/latest/download/InstallONE-Windows.zip)** · [운영 안내](development/OPERATIONS.md) · [GitHub Releases](https://github.com/ssw12099/openSW_InstallONE_1team/releases)

![체험 모드에서 설치 요청을 입력하고 실행 전 계획을 확인하는 화면](docs/presentation/images/install-plan.png)

## 테스트 브랜치에서 실행하기

[테스트 ZIP 다운로드](https://github.com/ssw12099/openSW_InstallONE_1team/archive/refs/heads/test.zip) → 전체 압축 해제 → `InstallONE-테스트/InstallONE.exe` 실행. 같은 문제를 재현할 수 있도록 제보에는 시험한 커밋 번호를 적어 주세요.

## 다운로드하고 시작하기

정식 배포 ZIP에는 관리 앱과 실행에 필요한 파일이 함께 들어 있습니다. 체험에는 Windows PC 한 대면 됩니다. Python, Node.js, API 키, 대상 PC를 따로 준비할 필요가 없습니다.

1. 위 **Windows 정식 버전 다운로드**를 누르고 ZIP 전체를 풉니다.
2. 압축을 푼 폴더에서 `InstallONE/InstallONE.exe`를 실행합니다. 옆의 `_internal` 폴더도 함께 두세요.
3. **체험 → 준비하고 시작**을 누르고 열린 브라우저에서 담당자 비밀번호를 설정합니다.
4. **프로그램 설치**에서 `1~4번 PC에 Git 설치해 줘`를 입력합니다. 계획을 확인하고 실행한 뒤 작업 내역에서 네 좌석의 모의 설치 결과를 확인하세요.

사용을 마치면 실행 창에서 **서버 종료**를 누르세요. 현재 EXE는 코드 서명 전이라 Windows 보안 정책에 따라 실행이 차단될 수 있습니다.

## 실습실에서 사용하기

- **좌석 관리** — 강의실 좌석을 배치하고 각 자리에 등록한 PC의 연결 상태를 확인합니다.
- **설치와 확인** — 프로그램을 검색하고 설치할 좌석을 선택합니다. 작업 내역에서 좌석별 결과를 확인하고 같은 대화에서 후속 질문을 할 수 있습니다.
- **화면 공유** — 대상 PC 사용자가 공유에 동의하면 관리 화면에서 해당 PC의 화면을 확인할 수 있습니다.

관리 화면은 관리 PC의 `127.0.0.1:8765`에서 열립니다. 실제 설치에는 AI 연결 설정, Windows OpenSSH 클라이언트, 대상 PC 등록이 필요합니다. [실제 PC 연결과 운영](development/OPERATIONS.md) · [화면 공유 설정](development/MONITORING.md)

<details>
<summary>네 좌석의 설치 결과 화면 보기</summary>

![모의 설치를 실행한 후 작업 내역에 표시된 좌석별 결과](docs/presentation/images/job-results.png)

</details>

## 프로젝트 구조

관리 앱 하나가 로컬 브라우저에 React 화면과 FastAPI API를 함께 제공합니다. 설치 요청은 계획 확인을 거쳐 실행되며, SQLite에 남은 작업 기록을 다음 실행에서도 조회할 수 있습니다.

| 작업하려는 부분 | 시작할 곳 |
| --- | --- |
| 좌석 배치, 프로그램 검색, 설치 대화 화면 | [React 화면](development/frontend/src) |
| 설치 계획 검증, 실행, 결과 저장 | [Python 서버](development/installone) · [구조와 실행 흐름](development/ARCHITECTURE.md) |
| Windows 실행 파일 빌드와 대상 PC 준비 | [빌드·운영 스크립트](development/scripts) |
| 변경 후 동작 확인 | [회귀 테스트](development/tests) · [개발 환경 설정](development/README.md) |

## 다음 개선 후보

- **설치 진행 표시** — 느린 PC에서도 담당자가 다운로드를 기다리는 중인지, 직접 확인해야 하는지 구분할 수 있도록 작업 내역을 개선합니다. [관련 논의 #15](https://github.com/ssw12099/openSW_InstallONE_1team/issues/15)
- **대상 PC 준비 점검** — 재부팅 대기 상태에서 설치를 시작해도 되는 경우와 실제로 재부팅해야 하는 경우를 구분할 수 있도록 Windows 환경별 사례를 모읍니다. [관련 논의 #13](https://github.com/ssw12099/openSW_InstallONE_1team/issues/13)
- **업데이트와 복구 검증** — 이전 버전의 좌석 등록과 작업 기록을 유지한 채 업데이트하고, 백업에서 복구하는 과정을 실제 PC에서 확인합니다. [배포 전 점검표](docs/RELEASE.md)

## 기여하기

오류를 발견했다면 Windows 버전, InstallONE 버전, 체험·실제 운영 여부, 재현 순서와 기대 결과를 알려주세요. 새 기능은 해결하고 싶은 실습실 상황부터 적어 주시면 함께 범위를 정할 수 있습니다. [이슈 목록](https://github.com/ssw12099/openSW_InstallONE_1team/issues)

1. **저장소를 Fork**하고 본인 계정의 저장소를 clone합니다. [Fork 만들기](https://github.com/ssw12099/openSW_InstallONE_1team/fork)
2. 최신 `main`에서 작업 브랜치를 만듭니다. 예를 들어 설치 진행 표시를 고친다면 `git switch -c fix/install-progress`로 시작합니다.
3. 변경한 기능을 테스트하고 본인 포크에 push합니다. 원본 저장소의 **`main`을 대상으로 Pull Request**를 열고 무엇을 바꿨는지, 어느 환경에서 확인했는지 적어 주세요. [기여 규칙](CONTRIBUTING.md)

빌드 없이 팀 테스트에 참여하려면 [`test` 브랜치](https://github.com/ssw12099/openSW_InstallONE_1team/tree/test)의 ZIP을 풀고 `InstallONE-테스트/InstallONE.exe`를 실행하세요. 결과를 공유할 때는 시험한 브랜치의 짧은 커밋 번호를 함께 적어 주세요.

---

오픈소스SW의 이해 기말 프로젝트 · 소선웅, 강건우, 지재헌, 신정빈. [프로젝트 기록](docs/README.md) · [발표와 시연 자료](docs/presentation/DEMO_GUIDE.md)
