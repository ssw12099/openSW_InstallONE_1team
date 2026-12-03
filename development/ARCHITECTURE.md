# FR-01 구조와 실행 계약

```mermaid
flowchart TD
    UI[React: 조교 / 관리자] --> API[FastAPI: 계정 접속키·localhost·Host·Origin·요청 토큰]
    API --> AI[HaiGPT / 명시적 mock]
    AI --> Validate[엄격한 스키마·등록 대상·프로필 검증]
    Validate --> SQL[(SQLite: 대화·버전별 계획)]
    SQL --> Confirm[plan_id + version 확인 저장]
    Confirm --> Reserve[BEGIN IMMEDIATE: 재검증·작업 생성·PC 잠금]
    Reserve --> Worker[최대 4개 백그라운드 작업]
    Worker --> Remote[SSH / Mock 실행 경계]
    Remote --> Checks[UUID·권한·버전·예제·pip]
    Checks --> Results[(좌석 결과·이벤트)]
    Results --> UI
```

`models.py`는 API/AI 신뢰 경계와 프로그램 프로필, `ai.py`는 공급자 호출/명시적 모의, `storage.py`는 SQL·등록·이력, `service.py`는 계획·실행 수명주기, `executors.py`는 원격 경계, `web.py`는 HTTP/UI를 담당합니다. 고정 설치 절차는 `python_task.ps1`와 `winget_task.ps1`이며 AI 응답을 코드로 실행하지 않습니다. `onboarding.py`는 최초 준비 ZIP/등록 파일 처리, `prepare_pc.ps1`은 대상 PC에서 사용자가 직접 실행하는 준비 도구입니다.

프로필 목록은 기존 profiles 테이블에 저장합니다. AI는 목록 중 한 ID만 선택합니다. WinGet 검색 결과를 서버에 보관하고 등록 요청의 ID/이름/버전과 대조합니다. SQL program_requests에 미등록 제품 검토 대기/등록 연결 상태를 보관합니다. 기존 테이블과 이력은 삭제하지 않습니다.

HaiGPT에는 대화와 좌석 목록, 프로그램 ID/이름/별칭/패키지 ID/버전/범위만 보냅니다. 공식 게이트웨이의 `/chat/completions/`와 strict JSON Schema를 사용하고 응답 크기·자료형·중복 키·추가 필드를 검사합니다. 서버가 다시 등록 대상/프로필과 대조한 뒤에만 계획을 만듭니다. 시간 초과·인증·크레딧·모델·형식 오류는 고정된 한국어 안내와 error_code로 반환하며 공급자의 오류 원문은 노출하지 않습니다. 자동 재시도나 모의 해석 전환은 하지 않습니다.

`POST /api/ai/check`는 기존 요청 토큰/Origin 검사를 거쳐 `/models/?type=llm`에서 설정 모델의 사용 가능 여부를 확인합니다. 실제 해석 성공 여부와는 별도 점검입니다. UI는 실제 AI+모의 설치를 구별해 표시하며 API 오류일 때만 같은 요청 재전송 버튼을 제공합니다. 실제 호출 회귀 검사는 `scripts/smoke_haigpt.py --live`로 분리하고 항상 MockExecutor를 사용합니다.

AI 응답의 `answer` 상태는 설명·설치 문제 상담이며 실행 계획을 만들지 않습니다. 프롬프트는 특정 예문 대조 대신 발화 의도·대화 맥락·불확실한 정보의 확인 원칙을 사용합니다. 직전 선택 정보와 현재 발화까지의 전체 메시지를 함께 전달합니다. `Turn.job_id`는 선택한 작업을 연결하며 해당 실습실과 일치해야 합니다. 대화의 job_id는 기존 response JSON에 보존하므로 스키마 이관 없이 다음 발화에서도 현재 결과를 다시 조회합니다. 한 대화에서 다른 작업으로 바꾸려면 새 대화를 시작합니다.

