# 소선웅용 통합판 VM 시험 안내

이 문서는 **소선웅이 승인한 테스트 환경에서 직접 수행할 절차**입니다. 2026-11-29 후속 작업에서 사용자 요청으로 실제 HaiGPT 해석을 검증했으며, 설치 실행기는 모의 모드만 사용했습니다. SSH 접속, VM 생성, 원격 설치, 방화벽/SSH 설정 변경은 하지 않았습니다. 대상용 `python_task.ps1`, `winget_task.ps1`, `prepare_pc.ps1`을 호스트 개발 PC에서 실행하지 마세요.

## 1. 시험 코드 식별·전달

- 로컬 브랜치: `integration/fr01`.
- 출발 HEAD: `66c8afe9b1bace88651a1cbe403e34fc35ae8c63` (기존 main).
- 1차 개발본 공유 브랜치는 `integration/fr01`입니다. 실제 시험 전 `git rev-parse HEAD`와 `git status --short`로 사용할 커밋·추가 변경을 기록하세요. 아래의 출발 HEAD는 통합 전 기준점입니다.
- `development/REVIEW_STATE.json`에 전달 소스별 SHA-256을 기록합니다. manifest 자체는 자기 해시에서 제외합니다. `.env`, `.venv`, `runtime`, `node_modules`, 개인 키는 전달/커밋하지 않습니다. 수신 측이 이미 가진 파일은 백업·비교 없이 덮어쓰지 않습니다.

저장소 루트에서 다음을 기록합니다.

```powershell
git branch --show-current
git rev-parse HEAD
git status --short
python -c "import json,hashlib; from pathlib import Path; m=json.loads(Path('development/REVIEW_STATE.json').read_text(encoding='utf-8')); content=lambda p: Path(p).read_bytes() if Path(p).suffix=='.docx' else Path(p).read_bytes().replace(b'\r\n',b'\n'); bad=[p for p,h in m['files'].items() if not Path(p).is_file() or hashlib.sha256(content(p)).hexdigest()!=h]; print('snapshot match' if not bad else bad); raise SystemExit(bool(bad))"
```

현재 화면 하단의 서버 시작 시각·소스 지문도 기록합니다. 변경 후에는 기존 서버를 종료하고 다시 시작하세요. 파일 변경만으로 실행 중 서버에 반영됐다고 판단하지 않습니다. 시험 일지는 아래 표를 복사해 별도의 로컬 파일에 작성합니다.

파일 manifest는 Git 체크아웃의 줄바꿈 변환을 허용하도록 텍스트의 CRLF를 LF로 정규화한 SHA-256을 사용합니다. docx 바이너리는 원본 바이트로 비교합니다. 서버 소스 지문은 해당 실행 환경의 값을 별도로 기록합니다.

| 항목 | 기록 |
|---|---|
| HEAD / 브랜치 / 파일 manifest 일치 | |
| 미커밋 변경과 서버 소스 지문 | |
| KST 시작/종료·실행 명령·해석/실행 모드 | |
| VM별 UUID·좌석·초기 Python 상태·체크포인트 | 비공개 로컬 기록 |
| 작업 ID·좌석별 상태·버전·예제·pip | |
| 학생 계정 사용 여부 / 미확인 항목 | |

## 2. 호스트 준비

Windows 호스트에 Python, Node/npm, OpenSSH 클라이언트가 이미 준비되어 있어야 합니다. 설치가 필요하면 관리자가 공식 설치 도구로 준비합니다. 프로젝트 의존성은 `.venv`와 `frontend/node_modules`만 사용합니다.

```powershell
python -m venv development/.venv
development/.venv/Scripts/python.exe -m pip install -r development/requirements.lock.txt
Push-Location development/frontend
npm.cmd ci --no-audit --no-fund
npm.cmd run build
Pop-Location
Push-Location development
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -v
Pop-Location
```

관리자는 `.env.example`을 참고해 **새로운** 로컬 `.env`에만 키/SSH 설정을 작성합니다. 기존 `.env`가 있으면 보존합니다. 다음은 비밀값 없는 형식 예시입니다.

```dotenv
HAIGPT_API_KEY=
HAIGPT_MODEL=gpt-6-luna
SSH_CREDENTIALS_JSON={"lab":{"user":"installone","identity_file":"C:/Users/OPERATOR/.ssh/installone_vm","known_hosts":"C:/Users/OPERATOR/.ssh/known_hosts"}}
```

