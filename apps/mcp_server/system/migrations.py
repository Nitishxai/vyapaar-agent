import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

CURRENT_SCHEMA_VERSION = 3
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
