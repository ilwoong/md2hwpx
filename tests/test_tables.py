"""Tables and code blocks (a code block is a 1x1 table): layout, widths, row heights, highlighting."""

from hwpx import HwpxDocument
from hwpx.form_fit.measure import estimate_text_width, measure, resolve_slot_metrics
from hwpx.layout import lint_layout
from hwpx.oxml.table_sizes import grid_widths_of

from helpers import (
    BODY_LEFT, BODY_WIDTH, HP, TEXT_WIDTH, _template_renaming, _template_with_code_style,
    _template_without_bullet_styles, _text,
)
from md2hwpx.convert import DEFAULT_TEMPLATE as TEMPLATE
from md2hwpx.convert import _highlight, convert
from md2hwpx.tables import TextStyles, _slot, column_widths


def test_convert_code_block(tmp_path):
    md = tmp_path / "code.md"
    md.write_text('```python\ndef f():\n    """doc\n    string"""\n\n    return 1\n```\n', encoding="utf-8")
    out = tmp_path / "code.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    table = doc.tables.all[0]
    assert (table.row_count, table.column_count) == (1, 1)
    # A line of space above and below, none at the sides, as a table.
    margin = table.element.find(f"{HP}outMargin").attrib
    assert margin == {"left": "0", "right": "0", "top": "1400", "bottom": "1400"}
    paragraphs = table.cell(0, 0).paragraphs
    assert [p.text for p in paragraphs] == ["def f():", '    """doc', '    string"""', "", "    return 1"]
    colors = {}
    for p in paragraphs:
        assert doc.styles.paragraph_property(p.para_pr_id_ref).line_spacing.value == 140
        for run in p.runs:
            char_pr_id = run.element.get("charPrIDRef")
            assert doc.styles.char_property(char_pr_id).attributes["height"] == "900"
            assert doc.styles.font_face(char_pr_id, "HANGUL") == "D2Coding"
            colors[run.text] = doc.styles.char_property(char_pr_id)
    # Pygments "default" style: keyword green bold, function name blue, string red italic.
    assert colors["def"].attributes["textColor"] == "#008000" and "bold" in colors["def"].child_attributes
    assert colors["f"].attributes["textColor"] == "#0000FF"
    assert colors['    string"""'].attributes["textColor"] == "#BA2121"
    assert "italic" in colors['    string"""'].child_attributes


def test_convert_code_block_without_language(tmp_path):
    md = tmp_path / "plain.md"
    md.write_text("```\ndef f():\n```\n\n```nosuchlang\nx\n```\n", encoding="utf-8")
    out = tmp_path / "plain.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    runs = [run for table in doc.tables.all for p in table.cell(0, 0).paragraphs for run in p.runs]
    assert [run.text for run in runs] == ["def f():", "x"]
    assert all(doc.styles.char_property(run.element.get("charPrIDRef")).attributes["textColor"] == "#000000" for run in runs)


def test_convert_console_code_block(tmp_path):
    # A console fence: the shell session lexers read "(gdb) " as a virtualenv prompt, a token the style
    # has no entry for, and leave the last line without a "\n" unhighlighted.
    md = tmp_path / "console.md"
    md.write_text(
        "```console\nASR-9010:/disk0:/var/tmp$ pidin | grep locald\n221309   1 locald_DSC\n(gdb) x/4xi 0x42371e4\n(gdb) c\n```\n",
        encoding="utf-8",
    )
    out = tmp_path / "console.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    paragraphs = doc.tables.all[0].cell(0, 0).paragraphs
    assert [p.text for p in paragraphs] == [
        "ASR-9010:/disk0:/var/tmp$ pidin | grep locald",
        "221309   1 locald_DSC",
        "(gdb) x/4xi 0x42371e4",
        "(gdb) c",
    ]
    # The prompt takes the color of its Generic.Prompt parent; the last line is highlighted too.
    colors = []
    for p in paragraphs:
        for run in p.runs:
            if run.text in ("(gdb)", "(gdb) c"):
                colors.append(doc.styles.char_property(run.element.get("charPrIDRef")).attributes["textColor"])
    assert colors[:2] == ["#000080"] * 2


