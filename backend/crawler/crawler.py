"""HTTP access to the NUTC public course inquiry site.

Only ever touches the public, unauthenticated course_list.aspx endpoint
(no login, no student data). Requests are serialized with a delay
between each one to avoid hammering the server.
"""

import logging
import random
import re
import time

import requests
from bs4 import BeautifulSoup

from backend import config
from backend.crawler.parser import (
    has_next_page,
    parse_clsno_js,
    parse_course_list_html,
    parse_semester_options,
)

logger = logging.getLogger(__name__)


class CrawlerError(Exception):
    """Raised when a page can't be fetched after all retries."""


class NutcCrawler:
    def __init__(self, sem=config.SEMESTER, division="day", delay=config.REQUEST_DELAY_SECONDS):
        self.sem = sem
        self.division = division
        self.delay = delay
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": config.USER_AGENT,
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            }
        )

    def _throttle(self):
        time.sleep(self.delay + random.uniform(0, self.delay * 0.4))

    def _get(self, url):
        """Fetches a URL with retries. Every successful request is
        followed by a throttle sleep so pagination follow-ups and the
        per-class loop are both rate-limited the same way."""
        last_error = None
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                resp = self.session.get(url, timeout=config.REQUEST_TIMEOUT_SECONDS)
                resp.raise_for_status()
                resp.encoding = "utf-8"
                self._throttle()
                return resp.text
            except requests.RequestException as exc:
                last_error = exc
                logger.warning(
                    "request failed (attempt %d/%d) for %s: %s",
                    attempt,
                    config.MAX_RETRIES,
                    url,
                    exc,
                )
                if attempt < config.MAX_RETRIES:
                    time.sleep(config.RETRY_BACKOFF_SECONDS * attempt)
        raise CrawlerError(f"failed to fetch {url}: {last_error}")

    def fetch_semester_options(self):
        """Returns [{"value": "1151", "label": "115(上)"}, ...] scraped
        from the search form's own semester dropdown — this is how newly
        published semesters show up without a code change on our side."""
        html = self._get(config.course_list_url(self.sem))
        return parse_semester_options(html)

    def fetch_class_list(self):
        """Returns [(clsno, class_name), ...] for self.sem and self.division,
        scraped from the same JS data file that drives the search form's
        dropdown."""
        js_text = self._get(config.clsno_list_url())
        clsno_prefix = config.DIVISIONS[self.division]["clsno_prefix"]
        return parse_clsno_js(js_text, self.sem, clsno_prefix)

    def fetch_class_courses(self, clsno):
        """Fetches and parses every page of the course table for a single
        class, following &_p=N links (results are paginated at 20
        rows/page) until there's no 下一頁 link left."""
        base_url = config.course_list_url(self.sem, clsno=clsno, division=self.division)
        rows = []
        page = 1
        while True:
            url = base_url if page == 1 else f"{base_url}&_p={page}"
            html = self._get(url)
            rows.extend(parse_course_list_html(html))
            if not has_next_page(html):
                break
            page += 1
        return rows

    def crawl_all(self, progress_callback=None):
        """Crawls every class for self.sem and returns a flat list of raw
        row dicts (see parser.parse_course_list_html). A class that fails
        after retries is skipped and logged rather than aborting the
        whole crawl."""
        classes = self.fetch_class_list()
        all_rows = []
        for index, (clsno, class_name) in enumerate(classes, start=1):
            try:
                rows = self.fetch_class_courses(clsno)
            except CrawlerError as exc:
                logger.error("skipping class %s (%s): %s", clsno, class_name, exc)
                rows = []

            all_rows.extend(rows)
            if progress_callback:
                progress_callback(index, len(classes), clsno, class_name, len(rows))
        return all_rows

    def crawl_observations(self):
        """Fail closed; preserve the query context for every source row."""
        classes = self.fetch_class_list()
        if not classes:
            raise CrawlerError("class list is empty or unavailable")
        observations = self.observations = []
        for clsno, class_name in classes:
            base = config.course_list_url(self.sem, clsno=clsno, division=self.division)
            expected = None
            count = 0
            fingerprints = set()
            for page in range(1, 501):
                url = base if page == 1 else f"{base}&_p={page}"
                html = self._get(url)
                soup = BeautifulSoup(html, "html.parser")
                options = parse_semester_options(html)
                if self.sem not in {option["value"] for option in options}:
                    raise CrawlerError("semester cannot be validated")
                totals = [re.search(r"共有\s*(\d+)\s*門課程", node.get_text(" ", strip=True))
                          for node in soup.select(".list_info")]
                totals = [int(match.group(1)) for match in totals if match]
                if len(totals) != 1 or (expected is not None and totals[0] != expected):
                    raise CrawlerError("course count cannot be validated")
                expected = totals[0]
                tables = soup.select("table.grid_view")
                if len(tables) != 1:
                    raise CrawlerError("course result table missing or ambiguous")
                table_rows = tables[0].find_all("tr")
                headings = [cell.get_text(" ", strip=True) for cell in
                            table_rows[0].find_all(["th", "td"])] if table_rows else []
                if headings[1:13] != ["課程代碼", "開課班級", "課程", "組別", "上課時間/教室", "修別",
                                      "時數 / 學分", "選課人數", "上課教師", "人數限制", "開放外系", "執行"]:
                    raise CrawlerError("unexpected course table headings")
                rows = parse_course_list_html(html)
                if len(rows) != len(table_rows) - 1:
                    raise CrawlerError("course rows could not be parsed completely")
                detail_terms = re.findall(r"course_details\.aspx\?sem=(\d+)", html)
                if rows and (not detail_terms or set(detail_terms) != {self.sem}):
                    raise CrawlerError("result semester cannot be validated")
                if page > 1 and not rows:
                    raise CrawlerError("empty paginated result")
                fingerprint = tuple((row["course_id"], row["class_name"], row["group"], row["ccid"]) for row in rows)
                if fingerprint in fingerprints:
                    raise CrawlerError("duplicate page")
                fingerprints.add(fingerprint)
                count += len(rows)
                if count > expected:
                    raise CrawlerError("course count exceeds expected total")
                observations.extend({"raw": row, "provenance": {
                    "clsno": clsno, "class_name": class_name, "list_url": url,
                    "page": page, "row": row_number
                }} for row_number, row in enumerate(rows, start=1))
                if not has_next_page(html):
                    if count != expected:
                        raise CrawlerError("incomplete course result")
                    break
            else:
                raise CrawlerError("pagination limit exceeded")
        if not observations:
            raise CrawlerError("empty course result cannot be validated")
        return observations
