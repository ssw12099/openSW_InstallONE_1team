"""One localhost server. Real services require explicit command-line mode selection."""
import argparse
import getpass
from pathlib import Path
import secrets
import threading
import webbrowser
import uvicorn
from installone.settings import ROOT, Settings
from installone.security import OperatorAuth, operator_path, private_directory, protect, protect_tree
from installone.web import create_app
from installone.monitor_network import validate_local_monitor_host


def build_server(db_path, ai='mock', executor='mock', port=8765, *, monitor_host=None):
    if monitor_host is not None:
        if executor != "ssh":
            raise ValueError("Monitoring requires SSH mode.")

        monitor_host = validate_local_monitor_host(
            monitor_host
        )

    db_path = Path(db_path).resolve()
    if not db_path.is_relative_to((ROOT / 'runtime').resolve()):
        raise ValueError(f'기록 파일은 {ROOT / "runtime"} 안에 있어야 합니다.')
    settings = Settings(ai, executor)
    if executor == 'ssh' or ai == 'haigpt':
        # Only private data belongs to the runtime ACL boundary, never the source tree.
        if settings.env_path.exists():
            protect(settings.env_path)
        for folder in {ROOT / 'runtime', db_path.parent}:
            private_directory(folder)
            for path in folder.iterdir():
                if path.is_file():
                    protect(path)
        for name in ('connections', 'backups', 'auth'):
            if (ROOT / 'runtime' / name).exists():
                protect_tree(ROOT / 'runtime' / name)
        if executor == 'ssh':
            for entry in settings.credentials().values():
                for field in ('identity_file', 'known_hosts'):
                    protect(Path(entry[field]))
    setup_token = secrets.token_urlsafe(32) if not operator_path(db_path, executor).is_file() else None
    app = create_app(db_path, settings, setup_token=setup_token, monitor_host=monitor_host)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, proxy_headers=False, access_log=False))
    url = f'http://127.0.0.1:{port}/' + ('#setup=' + setup_token if setup_token else '')
    return server, url


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--ai', choices=['mock', 'haigpt'], default='mock')
    parser.add_argument('--executor', choices=['mock', 'ssh'], default='mock')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--db')
    parser.add_argument(
        '--monitor-host',
        default=None,
        help='Local private IPv4 address for monitoring',
    )
    parser.add_argument('--setup-admin', action='store_true', help='담당자 비밀번호 설정 또는 재설정 후 종료')
    parser.add_argument('--open-browser', action='store_true', help='서버 준비 후 관리 화면 열기')
    args = parser.parse_args()
    db_path = Path(args.db) if args.db else ROOT / 'runtime' / f'{args.executor}.sqlite3'
    db_path = db_path.resolve()
    if not db_path.is_relative_to((ROOT / 'runtime').resolve()):
        raise SystemExit('--db는 development/runtime 안의 파일로 지정하세요. 기존 DB는 먼저 이 폴더로 백업·이관하세요.')
    if args.setup_admin:
        password = getpass.getpass('담당자 비밀번호 (12~128자): ')
        if password != getpass.getpass('다시 입력: '):
            raise SystemExit('비밀번호가 일치하지 않습니다. 변경하지 않았습니다.')
        OperatorAuth(operator_path(db_path, args.executor)).configure(password)
        print('설정 완료. 실행 중인 서버가 있다면 재시작하세요.')
        raise SystemExit(0)
    if args.monitor_host and args.executor != 'ssh':
        parser.error('--monitor-host requires --executor ssh')
    server, dashboard_url = build_server(
        db_path, args.ai, args.executor, args.port,
        monitor_host=args.monitor_host,
    )
    print(f'InstallONE localhost: ai={args.ai}, executor={args.executor}; Ctrl+C로 종료', flush=True)
    print(f'접속: http://127.0.0.1:{args.port}', flush=True)
    stopped = threading.Event()
    def open_ready():
        while not stopped.wait(.2):
            if server.started:
                webbrowser.open(dashboard_url)
                return
    if '#setup=' in dashboard_url or args.open_browser:
        threading.Thread(target=open_ready, daemon=True).start()
    try:
        server.run()
    finally:
        stopped.set()
