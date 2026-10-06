"""Shared constants and URL builders for the NUTC course crawler."""

import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")

# Target semester (115 學年度上學期). Override via NutcCrawler(sem=...) if needed.
SEMESTER = "1151"

BASE_URL = "https://aisap.nutc.edu.tw"
COURSE_LIST_PATH = "/public/day/course_list.aspx"
COURSE_DETAIL_PATH = "/public/day/course_details.aspx"
CLSNO_LIST_PATH = "/public/clsno_list.js"

# The site's WAF silently stalls requests from non-browser User-Agents
# instead of returning an error, so we present as a normal browser.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

REQUEST_TIMEOUT_SECONDS = 15
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 2.0

# Base delay between per-class requests; crawler adds jitter on top of this.
REQUEST_DELAY_SECONDS = 0.5

COURSES_JSON_PATH = os.path.join(DATA_DIR, "courses.json")
METADATA_JSON_PATH = os.path.join(DATA_DIR, "metadata.json")


def course_list_url(sem, clsno=None, stype=None):
    url = f"{BASE_URL}{COURSE_LIST_PATH}?sem={sem}"
    if clsno:
        url += f"&clsno={clsno}"
    if stype:
        url += f"&stype={stype}"
    return url


def clsno_list_url():
    return f"{BASE_URL}{CLSNO_LIST_PATH}"


def course_detail_url(sem, ccid):
    return f"{BASE_URL}{COURSE_DETAIL_PATH}?sem={sem}&ccid={ccid}"