`gpt-6-luna`는 선웅 기존 기록의 모델이며 현재 계정의 가용 모델/JSON Schema 지원을 다시 확인합니다. 키 발급·모델 이름을 추측해서 넣지 마세요. 접속 계정별로 별칭을 추가할 수 있습니다. 웹에는 `lab` 같은 별칭만 입력합니다. 암호화된 개인 키는 해당 서버 계정의 ssh-agent에서 미리 해제하는 등 비대화형 BatchMode 인증이 준비되어야 합니다. 패스프레이즈를 웹이나 명령 인자로 전달하지 않습니다.

## 3. 각 대상 VM의 초기 관리자 준비

Windows x64, PowerShell 5.1 이상, 고유한 장치 UUID/SSH 호스트 키, 승인된 로컬 접속 계정, 복구 지점을 준비합니다. 기존 네 VM은 인수인계 마지막 상태에서 계정 전용 Python 3.14.7이 설치되어 있었으므로 **현재 초기 상태를 다시 확인**해야 합니다.

초기 접속 준비는 Windows 기본 OpenSSH Server 선택 기능과 기관이 승인한 관리 절차를 사용합니다. 새 PC는 아래 9절의 준비 도구를, 기존 SSH PC는 이 절의 수동 절차를 사용합니다. [Microsoft OpenSSH 설치 안내](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse)와 [공개키 관리 안내](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)를 기준으로 준비하세요. 기본 방화벽 규칙도 관리 호스트 주소·시험망 범위로 제한해야 합니다. 모든 네트워크에 포트를 열거나 방화벽을 끄지 마세요.

일반 사용자와 Administrators 그룹 계정의 authorized_keys 위치/ACL 차이를 공식 문서로 확인합니다. 공개키만 대상에 등록하고 개인 키는 호스트에 둡니다. VM 복제 시 UUID와 호스트 키 중복을 점검합니다. 기본 SSH 셸은 Windows 기본 cmd.exe 구성을 기준으로 검증하며 사용자 임의 셸 변경은 별도 호환성 시험이 필요합니다.

VM 콘솔에서 읽기 전용 확인:

```powershell
hostname
whoami
(Get-CimInstance Win32_ComputerSystemProduct).UUID
Get-Service sshd
$PSVersionTable.PSVersion
Test-Path -LiteralPath "$env:LOCALAPPDATA\InstallONE\Python314\python.exe"
Test-Path -LiteralPath "$env:LOCALAPPDATA\InstallONE\install-python.active.json"
```

SSH 호스트 지문은 VM 콘솔에서 확인하고 호스트의 known_hosts와 대조합니다. `ssh-keyscan` 결과만 보고 신뢰하지 않습니다. 예를 들어 VM의 호스트 공개키 지문을 조회하는 공식 `ssh-keygen -lf C:/ProgramData/ssh/ssh_host_ed25519_key.pub`를 사용할 수 있습니다. 호스트에서 준비한 키와 `StrictHostKeyChecking=yes`로 인증·장치 UUID를 확인한 뒤 웹에 등록합니다. 인수인계의 실제 주소/키를 이 문서에 복사하지 않습니다.

## 4. 등록·준비 점검

먼저 모의로 UI를 익힙니다.

```powershell
development/.venv/Scripts/python.exe -X utf8 development/server.py --ai mock --executor mock
```

시험 VM 준비 후 기존 서버를 Ctrl+C로 종료하고, 소선웅이 실제 모드를 명시해 시작합니다.

```powershell
development/.venv/Scripts/python.exe -X utf8 development/server.py --ai mock --executor ssh --db development/runtime/vm-test.sqlite3
```

http://127.0.0.1:8765 의 **PC 연결** 메뉴에서 실습실을 만들고 VM 네 대를 등록합니다. 고급 수동 등록 값은 좌석 번호, **실제 UUID**, 주소, 포트, 자격 별칭, 승인 VM 여부입니다. 기존 PC 일괄 등록은 헤더 없는 아래 형식의 CSV 파일로 가져옵니다. UUID 자리에는 실제 값을 넣습니다. 새 PC는 9절 JSON 등록을 권장합니다.

```text
1,PC01의-실제-UUID,192.168.50.11,22,lab,true
2,PC02의-실제-UUID,192.168.50.12,22,lab,true
3,PC03의-실제-UUID,192.168.50.13,22,lab,true
4,PC04의-실제-UUID,192.168.50.14,22,lab,true
```

