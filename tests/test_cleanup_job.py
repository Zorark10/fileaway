from unittest.mock import Mock

import pytest

from app import cleanup_job, main


@pytest.mark.parametrize("result,code", [
    ({"expired_removed": 1, "expired_failed": 0}, 0),
    ({"busy": True}, 1),
    ({"error": 1, "failure": "private database error"}, 1),
])
def test_job(monkeypatch, capsys, result, code):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example.invalid/db")
    monkeypatch.setenv("STORAGE_BACKEND", "b2")
    monkeypatch.setenv("B2_UPLOAD_PREFIX", "uploads/")
    monkeypatch.setenv("ORPHAN_GRACE_SECONDS", "3600")
    monkeypatch.setenv("UPLOAD_SIGNING_SECRET", "test")
    monkeypatch.setattr(cleanup_job.logging, "disable", Mock())
    monkeypatch.setattr(main, "run_cleanup", lambda: result)
    assert cleanup_job.main() == code
    assert "private" not in capsys.readouterr().out


def test_job_requires_explicit_prefix(monkeypatch):
    monkeypatch.delenv("B2_UPLOAD_PREFIX", raising=False)
    cleanup = Mock()
    monkeypatch.setattr(main, "run_cleanup", cleanup)
    assert cleanup_job.main() == 1
    cleanup.assert_not_called()


def test_other_worker_holds_lock(monkeypatch):
    db, lock = Mock(), Mock()
    db.get_bind.return_value.dialect.name = "postgresql"
    lock.scalar.return_value = False
    monkeypatch.setattr(main, "SessionLocal", Mock(side_effect=[db, lock]))
    assert main.run_cleanup()["busy"]
    db.query.assert_not_called()
    lock.close.assert_called_once()
    db.close.assert_called_once()
    assert not main._CLEANUP_LOCK.locked()
