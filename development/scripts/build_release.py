"""Build a private-data-free operator ZIP from an explicit allowlist."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from installone.security import private_directory


def build_release(root=ROOT):
    root = Path(root)
    files = [root / name for name in ('server.py', 'desktop.py', 'pc_setup.py',
             'requirements.txt', 'requirements.lock.txt', '.env.example', 'README.md', 'OPERATIONS.md', 'VM_TEST.md', 'MONITORING.md')]
    files += list((root / 'installone').glob('*.py'))
    files += [root / 'assets' / name for name in ('installone.ico', 'pc-setup.ico')]
    files += [root / 'scripts' / name for name in ('prepare_pc.ps1', 'python_task.ps1', 'winget_task.ps1', 'launch_tools.ps1', 'monitor_agent.py', 'monitor_capture.py', 'monitor_agent_gui.py', 'build_monitor_agent.py')]
    files += [root / 'frontend/package-lock.json']
    files += [path for path in (root / 'frontend/dist').rglob('*') if path.is_file()]
    if not (root / 'frontend/dist/index.html').is_file():
        raise ValueError('프론트엔드 빌드를 먼저 실행하세요.')
    for path in files:
        if not path.is_file():
            raise ValueError(f'필수 배포 파일이 없습니다: {path.relative_to(root)}')
        for part in (path, *path.relative_to(root).parents):
            candidate = part if part.is_absolute() else root / part
            if candidate.is_symlink() or getattr(candidate.lstat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('배포 파일에 링크를 포함할 수 없습니다.')
    contents = {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(files)}
    manifest = {name: hashlib.sha256(value).hexdigest() for name, value in contents.items()}
    identifier = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:12]
    destination = private_directory(root / 'runtime/releases') / f'InstallONE-pilot-{identifier}.zip'
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr('InstallONE/' + name, data)
        archive.writestr('InstallONE/manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
    return destination


if __name__ == '__main__':
    if '--source-zip' in sys.argv:
        print(build_release())
    else:
        from scripts.build_exe import build_executables
        print(build_executables())