각 PC의 **준비 점검**은 SSH 인증/호스트 키, 실제 UUID, OS, 권한, 설치 루트에 작은 임시 파일 생성·삭제를 확인합니다. 패키지 설치나 설정 변경을 하지 않습니다. 준비 성공은 공식 다운로드나 학생 계정 성공이 아닙니다. 인증 실패/호스트 키 오류/UUID 불일치/권한 부족을 구분하며, 원인을 확정할 수 없는 연결 실패를 전원 꺼짐으로 표시하지 않습니다.

기본 프로필은 3.14.7 / 원격 관리 계정 전용입니다. 기존 네 VM 재사용 비교는 같은 계정·같은 범위로 수행합니다. 조교는 등록 이후 실습실 선택·자연어 요청·확인·결과 조회만 사용합니다.

## 5. 필수 시나리오와 예상 결과

| 시나리오 | 초기 상태·방법 | 예상 결과 |
|---|---|---|
| 실제 HaiGPT 해석 | 소선웅이 `--ai haigpt --executor mock`으로 실행. 아래 표현과 2턴 대화 시험 | 네 표현은 1·2·3·4, 제외 요청은 1·3·4. 미등록 좌석/다른 도구를 조용히 제외하지 않음. API 장애는 ai_error이며 실행 계획 없음 |
| 자연스러운 대화·설치 문제 상담 | 말투·오타·순서가 다른 요청, 중간 정정/설명 질문, 결과 화면의 '이 작업에 대해 물어보기' | 설치 의도가 없는 질문에는 계획 없음. 실제 기록과 추측을 구별. 확인 필요 좌석은 재조회 후 판단하고 실패 재시도는 새 계획 확인. 개발 중에는 모의 오류 상태로만 검증했으므로 실제 VM 오류로 별도 확인 |
| 4대 재사용 | 실제 DB, 같은 관리 계정의 전용 경로에 3.14.7·42·pip 존재 | 4개 reused, 신규 설치 없음. 기존 시험 기록을 결과로 복사하지 말고 새 job_id 기록 |
| 4대 신규 설치 | 소선웅이 각 VM의 준비된 설치 전 체크포인트 복구. 경로/설치 항목/활성 표시 실제 부재 확인 | 4개 installed, exact version/42/pip. 설치 전 상태가 불명확하면 먼저 중단·확인 |
| 재요청 | 신규 설치 후 새 대화로 같은 대상 실행 | 4개 reused. 같은 plan_id/version 재전송은 같은 job_id. 다른 계획이 진행 중 PC를 차지하면 409 |
| 대상/프로필 변경 | 계획 확인 후 주소·UUID·포트·프로필·scope 변경 | 기존 계획 실행 409. 수정 대화/새 계획을 다시 확인해야 함 |
| 한 좌석 연결 실패 | 한 VM의 연결을 소선웅이 통제된 방식으로 중단 | 해당 좌석 connection_failed 또는 상태 불명 시 needs_review. 다른 좌석 결과 보존. 전원 꺼짐 단정 없음 |
| Python 재부팅 요구 | 격리 VM에서 종료 코드 3010이 발생하는 승인된 조건 | installed로 표시하지 않음. needs_review와 진행 표시·PC 잠금 유지. 재부팅 및 관리자 확인 뒤 상태 재조회 |
| 다운로드/서명/버전 문제 | 격리된 시험 VM에서만 승인된 실패 조건 구성 | install_failed 또는 verification_failed. 잘못된 기존 설치를 덮어쓰지 않음 |
| 응답 시간 초과 | 설치가 진행되는 동안 호스트↔VM 연결 단절 또는 제한 조건 | 설치 명령 재전송 없음. 별도 probe로 확인되면 verified_after_review, 불명확하면 needs_review+잠금 |
| 서버 강제 종료·재시작 | 승인 VM 시험 중 소선웅이 호스트 서버만 중단 | 원격 작업 종료로 단정하지 않음. 기존 결과 보존, 미완료 좌석 needs_review, 새 설치 차단 |
| 복구 조회 | 연결 복구 후 결과의 실제 상태만 재조회 | 원래 UUID/버전/scope 확인, 설치 명령 없음. 검증 완료·명확한 부재·검증 실패일 때만 잠금 해제 |
| 학생 계정 | 아래의 범위별 수업 시험 | 관리 계정 검증과 별도 결과로 기록. 임의로 student_verified=true로 간주하지 않음 |

HaiGPT 표현 목록:

```text
1번부터 4번 PC에 Python 설치해 줘
1~4번 파이썬 준비해줘
1-4번에 파이썬 깔아줘
1, 2, 3, 4번 컴퓨터 파이썬 설치
1~4번 중 2번 빼고 파이썬 설치
전체 PC에 파이썬 설치
파이썬 수업 준비해줘 → 1~4번
저쪽 컴퓨터에 설치해줘
99번 Python 설치 / 1번 Python과 Java 설치
```

