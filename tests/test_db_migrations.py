"""Migration discovery: an empty migrations folder is a clear error, not an index failure."""
from __future__ import annotations

from pathlib import Path

import pytest

from aiwm.persistence import db
from aiwm.persistence.db import PersistenceError


def test_open_db_without_migrations_raises_persistence_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "migrations"
    empty.mkdir()
    monkeypatch.setattr(db, "MIGRATIONS_DIR", empty)
    with pytest.raises(PersistenceError, match="no schema migrations"):
        db.open_db(tmp_path / "aiwm.db")
