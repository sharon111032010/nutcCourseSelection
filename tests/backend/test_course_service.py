"""course_service.py 的測試：用假爬蟲與假資料庫驅動整個刷新／還原流程。"""

import threading
import time

from backend.services import course_service as course_service_module
from backend.services.course_service import CourseCacheService
from tests.backend.helpers import make_raw_row


class FakeStore:
    """記錄所有存讀呼叫，讓測試能驗證 service 有沒有正確持久化。"""

    def __init__(self, snapshot=None):
        self.snapshot = snapshot
        self.saved = []
        self.failed_runs = []

    def load_latest_snapshot(self, semester):
        return self.snapshot

    def save_snapshot(self, semester, courses, duplicate_skipped, parse_error_count, finished_at):
        self.saved.append(
            {
                "semester": semester,
                "courses": courses,
                "duplicate_skipped": duplicate_skipped,
                "parse_error_count": parse_error_count,
                "finished_at": finished_at,
            }
        )

    def record_failed_run(self, semester, error, finished_at):
        self.failed_runs.append({"semester": semester, "error": error})


class FakeCrawler:
    def __init__(self, rows=None, exc=None, block_on=None):
        self._rows = rows or []
        self._exc = exc
        self._block_on = block_on

    def crawl_all(self, progress_callback=None):
        if self._block_on is not None:
            self._block_on.wait(timeout=5)
        if self._exc is not None:
            raise self._exc
        return list(self._rows)

    def fetch_semester_options(self):
        return [{"value": "1151", "label": "115(上)"}]


def make_service(store=None, crawler_for=None):
    """crawler_for(division) -> FakeCrawler；預設每個學制都回一門可解析的課。"""
    if crawler_for is None:
        def crawler_for(division):
            return FakeCrawler(rows=[make_raw_row(course_id=f"{division}-1")])

    def factory(sem=None, division=None):
        return crawler_for(division)

    return CourseCacheService(store=store if store is not None else FakeStore(), crawler_factory=factory)


