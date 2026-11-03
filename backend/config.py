"""Shared constants and URL builders for the NUTC course crawler."""

import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")

# Target semester (115 學年度上學期). Override via NutcCrawler(sem=...) if needed.
SEMESTER = "1151"

BASE_URL = "https://aisap.nutc.edu.tw"
COURSE_DETAIL_PATH = "/public/day/course_details.aspx"
CLSNO_LIST_PATH = "/public/clsno_list.js"

# 學制（day=日間部／night=夜校・進修部）。兩者共用同一份 clsno_list.js，
# 只是陣列 key 前綴不同（D1/D2），課程詳細頁也不分學制、共用同一個路徑
# （已用 curl 實測確認：/public/day/ 和 /public/nig/ 的 course_details.aspx
# 對同一個 ccid 回傳的內容完全一樣），所以只有 list_path 需要按學制區分。
DIVISIONS = {
    "day": {"list_path": "/public/day/course_list.aspx", "clsno_prefix": "D1"},
    "night": {"list_path": "/public/nig/course_list.aspx", "clsno_prefix": "D2"},
}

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


def course_list_url(sem, clsno=None, stype=None, division="day"):
    url = f"{BASE_URL}{DIVISIONS[division]['list_path']}?sem={sem}"
    if clsno:
        url += f"&clsno={clsno}"
    if stype:
        url += f"&stype={stype}"
    return url


def clsno_list_url():
    return f"{BASE_URL}{CLSNO_LIST_PATH}"


def course_detail_url(sem, ccid):
    return f"{BASE_URL}{COURSE_DETAIL_PATH}?sem={sem}&ccid={ccid}"
