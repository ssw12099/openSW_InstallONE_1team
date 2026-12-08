# 자체 화면 모니터링 시스템

## 1. 구현 목적 및 범위

InstallONE의 등록된 승인 테스트 PC 화면을 관리 화면에서 조회한다. SSH 설치 연결과 화면 전송 상태는 별도로 관리한다. 여러 PC 동시 조회, 확대·축소, 2초 갱신, 마지막 수신 시각, 개별·전체 종료를 지원한다. 녹화, 원격제어, 키보드·마우스 수집, 잠금 및 전원 제어는 지원하지 않는다.

## 2. 시스템 구성 및 흐름

관리 PC는 FastAPI·React 관리 UI와 별도 Uvicorn HTTPS 수신 서버를 사용한다. 대상 PC는 MSS·Pillow·HTTPX 기반 GUI 에이전트를 PyInstaller EXE로 실행한다. Python 런타임은 EXE에 포함된다.

1. 관리 PC가 선택한 주소의 공개 TLS 인증서와 에이전트 EXE를 PC 준비 ZIP에 포함한다.
2. 대상 PC의 준비 도구가 동의 후 에이전트를 설치하고 장치별 Ed25519 인증 키를 생성한다. 등록 JSON에는 공개키를 포함한다.
3. 관리자가 등록 JSON을 가져오고 연결을 확인한다.
4. 대상 사용자가 GUI에서 화면 공유에 동의하고 관리자가 공유를 요청한다.
5. 장치가 일회용 challenge에 서명하고 서버가 등록 공개키와 장치·담당자 세션을 확인하여 임시 토큰을 자동 발급한다.
6. 에이전트가 JPEG 화면을 HTTPS로 전송한다. 서버는 검증된 최신 화면만 메모리에 유지한다.
7. 대상 사용자 또는 관리자가 종료하면 관련 전송 권한과 화면을 정리한다.

## 3. 배포 및 실행

승인된 테스트 PC에서 실제 화면을 조회하는 기능을 구현했습니다. 최신 기능 브랜치에서 검증한 내용이며, 기존 `test` 다운로드에 반영되었다는 의미는 아닙니다.

1. 관리 EXE의 실제 운영 → 연결 준비·접근키에서 대상 PC가 접속할 관리 PC 주소를 선택합니다.
2. 새 실습실 PC 준비에서 **대상 PC에 화면 모니터링 프로그램 설치**가 기본 선택됩니다. 선택을 확인한 뒤 ZIP을 저장합니다. 저장된 주소는 실제 운영 서버를 다음에 시작할 때 수신 주소로 적용됩니다. 프로그램만 설치할 PC에는 체크를 해제한 ZIP을 사용합니다.
3. 승인된 대상 PC에서 ZIP을 풀고 InstallONE-PC-Setup.exe를 실행하여 준비 및 에이전트 설치에 동의합니다. 생성된 pc-번호.json을 관리 화면에 등록하고 연결을 확인합니다.
4. 대상 PC에서 **화면 공유 프로그램 열기** 또는 설치된 바탕화면 바로가기를 사용하고 화면 공유에 동의합니다. 관리 화면에서 해당 PC의 화면 공유를 요청합니다.
5. 관리 화면의 실습실 PC 목록에서 **화면 모니터링 허용**을 해제하면 해당 PC의 진행 중인 공유와 대기 요청이 종료됩니다. 다시 허용해도 새 공유 요청과 대상 PC 동의가 필요합니다.
6. 자동 장치 인증 후 화면을 확인합니다. 대상 PC 또는 관리 화면에서 공유를 종료할 수 있습니다.

대상 PC에 Python, 가상환경, pip 설치 또는 토큰 복사가 필요하지 않습니다. 기존 설치를 다시 열 때 SSH 준비를 반복할 필요가 없습니다.

설치 위치: `%LOCALAPPDATA%/InstallONE-Monitor/InstallONE-Monitor-Agent.exe`. 동일 Windows 계정에서 기존 설치와 장치 인증 정보를 유지한다. 자동 시작이나 무인 화면 공유를 제공하지 않는다. 관리 PC 주소가 바뀌면 대상의 신뢰 설정과 SSH 방화벽 정책도 승인된 절차로 다시 준비해야 한다. 기존 설치를 임의로 덮어쓰지 않는다.

관리 웹은 localhost:8765, 화면 수신은 선택한 관리 PC 주소의 HTTPS 8766을 사용한다. 기본 모니터링 옵션은 꺼져 있으며 모의 실행기에서는 실제 수신을 활성화하지 않는다.

## 4. 주요 구현 파일

| 파일 | 역할 |
|---|---|
| installone/monitoring.py | 화면 검증 및 상태 관리 |
| installone/monitor_auth.py, monitor_api.py | 토큰 및 관리 API |
| installone/monitor_pairing.py, monitor_identity.py, monitor_device.py | 장치 인증 및 식별 |
| installone/monitor_receiver.py, monitor_runtime.py | HTTPS 수신 및 정리 |
| installone/monitor_network.py, monitor_tls.py, monitor_deploy.py | 주소 및 인증서 관리 |
| installone/monitor_bundle.py, monitor_install.py | 준비 ZIP 통합 및 설치 |
| installone/onboarding.py, desktop_keys.py, web.py | 등록·배포·관리 인증 연동 |
| desktop.py, pc_setup.py | 관리 및 대상 준비 GUI |
| scripts/monitor_agent_gui.py, monitor_capture.py | 화면 공유 GUI 및 캡처 |
| scripts/build_monitor_agent.py, build_exe.py, build_release.py | 세 EXE 및 배포 ZIP 빌드 |
| frontend/src/components/Monitoring.jsx | 관리 화면 |

## 5. 화면 전송 및 보안 정책

