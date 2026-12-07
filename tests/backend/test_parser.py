"""parser.py 的測試：純 HTML/JS 文字 -> 原始欄位，不碰網路。"""

import pytest

from backend.crawler import parser

CLSNO_JS = """
var g_Clsno = {
g_Clsno['D1_1151'] = [["A101","資工一甲"],["A102","資工一乙"]];
g_Clsno['D2_1151'] = [["B201","四技二專進修部"]] ;
};
"""

LIST_HTML = """
<table class="grid_view">
<tr><th>序號</th><th>課程代碼</th><th>開課班級</th><th>課程</th><th>組別</th>
<th>上課時間</th><th>必修選修</th><th>節數學分</th><th>人數</th><th>教師</th>
<th>容量</th><th>開放外系</th><th>操作</th></tr>
<tr>
  <td>1</td>
  <td>C0001</td>
  <td>資工四1</td>
  <td>計算導論</td>
  <td>A</td>
  <td>星期二第３～４節 (2703)</td>
  <td>必</td>
  <td>3 / 3</td>
  <td>50</td>
  <td>王小明</td>
  <td>40 ~ 60</td>
  <td>否</td>
  <td><a href="javascript:void(0)" onclick="course_detail(12345)">課程內容</a></td>
</tr>
<tr><td>2</td><td>格子不足的列</td></tr>
</table>
"""


def test_parse_clsno_js_day_division():
    assert parser.parse_clsno_js(CLSNO_JS, "1151", "D1") == [
        ("A101", "資工一甲"),
        ("A102", "資工一乙"),
    ]


def test_parse_clsno_js_night_division():
    # 陣列結尾是 "] ;"（分號前有空格）的格式化變體也要吃得到。
    assert parser.parse_clsno_js(CLSNO_JS, "1151", "D2") == [("B201", "四技二專進修部")]


def test_parse_clsno_js_missing_semester_raises():
    with pytest.raises(ValueError, match="not found"):
        parser.parse_clsno_js(CLSNO_JS, "9999", "D1")


def test_parse_clsno_js_skips_adjacent_semester():
    # 目標學期的陣列之後還貼著其他學期的資料，不能一起吞進來。
    js = "g_Clsno['D1_1151'] = [[\"A101\",\"資工一甲\"]];\ng_Clsno['D1_1152'] = [[\"A201\",\"資工二甲\"]];"
    assert parser.parse_clsno_js(js, "1151", "D1") == [("A101", "資工一甲")]


def test_parse_semester_options_id_select():
    html = (
        '<select id="sem">'
        '<option value="">請選擇</option>'
        '<option value="1151">115(上)</option>'
        '<option value="1152">115(下)</option>'
        "</select>"
    )
    assert parser.parse_semester_options(html) == [
        {"value": "1151", "label": "115(上)"},
        {"value": "1152", "label": "115(下)"},
    ]


def test_parse_semester_options_name_select():
    html = '<select name="sem"><option value="1151">115(上)</option></select>'
    assert parser.parse_semester_options(html) == [{"value": "1151", "label": "115(上)"}]


def test_parse_semester_options_no_select_returns_empty():
    assert parser.parse_semester_options("<html><body></body></html>") == []


def test_has_next_page():
    assert parser.has_next_page('<div class="page"><a href="?_p=2">下一頁</a></div>') is True
    assert parser.has_next_page('<div class="page"><a href="?_p=1">第一頁</a></div>') is False
    assert parser.has_next_page("<html></html>") is False


def test_parse_course_list_html_extracts_row():
    rows = parser.parse_course_list_html(LIST_HTML)
    # 第二列只有兩個格子，應被跳過並留下警告。
    assert len(rows) == 1
    row = rows[0]
    assert row["course_id"] == "C0001"
    assert row["class_name"] == "資工四1"
    assert row["time_raw"] == "星期二第３～４節 (2703)"
    assert row["ccid"] == 12345


def test_parse_course_list_html_no_table_returns_empty():
    assert parser.parse_course_list_html("<html><body></body></html>") == []