실습실 미선택의 전체 요청은 질문해야 합니다. 다른 버전·사용자 범위를 명시하면 등록 프로필과 차이를 확인하도록 질문해야 합니다. 실제 해석과 설치를 함께 검수할 때만 `--ai haigpt --executor ssh --db development/runtime/vm-test.sqlite3`로 다시 시작하고 새 계획을 만듭니다.

## 6. 불명확한 원격 실행 복구

서버 강제 종료나 SSH timeout은 VM 설치 프로세스를 종료하지 않습니다. 앱은 자동 재설치하거나 잠금을 강제 해제하지 않습니다.

VM에서 관리자만 `InstallONE\install-python.active.json`의 powershell_pid/installer_pid와 실제 프로세스, 설치 경로를 확인합니다. PID는 재사용될 수 있으므로 **PID만으로 판단하지 말고** 프로세스 이름·실행 파일·시작 시각을 함께 대조합니다. 현재 설치가 진행 중이면 기다립니다. 설치 프로세스가 완전히 종료됐음이 확인된 뒤에도 표시가 남은 경우에는 기록을 보존하고 해당 단일 표시 파일만 관리자가 정리합니다. 그 후 웹의 상태 재조회를 수행합니다. 폴더 전체 삭제, 실행 중 설치 종료, DB 잠금 직접 삭제를 일반 복구 절차로 사용하지 않습니다.

Python 설치 프로그램이 3010을 반환한 경우도 진행 표시를 보존합니다. 관리자가 재부팅 필요 상태와 실제 부팅 시각·설치 종료를 확인하고 기록을 남긴 뒤 위 절차에 따라 해당 단일 표시 파일을 정리합니다. 개발 중 검사는 모의 종료 코드 분기를 확인한 것이며 실제 VM 재부팅 시험을 대체하지 않습니다.

표시 경로는 계정 전용이면 `%LOCALAPPDATA%\InstallONE\install-python.active.json`, 머신 범위면 `%ProgramFiles%\InstallONE\install-python.active.json`입니다. SSH 계정의 경로를 확인해야 합니다. 자격 증명을 바꾼 경우 원래 확인 설정과의 차이로 조회가 차단될 수 있으므로 작업을 정리하기 전 키/계정을 변경하지 마세요.

## 7. 학생 계정 수업 사용

계정 전용 설치의 `%LOCALAPPDATA%`는 SSH 관리 계정 경로입니다. 학생 로그인 세션의 같은 변수와는 다릅니다. 이 모드 성공을 학생 수업 준비 완료로 판정하지 않습니다.

학생 사용 시험은 새 계획에서 프로필 범위를 **모든 사용자**로 바꾸고, 해당 VM에서 관리자 권한이 있는 SSH 계정을 사용합니다. 설치 위치는 `%ProgramFiles%\InstallONE\Python314\python.exe`입니다. 기존 관리 계정 전용 Python은 이 경로의 재사용 근거가 아닙니다.

소선웅이 VM의 실제 학생 계정으로 로그인해 다음을 직접 수행합니다.

```powershell
$labPython = Join-Path $env:ProgramFiles 'InstallONE\Python314\python.exe'
& $labPython -I -c 'import platform; print(platform.python_version())'
& $labPython -I -c 'print(sum([20,22]))'
& $labPython -I -m pip --version
```

예상 출력은 3.14.7, 42, pip 버전입니다. PATH를 변경하지 않으므로 수업 IDE에서 이 절대 경로를 선택하는 절차까지 확인하세요. 학생별 작업 폴더와 가상환경 생성/패키지 설치 가능 여부는 수업 요구에 맞춰 추가 검증합니다. 앱의 학생 검증 표시는 아직 자동화하지 않았으며 이 시험 결과를 별도로 기록합니다.

## 8. 로그와 결과 보관

SQLite의 conversations, plans, jobs, results, events, locks에 대화·계획·좌석별 상태·단계 시각을 저장합니다. UI 작업 이력에서 조회하며 기본 실험 DB는 `development/runtime/vm-test.sqlite3`입니다. 런타임 DB에는 주소·UUID·요청이 있으므로 공개 저장소에 올리지 마세요. 공유할 때는 비밀값을 제거한 시험 요약만 사용합니다.

