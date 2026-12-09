# InstallONE 패치 작업 일지

- 작성일: 2026-12-09
- 프로젝트: openSW_InstallONE_1team
- 작성 기준: 대화에서 제작한 패치 ZIP 11개, 대응 안내서 및 최신 원본 `openSW_InstallONE_1team-feat-chat-ui-bigger.zip`
- 기록 원칙: 동일 기능을 다른 브랜치에 재적용한 패치는 별도 기능 개발로 중복 집계하지 않는다. 아이콘의 SVG → 이미지 전환과 Python 이미지 추가는 하나의 기능 개선 이력으로 정리한다. 자동 빌드 지원은 기능 개발과 분리한다.

## 1. 작업 요약

| 구분 | 패치명 | 주요 성과 | 적용 범위 |
|---|---|---|---|
| P-01 | 프로그램 버전 관리 드롭다운 | 프로그램별 단일 카드, 여러 버전 보존, 배포 버전 선택 및 저장 | 프론트엔드·백엔드·DB·테스트 |
| P-02 | 프로그램별 이미지 아이콘 | 기본 상자 아이콘을 프로그램별 로고로 교체하고 이미지 용량 최적화 | 프론트엔드 |
| B-01 | Windows 자동 빌드 지원 | 의존성 설치, 테스트, EXE 및 배포 ZIP 생성 자동화 | 빌드 스크립트·안내서 |

독립적인 사용자 기능 변경은 총 2건이며, 배포 지원 작업은 1건이다. 모니터링 및 채팅 UI 확대는 원본 브랜치의 기존 기능으로, 이 일지의 신규 기능 개발 건수에 포함하지 않는다.

## 2. P-01 — 프로그램 버전 관리 드롭다운 패치

### 작업 목적

기존 프로그램 관리 화면에서 같은 프로그램의 다른 버전을 등록할 때 버전 정보를 덮어쓰지 않고, 하나의 카드에서 버전을 관리하고 기본 배포 버전을 선택할 수 있도록 개선한다.

### 작업 내용

1. 프로그램 ID를 기준으로 카드와 버전 목록을 그룹화하였다. Python 공식 설치 프로필(`python-lab`)과 `Python.Python.3.x` WinGet 패키지는 한 카드로 묶고, 다른 제품은 패키지 ID로 구분한다.
2. 카드에 배포 버전 드롭다운 및 저장 버튼을 추가하였다. 새 버전 등록 시 그 버전을 기본값으로 선택하고, 기존 버전도 보존한다. 같은 버전을 다시 등록하면 해당 버전의 설정을 갱신한다.
3. Python 카드 내부에 공식 설치 파일의 버전 및 사용 범위를 추가·수정하는 폼을 배치하였다. 공식 설치 파일과 WinGet의 동일 버전은 설치 방식으로 구분한다.
4. SQLite에 `program_versions`, `program_choices` 테이블을 추가하였다. 서버 시작 시 기존 등록 정보를 이전하도록 구성하였다.
5. `POST /api/programs/select-version` API를 추가하여 저장된 배포 버전이 새 AI 설치 계획에 반영되도록 하였다.
6. 버전 변경 전에 생성된 미실행 설치 계획은 재확인하도록 하고, 이미 실행 중인 작업은 기존 스냅샷을 유지하도록 처리하였다.

### 변경 파일

| 경로 | 작업 | 역할 |
|---|---|---|
| `development/frontend/src/components/Programs.jsx` | 수정 | 프로그램 카드 그룹화, 버전 선택 및 저장 UI |
| `development/frontend/src/App.css` | 수정 | 버전 선택 및 설정 폼 스타일 |
| `development/installone/models.py` | 수정 | 그룹 판별 및 버전 선택 요청 모델 |
| `development/installone/storage.py` | 수정 | 버전 보존, 기본 배포 버전 저장, 기존 DB 이전 |
| `development/installone/web.py` | 수정 | 프로그램 목록 및 버전 선택 API 연동 |
| `development/installone/service.py` | 수정 | 버전 변경 후 설치 계획 검증 |
| `development/tests/test_program_versions.py` | 추가 | 버전 관리 및 기존 DB 이전 테스트 |

소스 6개 수정, 테스트 1개 추가. 배포 지원용 CMD 및 안내서 2개는 B-01에 별도 기록한다.

### 결과 및 제한

