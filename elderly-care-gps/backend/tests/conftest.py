import os
import tempfile
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

# Configure test environment before importing app modules
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["SEED_DEMO_USERS"] = "true"
os.environ["SECRET_KEY"] = "test-secret-key-at-least-32-characters-long"

from app.core.config import get_settings  # noqa: E402
from app.database.session import Base, create_db_engine, get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.auth_service import seed_demo_users  # noqa: E402


@pytest.fixture()
def test_db_path() -> Generator[str, None, None]:
    fd, path = tempfile.mkstemp(prefix="gps_test_", suffix=".db")
    os.close(fd)
    yield path
    for suffix in ("", "-wal", "-shm"):
        p = path + suffix
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


@pytest.fixture()
def client(test_db_path: str, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, None, None]:
    get_settings.cache_clear()
    db_url = f"sqlite:///{test_db_path}"
    test_engine = create_db_engine(db_url)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine, future=True)

    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()
    try:
        seed_demo_users(db)
    finally:
        db.close()

    # Patch SessionLocal used in WS handler and main lifespan
    import app.api.v1.ws as ws_mod
    import app.main as main_mod

    monkeypatch.setattr(ws_mod, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(main_mod, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(main_mod, "engine", test_engine)

    app = create_app()

    def override_get_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as c:
        yield c

    test_engine.dispose()


def login_as(client: TestClient, username: str, password: str) -> str:
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]
