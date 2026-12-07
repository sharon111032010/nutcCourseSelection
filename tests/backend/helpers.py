"""測試共用工具：一列 parser 輸出的原始資料。"""


def make_raw_row(**overrides):
    """parser.parse_course_list_html 的一列輸出格式，預設值是一門正常、
    所有欄位都能被 clean_course 成功解析的課程。"""
    row = {
        "course_id": "C0001",
        "class_name": "資工四1",
        "subject_html": "計算導論",
        "group": "---",
        "time_raw": "星期二第３～４節 (2703)",
        "type_raw": "必",
        "hours_credits_raw": "3 / 3",
        "students_raw": "50",
        "teacher": "王小明",
        "capacity_raw": "40 ~ 60",
        "open_for_other_departments_raw": "否",
        "ccid": 12345,
    }
    row.update(overrides)
    return row