- 동일 프로그램의 버전을 하나의 카드에서 관리할 수 있도록 구현하였다.
- 저장한 기본 배포 버전만 AI 설치 카탈로그에 전달한다. 다른 버전을 설치하려면 먼저 해당 버전을 선택하고 저장해야 한다.
- 이미 설치된 사용자 PC의 프로그램은 자동 변경하거나 삭제하지 않는다.
- 이전 코드에서 이미 덮어써서 사라진 과거 버전 정보는 복구할 수 없다.
- Python 공식 설치 파일의 존재 여부는 실제 설치 시 검증한다.

### 검증 기록

| 검사 | 기록된 결과 |
|---|---|
| 다중 버전 테스트 (main5 기준) | 7/7 통과 |
| 기존 프로그램 테스트 (main5 기준) | 33개 통과, 1개 건너뜀 (총 34개) |
| 프론트엔드 테스트 (main5 기준) | 32/32 통과 |
| feat-monitoring 브랜치 모니터링 테스트 | 68개 통과, 15개 건너뜀, 1개 오류 (`mss` 미설치) |

위 결과는 당시 패치 안내서의 검증 기록이다. 일지 작성 시 테스트를 새로 실행하지 않았다. 실제 Windows EXE 생성·실행, 원격 설치 및 여러 PC 연결 모니터링은 별도 검증이 필요하다.

## 3. P-02 — 프로그램별 이미지 아이콘 패치

### 작업 목적

`사용할 수 있는 프로그램` 화면에서 모든 카드에 동일한 상자 아이콘이 표시되던 것을 프로그램별 로고로 변경하여 식별성을 높인다. `새 프로그램 찾기` 검색 결과에도 동일한 아이콘을 적용한다.

### 작업 이력 (한 기능의 개선 단계)

| 단계 | 작업 내용 |
|---|---|
| 1. SVG 아이콘 적용 | `ProgramIcon.jsx`를 추가하여 프로그램 이름 및 패키지 정보에 따라 벡터 아이콘을 표시하도록 구현 |
| 2. 이미지 최적화 | 사용자가 제공한 VLC, 7-Zip, Arduino, Eclipse, VS Code 이미지 5개를 작은 WebP로 변환하여 로컬 에셋으로 포함 |
| 3. Python 이미지 추가 | 제공받은 Python 이미지를 최적화하여 기존 Python 벡터 아이콘 대신 사용 |
| 4. 최신 브랜치 반영 | `feat-chat-ui-bigger` 원본의 CSS를 보존하고 아이콘 관련 규칙만 추가. 패키지 ID 및 정확한 프로그램 이름을 이용해 아이콘 판별 로직 개선 |

최종판은 6개 WebP 이미지와 Git SVG 아이콘을 사용한다. 제공된 Git 이미지는 그대로 포함하지 않고 기존 벡터 아이콘을 유지했다. 지원 목록에 없는 제품은 기본 Package 아이콘으로 표시한다.

### 변경 파일 (최종 feat-chat-ui-bigger 기준)

| 경로 | 작업 | 역할 |
|---|---|---|
| `development/frontend/src/App.css` | 수정 | 카드 24px·검색 결과 20px 아이콘 스타일 |
| `development/frontend/src/components/Programs.jsx` | 수정 | 카드 및 검색 결과의 `ProgramIcon` 연결 |
| `development/frontend/src/components/ProgramIcon.jsx` | 추가 | 패키지/이름에 따른 아이콘 선택, 로컬 이미지 연결, 기본 아이콘 처리 |
| `development/frontend/src/assets/program-icons/python.webp` | 추가 | Python 로고 |
| `development/frontend/src/assets/program-icons/7zip.webp` | 추가 | 7-Zip 로고 |
| `development/frontend/src/assets/program-icons/arduino.webp` | 추가 | Arduino IDE 로고 |
| `development/frontend/src/assets/program-icons/eclipse.webp` | 추가 | Eclipse 로고 |
| `development/frontend/src/assets/program-icons/vlc.webp` | 추가 | VLC 로고 |
| `development/frontend/src/assets/program-icons/vscode.webp` | 추가 | Visual Studio Code 로고 |

기존 파일 2개 수정, 신규 파일 7개 추가(총 9개). CMD 및 안내서는 B-01에 별도 기록한다.

### 이미지 최적화 결과

| 프로그램 | 업로드 원본 (B) | 최종 이미지 (B) |
|---|---:|---:|
| Python | 7,990 | 1,446 |
| 7-Zip | 491 | 408 |
| Arduino IDE | 1,051 | 586 |
| Eclipse | 1,323 | 700 |
| VLC | 10,086 | 1,346 |
| Visual Studio Code | 24,418 | 1,258 |
| **합계** | **45,359** | **5,744** |

