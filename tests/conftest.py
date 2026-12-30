"""Shared test setup. Every test gets its own empty data folder, so real data is never touched."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import storage  # noqa: E402


@pytest.fixture
def store(tmp_path, monkeypatch):
    """storage module pointed at a fresh temporary folder."""
    data = tmp_path / "data"
    monkeypatch.setattr(storage, "DATA_DIR", str(data))
    monkeypatch.setattr(storage, "DB_FILE", str(data / "outreach.db"))
    monkeypatch.setattr(storage, "ARCHIVE_DIR", str(data / "archive"))
    monkeypatch.setattr(storage, "_ready_for", None)
    return storage


def lead(n: int, **extra) -> dict:
    """A made-up lead (example.com addresses only)."""
    row = {c: "" for c in storage.COLUMNS}
    row.update(id=n, company=f"Test Roofing {n}", website=f"https://roof{n}.example.com",
               email=f"owner{n}@example.com", status="new", need_score="")
    row.update(extra)
    return row
