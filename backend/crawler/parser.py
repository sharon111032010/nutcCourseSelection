"""HTML -> raw field extraction.

This module only pulls values out of the page structure (which table
cell holds what). It does not interpret or type-convert the values —
that happens in cleaner.py, so a change in the site's markup only
requires fixing one layer instead of two.
"""

import json
import logging
import re

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_CCID_RE = re.compile(r"course_detail\((\d+)\)")


def parse_clsno_js(js_text, sem, clsno_prefix):
    """Extracts the [(clsno, class_name), ...] list for one semester from
    the g_Clsno JS data file served alongside the search form. clsno_prefix
    selects the 學制 (division) array — "D1" for 日間部, "D2" for 夜校／進修部.

    Raises ValueError if the semester key or array can't be found, since
    without a class list the crawl can't proceed at all.
    """
    key = f"g_Clsno['{clsno_prefix}_{sem}']"
    start = js_text.find(key)
    if start == -1:
        raise ValueError(f"semester {sem} not found in clsno list data")

    remainder = js_text[start:]
    # The array is followed by "];" or "] ;" depending on formatting, and
    # non-greedy matching keeps us from swallowing adjacent semesters.
    match = re.search(r"=\s*(\[.*?\])\s*;", remainder, re.S)
    if not match:
        raise ValueError(f"could not find closing bracket for semester {sem}")

    data = json.loads(match.group(1))
    return [(str(code), str(name)) for code, name in data]


def parse_semester_options(html):
    """Extracts the [{"value": "1151", "label": "115(上)"}, ...] list from
    the semester <select> on the search form landing page. The school adds
    a new option here each term, so this list (rather than a hardcoded
    one) is what lets the app offer newly-published semesters without a
    code change."""
    soup = BeautifulSoup(html, "html.parser")
    select = soup.find("select", id="sem") or soup.find("select", attrs={"name": "sem"})
    if select is None:
        return []
    return [
        {"value": opt["value"].strip(), "label": opt.get_text(strip=True)}
        for opt in select.find_all("option")
        if opt.get("value", "").strip()
    ]


def has_next_page(html):
    """Results are paginated at 20 rows/page via a &_p=N query param.
    Returns True if this page's pagination controls include a 下一頁
    (next page) link."""
    soup = BeautifulSoup(html, "html.parser")
    pagination = soup.find("div", class_="page")
    if pagination is None:
        return False
    return pagination.find("a", string=re.compile("下一頁")) is not None


def parse_course_list_html(html):
    """Parses one course_list.aspx result page into a list of raw row
    dicts. Returns an empty list if no result table is present (e.g. a
    class with zero scheduled courses) instead of raising. Only parses
    the current page — callers that need every row must follow
    has_next_page() across &_p=N requests.
    """
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", class_="grid_view")
    if table is None:
        return []

    rows = []
    for tr in table.find_all("tr")[1:]:
        tds = tr.find_all("td")
        if len(tds) < 13:
            logger.warning(
                "unexpected row with %d cells, skipping: %r",
                len(tds),
                tr.get_text(strip=True)[:60],
            )
            continue

        ccid = None
        action_link = tds[12].find("a")
        if action_link and action_link.get("onclick"):
            m = _CCID_RE.search(action_link["onclick"])
            if m:
                ccid = int(m.group(1))

        rows.append(
            {
                "course_id": tds[1].get_text(strip=True),
                "class_name": tds[2].get_text(strip=True),
                "subject_html": tds[3].decode_contents(),
                "group": tds[4].get_text(strip=True),
                "time_raw": tds[5].get_text(strip=True),
                "type_raw": tds[6].get_text(strip=True),
                "hours_credits_raw": tds[7].get_text(strip=True),
                "students_raw": tds[8].get_text(strip=True),
                "teacher": tds[9].get_text(strip=True),
                "capacity_raw": tds[10].get_text(strip=True),
                "open_for_other_departments_raw": tds[11].get_text(strip=True),
                "ccid": ccid,
            }
        )
    return rows