`Service.job_context`는 저장된 계획의 프로그램 정보와 좌석별 상태·실패 이유·단계·잠금 여부만 추출합니다. 상태와 이유는 허용 목록으로 제한하고 원본 로그/주소/UUID/키 경로는 전달하지 않습니다. SSH 실행기의 재부팅 필요·상태 불명과 서버 재시작 이유를 구조화 값으로 보존합니다. 상태 불명인 좌석은 AI가 ready를 반환하더라도 재설치 계획을 차단합니다. 대화의 재조회 버튼도 기존 reconcile 경계만 사용하며, AI 응답을 원격 명령으로 실행하지 않습니다.

계획은 당시 등록 장치·전체 실습실 등록 지문·프로필·실행 모드·대상 PC별 자격 증명 설정 지문·PowerShell 내용 지문을 저장합니다. 수정 대화는 미실행 계획을 폐기하고 새 버전을 만듭니다. 새 요청·실습실 변경·다른 작업 상담으로 전환할 때는 POST /api/plans/discard에 기존 plan_id/version을 보내 미실행 계획을 폐기합니다. 폐기는 오래된 탭의 대화 버전도 무효화하며 이미 실행한 작업·잠금·다른 대화는 유지합니다. 클라이언트가 실행할 수 있는 입력은 plan_id/version뿐입니다. 서버에 확인을 저장한 뒤 실행 시 다시 검사합니다. 실행 전 계획 확인 절차는 유지합니다. API는 localhost 직접 접속을 허용하고 로컬 호스트 외 요청은 거절합니다. 로그인·사용자별 권한 분리는 미구현입니다.

한 SQL 트랜잭션에서 중복 plan_id, PC 점유, 대상 승인을 확인하고 jobs/results/locks를 생성합니다. 결과 저장은 좌석별 독립 트랜잭션입니다. 실패 좌석이 다른 결과를 지우지 않습니다. 실행 중 등록 교체/해제는 막고 프로필은 실행 시점 스냅샷을 사용합니다. 각 SSH 단계도 해당 PC의 확인 당시 설정 지문을 검사합니다. 새 계획은 device_id별 지문을 저장하고 해당 자격 별칭과 키 파일만 포함하므로 다른 PC 등록은 진행 중 작업을 무효화하지 않습니다. 이전 문자열 지문으로 저장된 작업은 전체 설정 검사를 유지합니다. 작업 중 자격 증명 변경은 중단/확인 필요 원인이므로 작업을 정리한 뒤 수행합니다.

서버는 DB별 OS 파일 잠금으로 하나만 실행됩니다. 재시작 시 queued/running/checking 결과를 needs_review로 바꾸고 PC 잠금을 유지합니다. `reconcile`은 원래 대상/프로필을 읽기 검증하며 verified_after_review, not_installed, verification_failed 중 명확한 결과가 나와야 잠금을 해제합니다. verified_after_review는 신규/재사용 여부를 확정하지 않습니다.

VM은 전역 이름의 mutex와 설치 범위의 `install-python.active.json`을 사용합니다. 설치 프로세스가 끝났는지 불명확한 표시는 자동 삭제하지 않습니다. 설치 실행기 또는 호스트 종료가 원격 프로세스 종료를 보장하지 않기 때문입니다. 읽기 검증에서도 이 표시가 있으면 확인 필요로 유지합니다. 이 보수적인 동작을 해제하는 관리자 절차는 VM_TEST.md에 있습니다.

SSH는 shell=False 인자 목록, BatchMode, IdentitiesOnly, StrictHostKeyChecking, 별도 known_hosts, DEVNULL을 사용합니다. Windows 기본 셸 명령 길이 제한 때문에 서버 소유 JSON+고정 스크립트를 gzip/base64로 전달합니다. 가변 데이터는 base64 안에 있고 바깥 명령은 고정 ASCII입니다. 전달 길이가 8,000자를 넘으면 접속 전에 거절합니다. 실제 Windows OpenSSH 전달은 별도 VM 검증 대상입니다.