원격 PowerShell은 구조화된 상태·버전·예제·pip만 반환하고 원격 stderr/계정 경로 원문은 저장하지 않습니다. 다운로드와 MSI 내부 진행률은 수집하지 않으며 호스트의 단계 시작·제한 시간·종료 이벤트만 기록합니다. 원인 확인이 부족하면 VM의 관리자 콘솔/Windows 로그에서 별도로 조사하고, 이를 실제 검증 결과와 구분해 기록하세요.

## 9. 새 PC 준비 도구와 시간 측정 (추가, 실제 미검증)

기존 SSH VM을 덮어쓰는 도구가 아닙니다. 복구 지점을 가진 새 Windows x64 테스트 VM 한 대부터 검증한 뒤 네 대로 확대하세요. 대상에는 영문 이름의 로컬 관리자 계정, Windows Update/PSGallery/WinGet 접근, 관리 PC로 가는 네트워크가 필요합니다. 기관 정책으로 제한된 환경에서는 담당자의 준비가 필요합니다.

1. 관리 EXE 실행 창에서 실제 운영 → 연결 준비·접근키 → 새 키 만들기 → 새 실습실 PC 준비 → 관리 PC IPv4 선택 → 준비 도구 ZIP 저장 순서로 진행합니다. 소스 GUI는 `desktop.py`로 실행합니다. 관리 PC 주소와 대상 IP는 고정 또는 DHCP 예약으로 유지합니다. ZIP에는 공개키만 있으며 개인 키는 EXE 데이터 폴더(소스 실행은 development)의 `runtime/connections`에 남습니다. 실제 준비 도구를 배포하기 전 이 구조와 ACL을 확인하세요.
2. 대상 VM에 ZIP을 옮겨 압축 해제하고 InstallONE-PC-Setup.exe를 관리자 권한으로 실행합니다. 이 파일은 대상 VM에서만 실행합니다. 관리 PC와 IP가 같으면 거절하며, 좌석 번호와 화면의 변경 승인을 받습니다. OpenSSH 기능·관리 주소만 허용한 22번 규칙·공개키·WinGet 모듈을 준비합니다. WinGet 자체가 없으면 Microsoft의 Repair-WinGetPackageManager를 호출합니다. 다운로드 지연/정책/UAC/재부팅 조건은 별도 기록합니다.
3. 기존 sshd가 있고 도구가 만든 준비 기록이 없으면 중단해야 합니다. 신규 도구가 이미 완료된 VM에서는 같은 관리 키/주소만 재실행을 허용합니다. 실패 시 부분 설정을 자동 롤백하지 않습니다. VM 체크포인트를 보존하고 실제 변경된 서비스·방화벽·설정 파일을 확인하세요. 광범위한 기존 방화벽 규칙/GPO는 별도 점검 대상입니다.
4. VM 옆에 생성된 pc-번호.json을 USB로 직접 회수합니다. 등록 파일의 공개 호스트 키가 VM 콘솔 값과 같은지 확인한 뒤 UI의 신뢰 체크로 일괄 등록합니다. 인터넷에서 받은 미확인 파일을 가져오지 않습니다. UUID/주소/좌석 중복은 일괄 실패, 이미 등록된 UUID의 호스트 키/주소 변경은 차단되어야 합니다.
5. 전체 연결 확인을 누르면 네 대씩 점검합니다. 이후 재시작·다음 수업에서는 다시 파일을 가져오거나 연결 정보를 입력하지 않아야 합니다. 준비 기록/등록은 연결 성공을 보장하지 않으므로 실제 SSH 키 인증과 UUID 결과를 확인하세요.

시간 측정: 도구 생성/복사 시간, PC당 관리자 실행 시간, Windows 기능·모듈 다운로드 대기, 파일 회수/등록, 최초 전체 점검을 나누어 기록합니다. 다음 수업의 프로그램 요청→4대 완료 시간도 기록해 **최초 준비 포함 총시간**과 **반복 사용 시간**을 각각 수동 설치와 비교합니다. 개발 PC 모의 검사로 시간 절약을 주장하지 않습니다.

## 10. 다른 프로그램 설치 시험 (추가, 실제 미검증)

실제 모드의 프로그램 관리에서 준비한 PC 하나로 Git 또는 7-Zip을 검색합니다. 결과에서 정확한 제품/버전/범위와 사용 조건을 확인하고 등록하세요. 예시 버전을 최신 버전으로 간주하지 않습니다. 모의 모드에서 등록한 항목은 실제 모드로 바꿔도 실행이 차단되어야 하며 실제 검색으로 다시 등록해야 합니다.

