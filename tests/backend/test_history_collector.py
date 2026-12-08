"""歷史課程收集器的離線測試；所有 HTTP 回應均由 fake session 提供。"""

from html import escape

import pytest
import requests

from backend import config, history_collector
from backend.history_collector import CollectionError, HistoryCrawler, RateLimit


SEM = "1151"
HEADINGS = [
    "#", "課程代碼", "開課班級", "課程", "組別", "上課時間/教室", "修別",
    "時數 / 學分", "選課人數", "上課教師", "人數限制", "開放外系", "執行",
]


def course_row(course_id="C0001", class_name="通識四1", subject="計算導論",
               ccid=12345, time="星期二第３～４節 (2703)"):
    cells = [
        "1", course_id, class_name, subject, "A", time, "選", "3 / 3", "50",
        "王小明", "40 ~ 60", "否",
    ]
    action = f'<a onclick="course_detail({ccid})">詳細</a>' if ccid is not None else ""
    return "<tr>" + "".join(f"<td>{escape(value)}</td>" for value in cells) + f"<td>{action}</td></tr>"


def list_html(rows=None, total=1, options=(SEM,), detail_terms=(SEM,), next_href=None):
    if rows is None:
        rows = [course_row()]
    options_html = "".join(f'<option value="{term}">{term}</option>' for term in options)
    detail_html = "".join(f'<script>course_details.aspx?sem={term}</script>' for term in detail_terms)
    headings = "".join(f"<th>{name}</th>" for name in HEADINGS)
    next_link = f'<a href="{escape(next_href, quote=True)}">下一頁</a>' if next_href else ""
    return (
        f'<select id="sem">{options_html}</select>{detail_html}'
        f'<div class="list_info">共有 {total} 門課程</div>'
        f'<table class="grid_view"><tr>{headings}</tr>{"".join(rows)}</table>'
        f'<div class="page">{next_link}</div>'
    )


class FakeResponse:
    def __init__(self, text="", status=200):
        self.text = text
        self.status_code = status
        self.encoding = None


class FakeSession:
    def __init__(self):
        self.headers = {}
        self.routes = {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        assert url in self.routes, f"unexpected request: {url}"
        outcomes = self.routes[url]
        assert outcomes, f"unexpected repeated request: {url}"
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def add(self, url, *outcomes):
        self.routes[url] = [
            FakeResponse(item) if isinstance(item, str) else item for item in outcomes
        ]


def test_captcha_stops_without_retry(monkeypatch):
    session = FakeSession()
    session.add("https://example.test", "<html>請輸入驗證碼</html>")
    monkeypatch.setattr(history_collector.requests, "Session", lambda: session)
    crawler = HistoryCrawler("1131", limiter=FakeLimiter())
    with pytest.raises(CollectionError, match="網站要求驗證") as exc:
        crawler._get("https://example.test")
    assert exc.value.status == "http_error"
    assert len(session.calls) == 1


class FakeLimiter:
    def __init__(self):
        self.calls = 0

    def wait(self):
        self.calls += 1


@pytest.fixture
def setup_crawler(monkeypatch):
    session = FakeSession()
    limiter = FakeLimiter()
    monkeypatch.setattr(history_collector.requests, "Session", lambda: session)

    def make(sem=SEM, **kwargs):
        return HistoryCrawler(sem, limiter=limiter, **kwargs)

    return make, session, limiter


def list_url(division="day", sem=SEM):
    return config.course_list_url(sem, stype="ge", division=division)


def detail_url(ccid=12345, sem=SEM):
    return config.course_detail_url(sem, ccid)


def assert_collection_error(status, match, call):
    with pytest.raises(CollectionError, match=match) as exc:
        call()
    assert exc.value.status == status


@pytest.mark.parametrize(("sem", "detail"), [("1151", "115 年（上）"), ("1152", "115 年 (下)")])
def test_collects_both_divisions_for_requested_semester(setup_crawler, sem, detail):
    make, session, limiter = setup_crawler
    crawler = make(sem)
    for division in config.DIVISIONS:
        session.add(list_url(division, sem), list_html(options=(sem,), detail_terms=(sem,)))
    session.add(detail_url(sem=sem), f"<html>{detail}</html>", f"<html>{detail}</html>")
    progress = []

    result = crawler.collect(lambda *args: progress.append(args))

    assert [row["clean"]["division"] for row in result] == list(config.DIVISIONS)
    assert all(row["raw"]["course_id"] == "C0001" for row in result)
    assert all(row["clean"]["course_name"] == "計算導論" for row in result)
    assert [row["list_url"] for row in result] == [list_url(d, sem) for d in config.DIVISIONS]
    assert progress == [(d, 1, 1, 1) for d in config.DIVISIONS]
    assert crawler.requests == crawler.http_successes == limiter.calls == 4
    assert crawler.http_errors == 0
    assert all(kwargs == {"timeout": 15, "allow_redirects": False} for _, kwargs in session.calls)


@pytest.mark.parametrize("sem", ["", "115", "1153", "1151x", "11a1"])
def test_invalid_semester_fails_before_any_request(setup_crawler, sem):
    make, session, _ = setup_crawler
    assert_collection_error("validation_failed", "無效學期", make(sem).collect)
    assert session.calls == []


@pytest.mark.parametrize("options", [(), ("1142",)])
def test_unpublished_semester_is_rejected(setup_crawler, options):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(options=options))
    assert_collection_error("validation_failed", "不在學校公布清單", lambda: make()._division("day", None))
    assert len(session.calls) == 1


