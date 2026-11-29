import sqlite3
from pathlib import Path
from typing import Any, Iterable


class TradingStore:
    def __init__(self, path: Path | str | None = None) -> None:
        if path is None:
            project_root = Path(__file__).resolve().parents[2]
            path = project_root / "data" / "bot.db"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY,
                    started_at TEXT,
                    finished_at TEXT,
                    status TEXT,
                    equity REAL,
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY,
                    run_id INTEGER,
                    symbol TEXT,
                    candle_close_time INTEGER,
                    action TEXT,
                    reason TEXT,
                    price REAL,
                    atr REAL,
                    UNIQUE(symbol, candle_close_time)
                );
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY,
                    position_id INTEGER,
                    client_order_id TEXT UNIQUE,
                    binance_id TEXT,
                    type TEXT,
                    status TEXT,
                    qty REAL,
                    price REAL,
                    fee REAL,
                    created_at TEXT
                );
                CREATE TABLE IF NOT EXISTS positions (
                    id INTEGER PRIMARY KEY,
                    signal_id INTEGER UNIQUE,
                    symbol TEXT,
                    mode TEXT,
                    state TEXT,
                    qty REAL,
                    entry_price REAL,
                    stop_price REAL,
                    target_price REAL,
                    exit_price REAL,
                    pnl REAL,
                    opened_at TEXT,
                    closed_at TEXT,
                    client_order_id TEXT,
                    entry_order_id TEXT,
                    oco_order_id TEXT,
                    take_profit_order_id TEXT,
                    stop_loss_order_id TEXT
                );
                CREATE TABLE IF NOT EXISTS day_start (
                    date TEXT,
                    mode TEXT,
                    equity REAL,
                    UNIQUE(date, mode)
                );
                CREATE TABLE IF NOT EXISTS notification_state (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
            """)
            position_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(positions)").fetchall()
            }
            for name in (
                "client_order_id",
                "entry_order_id",
                "oco_order_id",
                "take_profit_order_id",
                "stop_loss_order_id",
            ):
                if name not in position_columns:
                    connection.execute(f"ALTER TABLE positions ADD COLUMN {name} TEXT")

    def table_names(self) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        return [row["name"] for row in rows]

    def record_run(self, started_at: str, status: str, equity: float, error: str | None = None) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO runs (started_at, status, equity, error) VALUES (?, ?, ?, ?)",
                (started_at, status, equity, error),
            )
            return int(cursor.lastrowid)

    def finish_run(self, run_id: int, finished_at: str, status: str, error: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE runs SET finished_at = ?, status = ?, error = ? WHERE id = ?",
                (finished_at, status, error, run_id),
            )

    def record_signal(
        self,
        run_id: int,
        symbol: str,
        candle_close_time: int,
        action: str,
        reason: str,
        price: float,
        atr: float | None,
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO signals
                    (run_id, symbol, candle_close_time, action, reason, price, atr)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, candle_close_time) DO NOTHING
                """,
                (run_id, symbol, candle_close_time, action, reason, price, atr),
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            row = connection.execute(
                "SELECT id FROM signals WHERE symbol = ? AND candle_close_time = ?",
                (symbol, candle_close_time),
            ).fetchone()
            return int(row["id"])

    def record_day_start(self, date: str, mode: str, equity: float) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO day_start (date, mode, equity) VALUES (?, ?, ?)
                ON CONFLICT(date, mode) DO NOTHING
                """,
                (date, mode, equity),
            )

    def get_day_start(self, date: str, mode: str) -> float | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT equity FROM day_start WHERE date = ? AND mode = ?",
                (date, mode),
            ).fetchone()
        return float(row["equity"]) if row else None

    def record_position(
        self,
        signal_id: int,
        symbol: str,
        mode: str,
        state: str,
        qty: float,
        entry_price: float,
        stop_price: float,
        target_price: float,
        exit_price: float | None = None,
        pnl: float = 0.0,
        opened_at: str = "",
        closed_at: str | None = None,
        client_order_id: str | None = None,
        entry_order_id: str | None = None,
        oco_order_id: str | None = None,
        take_profit_order_id: str | None = None,
        stop_loss_order_id: str | None = None,
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO positions (
                    signal_id, symbol, mode, state, qty, entry_price,
                    stop_price, target_price, exit_price, pnl, opened_at, closed_at,
                    client_order_id, entry_order_id, oco_order_id,
                    take_profit_order_id, stop_loss_order_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(signal_id) DO UPDATE SET
                    state=excluded.state,
                    qty=excluded.qty,
                    entry_price=excluded.entry_price,
                    stop_price=excluded.stop_price,
                    target_price=excluded.target_price,
                    exit_price=excluded.exit_price,
                    pnl=excluded.pnl,
                    closed_at=excluded.closed_at,
                    client_order_id=COALESCE(excluded.client_order_id, positions.client_order_id),
                    entry_order_id=COALESCE(excluded.entry_order_id, positions.entry_order_id),
                    oco_order_id=COALESCE(excluded.oco_order_id, positions.oco_order_id),
                    take_profit_order_id=COALESCE(excluded.take_profit_order_id, positions.take_profit_order_id),
                    stop_loss_order_id=COALESCE(excluded.stop_loss_order_id, positions.stop_loss_order_id)
                """,
                (
                    signal_id, symbol, mode, state, qty, entry_price,
                    stop_price, target_price, exit_price, pnl, opened_at, closed_at,
                    client_order_id, entry_order_id, oco_order_id,
                    take_profit_order_id, stop_loss_order_id,
                ),
            )
            if cursor.lastrowid:
                row = connection.execute(
                    "SELECT id FROM positions WHERE signal_id = ?", (signal_id,)
                ).fetchone()
                return int(row["id"])
            return int(cursor.lastrowid or 0)

    def record_order(
        self,
        position_id: int,
        client_order_id: str,
        binance_id: str,
        order_type: str,
        status: str,
        qty: float,
        price: float,
        fee: float,
        created_at: str,
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO orders (
                    position_id, client_order_id, binance_id, type, status,
                    qty, price, fee, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(client_order_id) DO NOTHING
                """,
                (
                    position_id, client_order_id, binance_id, order_type, status,
                    qty, price, fee, created_at,
                ),
            )
            return int(cursor.lastrowid)

    def open_positions(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM positions
                WHERE state IN ('PENDING', 'OPEN', 'PROTECTED', 'UNKNOWN')
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def position_for_signal(self, signal_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM positions WHERE signal_id = ?",
                (signal_id,),
            ).fetchone()
        return dict(row) if row else None

    def update_order(
        self,
        client_order_id: str,
        status: str,
        *,
        position_id: int,
        binance_id: str = "",
        order_type: str = "MARKET_BUY",
        qty: float = 0.0,
        price: float = 0.0,
        fee: float = 0.0,
        created_at: str = "",
    ) -> int:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO orders (
                    position_id, client_order_id, binance_id, type, status,
                    qty, price, fee, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(client_order_id) DO UPDATE SET
                    position_id=excluded.position_id,
                    binance_id=excluded.binance_id,
                    type=excluded.type,
                    status=excluded.status,
                    qty=excluded.qty,
                    price=excluded.price,
                    fee=excluded.fee,
                    created_at=excluded.created_at
                """,
                (
                    position_id, client_order_id, binance_id, order_type, status,
                    qty, price, fee, created_at,
                ),
            )
            row = connection.execute(
                "SELECT id FROM orders WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        return int(row["id"])

    def list_positions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM positions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def paper_positions(self) -> list[dict[str, Any]]:
        return [
            row for row in self.list_positions(limit=10000)
            if row["mode"] == "paper"
        ]

    def paper_entry_fees(self) -> dict[int, float]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT position_id, SUM(fee) AS total_fee
                FROM orders
                WHERE type = 'MARKET_BUY'
                GROUP BY position_id
                """
            ).fetchall()
        return {
            int(row["position_id"]): float(row["total_fee"] or 0)
            for row in rows
        }

    def recent_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            runs = [dict(row) for row in rows]
            for run in runs:
                run["signals"] = [
                    dict(signal)
                    for signal in connection.execute(
                        "SELECT * FROM signals WHERE run_id = ? ORDER BY id",
                        (run["id"],),
                    ).fetchall()
                ]
        return runs

    def latest_run(self) -> dict[str, Any] | None:
        runs = self.recent_runs(limit=1)
        return runs[0] if runs else None

    def get_notification_state(self, key: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM notification_state WHERE key = ?",
                (key,),
            ).fetchone()
        return str(row["value"]) if row else None

    def set_notification_state(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO notification_state (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
