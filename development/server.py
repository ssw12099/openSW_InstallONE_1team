"""One localhost server. Real services require explicit command-line mode selection."""
import argparse
import getpass
from pathlib import Path
import uvicorn
from installone.settings import ROOT, Settings
from installone.security import OperatorAuth, protect, protect_tree
from installone.web import create_app


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--ai', choices=['mock', 'haigpt'], default='mock')
    parser.add_argument('--executor', choices=['mock', 'ssh'], default='mock')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--db')
    parser.add_argument('--setup-admin', action='store_true', help='담당자 비밀번호 설정 또는 재설정 후 종료')
    args = parser.parse_args()
    db_path = Path(args.db) if args.db else ROOT / 'runtime' / f'{args.executor}.sqlite3'
    db_path = db_path.resolve()
    if not db_path.is_relative_to((ROOT / 'runtime').resolve()):
        raise SystemExit('--db는 development/runtime 안의 파일로 지정하세요. 기존 DB는 먼저 이 폴더로 백업·이관하세요.')
    if args.setup_admin:
        password = getpass.getpass('담당자 비밀번호 (12~128자): ')
        if password != getpass.getpass('다시 입력: '):
            raise SystemExit('비밀번호가 일치하지 않습니다. 변경하지 않았습니다.')
        OperatorAuth(db_path.parent / 'operator.json').configure(password)
        print('설정 완료. 실행 중인 서버가 있다면 재시작하세요.')
        raise SystemExit(0)
    if not (db_path.parent / 'operator.json').is_file():
        raise SystemExit('먼저 같은 --db 옵션으로 server.py --setup-admin을 실행하세요.')
    if args.executor == 'ssh' or args.ai == 'haigpt':
        # The executable code and its dependencies are part of the credential trust boundary.
        protect_tree(ROOT)
        protect_tree(db_path.parent)
        if args.executor == 'ssh':
            for entry in Settings(args.ai, args.executor).credentials().values():
                for field in ('identity_file', 'known_hosts'):
                    protect(Path(entry[field]))
    print(f'InstallONE localhost: ai={args.ai}, executor={args.executor}; Ctrl+C로 종료', flush=True)
    app = create_app(db_path, Settings(args.ai, args.executor))
    print(f'접속: http://127.0.0.1:{args.port}', flush=True)
    uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False)