def test_convert_table(tmp_path):
    md = tmp_path / "table.md"
    md.write_text(
        "| 왼쪽 | 가운데 | 오른쪽 | 기본 |\n|:--|:-:|--:|---|\n| a | b \\| c | 3 |\n| d |\n\n뒤 문단\n",
        encoding="utf-8",
    )
    out = tmp_path / "table.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    table = doc.tables.all[0]
    assert (table.row_count, table.column_count) == (3, 4)
    texts = [[table.cell(r, c).text for c in range(4)] for r in range(3)]
    assert texts == [["왼쪽", "가운데", "오른쪽", "기본"], ["a", "b | c", "3", ""], ["d", "", "", ""]]

    def bold(cell):
        return "bold" in doc.styles.char_property(cell.paragraphs[0].char_pr_id_ref).child_attributes

    def align(cell):
        return doc.styles.paragraph_property(cell.paragraphs[0].para_pr_id_ref).align.horizontal

    def fill(cell):
        return doc.styles.border_fill_info(cell.element.get("borderFillIDRef")).fill

    header = [table.cell(0, c) for c in range(4)]
    body = [table.cell(1, c) for c in range(4)]
    assert all(bold(cell) and fill(cell) == "#D9D9D9" for cell in header)
    assert not any(bold(cell) or fill(cell) for cell in body)

    def borders(cell):
        info = doc.styles.border_fill_info(cell.element.get("borderFillIDRef"))
        return info.left.type, info.right.type, info.top.type, info.bottom.type

    # The shading keeps the table's border: a fill matched on colour alone would drop all four sides.
    assert all(borders(cell) == ("SOLID",) * 4 for cell in header + body)
    # A line of space above and below, none at the sides.
    margin = table.element.find(f"{HP}outMargin").attrib
    assert margin == {"left": "0", "right": "0", "top": "1400", "bottom": "1400"}
    # The header row repeats on each page the table runs on to.
    assert table.element.get("repeatHeader") == "1"
    assert [cell.element.get("header") for cell in header + body] == ["1"] * 4 + ["0"] * 4
    assert [align(cell) for cell in body[:3]] == ["LEFT", "CENTER", "RIGHT"]
    # The header row's look is the template's 표 헤더 style (bold, centred); a column's alignment comes first.
    assert [align(cell) for cell in header] == ["LEFT", "CENTER", "RIGHT", "CENTER"]
    # 바탕글 with 휴먼명조, so the 본문 first-line indent does not push the text in from the left edge.
    plain, header_style = doc.styles.resolve("바탕글"), doc.styles.resolve("표 헤더")
    for cell in header + body:
        paragraph = cell.paragraphs[0]
        assert int(paragraph.style_id_ref) == (header_style if cell in header else plain).id
        assert int(doc.styles.paragraph_property(paragraph.para_pr_id_ref).margin.intent) == 0
        assert doc.styles.font_face(paragraph.char_pr_id_ref, "HANGUL") == "휴먼명조"
    # Cell padding, as Hancom's own tables have it: 1.8 mm at the sides, 0.5 mm above and below. The cells
    # leave hasMargin off, so Hancom takes the table's inMargin.
    padding = table.element.find(f"{HP}inMargin").attrib
    assert padding == {"left": "510", "right": "510", "top": "141", "bottom": "141"}
    for cell in header + body:
        assert cell.element.get("hasMargin") != "1"
        # The stored row height holds the padding plus one line of text (1800), or the padding would have
        # no room to show in.
        assert cell.height == 2082
    assert table.element.find(f"{HP}sz").get("height") == str(2082 * 3)
    assert doc.paragraphs[-1].text == "뒤 문단"


def test_convert_table_header_without_header_style(tmp_path):
    # A template without 표 헤더: the header row is in 바탕글 like the others, not bold.
    template = _template_renaming(tmp_path, {"표 헤더": "다른 이름"})
    md = tmp_path / "table.md"
    md.write_text("| 머리 | 둘 |\n|---|---|\n| a | b |\n", encoding="utf-8")
    out = tmp_path / "table.hwpx"

    convert(md, template, out)

    doc = HwpxDocument.open(out)
    table = doc.tables.all[0]
    plain = doc.styles.resolve("바탕글")
    for c in range(2):
        paragraph = table.cell(0, c).paragraphs[0]
        assert int(paragraph.style_id_ref) == plain.id
        assert "bold" not in doc.styles.char_property(paragraph.char_pr_id_ref).child_attributes
        assert table.cell(0, c).height == 2082