def wait_for_status(service, statuses, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = service.get_state()
        if state["status"] in statuses:
            return state
        time.sleep(0.01)
    raise AssertionError(f"等待狀態 {statuses} 逾時，目前為 {service.get_state()['status']}")


class TestStartup:
    def test_seeds_from_store_without_crawling(self):
        snapshot = {
            "courses": [{"course_id": "C1", "parsed": {"parse_error": False}}],
            "count": 1,
            "duplicate_skipped": 5,
            "parse_error_count": 2,
            "updated_at": "2026-12-01T10:00:00+08:00",
        }

        def exploding_factory(sem=None, division=None):
            raise AssertionError("從資料庫還原成功時不應該觸發爬蟲")

        service = CourseCacheService(store=FakeStore(snapshot=snapshot), crawler_factory=exploding_factory)
        service.startup()

        state = service.get_state()
        assert state["status"] == "ready"
        assert state["courses"] == snapshot["courses"]
        # 快照的統計欄位也要整組還原（靠 **snapshot 展開），不能只還原 courses
        assert state["count"] == 1
        assert state["duplicate_skipped"] == 5
        assert state["parse_error_count"] == 2
        assert state["updated_at"] == snapshot["updated_at"]

    def test_crawls_when_store_empty(self):
        store = FakeStore(snapshot=None)
        service = make_service(store=store)

        service.startup()
        state = wait_for_status(service, {"ready", "error"})

        assert state["status"] == "ready"
        # day 與 night 各一門，course_id 不同 -> 不去重
        assert state["count"] == 2
        assert len(store.saved) == 1
        assert store.saved[0]["semester"] == state["semester"]


class TestRefreshAsync:
    def test_returns_false_while_loading(self):
        gate = threading.Event()
        service = make_service(crawler_for=lambda division: FakeCrawler(block_on=gate))

        assert service.refresh_async() is True
        assert service.get_state()["status"] == "loading"
        # 第二次呼叫在第一次還沒完成時必須被拒絕
        assert service.refresh_async() is False

        gate.set()
        state = wait_for_status(service, {"ready", "error"})
        assert state["status"] == "ready"

    def test_clears_courses_on_semester_switch(self):
        service = make_service()
        service.startup()
        wait_for_status(service, {"ready"})
        assert service.get_state()["count"] == 2

        gate = threading.Event()
        service._crawler_factory = lambda sem=None, division=None: FakeCrawler(block_on=gate)
        service.refresh_async(sem="1152")

        state = service.get_state()
        assert state["status"] == "loading"
        assert state["courses"] == []
        assert state["count"] == 0
        assert state["semester"] == "1152"
        gate.set()
        wait_for_status(service, {"ready"})


class TestFailureHandling:
    def test_all_divisions_failed_sets_error(self):
        store = FakeStore()
        service = make_service(
            store=store,
            crawler_for=lambda division: FakeCrawler(exc=ValueError("semester not found")),
        )

        service.refresh_async()
        state = wait_for_status(service, {"error"})

        assert "1151" in state["error"]
        assert len(store.failed_runs) == 1
        assert store.saved == []

    def test_one_division_failure_still_succeeds(self):
        def crawler_for(division):
            if division == "night":
                return FakeCrawler(exc=RuntimeError("boom"))
            return FakeCrawler(rows=[make_raw_row(course_id="day-1")])

        service = make_service(crawler_for=crawler_for)
        service.refresh_async()
        state = wait_for_status(service, {"ready"})

        assert state["count"] == 1
        assert state["courses"][0]["division"] == "day"

    def test_duplicate_course_ids_are_skipped(self):
        def crawler_for(division):
            # 每個學制都帶一門同一個 course_id 的課，只有第一個會留下
            return FakeCrawler(rows=[make_raw_row(course_id="DUP"), make_raw_row(course_id=f"{division}-unique")])

        service = make_service(crawler_for=crawler_for)
        service.refresh_async()
        state = wait_for_status(service, {"ready"})

        ids = sorted(c["course_id"] for c in state["courses"])
        assert ids == ["DUP", "day-unique", "night-unique"]
        assert state["duplicate_skipped"] == 1


class TestParseErrorCounting:
    def test_parse_error_counted_once_and_duplicates_not_counted(self):
        # 時間寫法無法解析的課（parse_error）要被計數；被去重跳過的重複列
        # （night 的 BAD）在計數前就 continue，即使也是 parse_error 也不計入——
        # 這條「去重與計數的交互」就是本測試要鎖住的行為。
        bad_row = make_raw_row(course_id="BAD", time_raw="星期一中午時間 (0000)")

        def crawler_for(division):
            return FakeCrawler(rows=[bad_row, make_raw_row(course_id="GOOD")])

        service = make_service(crawler_for=crawler_for)
        service.refresh_async()
        state = wait_for_status(service, {"ready"})

        assert state["parse_error_count"] == 1  # 只有 day 的 BAD 被計入
        assert state["duplicate_skipped"] == 2  # night 的 BAD、GOOD 都是重複列，被去重跳過
        assert state["count"] == 2  # BAD 有 parse_error 但仍留在清單裡
        assert service._store.saved[0]["parse_error_count"] == 1


class TestModuleWrappers:
    """app.py 完全依賴模組底部的包裝函式，這裡驗證它們確實委派到
    預設 instance，且簽名與 app.py 的呼叫方式一致。"""

    def test_wrappers_delegate_to_default_service(self, monkeypatch):
        class StubService:
            def __init__(self):
                self.calls = []

            def get_state(self):
                self.calls.append("get_state")
                return {"status": "ready"}

            def get_semester_options(self):
                self.calls.append("get_semester_options")
                return [{"value": "1151", "label": "115(上)"}]

            def refresh_async(self, sem=None):
                self.calls.append(("refresh_async", sem))
                return sem != "1152"

            def startup(self):
                self.calls.append("startup")

        stub = StubService()
        monkeypatch.setattr(course_service_module, "_default_service", stub)

        # 以下呼叫方式與 backend/app.py 的實際用法一致
        assert course_service_module.get_state() == {"status": "ready"}
        assert course_service_module.get_semester_options() == [{"value": "1151", "label": "115(上)"}]
        assert course_service_module.refresh_async() is True
        assert course_service_module.refresh_async(sem="1152") is False
        course_service_module.startup()

        assert stub.calls == [
            "get_state",
            "get_semester_options",
            ("refresh_async", None),
            ("refresh_async", "1152"),
            "startup",
        ]


class TestSemesterOptions:
    def test_cached_after_first_fetch(self):
        calls = []
        crawler = FakeCrawler()

        def factory(sem=None, division=None):
            calls.append(sem)
            return crawler

        service = CourseCacheService(store=FakeStore(), crawler_factory=factory)

        first = service.get_semester_options()
        second = service.get_semester_options()

        assert first == second == [{"value": "1151", "label": "115(上)"}]
        assert len(calls) == 1  # 第二次命中快取，不再產生爬蟲

    def test_fetch_failure_returns_empty(self):
        class BrokenCrawler(FakeCrawler):
            def fetch_semester_options(self):
                raise RuntimeError("boom")

        service = CourseCacheService(
            store=FakeStore(), crawler_factory=lambda sem=None, division=None: BrokenCrawler()
        )
        assert service.get_semester_options() == []