| 시험 | 기대 결과 |
|---|---|
| 프로그램 등록 → 자연어 요청 | 등록 ID/버전을 계획에 저장. Python으로 대체하지 않음 |
| 다른 제품/버전/출처·임의 명령 주입 | 등록 검색 결과와 불일치하거나 스키마 위반이면 거절 |
| 없는 프로그램·두 프로그램 동시 요청 | 일부만 설치하지 않음. 한 프로그램씩 선택하거나 추가 요청 저장 |
| 신규 설치 | 정확한 ID/버전/범위의 무인 설치 후 설치 목록을 별도로 조회 |
| 다른 버전이 이미 설치됨 | 자동 업그레이드/덮어쓰기하지 않고 검증 실패 |
| 기존 설치의 모든 사용자 범위 불명 | 재사용 성공으로 단정하지 않고 관리자 확인 |
| 연결/응답 유실 | 설치 재전송 없음, marker/잠금 보존, 상태 조회만 수행 |
| 재부팅 요구 | 자동 재부팅 없음, 확인 필요 유지 |
| 설치 목록 확인 성공 | 프로그램 실행·수업 파일 열기·학생 계정 접근은 별도 시험 |

WinGet 모듈/클라이언트 버전, Windows 빌드, 설치 프로그램 버전, 사용자 범위를 기록합니다. 일부 제품의 라이선스/로그인/대화형 설치/권한/재부팅 요구는 이 경로로 완결되지 않습니다. 기관 전용 EXE/MSI 직접 실행기는 아직 없으며 추가 요청 대기열로 보관합니다.

WinGet 표시 파일은 SSH 계정의 `%LOCALAPPDATA%\InstallONE\winget.active.json`입니다. 응답 유실/재부팅 요구 후에는 관리자가 프로세스·부팅 시각·설치 목록을 확인하고 기록을 보존한 뒤 해당 단일 표시 파일을 정리해야 합니다. 자동 삭제하거나 설치를 반복하지 않습니다. Python 검증과 WinGet 설치 목록 검증은 같은 기능 검증으로 보고하지 않습니다.

## 11. Pre-Push 수정 후 필수 인수 시험 — NOT VERIFIED

2026-11-29 초기 감사 시에는 VM을 사용하지 못했으며, 후속 1차 공유 단계에서 사용자 제공 Hyper-V VM 4대와 체크포인트의 존재를 확인했습니다. VM은 꺼져 있고 외부 스위치에 연결되어 있어 격리 시험망이라고 단정할 수 없습니다. 아래 항목은 이 통합 소스로 실제 수행하지 않았습니다. 이름이 ‘Python 없음’인 체크포인트도 부팅 후 실제 상태를 확인해야 합니다. 복원은 현재 상태를 잃을 수 있으므로 사전 보존과 명시적 확인이 필요합니다. 호스트 PC·실습실 PC에서 대상 설치 스크립트를 실행하지 않습니다. 로컬 AST/주입 테스트와 브라우저의 모의 결과를 실제 설치 증거로 대체하지 않습니다.

각 시험 전 체크포인트, Windows 빌드, WinGet 모듈·클라이언트 버전, 프로그램 ID·정확한 버전·범위, SSH 계정 권한, UUID, 소스 지문을 비공개 시험 일지에 기록하세요. 시험 후 installer 종료 코드, API 결과·reason, UI 성공 수, DB locks 수, 원격 marker 및 실제 프로세스를 대조합니다.

