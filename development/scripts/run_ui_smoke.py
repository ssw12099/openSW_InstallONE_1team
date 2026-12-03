"""Own a mock server and isolated Edge process; never attach to personal browser profiles."""
import json
import os
import secrets
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urlsplit, urlunsplit

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
UI_PORT = int(os.environ.get('INSTALLONE_UI_PORT', '8765'))
CDP_PORT = int(os.environ.get('INSTALLONE_CDP_PORT', '9223'))
if not (0 < UI_PORT < 65536 and 0 < CDP_PORT < 65536 and UI_PORT != CDP_PORT):
    raise ValueError('UI and browser ports must be distinct valid ports')
sys.path.insert(0, str(ROOT))
from installone.settings import Settings
from installone.web import create_app


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(.2)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def targets():
    with urllib.request.urlopen(f'http://127.0.0.1:{CDP_PORT}/json/list', timeout=5) as response:
        def clean_url(value):
            parsed = urlsplit(value)
            return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, '', ''))
        return sorted(({'id': item['id'], 'title': item.get('title', ''), 'url': clean_url(item.get('url', ''))}
                       for item in json.load(response) if item.get('type') == 'page'), key=lambda item: item['id'])


def main():
    if any(listening(port) for port in (UI_PORT, CDP_PORT)):
        raise RuntimeError(f'Ports {UI_PORT}/{CDP_PORT} must be free; existing processes will not be stopped')
    browser = next((Path(os.environ.get(name, ''))/'Microsoft/Edge/Application/msedge.exe'
                    for name in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA')
                    if (Path(os.environ.get(name, ''))/'Microsoft/Edge/Application/msedge.exe').is_file()), None)
    node = shutil.which('node')
    if not browser or not node:
        raise RuntimeError('Existing Microsoft Edge and Node are required')
    (ROOT/'runtime').mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='ui-run-', dir=ROOT/'runtime'))
    setup_token = secrets.token_urlsafe(32)
    app = create_app(folder/'mock.sqlite3', Settings(env_path=folder/'.env'), setup_token=setup_token)
    password = secrets.token_urlsafe(24)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=UI_PORT, access_log=False, log_level='error', proxy_headers=False, timeout_graceful_shutdown=3))
    thread = threading.Thread(target=server.run, daemon=True)
    process = None
    report = {'mode': 'mock', 'ports_before': {str(p): listening(p) for p in (UI_PORT, CDP_PORT)}}
    no_window = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        thread.start()
        with (folder/'browser.log').open('w', encoding='utf-8') as log:
            process = subprocess.Popen([str(browser), '--headless', '--disable-sync', '--disable-features=msImplicitSignin',
                '--no-first-run', '--no-default-browser-check',
                '--remote-debugging-address=127.0.0.1', f'--remote-debugging-port={CDP_PORT}',
                '--user-data-dir=' + str(folder/'edge-profile'), 'about:blank'],
                stdout=log, stderr=log, creationflags=no_window)
        report['browser_pid'] = process.pid
        deadline = time.monotonic() + 30
        while not (server.started and listening(CDP_PORT)):
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError('Isolated server/browser startup failed')
            time.sleep(.1)
        report['targets_before'] = targets()
        env = {**os.environ, 'INSTALLONE_UI_OUTPUT_DIR': str(folder), 'INSTALLONE_UI_PASSWORD': password, 'INSTALLONE_UI_SETUP': setup_token}
        completed = subprocess.run([node, 'ui-smoke.mjs'], cwd=ROOT/'frontend', env=env, timeout=240,
                                   capture_output=True, encoding='utf-8', creationflags=no_window)
        (folder/'smoke.log').write_text(completed.stdout + completed.stderr, encoding='utf-8')
        report['smoke_exit'] = completed.returncode
        report['targets_after'] = targets()
        if {t['id'] for t in report['targets_after']} != {t['id'] for t in report['targets_before']}:
            raise RuntimeError('UI test left browser targets behind')
        if completed.returncode:
            print(completed.stderr[-8000:], file=sys.stderr)
            raise RuntimeError('UI smoke failed; see ' + str(folder/'smoke.log'))
        print(completed.stdout.strip())
    finally:
        try:
            if process is not None and process.poll() is None:
                # Only the endpoint and process launched above belong to this runner.
                close_code = "const r=await fetch('http://127.0.0.1:9223/json/version');const v=await r.json();const w=new WebSocket(v.webSocketDebuggerUrl);const t=setTimeout(()=>{w.close();process.exitCode=1},5000);w.onopen=()=>w.send(JSON.stringify({id:1,method:'Browser.close'}));w.onclose=()=>clearTimeout(t);w.onerror=()=>{clearTimeout(t);process.exitCode=1};"
                close_code = close_code.replace(':9223/', f':{CDP_PORT}/')
                try:
                    subprocess.run([node, '--input-type=module', '-e', close_code], timeout=8,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=no_window)
                    process.wait(timeout=10)
                except (subprocess.TimeoutExpired, OSError):
                    if process.poll() is None:
                        subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'], check=True,
                                       capture_output=True, timeout=10, creationflags=no_window)
                        process.wait(timeout=10)
        finally:
            server.should_exit = True
            if thread.ident is not None:
                thread.join(timeout=30)
            report['server_thread_alive'] = thread.is_alive()
            report['browser_exited'] = process is None or process.poll() is not None
            report['ports_after'] = {str(p): listening(p) for p in (UI_PORT, CDP_PORT)}
            preferences = folder/'edge-profile/Default/Preferences'
            report['signed_in_account_count'] = len(json.loads(preferences.read_text(encoding='utf-8')).get('account_info', [])) if preferences.exists() else 0
            (folder/'lifecycle.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
            print('UI lifecycle evidence:', folder/'lifecycle.json')
            if thread.is_alive() or not report['browser_exited'] or any(report['ports_after'].values()) or report['signed_in_account_count']:
                raise RuntimeError('Owned server/browser did not finish cleanup; inspect lifecycle evidence')


if __name__ == '__main__':
    main()
