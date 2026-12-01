"""Small executable template for kit tests, independent of local release builds."""
import hashlib
import json
from pathlib import Path
import zipfile


def template(folder):
    script = Path(__file__).resolve().parents[1] / 'scripts/prepare_pc.ps1'
    (folder / 'scripts').mkdir(exist_ok=True)
    (folder / 'scripts/prepare_pc.ps1').write_bytes(script.read_bytes())
    with zipfile.ZipFile(folder / 'pc-setup.zip', 'w') as archive:
        archive.writestr('InstallONE-PC-Setup.exe', b'fixture')
        archive.writestr('build.json', json.dumps({'prepare_sha256': hashlib.sha256(script.read_bytes()).hexdigest()}))