총 이미지 용량은 45,359바이트에서 5,744바이트(약 5.74 KB)로 줄었으며, 약 87.3% 감소하였다. Git 벡터 코드는 이미지 파일 합계에서 제외하였다.

- 64×64px WebP로 변환하고 색상 수 및 품질을 조정하였다.
- 로컬 에셋을 프론트엔드에서 import하므로 외부 이미지 서버 연결이 필요하지 않다.
- 관리자 UI에만 적용한다. 사용자 PC로 별도 이미지 파일을 전송하지 않으며 설치 프로그램 자체의 아이콘을 사용하도록 기존 설치 방식을 유지한다.

### 기존 기능 보존 및 검증

최신 원본과 최종 패치 ZIP을 비교한 결과, 기존 파일 중 `Programs.jsx`와 `App.css`만 다르다. `Programs.jsx`는 import와 카드·검색 결과 아이콘 호출 부분만 교체하였고, `App.css`는 기존 CSS를 보존한 채 아이콘 관련 규칙을 추가하였다.

따라서 기존 채팅 글자 크기, 추천 명령 버튼, 입력창 스타일, 버전 드롭다운, 모니터링 서버 및 에이전트, AI 처리, SSH 원격 설치, 데이터베이스 소스는 이 패치에서 직접 수정하지 않았다.

- 당시 기록: 최신 브랜치 프론트엔드 테스트 34/34 통과.
- 일지 작성 시 재검사: 최종 패치 ZIP 무결성 및 6개 이미지 디코딩·해상도 확인, 원본과 수정 파일 비교.
- 실제 Windows EXE 빌드, 브라우저 UI 렌더링, 실시간 다중 PC 모니터링 회귀 테스트는 별도 필요하다.

## 4. B-01 — 자동 빌드 및 배포 지원 작업

### 작업 목적

소스 패치 이후 EXE 재생성에 필요한 명령을 한 번에 실행할 수 있도록 Windows CMD 스크립트를 제공한다. 새로운 프로그램 기능을 추가하는 패치는 아니다.

| 스크립트 | 용도 |
|---|---|
| `build-dropdown.cmd` | 드롭다운 패치용 의존성 설치·테스트·프론트엔드 및 EXE 빌드 |
| `build-image-icons.cmd` | 이미지 패치용 검사·테스트·프론트엔드 및 EXE 빌드 (최신 브랜치 모니터링 에이전트 포함) |
| `PATCH_README.md` | 드롭다운 패치 적용 안내 |
| `ICON_PATCH_README.md` / `ICON_ASSET_PATCH_README.md` | 아이콘 패치 및 배포 안내 (SVG 단계/이미지 단계) |

최신 `build-image-icons.cmd`의 처리 순서:

1. 원본 프로젝트 구조 및 아이콘 파일 6개 확인.
2. Node.js 버전 및 npm 검사, Python 3.14 가상환경 생성 또는 재사용.
3. 원본 `requirements.lock.txt`, `requirements-build.txt`에 따라 의존성 설치.
4. 프로그램 버전 관리·기존 프로그램·모니터링 관련 테스트 실행.
5. `npm ci`, `npm test`, `npm run build` 실행.
6. 원본 `development/scripts/build_exe.py`를 호출하여 EXE와 모니터링 에이전트 등을 패키징.
7. 배포 ZIP의 필수 파일 및 무결성 검사. 실패 시 중단하고 실패 단계를 표시.

원본 빌드 스크립트와 의존성 목록을 직접 변경하지 않는다. 새 배포 ZIP은 `development/runtime/releases/InstallONE-Windows.zip`에 생성되며, 기존 `InstallONE-테스트`나 운영 데이터를 CMD가 자동으로 교체하지 않는다.

최신 브랜치 기준 준비 환경: Windows, Python 3.14(원본 지정 3.14.10), Node.js 22.13 이상인 22 계열 또는 24 이상, npm 및 인터넷 연결. 실제 Windows에서 CMD 실행 및 EXE 빌드는 이 일지에서 검증하지 않았다.

## 5. 브랜치별 재적용 기록 (중복 기능 개발 제외)

