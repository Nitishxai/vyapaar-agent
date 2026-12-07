from pathlib import Path
import pytest
from nitrostack.core.di import DIContainer


@pytest.fixture(autouse=True)
def isolate_test_database_and_di(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prevent any test from accidentally writing to data/inventory.sqlite3 or leaking DI singletons."""
    DIContainer.get_instance()._instances.clear()
    monkeypatch.setenv(
        "VYAPAAR_INVENTORY_DB_PATH",
        str(tmp_path / "isolated_inventory.sqlite3"),
    )
    yield
    DIContainer.get_instance()._instances.clear()