@pytest.mark.parametrize("terms", [(), ("1142",), (SEM, "1142")])
def test_list_silent_fallback_or_ambiguous_semester_is_rejected(setup_crawler, terms):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(detail_terms=terms))
    assert_collection_error("validation_failed", "列表學期", lambda: make()._division("day", None))
    assert len(session.calls) == 1


@pytest.mark.parametrize("detail", ["沒有學期", "114 年（下）", "115 年（上） 114 年（下）"])
def test_detail_silent_fallback_or_ambiguous_semester_is_rejected(setup_crawler, detail):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html())
    session.add(detail_url(), detail)
    assert_collection_error("validation_failed", "詳細頁學期", lambda: make()._division("day", None))
    assert len(session.calls) == 2


def test_pagination_collects_all_pages_and_checks_detail(setup_crawler):
    make, session, limiter = setup_crawler
    first = list_url()
    second = first + "&_p=2"
    session.add(first, list_html(total=2, next_href="?sem=1151&stype=ge&_p=2"))
    session.add(second, list_html(rows=[course_row("C0002", ccid=23456)], total=2))
    session.add(detail_url(), "115 年（上）")
    progress = []

    rows = make()._division("day", lambda *args: progress.append(args))

    assert [r["raw"]["course_id"] for r in rows] == ["C0001", "C0002"]
    assert [r["list_url"] for r in rows] == [first, second]
    assert progress == [("day", 1, 1, 2), ("day", 2, 2, 2)]
    assert [url for url, _ in session.calls] == [first, second, detail_url()]
    assert limiter.calls == 3


@pytest.mark.parametrize("href", [
    "https://example.invalid/public/day/course_list.aspx?sem=1151&stype=ge&_p=2",
    "?sem=1142&stype=ge&_p=2", "?sem=1151&stype=all&_p=2",
    "?sem=1151&stype=ge&_p=3", "?sem=1151&stype=ge&_p=2&_p=2",
])
def test_invalid_next_link_is_not_fetched(setup_crawler, href):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(total=2, next_href=href))
    assert_collection_error("partial", "下一頁連結不符合預期", lambda: make()._division("day", None))
    assert len(session.calls) == 1


def test_duplicate_page_is_rejected(setup_crawler):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(total=2, next_href="?sem=1151&stype=ge&_p=2"))
    session.add(list_url() + "&_p=2", list_html(total=2))
    assert_collection_error("partial", "重複頁面", lambda: make()._division("day", None))
    assert len(session.calls) == 2


def test_page_total_must_remain_consistent(setup_crawler):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(total=2, next_href="?sem=1151&stype=ge&_p=2"))
    session.add(list_url() + "&_p=2", list_html(rows=[course_row("C0002")], total=3))
    assert_collection_error("partial", "總筆數不一致", lambda: make()._division("day", None))


@pytest.mark.parametrize("attempts", [1, 2, 3])
@pytest.mark.parametrize("failure", [requests.Timeout, requests.ConnectionError])
def test_transient_network_failure_obeys_retry_limit(setup_crawler, attempts, failure):
    make, session, limiter = setup_crawler
    crawler = make(attempts=attempts, timeout=7)
    session.add(list_url(), *(failure("offline") for _ in range(attempts)))
    assert_collection_error("http_error", "offline", lambda: crawler._get(list_url()))
    assert crawler.requests == crawler.http_errors == limiter.calls == attempts
    assert crawler.http_successes == 0
    assert all(kwargs == {"timeout": 7, "allow_redirects": False} for _, kwargs in session.calls)


def test_timeout_then_success_is_counted_and_rate_limited(setup_crawler):
    make, session, limiter = setup_crawler
    response = FakeResponse("ok")
    session.add(list_url(), requests.Timeout("slow"), response)
    crawler = make(attempts=2)
    assert crawler._get(list_url()) == "ok"
    assert (crawler.requests, crawler.http_successes, crawler.http_errors, limiter.calls) == (2, 1, 1, 2)
    assert response.encoding == "utf-8"