Python 성공은 exact version + 예제 `42` + pip 버전 + UUID + scope + 종료 코드로 결정합니다. 계정 전용/모든 사용자 경로를 구분하며 학생 검증은 별도 표시합니다. 준비 점검은 연결/인증/장치/OS/범위 권한과 임시 파일 쓰기를 확인하지만 다운로드·학생 계정은 별도 시험 대상입니다.

WinGet은 Microsoft.WinGet.Client 구조화 객체를 사용합니다. 검색은 winget 출처, 설치는 정확한 ID/버전/Scope와 Silent 모드입니다. override/force/hash 무시/upgrade/reboot를 받지 않습니다. 재조회한 설치 목록의 ID/버전으로 확인하며 verification=package_inventory, scope_verified=false, student_verified=false를 보존합니다. 모든 사용자 범위를 증명하지 못하는 기존 설치는 재사용 성공으로 표시하지 않습니다. WinGet mutex와 %LOCALAPPDATA%/InstallONE/winget.active.json은 실행 불명·재부팅 필요 때 잠금을 유지합니다.

EXE의 실제 운영 모드에서 연결 준비·접근키를 열어 명시적으로 키를 생성합니다. 서버 실행 중에도 관리 창을 사용할 수 있습니다. PC 목록은 읽기 전용 SQLite 연결로 조회하고, 공유 키 목록 조회·생성·등록은 enrollment_lock으로 직렬화합니다. 최초 실제 운영은 연결 준비 창의 명시적 다음 버튼 → HAI-GPT 설정 저장 → 서버 시작 순서입니다. 창 닫기는 다음 단계로 진행하지 않습니다. HTTP에는 키 목록·생성·준비 ZIP 생성 경로가 없으며 결과 파일 등록만 유지합니다. 네이티브 창은 desktop_keys.py가 담당하고 키·ZIP·등록 검증은 onboarding.py를 재사용합니다. 새 대상 PC에서 설정 변경 확인 후에만 SSH/방화벽/공개키/WinGet을 준비합니다. 기존 SSH 서비스가 있고 이 도구의 기록이 없으면 중단합니다. 파일 등록은 직접 회수한 파일의 신뢰 확인이 필요하며 개인 키는 전송하지 않습니다. 키 파일과 known_hosts의 크기/수정 시각 변화도 계획 지문에 반영합니다. 중앙 인증/자동 장치 등록 프로토콜은 미구현입니다.

데이터는 Git 제외 `runtime/`에만 저장합니다. API 키/키 파일 내용과 원격 stderr 원문은 결과/로그에 저장하지 않습니다. AI에는 대화와 프로필·좌석 목록만 보내며 주소나 SSH 자격 증명을 보내지 않습니다. SQLite 스키마와 원래 스냅샷을 보존하므로 다른 프로토타입의 DB는 가져오지 않습니다.

## 2026-11-29 정비 후 저장·복구

해석을 시작할 때 ai/job_id를 함께 저장합니다. 정상 응답, 요청 처리 오류, 서버 재시작 복원은 Store.finish_turn에서 대화 상태·마지막 답변·메시지를 함께 저장합니다. 예상하지 못한 처리 오류는 원문을 노출하지 않는 ai_error/request_failed, 중단 복원은 ai_error/server_interrupted입니다. messages는 별도 열에 한 번만 저장하고 HTTP 응답에서는 기존 필드를 유지합니다. 기존 DB의 response.messages도 읽을 수 있으며 파괴적인 일괄 변환은 하지 않습니다.

PC 준비 등록은 관리 파일만 읽어 갱신합니다. .env의 수동 자격 설정은 실행 시에만 합치며 관리 파일에 복사하지 않습니다. 기존 관리 파일 항목은 출처 확인 없이 삭제하지 않습니다. 정비 당시 이 작업 공간에는 실제 connections.json이 없었습니다.