| 항목 | 적용 정책 |
|---|---|
| 전송 방식 | HTTPS |
| 이미지 형식 | JPEG |
| 최대 해상도 | 1280 × 720 |
| 최대 이미지 크기 | 300,000 bytes |
| 기본 화면 전송 주기 | 2초 |
| 최소 수신 간격 | 1초 |
| 연결 중단 판단 | 마지막 수신 후 8초 초과 |
| 화면 보관 제한 | 마지막 수신 후 60초 |
| 인증 토큰 최대 유효시간 | 1시간 |
| 최대 관리 장치 수 제한 | 200대 |

최대 관리 장치 수는 코드상 제한이며 실제 200대 동시 연결 성능을 보장하지 않는다.

### 인증 및 접근 제어

- 기존 담당자 로그인 및 CSRF 보호를 유지한다.
- 화면 전송 인증은 SSH 개인키와 분리한다.
- 인증 토큰은 서버 메모리에 SHA-256 해시 형태로 관리한다.
- 토큰 재발급 시 기존 토큰을 무효화한다.
- 등록된 장치 ID, UUID, revision 및 접속 IP를 검사한다.
- 승인된 테스트 VM과 관리되는 연결 자격 증명이 존재하는 PC만 모니터링 대상으로 허용한다.
- 화면 수신 전과 저장 직전에 인증을 검사한다.
- 모니터링 토큰을 발급한 담당자의 로그인 세션과 연결한다.
- 담당자 세션이 만료되거나 무효화되면 기존 화면 전송 권한도 무효화한다.
- 로그아웃, 비밀번호 변경, 실습실 변경, PC 삭제 및 등록 정보 변경 시 관련 세션을 정리한다.
- 접근권한 회수 결과를 반영하여 관련 모니터링 세션을 종료한다.
- 백그라운드 정리 작업을 통해 만료된 세션과 화면을 제거한다.

### 개인정보 보호

- 대상 PC 사용자의 명시적인 동의 이후 화면 전송을 시작한다.
- 화면 이미지는 파일이나 데이터베이스에 기록하지 않고 최신 화면만 메모리에 유지한다.
- 화면 녹화 및 원격제어 기능을 제공하지 않는다.
- PC 준비 ZIP에는 TLS 개인키, SSH 개인키, 인증 토큰 및 운영 데이터베이스를 포함하지 않는다.
- TLS 인증서 검증을 유지하며 인증서 오류 발생 시 연결을 중단한다.

장치 인증 개인키는 대상 PC에만 보관한다. 일회용 challenge 및 공개키 변경 시 인증 무효화 검사를 적용한다. 토큰은 사용자에게 복사하도록 요구하지 않는다.

## 6. 테스트 결과

### 검증 기록 (2026-12-07)

| 단계 | 결과 |
|---|---|
| 이전 수동 에이전트 방식 | 실제 VM 3대 동시 수신, 확대, 종료, 재연결, 로그아웃 검증 |
| 자동 배포·인증 통합 | 백엔드 438개(39개 파일), 프론트엔드 32개 통과; lint, build, pip check 통과 |
| 바로가기·재실행 수정 후 | 관련 테스트 41개 통과(설치 11, 데스크톱 15, 장치 인증 8, 유지보수 7) |
| 최신 EXE 수동 검증 | PC01·PC04 동시 수신, 오류 0, 권한 없음 0, 준비 도구 재실행 시 공유 버튼 활성화 및 바탕화면 바로가기 확인 |
| 신규 PC04 | 별도 Python 설치 없이 에이전트 실행 및 화면 수신 성공 |

438개 전체 검사는 바로가기 수정 이전 결과이며, 수정 후 41개 관련 검사와 실제 EXE 동작을 별도로 기록한다. 두 검사 수를 합산하지 않는다. 자동 배포 단계에서 개별·전체 종료, 대상 종료, 재요청, 로그아웃 차단 및 SSH 연결을 수동 확인하였다. 자연 만료는 자동화 검사로 확인하였다. 최신 배포 ZIP의 정확한 해시와 전체 CI 결과는 별도 확인 대상이다.

### 테스트 실행 명령어

Windows 관리자 권한 PowerShell에서 UTF-8 환경을 설정한다.

```powershell
chcp 65001
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
```

프로젝트 루트에서 백엔드 테스트를 실행한다.

```powershell
Push-Location development
foreach ($file in Get-ChildItem tests -Filter "test_*.py") {
    .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p $file.Name -v
    if ($LASTEXITCODE -ne 0) { throw "Failed: $($file.Name)" }
}
.\.venv\Scripts\python.exe -m pip check
Pop-Location
```

모니터링 관련 테스트만 실행하는 경우 다음 명령어를 사용한다.

```powershell
Push-Location development
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p "test_monitor*.py" -v
Pop-Location
```

프론트엔드 검사는 다음 명령어를 사용한다.

```powershell
Push-Location development/frontend
npm.cmd test
npm.cmd run lint
npm.cmd run build
Pop-Location
```

## 7. 제한 사항

- 학교 실습실 설치·운영, 대규모 동시 연결, 장시간 운영, 최신 전체 설치 기능 회귀 시험은 미검증이다.
- 신규 PC04의 화면 공유 성공은 모든 개발 프로그램 설치 성공을 뜻하지 않는다.
- 실제 SSH 접근권한 회수 통합 시험과 관리자 자연 만료 장시간 VM 시험은 별도 검증 대상이다.
- 코드 서명 및 학교 정책 승인이 필요하다. PyInstaller tzdata 경고가 이전 빌드에서 발생했으나 당시 자체 검사와 VM 시험은 통과했다.
- 기존 test 브랜치 배포판 갱신과 PR 병합은 통합 담당자 검토 후 진행한다.
