"""One localhost server. Real services require explicit command-line mode selection."""
import argparse
import uvicorn
from installone.settings import Settings
from installone.web import create_app


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--ai', choices=['mock', 'haigpt'], default='mock')
    parser.add_argument('--executor', choices=['mock', 'ssh'], default='mock')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--db')
    args = parser.parse_args()
    print(f'InstallONE localhost: ai={args.ai}, executor={args.executor}; Ctrl+C로 종료', flush=True)
    app = create_app(args.db, Settings(args.ai, args.executor))
    print(f'접속: http://127.0.0.1:{args.port}', flush=True)
    uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False)