def test_convert_table_header_row_takes_its_styles_line_height(tmp_path):
    # 표내부 (한컴돋움 12pt, 160%) as 표 헤더: the header row's lines are 1920 high, the others 바탕글's 1800.
    template = _template_renaming(tmp_path, {"표 헤더": "옛 표 헤더", "표내부": "표 헤더"})
    md = tmp_path / "table.md"
    md.write_text("| 머리 | 둘 |\n|---|---|\n| a | b |\n", encoding="utf-8")
    out = tmp_path / "table.hwpx"

    convert(md, template, out)

    doc = HwpxDocument.open(out)
    table = doc.tables.all[0]
    paragraph = table.cell(0, 0).paragraphs[0]
    assert int(paragraph.style_id_ref) == doc.styles.resolve("표 헤더").id
    assert doc.styles.font_face(paragraph.char_pr_id_ref, "HANGUL") == "한컴돋움"
    assert (table.cell(0, 0).height, table.cell(1, 0).height) == (1920 + 141 * 2, 1800 + 141 * 2)


def test_convert_table_cell_line_breaks(tmp_path):
    md = tmp_path / "lines.md"
    # "<br>" in a cell, as GitHub shows it: the cell's next paragraph. Inline code keeps it as text.
    md.write_text(
        "| 머리<BR/>둘째 | 오른쪽 |\n|---|--:|\n"
        "| 첫 줄 <br> **둘째** 줄<br />`a<br>b` | 짧음<br>긴 둘째 줄 글자 |\n"
        "| 빈 줄 사이<br><br>끝 | x |\n",
        encoding="utf-8",
    )
    out = tmp_path / "lines.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    table = doc.tables.all[0]

    def lines(r, c):
        return [p.text for p in table.cell(r, c).paragraphs]

    assert lines(0, 0) == ["머리", "둘째"]
    assert lines(1, 0) == ["첫 줄", "둘째 줄", "a<br>b"]
    assert lines(1, 1) == ["짧음", "긴 둘째 줄 글자"]
    assert lines(2, 0) == ["빈 줄 사이", "", "끝"]
    char = doc.styles.char_property
    header = table.cell(0, 0).paragraphs
    # Each line takes the cell's look: the header's bold, the column's alignment, its own runs' marks.
    assert all("bold" in char(p.char_pr_id_ref).child_attributes for p in header)
    assert all(doc.styles.paragraph_property(p.para_pr_id_ref).align.horizontal == "RIGHT"
               for p in table.cell(1, 1).paragraphs)
    bold_run = next(run for run in table.cell(1, 0).paragraphs[1].runs if run.text == "둘째")
    assert "bold" in char(bold_run.char_pr_id_ref).child_attributes
    assert doc.styles.font_face(table.cell(1, 0).paragraphs[2].runs[0].char_pr_id_ref, "LATIN") == "D2Coding"
    # A row is as tall as its cell of most lines, each a line high.
    assert [table.cell(r, 0).height for r in range(3)] == [n * 1800 + 141 * 2 for n in (2, 3, 3)]
    # A column is as wide as its longest line wants, not as the cell's lines run together.
    narrow, wide = column_widths([["가나\n가나", "가나가나"]], TEXT_WIDTH, 10)
    assert narrow < wide


def test_convert_tables_flow_across_pages(tmp_path):
    # Taller than a page only once filled: a long code block, and a few rows of long text.
    code = "".join(f"x = {i}\n" for i in range(90))
    rows = "".join(f"| {i} | {'긴 내용 ' * 60} |\n" for i in range(10))
    md = tmp_path / "long.md"
    md.write_text(f"```python\n{code}```\n\n| a | b |\n|---|---|\n{rows}\n- 항목\n\n  | c |\n  |---|\n", encoding="utf-8")
    out = tmp_path / "long.hwpx"

    convert(md, TEMPLATE, out)

    tables = HwpxDocument.open(out).tables.all
    assert len(tables) == 3
    for table in tables:
        assert not table.treat_as_char
        # From the paragraph, so a table in a list item keeps its indent.
        assert table.element.find(f"{HP}pos").get("horzRelTo") == "PARA"
    assert not [f for f in lint_layout(out.read_bytes()).findings if f.code == "TABLE_TALLER_THAN_PAGE"]


