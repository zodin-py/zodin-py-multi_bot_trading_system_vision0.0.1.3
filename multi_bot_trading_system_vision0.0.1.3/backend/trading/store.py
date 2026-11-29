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
                    mode TEXT NOT NULL DEFAULT 'paper',
                    symbol TEXT,
                    candle_close_time INTEGER,
                    action TEXT,
                    reason TEXT,
                    price REAL,
                    atr REAL,
                    final_action TEXT,
                    final_reason TEXT,
                    UNIQUE(mode, symbol, candle_close_time)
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
                    stop_loss_order_id TEXT,
                    close_reason TEXT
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
            if "close_reason" not in position_columns:
                connection.execute("ALTER TABLE positions ADD COLUMN close_reason TEXT")

            signal_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(signals)").fetchall()
            }
            if "mode" not in signal_columns:
                connection.execute("ALTER TABLE signals RENAME TO signals_legacy")
                connection.execute("""
                    CREATE TABLE signals (
                        id INTEGER PRIMARY KEY,
                        run_id INTEGER,
                        mode TEXT NOT NULL DEFAULT 'paper',
                        symbol TEXT,
                        candle_close_time INTEGER,
                        action TEXT,
                        reason TEXT,
                        price REAL,
                        atr REAL,
                        final_action TEXT,
                        final_reason TEXT,
                        UNIQUE(mode, symbol, candle_close_time)
                    )
                """)
                final_action = (
                    "COALESCE(final_action, action)"
                    if "final_action" in signal_columns
                    else "action"
                )
                final_reason = (
                    "COALESCE(final_reason, reason)"
                    if "final_reason" in signal_columns
                    else "reason"
                )
                connection.execute(f"""
                    INSERT INTO signals (
                        id, run_id, mode, symbol, candle_close_time, action, reason,
                        price, atr, final_action, final_reason
                    )
                    SELECT id, run_id, 'paper', symbol, candle_close_time, action, reason,
                        price, atr, {final_action}, {final_reason}
                    FROM signals_legacy
                """)
                connection.execute("DROP TABLE signals_legacy")
                signal_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(signals)").fetchall()
                }
            for name in ("final_action", "final_reason"):
                if name not in signal_columns:
                    connection.execute(f"ALTER TABLE signals ADD COLUMN {name} TEXT")

            connection.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_position_per_symbol_mode
                ON positions (mode, symbol)
                WHERE state IN ('PENDING', 'OPEN', 'PROTECTED', 'UNKNOWN')
            """)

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
        mode: str = "paper",
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO signals
                    (run_id, mode, symbol, candle_close_time, action, reason, price, atr,
                     final_action, final_reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mode, symbol, candle_close_time) DO NOTHING
                """,
                (run_id, mode, symbol, candle_close_time, action, reason, price, atr, action, reason),
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            row = connection.execute(
                "SELECT id FROM signals WHERE mode = ? AND symbol = ? AND candle_close_time = ?",
                (mode, symbol, candle_close_time),
            ).fetchone()
            return int(row["id"])

    def finalize_signal(self, signal_id: int, action: str, reason: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE signals SET final_action = ?, final_reason = ? WHERE id = ?",
                (action, reason, signal_id),
            )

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
        close_reason: str | None = None,
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO positions (
                    signal_id, symbol, mode, state, qty, entry_price,
                    stop_price, target_price, exit_price, pnl, opened_at, closed_at,
                    client_order_id, entry_order_id, oco_order_id,
                    take_profit_order_id, stop_loss_order_id, close_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    stop_loss_order_id=COALESCE(excluded.stop_loss_order_id, positions.stop_loss_order_id),
                    close_reason=COALESCE(excluded.close_reason, positions.close_reason)
                """,
                (
                    signal_id, symbol, mode, state, qty, entry_price,
                    stop_price, target_price, exit_price, pnl, opened_at, closed_at,
                    client_order_id, entry_order_id, oco_order_id,
                    take_profit_order_id, stop_loss_order_id, close_reason,
                ),
            )
            if cursor.lastrowid:
                row = connection.execute(
                    "SELECT id FROM positions WHERE signal_id = ?", (signal_id,)
                ).fetchone()
                return int(row["id"])
            return int(cursor.lastrowid or 0)

    def reserve_position(
        self,
        signal_id: int,
        symbol: str,
        mode: str,
        entry_price: float,
        stop_price: float,
        target_price: float,
        opened_at: str,
        client_order_id: str,
    ) -> int | None:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO positions (
                    signal_id, symbol, mode, state, qty, entry_price,
                    stop_price, target_price, opened_at, client_order_id
                ) VALUES (?, ?, ?, 'PENDING', 0, ?, ?, ?, ?, ?)
                ON CONFLICT(signal_id) DO NOTHING
                """,
                (
                    signal_id,
                    symbol,
                    mode,
                    entry_price,
                    stop_price,
                    target_price,
                    opened_at,
                    client_order_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            return int(cursor.lastrowid)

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

    def open_positions(self, mode: str | None = None) -> list[dict[str, Any]]:
        query = """
            SELECT * FROM positions
            WHERE state IN ('PENDING', 'OPEN', 'PROTECTED', 'UNKNOWN')
        """
        params: tuple[str, ...] = ()
        if mode is not None:
            query += " AND mode = ?"
            params = (mode,)
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def has_open_position(self, symbol: str, mode: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM positions
                WHERE symbol = ? AND mode = ?
                    AND state IN ('PENDING', 'OPEN', 'PROTECTED', 'UNKNOWN')
                LIMIT 1
                """,
                (symbol, mode),
            ).fetchone()
        return row is not None

    def last_stop_loss_close(self, symbol: str, mode: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT closed_at FROM positions
                WHERE symbol = ? AND mode = ? AND state = 'CLOSED'
                    AND close_reason = 'STOP_LOSS' AND closed_at IS NOT NULL
                ORDER BY id DESC LIMIT 1
                """,
                (symbol, mode),
            ).fetchone()
        return str(row["closed_at"]) if row else None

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