| 시험 | 준비와 실행 | 합격 기준 |
|---|---|---|
| Python 신규 설치 | 전용 경로가 없는 체크포인트에서 사용자/머신 범위를 각각 실행 | 실제 설치 명령에 `/quiet /norestart`; 지정 경로에서 정확한 버전·42·pip 확인; 자동 재부팅 없음 |
| Python 3010 | 재부팅 필요 조건을 승인 VM에서만 구성. 실제 재부팅은 관리자가 수행 | `installer_exit_code=3010`, `needs_review`, `reason=reboot_required`, 성공 0, marker·잠금 유지. 재부팅 뒤 관리자 확인 및 재조회로만 해제 |
| Python 실패/잘못된 기존 버전 | 실패 조건 및 다른 버전이 있는 체크포인트 | 실패/검증 실패, 성공 0; 기존 설치 덮어쓰기 없음. 진행 여부 불명일 때 잠금 유지 |
| WinGet 신규 설치 | 정확한 ID/버전의 공식 카탈로그 항목을 승인 VM에 등록 | 설치 목록 버전 및 해당 HKLM/HKCU 제품 코드·DisplayVersion 확인 후에만 성공. 설치기·의존 패키지의 재부팅 정책도 제품별로 확인 |
| WinGet 정상 재사용 | 같은 버전과 요청 범위가 모두 확인된 설치 | 사전 조회에서 reused, 설치 명령 0회, scope_verified=true, 성공 1, DB 잠금 0 |
| WinGet 잘못된 범위 | 사용자 설치만 있는 VM에 모든 사용자 범위를 요청. 반대 범위도 시험 | verification_failed/scope_unverified, 성공 0, 덮어쓰기 없음, 완료 후 DB 잠금 해제 |
| WinGet 범위 증거 없음 | 제품 코드 누락·조회 실패·표시 버전 불일치·MSIX 항목 | false/누락/불명확한 범위를 성공으로 인정하지 않음. 수동 관리자 검증 필요 |
| 설치 사이 경쟁 상태 | 전용 시험 어댑터에서 probe missing 뒤 동일 버전 설치를 준비한 후 install 재사용 경로 실행 | reused + scope_verified=false/누락이면 성공 0, true이면 재사용 성공; 두 경우 작업 종료 후 DB 잠금 0. 실제 경쟁 타이밍을 기록 |
| 학생 계정 | 머신 범위 설치 뒤 표준 학생 계정으로 로그인 | Python 절대 경로·예제·pip, 다른 프로그램 실행·수업 파일 열기 확인. 관리 계정 성공과 별도 기록 |
| SSH 중단·900초 초과 | VM 설치 중 연결만 통제된 방식으로 중단 | 설치 재전송 없음. probe로 상태가 확정되지 않으면 needs_review와 잠금 유지 |
| 다운로드·서명 실패 | VM 체크포인트에서 승인된 실패 조건 사용 | 설치 성공 오판 없음. 진행 중 프로세스가 남은 경우 marker 제거 없음 |
| 중복·병렬 요청 | 동일 계획 반복 및 서로 겹치는 대상, 4대 동시 작업 | 같은 계획은 같은 job_id; 겹치는 대상 409; 실행 작업 최대 4, 나머지 대기; 완료 후 잠금 해제 |
| 서버 강제 종료·재시작 | 시험 설치 중 서버만 강제 종료한 뒤 같은 DB로 재기동 | 미완료 결과 needs_review, 잠금 유지, 자동 설치 없음. 실제 상태 조회로만 복구 |
| 새 PC 준비 도구 | 복구 가능한 신규 VM에서 관리자 승인 후 실행 | 관리 호스트 실행 거부, 공개키만 전달, 방화벽은 관리 주소만 허용. RestartNeeded이면 완료로 표시하지 않고 중단; 부분 설정 점검 후 관리자 재시도 |
| 최소 런타임 | Python 3.11 / Node 22.13.1부터 잠금 파일 설치·서버·UI 검사 | 의존성 오류·UI 오류 없음. 운영 OS·SSH·WinGet 조합은 별도 기록 |

범위 검사 실패로 DB 잠금이 풀렸다는 사실은 프로그램 제거 또는 학생 계정 사용 가능을 뜻하지 않습니다. 재부팅/응답 불명으로 남은 marker는 프로세스·부팅 시각을 확인하기 전 지우지 않습니다. 시험용 코드 주입·네트워크 차단·체크포인트 복구는 승인 VM에만 적용합니다.

Alt+Tab 조사에서는 프로젝트 관련 HWND/PID 또는 전용 브라우저 target ID를 함께 기록하세요. 수정된 테스트의 생성/종료 기록과 일치할 때만 원인을 확정합니다. 이번 검사 후에도 사용자는 기존 2개 항목이 남아 있다고 답했으며, 기존 항목과 새 테스트 탭의 인과관계는 미확정입니다. Alt+Tab 설정 변경·단순 숨김·사용자 브라우저 종료는 시험 또는 해결책으로 사용하지 않습니다. favicon은 별도 외형 개선 항목입니다.


## EXE 변경 검증 (2026-12-01)

관리 PC와 대상 VM의 IP·OS·UUID·역할·Python/Node 상태를 각각 기록합니다. 다른 기기의 성공 로그를 재사용하지 않습니다.