def test_convert_table_column_widths(tmp_path):
    md = tmp_path / "widths.md"
    md.write_text(
        "| 번호 | 설명 | `code` |\n|---|---|---|\n"
        "| 1 | 열 너비가 내용 길이에 비례하는지 확인하는 긴 설명 | abcdefgh |\n",
        encoding="utf-8",
    )
    out = tmp_path / "widths.hwpx"

    convert(md, TEMPLATE, out)

    table = HwpxDocument.open(out).tables.all[0]
    widths = [table.cell(0, c).width for c in range(3)]
    # Every column carries its longest cell's text and its own padding, so no cell has to wrap: a width of
    # 1 unit per character would have been too narrow for the short columns, whose padding is 1020 of it.
    assert sum(widths) == TEXT_WIDTH
    assert widths[0] < widths[2] < widths[1]
    for column, text in enumerate(("번호", "code")):
        assert widths[column] - 1020 >= round(estimate_text_width(text, 10))
    assert [table.cell(1, c).width for c in range(3)] == widths


def test_convert_table_row_heights(tmp_path):
    md = tmp_path / "rows.md"
    # A cell taller than one line, and a code block of several lines: each must declare the height it
    # needs, or the table takes more room on the page than it says and pushes the next block away.
    md.write_text(
        "| 짧음 | 긴 설명 |\n|---|---|\n"
        "| a | 이 셀은 좁은 열이라 여러 줄로 접히는 아주 긴 문장을 담고 있습니다. 계속 이어집니다. "
        "본문 폭을 넘을 만큼 문장이 더 길게 이어집니다. |\n\n"
        "```py\n" + "".join(f"x{i} = {i}\n" for i in range(12)) + "```\n",
        encoding="utf-8",
    )
    out = tmp_path / "rows.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    table = doc.tables.all[0]
    # The two cells of the row share the row's height, which holds the taller one's wrapped lines.
    assert table.cell(0, 0).height == table.cell(0, 1).height
    wrapped = table.cell(1, 1)
    lines = measure(wrapped.text, resolve_slot_metrics(wrapped, doc, safety=1.0)).lines
    assert lines > 1
    assert wrapped.height >= lines * 1800 + 141 * 2
    assert table.cell(1, 0).height == wrapped.height  # the short cell takes its row's height too
    assert table.element.find(f"{HP}sz").get("height") == str(
        table.cell(0, 0).height + table.cell(1, 0).height
    )

    # The code block is 12 lines at 1260 each (9pt at 140%), not the one line of a bare table.
    code = doc.tables.all[1].cell(0, 0)
    assert len(code.paragraphs) == 12
    assert code.height == 12 * 1260 + 141 * 2
    assert doc.tables.all[1].element.find(f"{HP}sz").get("height") == str(code.height)
    # One line of code is one code line high, not one line of the cells' 바탕글.
    md.write_text("```\none\n```\n", encoding="utf-8")
    convert(md, TEMPLATE, out)
    assert HwpxDocument.open(out).tables.all[0].cell(0, 0).height == 1260 + 141 * 2


def test_convert_table_row_heights_match_hancom(tmp_path):
    md = tmp_path / "hancom.md"
    # Cells whose text takes 93-100% of their lines' width, with the line counts Hancom laid them out in
    # (its saved lineseg): measured at 93% of the width they took a line more, and the row was a line taller.
    md.write_text(
        "<!-- [cols: 15%, 85%] -->\n| 번호 | 내용 |\n|---|---|\n"
        "| 2 | 표의 셀 높이가 실제 줄 수에 맞는지 확인하기 위한 문장입니다 줄바꿈이 어디서 일 |\n"
        "| 6 | 표의 셀 높이가 실제 줄 수에 맞는지 확인하기 위한 문장입니다 줄바꿈이 어디서 일어나는지 봅니다 "
        "표의 셀 높이가 실제 줄 수에 맞는지 확인하기 위한 문장입니다 줄 |\n"
        "| 21 | HWPX 셀 높이 check 문장 version 1.2.3 에서 width 와 lines 를 비교합니다 test-case |\n\n"
        "<!-- [cols: 60%, 40%] -->\n| 번호 | 내용 |\n|---|---|\n"
        "| 40 | 표의 셀 높이가 실제 줄 수에 맞는지 확인하기 위한 문장입니다 줄바꿈이 어 |\n"
        "| 49 | HWPX 셀 높이 check 문장 version 1.2. |\n",
        encoding="utf-8",
    )
    out = tmp_path / "hancom.hwpx"

    convert(md, TEMPLATE, out)

    tables = HwpxDocument.open(out).tables.all
    heights = [table.cell(r, 1).height for table in tables for r in range(1, table.row_count)]
    assert heights == [lines * 1800 + 141 * 2 for lines in (1, 2, 1, 2, 1)]


