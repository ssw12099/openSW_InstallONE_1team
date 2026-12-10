# InstallONE

Windows 실습실에서 여러 PC에 개발 도구를 설치하고, 어느 좌석에서 설치가 끝났는지 확인하는 관리 앱입니다. 담당자가 **“1~4번 PC에 Git 설치해 줘”**라고 입력하면 대상 좌석과 프로그램을 보여줍니다. 담당자가 계획을 확인하면 설치를 시작하고 좌석별 결과를 기록합니다.

**[Windows 정식 버전 다운로드](https://github.com/ssw12099/openSW_InstallONE_1team/releases/latest/download/InstallONE-Windows.zip)** · [운영 안내](development/OPERATIONS.md) · [GitHub Releases](https://github.com/ssw12099/openSW_InstallONE_1team/releases)

![체험 모드에서 설치 요청을 입력하고 실행 전 계획을 확인하는 화면](docs/presentation/images/install-plan.png)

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

## 개발과 기여

소스와 테스트는 `development/`에 있습니다. 서버는 Python·FastAPI, 관리 화면은 React로 구성하며 작업 이력은 SQLite에 저장합니다. [개발 환경과 테스트](development/README.md) · [기여 안내](CONTRIBUTING.md) · [배포 전 점검표](docs/RELEASE.md)

오픈소스SW의 이해 기말 프로젝트 · 소선웅, 강건우, 지재헌, 신정빈. [프로젝트 기록](docs/README.md) · [발표와 시연 자료](docs/presentation/DEMO_GUIDE.md)
