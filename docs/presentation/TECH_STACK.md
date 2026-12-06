# 사용 서비스·기술 스택

2026-12-06 저장소와 잠금 파일 기준입니다. 현재 코드에 없는 과거 프로토타입 기술은 별도로 표시합니다.

| 영역 | 기술·서비스 | 현재 역할·선택 이유 | 코드 근거 |
| --- | --- | --- | --- |
| AI 서비스 | HaiGPT / HAI-GPT API Gateway | 자연어 요청을 구조화된 JSON으로 해석, 작업 기록에 대한 상담. 현재 로컬 검증 모델은 `gpt-6-luna`이며 로컬 설정에서 선택 | `development/installone/ai.py`, `settings.py` |
| HTTP 클라이언트 | httpx 0.28.1 | AI 공급자 요청·시간 제한·오류 분류 | `requirements.lock.txt`, `ai.py` |
| 서버 언어 | Python, 최소 3.11; 로컬 검증 3.14.10 | Windows 실행·DB·검증·도구를 한 환경에서 구성 | `.python-version`, workflow |
| 웹 API | FastAPI 0.136.3 / Uvicorn 0.38.0 | localhost API와 빌드된 프런트 제공 | `web.py`, `server.py` |
| 입력 계약 | Pydantic 2.14.4 | AI·브라우저 입력의 타입·허용 필드·범위 검증 | `models.py` |
| 데이터 | SQLite, Python 표준 `sqlite3` | 대화·계획·작업·이벤트·PC 잠금 저장, 트랜잭션으로 중복 방지 | `storage.py`, `service.py` |
| 웹 화면 | React / React DOM 19.3.1 | 채팅, 작업 내역, PC·프로그램·배치 관리 | `frontend/src` |
| 빌드 도구 | Vite 8.3.8, Node.js | 프런트 번들 생성. 최종 사용자는 Node 설치 불필요 | `frontend/package-lock.json` |
| 아이콘 | Lucide React 1.80.0, 앱 전용 ICO/PNG | 화면 기능 아이콘과 두 EXE·창 아이콘 | `frontend/src`, `assets` |
| 데스크톱 실행 창 | Python Tkinter | 체험/실제 운영 선택, 서버 관리, AI 설정, 준비 ZIP 생성 | `desktop.py`, `pc_setup.py` |
| EXE 패키징 | PyInstaller | Python·화면·고정 스크립트를 Windows 실행 묶음으로 전달 | `scripts/build_exe.py` |
| 원격 통신 | Windows OpenSSH | 등록된 별도 Windows PC에 공개키 방식으로 접속 | `executors.py`, `prepare_pc.ps1` |
| 대상 실행 | Windows PowerShell | 정해진 설치·확인 스크립트 실행. 임의 AI 코드 실행 없음 | `scripts/*.ps1` |
| 프로그램 카탈로그 | Microsoft.WinGet.Client / WinGet | 대상 PC에서 설치 가능 패키지 검색·설치 목록 확인·설치 요청 | `executors.py`, `winget_task.ps1` |
| Python 배포 | 공식 Python 설치 파일 | 고정 버전·출처를 검증한 실습환경 준비 | `python_task.ps1`, `models.py` |
| 로컬 설정 | python-dotenv 1.2.4 | API 키·모델·로컬 한도 읽기. 비밀값은 Git 제외 | `.env.example`, `settings.py` |
| 검증 | unittest, Node test, ESLint, 격리 Edge/CDP | 단위·통합·Windows 권한·UI·브라우저 수명 검사 | `tests`, `ui-smoke.mjs` |
| 협업·CI | Git / GitHub Pull Requests / GitHub Actions | 기능 브랜치, 변경 검토, Windows 두 버전 조합 검사 | `.github/workflows/verify.yml` |
| 실제 PC 시험 | Windows 테스트 VM | 준비·연결·설치·실행의 실제 환경 근거 | `VM_TEST.md` |

## 서비스와 로컬 구성의 경계

외부 AI 서비스에는 해석에 필요한 프로그램·좌석·허용된 작업 근거를 전달합니다. 원문 SSH 메시지·IP·개인키·비밀번호를 작업 상담 문맥으로 그대로 보내지 않습니다. 임의 자유문에 숨긴 모든 비밀값을 완벽하게 탐지한다고 보장하지 않으므로 사용자는 채팅에 비밀정보를 입력하지 않습니다.

운영 기록, API 설정, 연결키, AI 사용량 장부는 관리 PC에 남습니다. GitHub는 소스·문서·검증한 실행 파일 공유와 CI에 사용하며 운영 DB 저장 서비스로 사용하지 않습니다. Azure·AWS·Firebase·클라우드 DB를 현재 앱의 필수 스택으로 사용하지 않습니다.

## 이전 프로토타입과 다른 점

Flask, Ansible, WinRM, YAML 프로필은 비교 대상 프로토타입에 등장합니다. 현재 통합판은 FastAPI·React·SQLite와 SSH/PowerShell로 리빌딩했으며, 이 과거 기술을 현재 실행 경로에 포함한 그림으로 발표하지 않습니다. 선택 근거는 [프로토타입 비교](../../development/COMPARISON.md)를 참고하세요.

정확한 설치 버전은 [Python 잠금 파일](../../development/requirements.lock.txt), [프런트 잠금 파일](../../development/frontend/package-lock.json), [빌드 의존성](../../development/requirements-build.txt)을 기준으로 합니다. 이 표는 최신 버전을 추천하는 목록이 아닙니다.
