import hashlib
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.system.migrations import run_migrations, verify_database_integrity


class DatabaseAdminError(RuntimeError):
    pass


def backup_database(source_path: str | Path, backup_path: str | Path) -> dict[str, object]:
    src_path = Path(source_path).expanduser().resolve()
    dst_path = Path(backup_path).expanduser().resolve()
    if not src_path.exists():
        raise DatabaseAdminError(f"Source database does not exist: {src_path}")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=5)
    dst_conn = sqlite3.connect(dst_path, timeout=5)
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    digest = hashlib.sha256(dst_path.read_bytes()).hexdigest()
    return {
        "backup_path": str(dst_path),
        "size_bytes": dst_path.stat().st_size,
        "sha256": digest,
    }


def restore_database(backup_path: str | Path, target_path: str | Path) -> dict[str, object]:
    src_path = Path(backup_path).expanduser().resolve()
    dst_path = Path(target_path).expanduser().resolve()
    if not src_path.exists():
        raise DatabaseAdminError(f"Backup database does not exist: {src_path}")
    check = verify_database_integrity(src_path)
    if check["integrity_check"] != "ok" or check["foreign_key_errors"]:
        raise DatabaseAdminError("Backup database failed integrity or foreign-key check.")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=5)
    dst_conn = sqlite3.connect(dst_path, timeout=5)
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return verify_database_integrity(dst_path)


def seed_development_data(database_path: str | Path) -> list[str]:
    repo = ProductRepository(database_path)
    existing_skus = {p.sku.upper() for p in repo.list_products()}
    demo_products = [
        ProductCreateInput(
            name="chawal", sku="DEMO-RICE-1", unit_price=60.0, stock_quantity=25, low_stock_threshold=5
        ),
        ProductCreateInput(
            name="Tea", sku="DEMO-TEA-1", unit_price=125.50, stock_quantity=15, low_stock_threshold=3
        ),
        ProductCreateInput(
            name="Maggi", sku="DEMO-MAGGI-1", unit_price=14.0, stock_quantity=30, low_stock_threshold=5
        ),
        ProductCreateInput(
            name="Sugar", sku="DEMO-SUGAR-1", unit_price=45.0, stock_quantity=2, low_stock_threshold=4
        ),
    ]
    created: list[str] = []
    for item in demo_products:
        if item.sku not in existing_skus:
            repo.create(item)
            created.append(item.sku)
    return created


def reset_development_database(
    database_path: str | Path,
    *,
    allow_reset: bool = False,
    backup_dir: str | Path | None = None,
) -> dict[str, object]:
    if os.environ.get("VYAPAAR_ENV", "development").strip().lower() == "production":
        raise DatabaseAdminError("Database reset is forbidden in production mode.")
    if not allow_reset or os.environ.get("VYAPAAR_ALLOW_DB_RESET", "").strip().lower() != "true":
        raise DatabaseAdminError(
            "Explicit allow_reset=True and VYAPAAR_ALLOW_DB_RESET=true are required."
        )
    db_path = Path(database_path).expanduser().resolve()
    backup_info: dict[str, object] | None = None
    if db_path.exists():
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target_backup_dir = (
            Path(backup_dir).expanduser().resolve()
            if backup_dir is not None
            else db_path.parent / "backups"
        )
        backup_info = backup_database(db_path, target_backup_dir / f"{db_path.stem}.{ts}.bak.sqlite3")
        db_path.unlink()
    version = run_migrations(db_path)
    seeded = seed_development_data(db_path)
    return {
        "schema_version": version,
        "seeded_skus": seeded,
        "backup": backup_info,
    }
