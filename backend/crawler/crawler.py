"""HTTP access to the NUTC public course inquiry site.

Only ever touches the public, unauthenticated course_list.aspx endpoint
(no login, no student data). Requests are serialized with a delay
between each one to avoid hammering the server.
"""

import logging
import random
import time

import requests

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
