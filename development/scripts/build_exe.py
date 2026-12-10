"""Build both Windows applications without including local settings or records."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from installone.security import private_directory
from installone.web import source_digest


def archive_folder(folder, destination, prefix=''):
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob('*')):
            if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('배포 폴더에 링크를 포함할 수 없습니다.')
            if path.is_file():
                relative = path.relative_to(folder)
                if path.name == '.env' or any(part in ('runtime', '.git', 'node_modules', '.venv') for part in relative.parts):
                    raise ValueError('개인 데이터나 개발 파일이 배포에 포함되었습니다.')
                archive.write(path, prefix + relative.as_posix())


def build_executables():
    from build_monitor_agent import build_monitor_agent

    monitor_agent = build_monitor_agent()
    print(f"Monitoring agent ready: {monitor_agent}")

    if sys.platform != 'win32':
        raise ValueError('Windows에서 EXE를 빌드하세요.')
    if not (ROOT / 'frontend/dist/index.html').is_file():
        raise ValueError('먼저 frontend에서 npm ci와 npm run build를 실행하세요.')
    work = private_directory(ROOT / 'runtime/exe-build' / uuid.uuid4().hex)
    releases = private_directory(ROOT / 'runtime/releases')
    metadata = {'source_sha256': source_digest(),
                'prepare_sha256': hashlib.sha256((ROOT / 'scripts/prepare_pc.ps1').read_bytes()).hexdigest()}
    (work / 'build.json').write_text(json.dumps(metadata), encoding='utf-8')
    base = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed', '--noupx',
            '--distpath', str(work / 'dist'), '--workpath', str(work / 'work'), '--specpath', str(work),
            '--add-data', f'{work / "build.json"}:.']
    subprocess.run([*base, '--name', 'InstallONE-PC-Setup', '--uac-admin',
                    '--icon', str(ROOT / 'assets/pc-setup.ico'), '--add-data', f'{ROOT / "assets/pc-setup.ico"}:assets', '--add-data',
                    f'{ROOT / "scripts/prepare_pc.ps1"}:scripts', str(ROOT / 'pc_setup.py')], check=True, cwd=ROOT)
    target = work / 'dist/InstallONE-PC-Setup'
    shutil.copyfile(work / 'build.json', target / 'build.json')
    template = work / 'pc-setup.zip'
    archive_folder(target, template)
    subprocess.run([*base, '--name', 'InstallONE', '--collect-submodules', 'uvicorn',
                    '--icon', str(ROOT / 'assets/installone.ico'), '--add-data', f'{ROOT / "assets/installone.ico"}:assets',
                    '--add-data', f'{ROOT / "frontend/dist"}:frontend/dist',
                    '--add-data', f'{ROOT / "scripts/prepare_pc.ps1"}:scripts',
                    '--add-data', f'{ROOT / "scripts/python_task.ps1"}:scripts',
                    '--add-data', f'{ROOT / "scripts/winget_task.ps1"}:scripts',
                    '--add-data', f'{ROOT / "scripts/launch_tools.ps1"}:scripts',
                    '--add-data', f'{ROOT / "scripts/monitor_agent.py"}:scripts',
                   '--add-data', f'{ROOT / "scripts/monitor_capture.py"}:scripts',
                   '--add-data', f'{monitor_agent}:.',
                   '--add-data', f'{template}:.', str(ROOT / 'desktop.py')], check=True, cwd=ROOT)
    application = work / 'dist/InstallONE'
    for name in ('OPERATIONS.md', 'VM_TEST.md', 'MONITORING.md'):
        shutil.copyfile(ROOT / name, application / name)
    (application / 'README.md').write_text(
        '# InstallONE 사용하기\n\nWindows 관리 PC에서 사용하는 InstallONE입니다. 이 빌드의 실행 파일은 코드 서명 전이며 PC 보안 정책에 따라 실행이 제한될 수 있습니다.\n\n'
        '1. ZIP 전체를 새 폴더에 풀고 **InstallONE.exe**를 실행하세요. `_internal` 폴더도 함께 있어야 합니다. Python·Node·Git 설치는 필요 없습니다.\n'
        '2. 처음에는 **체험 → 준비하고 시작**을 누르고 열린 브라우저에서 비밀번호를 설정하세요. 다음 실행부터는 체험·실제 운영을 확인하고 **서버 시작**을 누르세요. 실행 창을 닫으면 서버도 종료됩니다.\n'
        '3. 프로그램 설치에서 `1~4번 PC에 Git 설치해 줘`를 입력해 체험하세요. 실제 PC나 API 키 없이 사용할 수 있습니다.\n'
        '4. 사용을 마치면 실행 창에서 **서버 종료**를 누르세요.\n\n'
        '실제 운영에는 AI 설정과 Windows OpenSSH 클라이언트가 필요합니다. 처음 실제 운영은 **연결 준비 → 다음: HAI-GPT 연결 → 키·모델 입력 → 저장하고 시작** 순서입니다. 중간 창을 닫으면 서버를 시작하지 않습니다. 이후에도 서버를 켠 채 **연결 준비·접근키**에서 대상 PC 준비 ZIP을 저장할 수 있습니다. 키를 만들거나 선택하고 연결 목적과 관리 PC 주소를 고르세요. 결과 파일은 웹의 **PC 연결**에서 등록합니다. 승인된 별도 대상 PC에서 실행하세요.\n\n'
        '체험과 실제 운영의 담당자 비밀번호·로그인은 별개이며 각 모드에서 처음 한 번씩 설정합니다. 비밀번호 재설정도 선택한 모드에만 적용됩니다.\n\n'
        '기록·키·설정은 `%LOCALAPPDATA%/InstallONE`에 보관됩니다. 기존 PC 등록을 유지할 때는 SSH 연결키 쌍을 보존하세요. VM까지 처음 상태로 되돌리는 시험은 전체 백업 후 관리 앱의 runtime도 초기화하고 새 연결키·준비 ZIP을 만듭니다. `.env`는 보존합니다. 자세한 순서는 테스트 범위를 참고하세요.\n\n'
        '[연결·백업·업데이트 안내](OPERATIONS.md) · [테스트 범위](VM_TEST.md) · [모니터링 연동](MONITORING.md)\n\n'
        '[개발·테스트 README](https://github.com/ssw12099/openSW_InstallONE_1team/blob/main/development/README.md) · '
        '[공식 릴리스](https://github.com/ssw12099/openSW_InstallONE_1team/releases)\n', encoding='utf-8-sig')
    destination = releases / f'InstallONE-Windows-{metadata["source_sha256"][:12]}.zip'
    archive_folder(application, destination, 'InstallONE/')
    public = releases / 'InstallONE-Windows.zip'
    temporary = public.with_suffix('.tmp')
    shutil.copyfile(destination, temporary)
    temporary.replace(public)
    checksum = hashlib.sha256(public.read_bytes()).hexdigest()
    public.with_suffix('.zip.sha256').write_text(f'{checksum}  {public.name}\n', encoding='ascii')
    shutil.copyfile(template, ROOT / 'runtime/pc-setup.zip')
    return destination


if __name__ == '__main__':
    print(build_executables())
