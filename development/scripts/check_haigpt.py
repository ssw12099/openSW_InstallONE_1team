"""Explicit live model check; prints no credentials or provider response bodies."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from installone.ai import AIError, Interpreter
from installone.settings import Settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='Contact the documented HaiGPT models endpoint')
    args = parser.parse_args()
    interpreter = Interpreter(Settings(ai='haigpt'))
    try:
        _, model = interpreter.configuration()
        result = interpreter.check_connection() if args.live else {'status':'configured', 'model':model, 'network_called':False}
        print(json.dumps(result, ensure_ascii=False))
    except AIError as exc:
        print(json.dumps({'status':'ai_error', 'error_code':exc.code, 'http_status':exc.http_status, 'message':str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