@pytest.mark.parametrize("status", [302, 403, 429, 500])
def test_http_errors_and_redirects_are_not_retried(setup_crawler, status):
    make, session, limiter = setup_crawler
    session.add(list_url(), FakeResponse(status=status))
    crawler = make(attempts=3)
    assert_collection_error("http_error", f"HTTP {status}", lambda: crawler._get(list_url()))
    assert (crawler.requests, crawler.http_successes, crawler.http_errors, limiter.calls) == (1, 0, 1, 1)


def test_other_request_exception_is_not_retried(setup_crawler):
    make, session, limiter = setup_crawler
    session.add(list_url(), requests.RequestException("bad response"))
    crawler = make(attempts=3)
    assert_collection_error("http_error", "bad response", lambda: crawler._get(list_url()))
    assert (crawler.requests, crawler.http_errors, limiter.calls) == (1, 1, 1)


@pytest.mark.parametrize("kwargs", [
    {"timeout": 0}, {"timeout": -1}, {"attempts": 0}, {"attempts": 4},
])
def test_invalid_request_limits(setup_crawler, kwargs):
    make, _, _ = setup_crawler
    with pytest.raises(ValueError):
        make(**kwargs)


def test_rate_limit_enforces_minimum_and_delays(monkeypatch):
    with pytest.raises(ValueError):
        RateLimit(delay=1.99)
    times = iter([10.0, 10.0, 10.5, 12.0])
    sleeps = []
    monkeypatch.setattr(history_collector.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(history_collector.time, "sleep", sleeps.append)
    limiter = RateLimit()
    limiter.wait()
    limiter.wait()
    assert sleeps == [1.5]


@pytest.mark.parametrize(("html", "message"), [
    (list_html().replace('class="list_info"', 'class="other"'), "總筆數"),
    (list_html().replace('class="grid_view"', 'class="other"'), "結果表缺失"),
    (list_html().replace("<th>課程代碼</th>", "<th>代碼</th>"), "欄位異常"),
    (list_html().replace('<div class="page"></div>', ""), "分頁控制"),
    (list_html().replace('<div class="page"></div>', '<div class="page"></div><div class="page"></div>'), "分頁控制"),
    (list_html().replace('<div class="page"></div>', '<div class="page"><a>下一頁</a></div>'), "下一頁連結異常"),
])
def test_malformed_html_fails_closed(setup_crawler, html, message):
    make, session, _ = setup_crawler
    session.add(list_url(), html)
    assert_collection_error("partial", message, lambda: make()._division("day", None))
    assert len(session.calls) == 1


def test_empty_result_cannot_be_confirmed(setup_crawler):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(rows=[], total=0))
    assert_collection_error("partial", "無課程", lambda: make()._division("day", None))


@pytest.mark.parametrize("row", [
    course_row(course_id=""), course_row(class_name=""), course_row(subject=""),
    course_row(ccid=None),
])
def test_missing_required_field_is_rejected(setup_crawler, row):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(rows=[row]))
    assert_collection_error("partial", "必要欄位缺失", lambda: make()._division("day", None))


@pytest.mark.parametrize(("html", "message"), [
    (list_html(rows=["<tr><td>too short</td></tr>"]), "資料列缺漏"),
    (list_html(rows=[], total=1), "資料列缺漏"),
    (list_html(total=2), "僅取得 1/2"),
    (list_html(rows=[course_row(), course_row("C0002")], total=1), "超過總筆數"),
])
def test_incomplete_or_malformed_rows_are_rejected(setup_crawler, html, message):
    make, session, _ = setup_crawler
    session.add(list_url(), html)
    assert_collection_error("partial", message, lambda: make()._division("day", None))
    assert len(session.calls) == 1


def test_time_parse_error_is_exposed_in_collected_row(setup_crawler):
    # 記錄目前行為：時間解析失敗會標記，但 collector 不會拒絕該列。
    make, session, _ = setup_crawler
    session.add(list_url(), list_html(rows=[course_row(time="未知時間")]))
    session.add(detail_url(), "115 年（上）")
    rows = make()._division("day", None)
    assert rows[0]["clean"]["parsed"]["parse_error"] is True
    assert rows[0]["clean"]["raw"]["time"] == "未知時間"


def test_parser_exception_propagates_without_returning_partial_rows(setup_crawler, monkeypatch):
    make, session, _ = setup_crawler
    session.add(list_url(), list_html())

    def fail(_html):
        raise ValueError("parser broke")

    monkeypatch.setattr(history_collector, "parse_course_list_html", fail)
    with pytest.raises(ValueError, match="parser broke"):
        make()._division("day", None)
    assert len(session.calls) == 1
