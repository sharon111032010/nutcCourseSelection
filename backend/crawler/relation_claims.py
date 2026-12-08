"""Conservative, non-identity diagnostics for source merge annotations.

``raw_text`` is the entire original parser field, including any HTML. The
separate ``matched_text`` is decoded visible text, not an original HTML slice.
Parsing a claim never establishes a relationship between observations.
"""
import re
from html.parser import HTMLParser


PARSER_VERSION = "merge-claim-v1"

# These are the textual fields currently returned by parse_course_list_html.
_TEXT_FIELDS = (
    "course_id", "class_name", "subject_html", "group", "time_raw", "type_raw",
    "hours_credits_raw", "students_raw", "teacher", "capacity_raw",
    "open_for_other_departments_raw",
)
_MARKER = re.compile(r"合併至|另併|合併(?:到|往|於)?")
_END = re.compile(r"[\n\r()（）\[\]【】「」『』。]")
_MULTIPLE = re.compile(r"[,，、/／;；+＋&＆及與和或]")
# A closing bracket ends the matched annotation, but a following connector
# can continue the target list outside it. Treat even an unknown continuation
# as ambiguous rather than accepting the first target as complete.
_AFTER_CLOSING = re.compile(r"^[ \t]*[)）\]】」』]+[ \t\r\n]*[,，、/／;；+＋&＆及與和或]")
# This deliberately recognizes only a narrow class-name shape. It is not a
# class lookup, a class code, or proof that such a class exists.
_CLASS_NAME = re.compile(
    r"(?:(?![一二三四五六])[\u3400-\u9fff])+[一二三四五六]"
    r"(?:[甲乙丙丁戊己庚辛壬癸Ａ-ＺA-Z]|[0-9０-９]+)"
)
_BLOCK_TAGS = {"br", "p", "div", "li", "tr", "td"}


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        elif not self.hidden and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if not self.hidden and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        elif not self.hidden and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def extract_relation_claims(raw):
    """Extract possible source claims without changing ``raw`` or clean data.

    ``parsed`` only means a narrow "合併至" text form was recognized.
    Other-merge notes, unknown forms, multiple targets and unrecognized target
    shapes remain unresolved or ambiguous; no class code is inferred.
    """
    claims = []
    for field in _TEXT_FIELDS:
        original = raw.get(field)
        if not isinstance(original, str) or not original:
            continue
        if field == "subject_html":
            parser = _VisibleText()
            parser.feed(original)
            parser.close()
            text = "".join(parser.parts)
        else:
            text = original
        markers = list(_MARKER.finditer(text))
        for marker in markers:
            end = _END.search(text, marker.end())
            fragment = text[marker.start():end.start() if end else len(text)]
            target = fragment[len(marker.group()):].strip()
            relation_type = ("merged_into" if marker.group() == "合併至" else
                             "other_merge" if marker.group() == "另併" else "unknown_merge")
            status = "unresolved"
            declared_target = None
            # An opening bracket immediately after a target can introduce
            # another target or qualification; do not silently discard it.
            if (len(markers) > 1 or _MULTIPLE.search(target) or
                    (end and (end.group() in "([（【「『" or
                              _AFTER_CLOSING.match(text[end.start():])))):
                status = "ambiguous"
            elif relation_type == "merged_into" and _CLASS_NAME.fullmatch(target):
                status = "parsed"
                declared_target = target
            claims.append({
                "relation_type": relation_type,
                "raw_text": original,
                "matched_text": fragment,
                "source_field": field,
                "declared_target_class": declared_target,
                "parse_status": status,
                "parser_version": PARSER_VERSION,
            })
    return claims