| 패치 ZIP | 작업 분류 | 비고 |
|---|---|---|
| `InstallONE_dropdown_patch.zip` | P-01 최초 구현 | 드롭다운 및 다중 버전 관리 |
| `InstallONE_dropdown_fix_windows_patch.zip` | P-01 호환 적용 | Windows 권한 테스트 수정 브랜치 보존, DB 이전 테스트 보강 |
| `InstallONE_dropdown_main_patch.zip` | P-01 호환 적용 | main 브랜치 반영 |
| `InstallONE_dropdown_feat_monitoring_patch.zip` | P-01 호환 적용 | 모니터링 API가 있는 `web.py` 병합, 모니터링 테스트 추가 실행 |
| `InstallONE_dropdown_main4_patch.zip` | P-01 재적용 | main(4) 원본 기준 |
| `InstallONE_dropdown_main5_patch.zip` | P-01 재적용 | main(4)와 동일 원본, 동일 소스 패치 |
| `InstallONE_program_icons_patch.zip` | P-02 최초 구현 | SVG 기반 아이콘 |
| `InstallONE_program_image_icons_patch.zip` | P-02 개선 | 최적화 WebP 5개 포함 |
| `InstallONE_program_image_icons_python_patch.zip` | P-02 개선 | Python 이미지 추가 |
| `InstallONE_program_image_icons_with_build_patch.zip` | B-01 지원 | Python 포함 이미지 패치와 빌드 CMD 통합 |
| `InstallONE_chat_ui_bigger_image_icons_patch.zip` | P-02/B-01 호환 적용 | 채팅 UI 확대 브랜치 CSS 보존, 아이콘 판별 및 빌드 환경 검사 개선 |

위 패치 파일들은 순서대로 전부 누적 적용해야 하는 것이 아니다. 각 원본 브랜치에 맞춰 제작한 대체 패치가 포함되어 있다. 특히 main4/main5는 같은 기능이며, 최종 이미지 패치는 앞선 SVG·이미지 패치를 포함하는 후속판이다.

## 6. 최종 프로젝트 반영 및 Git 관리

현재 기준 원본: `openSW_InstallONE_1team-feat-chat-ui-bigger.zip` (Git 식별자 `edd74f4aa00c0a1b04edb2955bf15b0c1e77b3f1`). 원본에 드롭다운 및 모니터링 관련 소스가 이미 포함되어 있으므로 해당 브랜치에는 이전 드롭다운 ZIP을 다시 덮어쓰지 않는다.

패치 완료 프로젝트에서 원본 프로젝트로 변경 내용을 옮길 경우:

- `development/frontend/src/App.css`, `development/frontend/src/components/Programs.jsx`를 동일 경로에 덮어쓴다.
- `development/frontend/src/components/ProgramIcon.jsx` 및 `development/frontend/src/assets/program-icons/`(6개 이미지)를 추가한다.
- `build-image-icons.cmd`, `ICON_ASSET_PATCH_README.md`는 재빌드·인수인계를 위해 프로젝트 루트에 보관할 수 있다.
- 새 빌드가 정상 동작하는지 확인한 다음 기존 앱을 종료하고 배포판을 백업한다. `InstallONE-테스트` 내부 배포 파일 전체를 새 배포판 내용물로 교체한다. 특히 EXE와 `_internal`은 같은 빌드의 세트를 사용한다.
- `development/.venv`, `development/frontend/node_modules`, `development/frontend/dist`, 빌드 전용 `development/runtime` 산출물은 원본에 복사할 필요가 없다. runtime에 운영 데이터가 있으면 별도 보존한다.
- `%LOCALAPPDATA%/InstallONE`의 운영 기록, 키, 설정 및 별도로 지정한 DB는 보존한다. 개인 API 키, SSH 개인키, 운영 DB는 GitHub에 올리지 않는다.

빌드 시 `_internal/build.json`의 `source_sha256` 및 번들 JS/CSS, EXE, 의존 라이브러리 등도 변경될 수 있다. 이러한 산출물 변경은 독립적인 기능 패치 건수에 포함하지 않는다. 가능하면 기능 변경 커밋과 배포판 재빌드 커밋을 분리한다.

## 7. 기록 범위 및 한계

- 작업 일지는 보관된 실제 패치 ZIP, 원본 소스와 기존 안내서의 기록을 기준으로 작성하였다. 11개 ZIP 모두 압축 무결성 검사를 통과했다.
- 패치별 정확한 최초 작업 일시 및 GitHub PR 번호는 확인되지 않아 임의로 작성하지 않았다. 작성일만 명시하고 패치의 개선 순서를 기록하였다.
- 사용자 PC에서 별도로 수행한 변경이나 최종 빌드 결과물, 실제 GitHub 반영 여부는 확인하지 못했다. 따라서 배포 완료나 Windows 실환경 검증 완료로 기록하지 않는다.
- 모니터링 및 채팅 UI 확대 기능의 신규 구현은 이 일지의 작업 범위가 아니며, 기존 브랜치 기능을 보존하는 호환 작업으로만 기록하였다.
