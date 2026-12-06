"""Conservative reservations survive timeouts and restarts; never auto-retry paid calls."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone, timedelta
import sqlite3
import threading
from .security import private_directory


class BudgetExceeded(ValueError):
    def __init__(self, code='usage_limited'):
        self.code = code
        super().__init__(code)


class AIBudget:
    DAILY_CALLS = 100
    DAILY_TOKEN_CEILING = 2_000_000
    MAX_REQUEST_BYTES = 100_000
    concurrent = threading.BoundedSemaphore(2)

    def __init__(self, path):
        self.path = path

    @contextmanager
    def reserve(self, input_bytes, *, daily_calls=None, daily_token_ceiling=None):
        limits = []
        for value, default, maximum in ((daily_calls, self.DAILY_CALLS, 10_000),
                                        (daily_token_ceiling, self.DAILY_TOKEN_CEILING, 100_000_000)):
            if value is None or value == '':
                value = default
            if (not str(value).isascii() or not str(value).isdecimal()
                    or not 1 <= int(value) <= maximum):
                raise BudgetExceeded('configuration_error')
            limits.append(int(value))
        # UTF-8 byte count conservatively bounds text tokens; include schema and fixed overhead.
        ceiling = input_bytes + 4096 + 4096
        if input_bytes > self.MAX_REQUEST_BYTES:
            raise BudgetExceeded('request_too_large')
        if not self.concurrent.acquire(blocking=False):
            raise BudgetExceeded()
        try:
            private_directory(self.path.parent)
            day = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
            with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, calls INTEGER NOT NULL, ceiling INTEGER NOT NULL)')
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT calls,ceiling FROM usage WHERE day=?', (day,)).fetchone() or (0, 0)
                if row[0] >= limits[0] or row[1] + ceiling > limits[1]:
                    raise BudgetExceeded()
                db.execute('INSERT INTO usage VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET calls=excluded.calls, ceiling=excluded.ceiling',
                           (day, row[0] + 1, row[1] + ceiling))
            yield
        finally:
            self.concurrent.release()
