from fastapi.testclient import TestClient

import app.config as config
import app.main as main_module


def test_vercel_upload_dir_uses_temporary_storage(monkeypatch):
    monkeypatch.delenv("UPLOAD_DIR", raising=False)
    monkeypatch.setenv("VERCEL", "1")

    assert config._upload_dir() == config.Path(config.tempfile.gettempdir()) / "fileaway-uploads"


def test_vercel_lifespan_does_not_start_cleanup(test_environment, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")

    def unexpected_cleanup():
        raise AssertionError("Cleanup must not run on a function startup")

    monkeypatch.setattr(main_module, "run_cleanup", unexpected_cleanup)

    with TestClient(main_module.app) as client:
        assert client.get("/").status_code == 200
        assert not main_module.scheduler.running
