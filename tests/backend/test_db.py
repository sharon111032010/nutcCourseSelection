"""New-cache initialization and v4 persistence, using synthetic data only."""
import sqlite3

import pytest

from backend.db import CourseStore
from backend.app import app
from backend.init_db import initialize
from backend.services import course_service
from backend.services.course_service import CourseCacheService
from tests.backend.cache_helpers import new_store, seed, stage


@pytest.mark.parametrize("parts", [("new",), ("new", "nested", "data")])
def test_initialize_creates_missing_parents_and_supports_v4(tmp_path, parts):
    path = tmp_path.joinpath(*parts, "cache.db")
    assert not path.parent.exists()
    assert initialize(path) == path
    store = CourseStore(path)
    snapshot = seed(store)
    published = store.load_latest_snapshot("1151")
    assert published["snapshot_id"] == snapshot
    assert published["published_kind"] == "v4"
    assert published["courses"][0]["identity_scheme"] == "snapshot-v4"


def test_initialize_rejects_existing_file_without_changes(tmp_path):
    path = tmp_path / "cache.db"
    path.write_bytes(b"existing database")
    with pytest.raises(FileExistsError):
        initialize(path)
    assert path.read_bytes() == b"existing database"


def test_initialize_rejects_symlink_without_changes(tmp_path):
    source = tmp_path / "source.db"
    source.write_bytes(b"source database")
    path = tmp_path / "cache.db"
    path.symlink_to(source)
    with pytest.raises(FileExistsError):
        initialize(path)
    assert path.is_symlink()
    assert source.read_bytes() == b"source database"


def test_empty_and_no_implicit_creation(tmp_path):
    path = tmp_path / "cache.db"
    with pytest.raises(sqlite3.Error):
        CourseStore(path).list_semesters()
    assert not path.exists()
    store = new_store(path)
    assert store.list_semesters() == []
    assert store.load_latest_snapshot("1151") is None
    assert store.load_publication("1151") is None


def test_empty_api_and_invalid_schema_fail_closed(tmp_path, monkeypatch):
    path = tmp_path / "cache.db"
    service = CourseCacheService(CourseStore(path), lambda **_: pytest.fail("unexpected network"))
    monkeypatch.setattr(course_service, "_default_service", service)
    client = app.test_client()
    service.startup()
    assert client.get("/api/semesters").status_code == 503
    assert client.get("/api/courses?semester=1151").status_code == 503
    assert not path.exists()
    initialize(path)
    assert client.get("/api/semesters").json == {"options": []}
    for endpoint in ("courses", "status", "publication"):
        response = client.get(f"/api/{endpoint}?semester=1151")
        assert response.status_code == 404
        assert response.headers["Cache-Control"] == "no-store"
    assert client.post("/api/refresh").status_code == 403
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE cache_recovery_log")
    assert client.get("/api/semesters").status_code == 503
    assert client.get("/api/publication?semester=1151").status_code == 503


def test_missing_observation_cannot_be_published(tmp_path):
    store = new_store(tmp_path / "cache.db")
    snapshot = stage(store)
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("DELETE FROM cache_offering_observations WHERE snapshot_id=?", (snapshot,))
    with pytest.raises(ValueError, match="observation"):
        store.publish("1151", snapshot, 0, "tester", "test", "time")
    assert store.load_latest_snapshot("1151") is None


def test_existing_and_protected_alias_rejected(tmp_path, monkeypatch):
    import backend.init_db as init
    protected = tmp_path / "original.db"
    protected.write_bytes(b"original")
    monkeypatch.setattr(init, "PROTECTED", (protected,))
    alias = tmp_path / "alias.db"
    alias.symlink_to(protected)
    with pytest.raises((FileExistsError, ValueError)):
        initialize(alias)
    with pytest.raises(ValueError):
        CourseStore(alias).list_semesters()
    assert protected.read_bytes() == b"original"
    missing = tmp_path / "missing"
    dangling = tmp_path / "dangling"
    dangling.symlink_to(missing)
    with pytest.raises(FileExistsError):
        initialize(dangling)
    assert not missing.exists()


def test_protected_missing_path_rejected_before_creating_parents(tmp_path, monkeypatch):
    import backend.init_db as init
    path = tmp_path / "missing" / "original.db"
    monkeypatch.setattr(init, "PROTECTED", (path,))
    with pytest.raises(ValueError, match="protected"):
        initialize(path)
    assert not path.parent.exists()


def test_initialization_failure_does_not_leave_valid_database(tmp_path, monkeypatch):
    import backend.init_db as init
    existing = tmp_path / "existing"
    existing.mkdir()
    sentinel = existing / "keep.txt"
    sentinel.write_bytes(b"keep")
    path = existing / "new" / "nested" / "cache.db"
    monkeypatch.setattr(init, "validate_schema", lambda conn: (_ for _ in ()).throw(ValueError("injected")))
    with pytest.raises(ValueError, match="injected"):
        init.initialize(path)
    assert not path.exists()
    assert path.parent.is_dir()
    assert sentinel.read_bytes() == b"keep"


def test_initialization_failure_does_not_delete_replacement(tmp_path, monkeypatch):
    import backend.init_db as init
    path = tmp_path / "cache.db"
    original = tmp_path / "original-created-file"

    def replace_then_fail(_conn):
        path.rename(original)
        path.write_bytes(b"replacement")
        raise ValueError("injected")

    monkeypatch.setattr(init, "validate_schema", replace_then_fail)
    with pytest.raises(ValueError, match="injected"):
        initialize(path)
    assert path.read_bytes() == b"replacement"
    assert original.exists()


@pytest.mark.parametrize("damage", ["legacy", "version", "missing_table", "bad_structure"])
def test_invalid_schema_rejected(tmp_path, damage):
    path = tmp_path / "cache.db"
    if damage == "legacy":
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE courses (semester TEXT)")
    else:
        initialize(path)
        with sqlite3.connect(path) as conn:
            if damage == "version":
                conn.execute("UPDATE cache_schema SET version=999")
            elif damage == "missing_table":
                conn.execute("DROP TABLE cache_observations")
            else:
                conn.execute("ALTER TABLE cache_snapshots ADD COLUMN unexpected TEXT")
    with pytest.raises((ValueError, sqlite3.Error)):
        CourseStore(path).list_semesters()


def test_stage_publish_rollback_and_isolation(tmp_path):
    store = new_store(tmp_path / "cache.db")
    a = stage(store, code="A")
    assert store.load_latest_snapshot("1151") is None
    assert store.publish("1151", a, 0, "tester", "first", "one") == 1
    b = stage(store, code="B", ccid=2)
    assert store.load_latest_snapshot("1151")["snapshot_id"] == a
    assert store.publish("1151", b, 1, "tester", "second", "two") == 2
    seed(store, "1021", "OTHER", 3)
    assert store.publish("1151", a, 2, "tester", "rollback", "three") == 3
    assert store.load_latest_snapshot("1151")["snapshot_id"] == a
    assert store.load_latest_snapshot("1021")["courses"][0]["course_id"] == "OTHER"
    assert store.load_publication("1151")["publication_version"] == 3
    with pytest.raises(ValueError, match="stale"):
        store.publish("1151", b, 2, "tester", "stale", "four")
    with store._connect_write_existing() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE cache_publications SET snapshot_id=? WHERE semester='1021'", (a,))