def test_convert_row_heights_measure_each_run_in_its_face(tmp_path):
    md = tmp_path / "runs.md"
    # Cells with inline code amid their text, and a code block line, with the line counts Hancom laid them
    # out in (its saved lineseg). The code is D2Coding, half an em to every Latin character: measured in the
    # cell's first face, or in python-hwpx's guess at a face it has no widths for, they took a line less or more.
    text = "앞부분 `inline_code(x, y)` 가운데 표의 셀 높이가 실제 줄 수에 맞는지 확인하기 위"
    more = "한 문장입니다 줄바꿈이 어디서 일어나는지 봅니다 표의 셀 높이가 실제 줄 수에 맞는"
    md.write_text(
        "<!-- [cols: 15%, 85%] -->\n| 번호 | 내용 |\n|---|---|\n"
        f"| 1 | {text} |\n"
        f"| 2 | {text}한 |\n"
        f"| 4 | {text}{more} |\n"
        f"| 7 | {text}{more}지 확인하기 위한 문장입니다 줄바꿈이 어디서 일어나는지 봅니다 표의 셀 높이가 실제 |\n\n"
        "```\nresult = compute_value(alpha, beta, gamma) + offset * scale  # 한글 주석도 들어갑니다 result = compute_v\n```\n",
        encoding="utf-8",
    )
    out = tmp_path / "runs.hwpx"

    convert(md, TEMPLATE, out)

    table, code = HwpxDocument.open(out).tables.all
    assert [table.cell(r, 1).height for r in range(1, 5)] == [lines * 1800 + 141 * 2 for lines in (1, 2, 3, 4)]
    assert code.cell(0, 0).height == 1260 + 141 * 2


def test_cell_slot_is_python_hwpxs(tmp_path):
    # The rows are measured in a slot worked out without python-hwpx's resolve_slot_metrics (slow: see
    # tables.TextStyles): its width, size and layout settings must stay what that function gives.
    md = tmp_path / "slots.md"
    md.write_text(
        "| 머리 `코드` | **굵게** | 오른쪽 |\n|---|:-:|--:|\n"
        "| 긴 문장이 이어집니다 | `code_value()` 와 글 | [링크](http://a.b) |\n| 줄<br>나눔 |  | 3 |\n\n"
        "<!-- [cols: 20%, 80%] -->\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "> - | 들여쓴 | 표 |\n>   |---|---|\n>   | x | y |\n\n"
        "```python\ndef f():\n    return 1\n```\n",
        encoding="utf-8",
    )
    out = tmp_path / "slots.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    text_styles = TextStyles(doc)
    cells = 0
    for table in doc.tables.all:
        grid = grid_widths_of(table.element)
        for r in range(table.row_count):
            for c in range(table.column_count):
                cell = table.cell(r, c)
                theirs = resolve_slot_metrics(cell, doc, safety=1.0)
                assert _slot(cell, grid, text_styles) == (theirs.line_width, theirs.font_pt, theirs.text_style)
                cells += 1
    assert cells == 9 + 4 + 4 + 1


def test_convert_indented_tables_fit_the_body(tmp_path):
    md = tmp_path / "indented.md"
    long = "아주 긴 열 제목을 넣어 표가 본문 폭을 채우게 함"
    md.write_text(
        f"| {long} | {long} |\n|---|---|\n\n"
        f"- 항목\n\n  | {long} | {long} |\n  |---|---|\n\n  ```\n  x\n  ```\n\n"
        f"  - 둘째 수준\n\n    > | {long} | {long} |\n    > |---|---|\n",
        encoding="utf-8",
    )
    out = tmp_path / "indented.hwpx"

    convert(md, _template_without_bullet_styles(tmp_path), out)

    doc = HwpxDocument.open(out)
    placed = []
    for paragraph in doc.paragraphs:
        for table in paragraph.element.iter(f"{HP}tbl"):
            left = int(doc.styles.paragraph_property(paragraph.para_pr_id_ref).margin.left) - BODY_LEFT
            cells = table.find(f"{HP}tr").findall(f"{HP}tc")
            placed.append((left, int(table.find(f"{HP}sz").get("width")),
                           sum(int(c.find(f"{HP}cellSz").get("width")) for c in cells)))
    # Each table, its cells too, ends at the body's right edge however far its paragraph is indented.
    assert [left for left, _, _ in placed] == [0, 1000, 1000, 3000]
    assert all(left + width == BODY_WIDTH and cells == width for left, width, cells in placed)