1. 개발 도구 없는 Windows에서 EXE 실행·체험 화면·로그인·종료·재실행·기록 보존을 확인합니다.
2. 새 준비 ZIP을 대상 VM에서 실행하고 승인 전 취소·좌석 오류·관리자 권한·패키지 제한 방화벽·진짜 광역 SSH·BOM·재부팅 필요와 부분 실패를 확인합니다.
3. 결과 파일 등록 후 새 키 추가 → 새 키 연결 확인 → 이전 키 회수 → 결과 가져오기를 시험합니다. 회수한 키의 새 SSH 인증은 실패해야 합니다.
4. 승인된 VM 한 대에서 설치·재사용·재조회, 모니터링 미연결 표시를 확인합니다. 실제 화면 전송은 담당자의 연동 후 검사합니다.
5. 학교 승인 후 실습실 PC 한 대부터 시험합니다. 승인 전 학교 PC 설정을 변경하지 않습니다.

개발 PC에서의 EXE 실행 검사는 깨끗한 Windows VM의 전체 준비·설치 시험을 대신하지 않습니다. 통과 단계와 미검증 단계를 따로 기록합니다.

### 이번 실행 결과

- 백엔드 183개, 프론트엔드 20개 테스트와 lint·빌드·브라우저 검사가 통과했습니다. 모니터링 미연결 화면과 접근키의 회수 대기/확인 표시도 검사했습니다.
- 관리 EXE와 대상 준비 EXE는 개발 PC와 기존 Windows 11 VM에서 개발 도구를 PATH에서 제외하고 실행했습니다. 관리 EXE의 실제 HTTP 서버·로그인·API와 두 EXE의 Tk/내장 자산 로딩이 통과했습니다. VM에는 기존 Python이 있으므로 Python 미설치 OS 검증으로 간주하지 않습니다.
- VM 키 교체 시험은 변경 전 방화벽 검사에서 중단됐습니다. `Microsoft.AAD.BrokerPlugin_cw5n1h2txyewyS-1-5-18-In-Allow-ServerCapability` 규칙의 Package는 비어 있고 Program·Service·Protocol·LocalPort·RemoteAddress는 모두 Any였습니다. 앱처럼 보이는 이름만으로 예외 처리하지 않았고 해당 규칙도 변경하지 않았습니다.
- 기존 준비 기록과 SSH 접근은 유지됐습니다. 실제 VM의 키 교체·회수 완료, 새 Windows의 최초 준비·신규 설치, 학교 PC 시험은 아직 검증되지 않았습니다. 방화벽 차단은 담당자가 정책을 확인하거나 해당 조건이 없는 별도 시험 VM에서 후속 검증해야 합니다.
- EXE는 코드 서명되지 않았습니다. 실제 화면 전송은 별도 담당자 구현 범위입니다.

### 단일 실행 파일 초기 설정 후속 검증

사용자용 CMD 파일을 제거했습니다. InstallONE.exe의 첫 실행 준비·실패 후 재시도·저장된 설정으로 시작하는 Tk 검사, 실제 운영 시작 및 AI 설정 저장 전후의 소스 ACL 비교, 두 배포 패키지의 CMD 부재를 확인했습니다. 백엔드 187개·프론트 20개 및 브라우저 검사가 통과했습니다. 새 EXE의 서버·로그인·내장 파일 검사는 개발 도구를 PATH에서 제외한 개발 PC에서 통과했습니다. 이 후속 빌드는 VM·학교 PC에서 재검증하지 않았습니다. 기존 버전이 변경한 개발 폴더 ACL은 자동 복원하지 않습니다.

### 2026-12-01 연결 준비·빈 실습실 안내 수정

- 최초 실제 운영은 HAI-GPT 설정 → 연결 준비·접근키 → 관리 화면 순서입니다. 이후에는 서버를 켠 채 연결 준비 창을 사용할 수 있습니다. DB는 읽기 전용으로 조회하고 공유 키 파일은 등록 작업과 같은 잠금을 사용합니다.
- PC가 없는 실습실의 설치 요청은 이미 해석한 프로그램과 대상을 유지하고 PC 연결에서 먼저 등록하도록 안내합니다. 설치 계획은 만들지 않습니다.
- 백엔드 199개·프론트엔드 23개 테스트와 lint·프론트 빌드가 통과했습니다. 키 회수 도중 공개키 파일·방화벽·상태 파일 저장 실패 후 실제 사전 검사를 거쳐 재시도하는 경우도 포함합니다. 방화벽 검사는 모의 명령으로 실행했으며 개발 PC의 방화벽을 변경하지 않았습니다.
- 개발 의존성 cross-spawn을 7.1.2로 갱신했고 npm 보안 감사는 취약점 0건입니다. 새 빌드의 실제 VM 준비·설치, 학교 PC, 유료 HAI-GPT 호출은 별도 검증이 필요합니다.
