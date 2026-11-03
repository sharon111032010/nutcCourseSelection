"""Raw field values -> standardized, typed course data.

The most important job here is turning a time string like
"星期二第５～７節 (2703)" into {"day": 2, "periods": [5, 6, 7],
"classroom": "2703"} so the frontend can do real schedule filtering
instead of substring matching on Chinese text.
"""

import logging
import re

from backend import config

logger = logging.getLogger(__name__)

_DAY_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

_GRADE_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}

# 開課班級名稱結尾代表「學制」，靠 section 的寫法分辨——同樣是年級數字，
# 五專用中文天干式座號（甲乙丙...），二技用全形拉丁字母（Ａ Ｂ Ｃ...），
# 四技用數字座號。這個規則是拿學校系統自己的「特定時段課程查詢」依學制
# 查詢結果（sch_type=1/3/4）交叉驗證過的，不是用名稱關鍵字猜的。
_PAT_5PROF = re.compile(r"[一二三四五六]([甲乙丙丁戊己庚辛壬癸])$")
_PAT_2TECH = re.compile(r"[一二三四五六]([Ａ-Ｚ])$")
_PAT_4TECH = re.compile(r"[一二三四五六]([0-9０-９]+)$")
_PAT_PHD = re.compile(r"博([一二三四])$")
_PAT_GRAD_INSERVICE = re.compile(r"所專([一二三四])$")
_PAT_GRAD = re.compile(r"(?:所)?研([一二三四])$")
_GRADE_CHAR_RE = re.compile(r"([一二三四五六])[^一二三四五六]*$")


def parse_program(class_name):
    """Classifies a 開課班級 name into its 學制 (program track) and 年級
    (grade). Returns {"track": None, "grade": None} for names that don't
    match any known convention (e.g. the rare 忠孝仁愛-style section names)
    rather than guessing — callers should treat that as "unknown", not
    as a 5th track.
    """
    name = class_name or ""

    # 通識/體育/語言 是跨學制的開放選修虛擬班級（排課用的班級名稱，不是學生
    # 真正的學制歸屬），例如「通識三Ｄ」只是通識課的某個開課時段代號，不代表
    # 修課學生是二技生。這三種前綴的年級/section 寫法剛好會跟五專/二技/四技
    # 撞型，直接套用規則會誤判，所以先排除、回傳 unknown。
    if name.startswith(("通識", "體育", "語言")):
        return {"track": None, "grade": None}

    m = _PAT_PHD.search(name)
    if m:
        return {"track": "博士班", "grade": _GRADE_MAP.get(m.group(1))}

    m = _PAT_GRAD_INSERVICE.search(name)
    if m:
        return {"track": "碩專班", "grade": _GRADE_MAP.get(m.group(1))}

    m = _PAT_GRAD.search(name)
    if m:
        return {"track": "碩士班", "grade": _GRADE_MAP.get(m.group(1))}

    grade_match = _GRADE_CHAR_RE.search(name)
    grade = _GRADE_MAP.get(grade_match.group(1)) if grade_match else None

    if _PAT_5PROF.search(name):
        return {"track": "五專", "grade": grade}
    if _PAT_2TECH.search(name):
        return {"track": "二技", "grade": grade}
    if _PAT_4TECH.search(name):
        return {"track": "四技", "grade": grade}

    return {"track": None, "grade": None}

_TIME_SLOT_RE = re.compile(
    r"星期(?P<day>[一二三四五六日天])第(?P<periods>[^節]+)節\s*(?:\((?P<room>[^)]*)\))?"
)

_NOTE_INFO_RE = re.compile(r"<span class=[\"']note_info[\"']>(.*?)</span>", re.S)
_EX_PROP_RE = re.compile(r"<span class=[\"']ex_prop[\"']>(.*?)</span>", re.S)
_MERGED_RE = re.compile(r"<em>\((另併.*?)\)</em>")
_YEAR_LONG_RE = re.compile(r"<strong>\(學年\)</strong>")
_CATEGORY_SUFFIX_RE = re.compile(r"\(([^()]*領域)\)\s*$")
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _normalize_digits(text):
    return text.translate(_FULLWIDTH_DIGITS)


def _parse_periods(raw_periods):
    """Converts period notation to a sorted list of ints. Handles plain
    lists ("５、６" -> [5, 6]), ranges ("５～７" -> [5, 6, 7]), and the
    two combined ("２～４、６" -> [2, 3, 4, 6], seen on courses that meet
    for a block plus one extra period). Returns None if any comma-
    separated part doesn't match (e.g. "中午時間")."""
    text = _normalize_digits(raw_periods).strip()
    if not text:
        return None

    periods = []
    for part in text.split("、"):
        part = part.strip()
        if not part:
            continue
        if "～" in part or "~" in part:
            start_str, _, end_str = part.replace("～", "~").partition("~")
            if not (start_str.strip().isdigit() and end_str.strip().isdigit()):
                return None
            start, end = int(start_str), int(end_str)
            if start > end:
                return None
            periods.extend(range(start, end + 1))
        elif part.isdigit():
            periods.append(int(part))
        else:
            return None
    return sorted(set(periods)) if periods else None


def _parse_time_slot(block):
    """Parses a single "星期X第N節 (room)" block. Returns None on no match
    (e.g. club-activity rows like "星期一中午時間 (0000)")."""
    match = _TIME_SLOT_RE.search(block)
    if not match:
        return None
    day = _DAY_MAP.get(match.group("day"))
    periods = _parse_periods(match.group("periods"))
    if day is None or periods is None:
        return None
    return {"day": day, "periods": periods, "classroom": (match.group("room") or "").strip()}


