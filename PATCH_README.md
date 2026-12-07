# InstallONE 드롭다운 버전 관리 패치 — main(4) 브랜치 전용

## 적용 기준
- 원본: `openSW_InstallONE_1team-main(4).zip`
- 원본 Git 식별자: `a9925950ab9babc46e5b477caa3842c8e5387a2a`
- 이번 ZIP은 이전 `openSW_InstallONE_1team-main (1)(1).zip`과 SHA-256 및 파일 내용이 완전히 동일합니다. 기존 main 전용 패치의 소스·테스트 7개와 빌드 스크립트를 그대로 적용했습니다. Windows 권한 관련 코드, 원격 설치 스크립트, 발표 자료 등 나머지 원본 파일을 유지합니다.
- 직전 `feat-monitoring` 브랜치와 달리 이번 원본에는 실제 화면 수집·전송 서버와 모니터링 에이전트가 없습니다. 원본의 모니터링 UI 틀만 유지하며 실시간 모니터링 기능을 이식하지 않습니다.

## 1. 준비 및 적용
1. 현재 실행 중인 InstallONE의 서버를 종료합니다. 원본 프로젝트 및 기록 파일을 백업합니다. 기존 운영 데이터는 `%LOCALAPPDATA%\InstallONE` 아래에 있으므로 필요한 기록과 키를 안전한 위치에 백업하세요.
2. 원본 ZIP을 압축 해제한 후 `README.md`와 `development`가 있는 프로젝트 루트 폴더를 엽니다.
3. `InstallONE_dropdown_main4_patch.zip`도 압축 해제한 다음, 내부의 `development` 폴더, `build-dropdown.cmd`, `PATCH_README.md`를 원본 프로젝트 루트에 복사하고 파일 덮어쓰기를 선택합니다. `development` 안에 또 다른 `development` 폴더가 생기지 않도록 합니다.
4. Windows에 Python 3.11 이상(원본 검증 버전 3.14.10 권장), Node.js 22.13 이상인 22 계열 또는 24 이상, npm이 설치되어 있어야 합니다. 새 의존성 다운로드에는 인터넷이 필요합니다.
5. 프로젝트 루트의 `build-dropdown.cmd`를 더블 클릭합니다. 가상환경과 패키지 설치 → 신규/기존 프로그램 테스트 → npm 설치 및 테스트 → Vite 빌드 → Windows EXE 패키징 순서입니다. 실패하면 명령창의 오류를 확인하세요.
6. 성공 후 `development/runtime/releases/InstallONE-Windows.zip`을 새 폴더에 전체 압축 해제합니다. 내부 `InstallONE/InstallONE.exe`를 실행하세요. 새 `_internal` 폴더와 EXE를 반드시 함께 사용합니다. 원본 `InstallONE-테스트` 폴더에는 이전 EXE가 그대로 남습니다.

## 2. 체험 방법
- 체험 모드 시작 → 담당자 로그인 → 프로그램 관리.
- Python 카드의 `Python 실습환경 설정 · 버전 추가`를 펼칩니다. 예: `3.12.10` 입력, 사용 범위를 확인하고 `등록 및 선택` 버튼을 누릅니다.
- 기존 버전과 새 버전이 같은 Python 카드의 드롭다운에 표시됩니다. 배포할 버전을 선택하고 `저장`을 누릅니다.
- 프로그램 설치 탭에서 `1번 PC에 파이썬 설치해 줘`라고 요청하고 설치 계획의 버전을 확인하세요.
- 일반 프로그램은 `새 프로그램 찾기`에서 기존 패키지를 재검색한 뒤 다른 버전을 등록하면 기존 카드에 추가됩니다. 체험 검색 데이터에는 Git, VS Code, VLC, 7-Zip 예시만 있습니다. 실제 운영에서 지원되는 버전은 WinGet 검색 결과를 따릅니다.

