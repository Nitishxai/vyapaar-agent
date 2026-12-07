import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

CURRENT_SCHEMA_VERSION = 6
MAX_SAFE_PAISE = 9_007_199_254_740_991


def price_to_paise(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("price must be numeric, not boolean")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError("price must be a valid finite decimal number") from error
    if not dec.is_finite() or dec < 0:
        raise ValueError("price must be a finite non-negative number")
    if dec.as_tuple().exponent < -2:
        raise ValueError("unit_price must have at most two decimal places")
    paise = int((dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if paise > MAX_SAFE_PAISE:
        raise ValueError("price exceeds maximum safe integer paise")
    return paise


def paise_to_rupees_float(paise: int) -> float:
    return float(Decimal(paise) / Decimal(100))


def _legacy_real_to_paise(value: object) -> int:
    dec = Decimal(str(value))
    if not dec.is_finite() or dec < 0:
        raise ValueError(f"Invalid legacy unit_price {value!r}")
    paise = int((dec * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if paise > MAX_SAFE_PAISE:
        raise ValueError(f"Legacy unit_price exceeds safe range: {value!r}")
    return paise


def _migrate_to_v1(connection: sqlite3.Connection) -> None:
    has_products = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'products'"
    ).fetchone()
    if has_products is None:
        connection.execute(
            """
            CREATE TABLE products (
                product_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                sku TEXT NOT NULL COLLATE NOCASE UNIQUE,
                unit_price REAL NOT NULL CHECK (unit_price >= 0),
                price_paise INTEGER NOT NULL CHECK (price_paise >= 0),
                stock_quantity INTEGER NOT NULL CHECK (stock_quantity >= 0),
                low_stock_threshold INTEGER NOT NULL DEFAULT 0
                    CHECK (low_stock_threshold >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
    else:
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(products)").fetchall()
        }
        if "price_paise" not in columns:
            connection.execute(
                "ALTER TABLE products ADD COLUMN price_paise INTEGER CHECK (price_paise >= 0)"
            )
        missing_rows = connection.execute(
            "SELECT product_id, unit_price FROM products WHERE price_paise IS NULL"
        ).fetchall()
        for row in missing_rows:
            paise = _legacy_real_to_paise(row["unit_price"])
            connection.execute(
                "UPDATE products SET price_paise = ? WHERE product_id = ?",
                (paise, int(row["product_id"])),
            )

    connection.execute("PRAGMA user_version = 1")


def _migrate_to_v2(connection: sqlite3.Connection) -> None:
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(products)").fetchall()
    }
    if "unit" not in columns:
        connection.execute(
            "ALTER TABLE products ADD COLUMN unit TEXT NOT NULL DEFAULT 'piece'"
        )
    if "aliases_json" not in columns:
        connection.execute(
            "ALTER TABLE products ADD COLUMN aliases_json TEXT NOT NULL DEFAULT '[]'"
        )
    if "is_active" not in columns:
        connection.execute(
            "ALTER TABLE products ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
        )
    connection.execute("PRAGMA user_version = 2")


def _migrate_to_v3(connection: sqlite3.Connection) -> None:
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(products)").fetchall()
    }
    if "category" not in columns:
        connection.execute(
            "ALTER TABLE products ADD COLUMN category TEXT NOT NULL DEFAULT 'general'"
        )
    connection.execute("PRAGMA user_version = 3")



def _migrate_to_v4(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_runs (
            run_id TEXT PRIMARY KEY,
            correlation_id TEXT NOT NULL UNIQUE,
            trigger_source TEXT NOT NULL,
            operation_name TEXT NOT NULL,
            actor_type TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
            error_code TEXT,
            error_summary TEXT,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_steps (
            step_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
            step_seq INTEGER NOT NULL CHECK (step_seq > 0),
            step_name TEXT NOT NULL,
            component TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
            summary_json TEXT NOT NULL DEFAULT '{}',
            error_code TEXT,
            error_summary TEXT,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
            UNIQUE (run_id, step_seq)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS stream_events (
            event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            run_id TEXT REFERENCES agent_runs(run_id) ON DELETE SET NULL,
            step_id INTEGER REFERENCES agent_steps(step_id) ON DELETE SET NULL,
            entity_type TEXT,
            entity_id TEXT,
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_runs_started_at ON agent_runs (started_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_steps_run_seq ON agent_steps (run_id, step_seq)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_stream_events_type ON stream_events (event_type, event_seq)"
    )
    connection.execute("PRAGMA user_version = 4")



def _migrate_to_v5(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS supplier_reorders (
            reorder_id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(product_id) ON DELETE RESTRICT,
            product_name_snapshot TEXT NOT NULL,
            sku_snapshot TEXT NOT NULL,
            supplier_name TEXT NOT NULL,
            current_stock_snapshot INTEGER NOT NULL CHECK (current_stock_snapshot >= 0),
            low_stock_threshold_snapshot INTEGER NOT NULL CHECK (low_stock_threshold_snapshot >= 0),
            recommended_qty INTEGER NOT NULL CHECK (recommended_qty > 0),
            estimated_unit_cost_paise INTEGER NOT NULL
                CHECK (estimated_unit_cost_paise >= 0 AND estimated_unit_cost_paise <= 9007199254740991),
            estimated_total_paise INTEGER NOT NULL
                CHECK (estimated_total_paise >= 0 AND estimated_total_paise <= 9007199254740991),
            status TEXT NOT NULL CHECK (status IN ('pending_approval', 'approved', 'rejected', 'expired')),
            idempotency_key TEXT NOT NULL UNIQUE,
            notes TEXT NOT NULL DEFAULT '',
            expires_at TEXT NOT NULL,
            decided_by TEXT,
            decision_note TEXT,
            decided_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_reorders_status ON supplier_reorders (status, created_at DESC)"
    )
    connection.execute("PRAGMA user_version = 5")


def _migrate_to_v6(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS udhaar_customers (
            customer_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            phone TEXT NOT NULL DEFAULT '',
            credit_limit_paise INTEGER NOT NULL DEFAULT 0
                CHECK (credit_limit_paise >= 0 AND credit_limit_paise <= 9007199254740991),
            outstanding_paise INTEGER NOT NULL DEFAULT 0
                CHECK (outstanding_paise >= 0 AND outstanding_paise <= 9007199254740991),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS udhaar_ledger_entries (
            entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL REFERENCES udhaar_customers(customer_id) ON DELETE RESTRICT,
            order_id INTEGER REFERENCES orders(order_id) ON DELETE RESTRICT,
            entry_type TEXT NOT NULL CHECK (entry_type IN ('debit', 'repayment', 'adjustment')),
            amount_paise INTEGER NOT NULL
                CHECK (amount_paise > 0 AND amount_paise <= 9007199254740991),
            balance_after_paise INTEGER NOT NULL
                CHECK (balance_after_paise >= 0 AND balance_after_paise <= 9007199254740991),
            due_date TEXT,
            repayment_method TEXT,
            status TEXT NOT NULL CHECK (status IN ('open', 'settled', 'reconciled')),
            idempotency_key TEXT NOT NULL UNIQUE,
            approved_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_udhaar_entries_customer ON udhaar_ledger_entries (customer_id, created_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_udhaar_entries_order ON udhaar_ledger_entries (order_id)"
    )
    connection.execute("PRAGMA user_version = 6")


def run_migrations(database_path: str | Path) -> int:
    db_path = Path(database_path).expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            current_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if current_version < 1:
                _migrate_to_v1(connection)
                current_version = 1
            if current_version < 2:
                _migrate_to_v2(connection)
                current_version = 2
            if current_version < 3:
                _migrate_to_v3(connection)
                current_version = 3
            if current_version < 4:
                _migrate_to_v4(connection)
                current_version = 4
            if current_version < 5:
                _migrate_to_v5(connection)
                current_version = 5
            if current_version < 6:
                _migrate_to_v6(connection)
                current_version = 6

            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise sqlite3.DatabaseError(f"SQLite integrity check failed: {integrity}")
            fk_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
            if fk_errors:
                raise sqlite3.DatabaseError(
                    f"SQLite foreign key check failed with {len(fk_errors)} violation(s)"
                )
        return current_version
    finally:
        connection.close()


def verify_database_integrity(database_path: str | Path) -> dict[str, object]:
    db_path = Path(database_path).expanduser().resolve()
    connection = sqlite3.connect(db_path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    try:
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        fk_errors = [
            dict(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()
        ]
        user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        fk_enabled = int(connection.execute("PRAGMA foreign_keys").fetchone()[0])
        return {
            "integrity_check": integrity,
            "foreign_key_errors": fk_errors,
            "user_version": user_version,
            "foreign_keys_enabled": fk_enabled == 1,
        }
    finally:
        connection.close()
