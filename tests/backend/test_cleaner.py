"""cleaner.py 的測試：原始欄位 -> 標準化課程資料（學制／時間／備註解析）。"""

import pytest

from backend import config
from backend.crawler import cleaner
from tests.backend.helpers import make_raw_row


class TestParseProgram:
    @pytest.mark.parametrize(
        ("class_name", "expected"),
        [
            ("資工五甲", {"track": "五專", "grade": 5}),
            ("資工二Ａ", {"track": "二技", "grade": 2}),
            ("資工四1", {"track": "四技", "grade": 4}),
            ("資工四１", {"track": "四技", "grade": 4}),  # 全形數字座號
            ("資研一", {"track": "碩士班", "grade": 1}),
            ("資所專二", {"track": "碩專班", "grade": 2}),
            ("博三", {"track": "博士班", "grade": 3}),
        ],
    )
    def test_known_tracks(self, class_name, expected):
        assert cleaner.parse_program(class_name) == expected

    @pytest.mark.parametrize(
        "class_name",
        [
            "通識三Ｄ",  # 通識虛擬班級的 section 寫法會跟二技撞型，不能誤判
            "體育一Ａ",
            "語言二Ｂ",
            "忠孝仁愛學分學程",  # 任何已知規則都對不上 -> unknown
            "",
        ],
    )
    def test_unknown_returns_none(self, class_name):
        assert cleaner.parse_program(class_name) == {"track": None, "grade": None}


class TestParseTime:
    def test_single_slot(self):
        result = cleaner.parse_time("星期二第５～７節 (2703)")
        assert result["parse_error"] is False
        assert result["no_schedule"] is False
        assert result["sessions"] == [{"day": 2, "periods": [5, 6, 7], "classroom": "2703"}]
        assert (result["day"], result["periods"], result["classroom"]) == (2, [5, 6, 7], "2703")

    def test_multiple_sessions(self):
        result = cleaner.parse_time("星期一第１～２節 (A101)/星期四第３～４節 (A102)")
        assert len(result["sessions"]) == 2
        assert result["sessions"][0]["day"] == 1
        assert result["sessions"][1]["day"] == 4
        # day/periods/classroom 鏡像第一個 session
        assert result["day"] == 1

    def test_comma_and_range_combined(self):
        result = cleaner.parse_time("星期二第２～４、６節 (2703)")
        assert result["sessions"][0]["periods"] == [2, 3, 4, 6]

    def test_empty_is_no_schedule(self):
        result = cleaner.parse_time("")
        assert result["no_schedule"] is True
        assert result["parse_error"] is False
        assert result["sessions"] == []

    def test_unparseable_text_is_parse_error(self):
        # 社團課程這種「中午時間」寫法不屬於任何已知節次標註法
        result = cleaner.parse_time("星期一中午時間 (0000)")
        assert result["sessions"] == []
        assert result["parse_error"] is True
        assert result["no_schedule"] is False

    def test_partially_unparseable(self):
        result = cleaner.parse_time("星期一第１節 (101)/星期二中午時間")
        assert len(result["sessions"]) == 1
        assert result["parse_error"] is True


class TestParseSubject:
    def test_plain_name(self):
        result = cleaner.parse_subject("計算導論")
        assert result == {
            "name": "計算導論",
            "category": None,
            "pe_activity": None,
            "year_long": False,
            "merged_note": None,
            "remark": None,
            "english_taught": False,
        }

    def test_remark_span(self):
        result = cleaner.parse_subject('<span class="note_info">隨班附讀</span>計算導論')
        assert result["remark"] == "隨班附讀"
        assert result["name"] == "計算導論"

    def test_category_suffix(self):
        result = cleaner.parse_subject("生命教育 (生活應用領域)")
        assert result["category"] == "生活應用領域"
        assert result["name"] == "生命教育"

    def test_pe_activity(self):
        result = cleaner.parse_subject("基礎體育 - 游泳")
        assert result["pe_activity"] == "游泳"
        assert result["name"] == "基礎體育"

    def test_year_long_flag(self):
        result = cleaner.parse_subject("<strong>(學年)</strong>專題製作")
        assert result["year_long"] is True
        assert result["name"] == "專題製作"

    def test_merged_note(self):
        result = cleaner.parse_subject("<em>(另併資四1)</em>英文閱讀")
        assert result["merged_note"] == "另併資四1"
        assert result["name"] == "英文閱讀"

    def test_english_taught(self):
        result = cleaner.parse_subject('<span class="ex_prop">全英語授課</span>演算法')
        assert result["english_taught"] is True
        assert result["name"] == "演算法"

    def test_ex_prop_without_english_keyword(self):
        result = cleaner.parse_subject('<span class="ex_prop">雙語課程</span>演算法')
        assert result["english_taught"] is False


class TestNumericParsers:
    def test_hours_credits(self):
        assert cleaner.parse_hours_credits("3 / 3") == (3, 3)
        assert cleaner.parse_hours_credits(" 2/0 ") == (2, 0)
        assert cleaner.parse_hours_credits("沒有格式") == (None, None)
        assert cleaner.parse_hours_credits(None) == (None, None)

    def test_capacity(self):
        assert cleaner.parse_capacity("40 ~ 60") == (40, 60)
        assert cleaner.parse_capacity("上限未知") == (None, None)

    @pytest.mark.parametrize(
        ("raw", "expected"), [("是", True), ("否", False), ("", None), (None, None)]
    )
    def test_open_for_other_departments(self, raw, expected):
        assert cleaner.parse_open_for_other_departments(raw) is expected


class TestCleanCourse:
    def test_default_row(self):
        course = cleaner.clean_course(make_raw_row(), "1151", "day")
        assert course["course_id"] == "C0001"
        assert course["course_name"] == "計算導論"
        assert course["program"] == {"track": "四技", "grade": 4}
        assert course["hours"] == 3
        assert course["credits"] == 3
        assert course["students"] == 50
        assert (course["capacity_min"], course["capacity_max"]) == (40, 60)
        assert course["open_for_other_departments"] is False
        assert course["type"] == "必"
        assert course["division"] == "day"
        assert course["ccid"] == 12345
        assert course["source_url"] == config.course_detail_url("1151", 12345)
        assert course["parsed"]["day"] == 2
        assert course["parsed"]["periods"] == [3, 4]
        assert course["parsed"]["classroom"] == "2703"
        # 原始字樣保留，方便日後 markup 變更時除錯
        assert course["raw"]["time"] == "星期二第３～４節 (2703)"

    def test_no_ccid_means_no_source_url(self):
        course = cleaner.clean_course(make_raw_row(ccid=None), "1151", "night")
        assert course["source_url"] is None
        assert course["division"] == "night"