events(job_id) 인덱스는 기존 DB에도 서버 시작 시 추가합니다. 작업 이력의 응답 필드는 유지하며 PC 연결 관리에서는 등록·점검 결과만 새로 받아 변경되지 않은 작업 이력을 반복 조회하지 않습니다. Python 종료 코드 3010은 reboot_required/needs_review로 처리하고 진행 표시와 PC 잠금을 보존합니다.

완료 작업 이력은 실습실별 최근 50개를 조회하고, 진행 중·확인 필요 작업은 제한에서 제외합니다. 따라서 완료 작업이 쌓여도 미해결 PC 잠금의 재조회 경로가 사라지지 않습니다.


## 전체 감사 후 경계 보강

사용자 요청으로 계정 전용 접속 파일 인증을 제거했습니다. 브라우저는 localhost 주소에 직접 접속합니다. Host·접속 주소·Origin·POST 토큰 검사와 API 속도 제한, 수신 중 본문 크기 제한을 유지하며, API 접근은 담당자 로그인을 별도로 검사합니다. 비밀번호와 세션 저장소는 DB 부모의 `auth/mock`과 `auth/ssh`로 분리합니다. 구버전의 공용 자격 증명은 어느 모드에서 만들었는지 알 수 없어 자동 이관하지 않습니다. 세션은 다른 모드에서 통하지 않으며 비밀번호 변경·재설정은 선택한 모드에만 적용합니다.

등록의 잠금 범위는 자격 파일 읽기부터 DB 확정까지입니다. 파일 교체 전 신규 내용과 이전 내용 복사본을 준비하고, 예외가 나면 DB를 되돌리고 파일을 복구합니다. 복구 자체가 실패하면 오류를 전파하고 복구용 임시 파일을 보존합니다. 전원 손실을 포함한 분산 트랜잭션은 제공하지 않습니다.

Store.read_jobs는 한 읽기 트랜잭션에서 필요한 행을 일괄 조회합니다. 기존 상세 이력 API는 같은 필드를 유지하며 요약 선택사항은 events/results/장치 스냅샷을 전송하지 않습니다. UI는 목록과 현재 선택된 작업만 갱신합니다. 이미 생성된 작업의 confirm/execute 재전송은 같은 job_id로 복구하며 실행 계획 상태를 되돌리지 않습니다.


## 2026-12-01 EXE·키 관리

settings.ASSETS는 읽기 리소스이고 ROOT는 데이터 기준 경로입니다. 소스에서는 같고 EXE의 ROOT는 LOCALAPPDATA/InstallONE입니다. 소스·EXE 실행 트리 ACL은 운영 시작 시 변경하지 않습니다. 데이터 폴더의 민감 파일과 connections/backups만 보호하며 빌드 산출물은 순회하지 않습니다. 최초 실행은 Desktop.initial_setup에서 준비하고, 서버가 실제 시작된 후에만 launcher.json을 저장합니다. 실제 운영 초기 설정 완료 여부는 launcher.json의 real_setup_complete로 체험과 별도 보존합니다. 필드가 없는 기존 버전은 새 안내를 한 번 진행하며 기존 키·기록은 유지합니다. 이후 실행은 저장한 모드와 기록 경로를 표시하고 사용자가 서버 시작을 눌러야 시작합니다.

대상 EXE는 검증한 공개 설정과 사용자가 승인한 입력만 base64 JSON으로 고정 PowerShell에 전달합니다. 진행 중 창 닫기를 막으며 결과 파일은 선택한 폴더에 저장합니다. 키 교체는 기존 키와 새 키의 공존 후 연결 확인과 이전 키 회수로 나눕니다. 대상에서 직접 회수한 파일을 신뢰 확인 후 기존 등록 잠금·DB 트랜잭션·파일 복원 절차로 반영합니다. 기존 SSH 세션 강제 종료나 개인별 권한은 제공하지 않습니다.

모니터링은 기존 실습실·PC 목록을 공유합니다. 전송 구현의 연결 규약은 MONITORING.md에 있으며 SSH 점검 결과를 화면 수신 상태로 사용하지 않습니다.