## 3. 동작 및 제한
- 같은 WinGet 패키지 ID의 여러 버전을 보존합니다. Python 공식 설치 프로필과 `Python.Python.3.x` 패키지는 동일한 Python 카드로 묶습니다. 나머지는 패키지 ID별로 구분하며 이름만 같은 별개 패키지는 합치지 않습니다.
- 새 버전을 등록하면 기본 배포 버전이 됩니다. 선택만 한 상태에서는 배포 버전이 변경되지 않고 저장 후 적용됩니다. 동일 버전 재등록은 그 버전의 설정을 갱신합니다.
- Python 공식 파일 버전은 입력할 수 있지만 해당 설치 파일 존재 여부는 실제 설치 시 검증합니다. 공식 설치 파일과 WinGet에 같은 버전이 있으면 설치 방식으로 구분합니다.
- 현재 선택된 기본 배포 버전만 AI 카탈로그에 전달됩니다. 다른 버전이 필요하면 먼저 카드에서 선택하고 저장해야 합니다. 미실행 계획은 버전 변경 후 다시 생성/확인해야 합니다. 이미 실행 중인 작업은 기존 스냅샷을 사용합니다.
- `program_versions`, `program_choices` 테이블이 자동 생성되고 기존 프로필이 이전됩니다. 이미 덮어써서 사라진 과거 버전은 복원할 수 없습니다. 기존 PC 설치 상태는 자동 변경되지 않습니다.
- EXE에는 Python 백엔드가 패키징되어 있으므로 .py/.jsx만 교체하거나 프론트엔드 dist만 교체해서는 전체 기능을 사용할 수 없습니다.

## 4. 수동 빌드 (Windows PowerShell, 프로젝트 루트)
```powershell
python -m venv development/.venv
$py = (Resolve-Path 'development/.venv/Scripts/python.exe').Path
& $py -m pip install -r development/requirements.lock.txt -r development/requirements-build.txt
Push-Location development
& $py -X utf8 -m unittest discover -s tests -p test_program_versions.py
& $py -X utf8 -m unittest discover -s tests -p test_programs.py
Pop-Location
Push-Location development/frontend
npm.cmd ci --no-audit --no-fund
npm.cmd test
npm.cmd run build
Pop-Location
& $py -X utf8 development/scripts/build_exe.py
```
각 단계가 성공했는지 확인 후 다음 단계를 진행하세요.

## 5. 검증 결과 및 한계
- 이번 원본에 패치를 적용해 Linux Python 3.13.5에서 신규 다중 버전 테스트 7개 모두 통과, 기존 프로그램 테스트 34개 중 33개 통과·1개 건너뜀.
- Node 22.16.0에서 기존 프론트엔드 테스트 32개 모두 통과.
- 전체 백엔드 테스트는 제한 시간 내 완료되지 않았으므로 최종 통과 수치를 확인하지 못했습니다.
- 실제 Windows 권한 테스트, SSH 원격 설치, Vite 프로덕션 빌드, Windows EXE 생성 및 실행은 이번 환경에서 검증하지 않았습니다. 패치에는 새 EXE가 없습니다.

## 6. 원본 식별 정보
- ZIP 내부 Git 식별자: `a9925950ab9babc46e5b477caa3842c8e5387a2a`
- 원본 ZIP SHA-256: `0878eaf112f1ccf9062cd00fb5f7c995518ec2297b2726eb5a555ecb6fdfe276`
- 이전 main ZIP과 바이트 단위로 동일함. 기존 발표 이미지에는 드롭다운 수정 전 화면이 들어 있을 수 있으므로 발표 자료의 캡처는 새 EXE 빌드 후 갱신하세요.

## 7. 기존 InstallONE-테스트 교체
새 배포 ZIP을 풀고 먼저 새 InstallONE.exe를 체험 모드에서 시험 실행하세요. 정상 확인 후 앱과 서버를 종료하고 기존 InstallONE-테스트 폴더 전체를 백업합니다. 새 InstallONE 폴더의 내용물 전체(EXE, _internal, 문서)를 기존 InstallONE-테스트 폴더에 복사해도 됩니다. 기존 EXE와 새 _internal을 섞지 마세요. `%LOCALAPPDATA%\InstallONE`의 기록·설정·키와 별도 지정한 기록 파일은 백업하여 보존하세요. 기존 배포판은 소스 패치만으로 자동 교체되지 않습니다.
