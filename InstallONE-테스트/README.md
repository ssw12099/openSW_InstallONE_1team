# InstallONE 사용하기

정식 Release가 아닌 팀 개발·노트북 테스트용 준비판입니다.

1. ZIP 전체를 새 폴더에 풀고 **InstallONE.exe**를 실행하세요. `_internal` 폴더도 함께 있어야 합니다. Python·Node·Git 설치는 필요 없습니다.
2. 처음에는 **체험 → 준비하고 시작**을 누르고 열린 브라우저에서 비밀번호를 설정하세요. 다음 실행부터는 체험·실제 운영을 확인하고 **서버 시작**을 누르세요. 실행 창을 닫으면 서버도 종료됩니다.
3. 프로그램 설치에서 `1~4번 PC에 Git 설치해 줘`를 입력해 체험하세요. 실제 PC나 API 키 없이 사용할 수 있습니다.
4. 사용을 마치면 실행 창에서 **서버 종료**를 누르세요.

실제 운영에는 AI 설정과 Windows OpenSSH 클라이언트가 필요합니다. 처음 실제 운영은 **연결 준비 → 다음: HAI-GPT 연결 → 키·모델 입력 → 저장하고 시작** 순서입니다. 중간 창을 닫으면 서버를 시작하지 않습니다. 이후에도 서버를 켠 채 **연결 준비·접근키**에서 대상 PC 준비 ZIP을 저장할 수 있습니다. 키를 만들거나 선택하고 연결 목적과 관리 PC 주소를 고르세요. 결과 파일은 웹의 **PC 연결**에서 등록합니다. 승인된 별도 대상 PC에서 실행하세요.

체험과 실제 운영의 담당자 비밀번호·로그인은 별개이며 각 모드에서 처음 한 번씩 설정합니다. 비밀번호 재설정도 선택한 모드에만 적용됩니다.

기록·키·설정은 `%LOCALAPPDATA%/InstallONE`에 보관됩니다. 기존 PC 등록을 유지할 때는 SSH 연결키 쌍을 보존하세요. VM까지 처음 상태로 되돌리는 시험은 전체 백업 후 관리 앱의 runtime도 초기화하고 새 연결키·준비 ZIP을 만듭니다. `.env`는 보존합니다. 자세한 순서는 테스트 범위를 참고하세요.

[연결·백업·업데이트 안내](OPERATIONS.md) · [테스트 범위](VM_TEST.md) · [모니터링 연동](MONITORING.md)

[개발·테스트 README](https://github.com/ssw12099/openSW_InstallONE_1team/blob/integration/fr01/development/README.md) · [최신 테스트 ZIP](https://github.com/ssw12099/openSW_InstallONE_1team/archive/refs/heads/integration/fr01.zip)