def parse_time(time_raw):
    """Standardizes the combined 上課時間/教室 cell. A course can meet in
    more than one weekly block (e.g. two "/"-separated sessions, common
    for 3-credit courses split across two days), so the canonical form
    is a list of sessions; day/periods/classroom mirror the first
    session for the common single-slot case.

    Some courses (clinical internships, thesis credits) legitimately
    have no weekly time slot at all — that's `no_schedule`, distinct
    from `parse_error`, which means the text didn't match any known
    notation and needs a look.
    """
    raw = (time_raw or "").strip()
    if not raw:
        return {
            "sessions": [],
            "day": None,
            "periods": [],
            "classroom": "",
            "parse_error": False,
            "no_schedule": True,
        }

    blocks = [b.strip() for b in raw.split("/") if b.strip()]
    sessions = []
    for block in blocks:
        slot = _parse_time_slot(block)
        if slot:
            sessions.append(slot)

    parse_error = len(sessions) != len(blocks) or not sessions
    if parse_error:
        logger.warning("could not fully parse time string: %r", raw)

    return {
        "sessions": sessions,
        "day": sessions[0]["day"] if sessions else None,
        "periods": sessions[0]["periods"] if sessions else [],
        "classroom": sessions[0]["classroom"] if sessions else "",
        "parse_error": parse_error,
        "no_schedule": False,
    }


def parse_subject(subject_html):
    """Pulls structured annotations (gen-ed category, year-long flag,
    merged-class note, restriction remarks, PE activity, English-taught
    tag) out of the 課程 cell, leaving a clean course name behind."""
    html = subject_html.replace("\n", " ").strip()

    remark = None
    m = _NOTE_INFO_RE.search(html)
    if m:
        remark = m.group(1).strip()
        html = _NOTE_INFO_RE.sub("", html)

    english_taught = False
    m = _EX_PROP_RE.search(html)
    if m:
        english_taught = "全英語" in m.group(1)
        html = _EX_PROP_RE.sub("", html)

    merged_note = None
    m = _MERGED_RE.search(html)
    if m:
        merged_note = m.group(1).strip()
        html = _MERGED_RE.sub("", html)

    year_long = bool(_YEAR_LONG_RE.search(html))
    html = _YEAR_LONG_RE.sub("", html)

    text = _TAG_STRIP_RE.sub(" ", html)
    text = re.sub(r"\s+", " ", text).strip()

    category = None
    cat_match = _CATEGORY_SUFFIX_RE.search(text)
    if cat_match:
        category = cat_match.group(1)
        text = _CATEGORY_SUFFIX_RE.sub("", text).strip()

    pe_activity = None
    if category is None and " - " in text:
        base, activity = text.rsplit(" - ", 1)
        base, activity = base.strip(), activity.strip()
        if base and activity:
            text, pe_activity = base, activity

    return {
        "name": text,
        "category": category,
        "pe_activity": pe_activity,
        "year_long": year_long,
        "merged_note": merged_note,
        "remark": remark,
        "english_taught": english_taught,
    }


def parse_hours_credits(raw):
    match = re.match(r"\s*(\d+)\s*/\s*(\d+)", raw or "")
    if not match:
        logger.warning("could not parse hours/credits: %r", raw)
        return None, None
    return int(match.group(1)), int(match.group(2))


def parse_capacity(raw):
    match = re.match(r"\s*(\d+)\s*~\s*(\d+)", raw or "")
    if not match:
        logger.warning("could not parse capacity: %r", raw)
        return None, None
    return int(match.group(1)), int(match.group(2))


def parse_open_for_other_departments(raw):
    text = (raw or "").strip()
    if text == "是":
        return True
    if text == "否":
        return False
    logger.warning("unexpected open-for-other-departments value: %r", raw)
    return None


def clean_course(raw_row, sem, division):
    """Converts one raw parser row into the final standardized course
    dict, keeping the original raw strings alongside the parsed time so
    a future markup change is easy to diagnose and backfill."""
    subject = parse_subject(raw_row["subject_html"])
    time_info = parse_time(raw_row["time_raw"])
    hours, credits = parse_hours_credits(raw_row["hours_credits_raw"])
    cap_min, cap_max = parse_capacity(raw_row["capacity_raw"])

    students_raw = raw_row["students_raw"].strip()
    students = int(students_raw) if students_raw.isdigit() else None

    ccid = raw_row["ccid"]

    return {
        "course_id": raw_row["course_id"],
        "class_name": raw_row["class_name"],
        "program": parse_program(raw_row["class_name"]),
        "course_name": subject["name"],
        "category": subject["category"],
        "pe_activity": subject["pe_activity"],
        "year_long": subject["year_long"],
        "merged_note": subject["merged_note"],
        "remark": subject["remark"],
        "english_taught": subject["english_taught"],
        "group": raw_row["group"],
        "type": raw_row["type_raw"],
        "hours": hours,
        "credits": credits,
        "students": students,
        "capacity_min": cap_min,
        "capacity_max": cap_max,
        "teacher": raw_row["teacher"],
        "open_for_other_departments": parse_open_for_other_departments(
            raw_row["open_for_other_departments_raw"]
        ),
        "ccid": ccid,
        "division": division,
        "source_url": config.course_detail_url(sem, ccid) if ccid else None,
        "raw": {
            "time": raw_row["time_raw"],
            "subject_html": raw_row["subject_html"],
        },
        "parsed": time_info,
    }
