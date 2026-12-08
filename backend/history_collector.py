"""Strict, rate-limited collection of the public general-education lists."""

import re
import time
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from backend import config
from backend.crawler.cleaner import clean_course
from backend.crawler.crawler import NutcCrawler
from backend.crawler.parser import parse_course_list_html, parse_semester_options


class CollectionError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class RateLimit:
    def __init__(self, delay=2.0):
        if delay < 2:
            raise ValueError("delay must be at least 2 seconds")
        self.delay = delay
        self.last_request = None

    def wait(self):
        now = time.monotonic()
        if self.last_request is not None:
            time.sleep(max(0, self.delay - (now - self.last_request)))
        self.last_request = time.monotonic()


class HistoryCrawler(NutcCrawler):
    """Reuses the existing session and parsing; unlike the cache, fail closed."""

    def __init__(self, sem, limiter=None, timeout=15, attempts=2):
        super().__init__(sem=sem, delay=2)
        if timeout <= 0 or attempts < 1 or attempts > 3:
            raise ValueError("invalid timeout or attempt limit")
        self.limiter = limiter or RateLimit()
        self.timeout = timeout
        self.attempts = attempts
        self.requests = 0
        self.http_successes = 0
        self.http_errors = 0
        self.rows = []
        self.verified_divisions = []

    def _get(self, url):
        last = None
        for attempt in range(self.attempts):
            self.limiter.wait()
            self.requests += 1
            try:
                response = self.session.get(url, timeout=self.timeout, allow_redirects=False)
                # Never follow redirects automatically: they can hide fallback or
                # make uncounted, unthrottled requests.
                if not 200 <= response.status_code < 300:
                    self.http_errors += 1
                    raise CollectionError("http_error", f"HTTP {response.status_code}: {url}")
                self.http_successes += 1
                response.encoding = "utf-8"
                text = BeautifulSoup(response.text, "html.parser").get_text(" ", strip=True).lower()
                if "captcha" in text or "驗證碼" in text:
                    raise CollectionError("http_error", "網站要求驗證，停止請求")
                return response.text
            except (requests.Timeout, requests.ConnectionError) as exc:
                self.http_errors += 1
                last = exc
                if attempt + 1 == self.attempts:
                    break
            except requests.RequestException as exc:
                self.http_errors += 1
                raise CollectionError("http_error", f"{url}: {exc}") from exc
        raise CollectionError("http_error", f"{url}: {last}")

    def collect(self, progress=None):
        if not re.fullmatch(r"\d{3,4}", self.sem) or self.sem[-1] not in "12":
            raise CollectionError("validation_failed", f"無效學期代碼：{self.sem}")
        for division in config.DIVISIONS:
            self._division(division, progress)
        return self.rows

    def _division(self, division, progress):
        base = config.course_list_url(self.sem, stype="ge", division=division)
        url = base
        page = 1
        expected = None
        result = []
        fingerprints = set()
        while True:
            if page > 500:
                raise CollectionError("partial", "頁數超過安全上限")
            html = self._get(url)
            soup = BeautifulSoup(html, "html.parser")
            options = parse_semester_options(html)
            if not options or self.sem not in {o["value"] for o in options}:
                raise CollectionError("validation_failed", f"{division} 學期 {self.sem} 不在學校公布清單")
            detail_terms = re.findall(r"course_details\.aspx\?sem=(\d+)", html)
            if not detail_terms or set(detail_terms) != {self.sem}:
                raise CollectionError("validation_failed", f"{division} 列表學期與 {self.sem} 不符或無法確認")
            info = soup.select(".list_info")
            totals = [re.search(r"共有\s*(\d+)\s*門課程", x.get_text(" ", strip=True)) for x in info]
            totals = [int(m.group(1)) for m in totals if m]
            if len(totals) != 1 or (expected is not None and totals[0] != expected):
                raise CollectionError("partial", f"{division} 無法確認或總筆數不一致")
            expected = totals[0]
            tables = soup.select("table.grid_view")
            if len(tables) != 1 or expected == 0:
                raise CollectionError("partial", f"{division} 結果表缺失或無課程，無法確認完整性")
            table_rows = tables[0].find_all("tr")
            headings = [x.get_text(" ", strip=True) for x in table_rows[0].find_all(["th", "td"])] if table_rows else []
            required_headings = ["課程代碼", "開課班級", "課程", "組別", "上課時間/教室", "修別", "時數 / 學分", "選課人數", "上課教師", "人數限制", "開放外系", "執行"]
            if headings[1:13] != required_headings:
                raise CollectionError("partial", f"{division} 結果表欄位異常")
            parsed = parse_course_list_html(html)
            if len(parsed) != len(table_rows) - 1 or not parsed:
                raise CollectionError("partial", f"{division} 有資料列缺漏或空頁")
            fingerprint = tuple((r["course_id"], r["class_name"], r["ccid"]) for r in parsed)
            if fingerprint in fingerprints:
                raise CollectionError("partial", f"{division} 重複頁面")
            fingerprints.add(fingerprint)
            for raw in parsed:
                course = clean_course(raw, self.sem, division)
                if not raw["course_id"] or not raw["class_name"] or not raw["ccid"] or not course["course_name"]:
                    raise CollectionError("partial", f"{division} 必要欄位缺失")
                item = {"raw": raw, "clean": course, "list_url": url}
                result.append(item)
                self.rows.append(item)
            if progress:
                progress(division, page, len(result), expected)
            if len(result) > expected:
                raise CollectionError("partial", f"{division} 實際筆數超過總筆數")
            pages = soup.select("div.page")
            if len(pages) != 1:
                raise CollectionError("partial", f"{division} 分頁控制缺失或異常")
            next_links = [a for a in pages[0].find_all("a") if "下一頁" in a.get_text(strip=True)]
            if not next_links:
                if len(result) != expected:
                    raise CollectionError("partial", f"{division} 僅取得 {len(result)}/{expected} 筆")
                break
            if len(next_links) != 1 or not next_links[0].get("href"):
                raise CollectionError("partial", f"{division} 下一頁連結異常")
            next_url = urljoin(url, next_links[0]["href"])
            original, following = urlparse(base), urlparse(next_url)
            query = parse_qs(following.query)
            if (following.scheme, following.netloc, following.path) != (original.scheme, original.netloc, original.path) or query.get("sem") != [self.sem] or query.get("stype") != ["ge"] or query.get("_p") != [str(page + 1)]:
                raise CollectionError("partial", f"{division} 下一頁連結不符合預期")
            page += 1
            url = next_url

        sample = result[0]["clean"]
        detail_html = self._get(config.course_detail_url(self.sem, sample["ccid"]))
        detail_text = BeautifulSoup(detail_html, "html.parser").get_text(" ", strip=True)
        terms = re.findall(r"(\d{2,3})\s*年\s*[（(]\s*([上下])\s*[）)]", detail_text)
        expected_term = (self.sem[:-1], "上" if self.sem[-1] == "1" else "下")
        if not terms or set(terms) != {expected_term}:
            raise CollectionError("validation_failed", f"{division} 詳細頁學期與 {self.sem} 不符或無法確認")
        self.verified_divisions.append(division)
        return result