def test_convert_table_column_percents(tmp_path):
    md = tmp_path / "percents.md"
    md.write_text(
        "[표] 표 제목\n<!-- [cols: 30%, 70%] -->\n| 항목 | 내용 |\n| :--- | :---: |\n| 값 1 | 값 2 |\n\n"
        "<!--\n[cols: 1%, 3%]\n-->\n\n| a | b |\n|---|---|\n\n"  # on its own lines; scaled to 100
        "<!-- [cols: 50%] -->\n| 아주 긴 열 제목을 넣어 넓게 | b |\n|---|---|\n\n"  # not one per column
        "<!-- [cols: 50, 50] -->\n| 아주 긴 열 제목을 넣어 넓게 | b |\n|---|---|\n\n"  # not percents
        "- 항목\n\n  <!-- [cols: 25%, 75%] -->\n  | a | b |\n  |---|---|\n",
        encoding="utf-8",
    )
    out = tmp_path / "percents.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    tables = doc.tables.all
    widths = [[table.cell(0, c).width for c in range(2)] for table in tables]
    # The comment leaves the caption on the table and goes into the document as nothing.
    assert _text(tables[0].caption.element) == "[표 1] 표 제목"
    assert all("cols" not in p.text for p in doc.paragraphs)
    first = sum(widths[0])
    assert first == TEXT_WIDTH
    assert widths[0] == [round(first * 0.3), first - round(first * 0.3)]
    assert widths[1] == [round(first * 0.25), first - round(first * 0.25)]
    # Ignored: the widths come from the text, as without the comment.
    assert widths[2][0] > widths[2][1] and widths[3] == widths[2]
    indented = sum(widths[4])
    assert indented < first and widths[4] == [round(indented * 0.25), indented - round(indented * 0.25)]
    assert [tables[0].cell(1, c).width for c in range(2)] == widths[0]


def test_convert_code_block_takes_the_templates_code_style(tmp_path):
    template = _template_with_code_style(tmp_path)
    md = tmp_path / "code.md"
    md.write_text("```python\ndef f():\n    return 1\n```\n", encoding="utf-8")
    out = tmp_path / "code.hwpx"

    convert(md, template, out)

    doc = HwpxDocument.open(out)
    style = doc.styles.resolve("코드블록")
    cell = doc.tables.all[0].cell(0, 0)
    colors = {}
    for p in cell.paragraphs:
        assert (p.style_id_ref, p.para_pr_id_ref) == (str(style.id), str(style.para_pr_id_ref))
        for run in p.runs:
            char_pr_id = run.element.get("charPrIDRef")
            assert doc.styles.char_property(char_pr_id).attributes["height"] == "1200"
            assert doc.styles.font_face(char_pr_id, "HANGUL") == "한컴돋움"
            colors[run.text] = doc.styles.char_property(char_pr_id)
    # Highlighting still colours the tokens on top of the style.
    assert colors["def"].attributes["textColor"] == "#008000" and "bold" in colors["def"].child_attributes
    # Rows are sized at the style's line height: 12pt at 160%.
    assert cell.height == 2 * 1920 + 141 * 2


def test_convert_code_block_never_closed_keeps_its_last_line(tmp_path):
    md = tmp_path / "open.md"
    md.write_text("~~~python\nfirst\nlast", encoding="utf-8")  # the file ends in the code, without a newline
    out = tmp_path / "open.hwpx"

    convert(md, TEMPLATE, out)

    [table] = HwpxDocument.open(out).tables.all
    assert [p.text for p in table.cell(0, 0).paragraphs] == ["first", "last"]


def test_code_a_lexer_changes_is_kept_as_written():
    # robotframework's lexer gives a tab back as two spaces: the code goes in as it is, without the colours.
    code = ["*** Test Cases ***", "a\tb"]
    assert ["".join(text for text, _ in line) for line in _highlight(code, "robotframework")] == code
