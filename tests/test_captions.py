"""Table and picture captions, and how they are numbered."""

from pathlib import Path

import pytest
from hwpx import HwpxDocument

from helpers import HP, _new_numbers, _png, _text
from md2hwpx.convert import DEFAULT_TEMPLATE as TEMPLATE
from md2hwpx.convert import convert, convert_markdown
from md2hwpx.source import ConversionError, caption_numbering, references


def test_convert_caption_numbers_restart_in_each_chapter(tmp_path):
    (tmp_path / "a.png").write_bytes(_png())
    md = tmp_path / "chapters.md"
    md.write_text(
        "# 1장\n\n[표] 첫 표\n| a |\n|---|\n| 1 |\n\n[그림] 첫 그림\n![](a.png)\n\n"
        "## 1.1\n\n[표] 둘째 표\n| b |\n|---|\n| 2 |\n\n"
        "# 2장\n\n[표] 장2 표1\n| c |\n|---|\n| 3 |\n\n[그림] 장2 그림1\n![](a.png)\n",
        encoding="utf-8",
    )
    out = tmp_path / "chapters.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    # The number is the chapter (level 1 heading) and the object's own count within it.
    assert [_text(t.caption.element) for t in doc.tables.all] == ["[표 1-1] 첫 표", "[표 1-2] 둘째 표", "[표 2-1] 장2 표1"]
    pictures = [_text(pic.find(f"{HP}caption")) for p in doc.paragraphs for pic in p.element.iter(f"{HP}pic")]
    assert pictures == ["[그림 1-1] 첫 그림", "[그림 2-1] 장2 그림1"]


def test_convert_chapter_start(tmp_path):
    out = tmp_path / "out.hwpx"
    markdown = (
        "[표] 장 앞\n| a |\n|---|\n| 0 |\n\n# 장\n\n[표 #첫] 첫\n| b |\n|---|\n| 1 |\n\n"
        "# 다음 장\n\n[표] 둘\n| c |\n|---|\n| 2 |\n\n[@첫] 참조\n"
    )

    convert_markdown(markdown, tmp_path, TEMPLATE, out, chapter_start=3)

    doc = HwpxDocument.open(out)
    # The first chapter is 3; a table before it keeps its number without one, and references read the chapter.
    assert [_text(t.caption.element) for t in doc.tables.all] == ["[표 1] 장 앞", "[표 3-1] 첫", "[표 4-1] 둘"]
    assert "표 3-1 참조" in [p.text for p in doc.paragraphs]


def test_convert_captions(tmp_path):
    (tmp_path / "a.png").write_bytes(_png())
    md = tmp_path / "cap.md"
    md.write_text(
        "[표] 표 캡션\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "[그림] 그림 캡션\n\n![](a.png)\n\n"
        "[표] 표가 뒤따르지 않음\n\n문단\n\n"
        "[표] 둘째 표\n| c |\n|---|\n\n"
        "[표] 코드 캡션\n\n```\nx = 1\n```\n",
        encoding="utf-8",
    )
    out = tmp_path / "cap.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    caption = doc.tables.all[0].caption
    # No level 1 heading here, so nothing is in a chapter and the numbers stay plain.
    assert (caption.side, _text(caption.element)) == ("TOP", "[표 1] 표 캡션")
    assert _text(doc.tables.all[1].caption.element) == "[표 2] 둘째 표"
    code_caption = doc.tables.all[2].caption
    assert (code_caption.side, _text(code_caption.element)) == ("TOP", "[표 3] 코드 캡션")
    pic = next(e for p in doc.paragraphs for e in p.element.iter(f"{HP}pic"))
    pic_caption = pic.find(f"{HP}caption")
    assert pic_caption.get("side") == "BOTTOM"
    assert _text(pic_caption) == "[그림 1] 그림 캡션"
    assert [p.text for p in doc.paragraphs if p.text] == ["[표] 표가 뒤따르지 않음", "문단"]

    style = doc.styles.resolve("표그림 제목")
    caption_paragraphs = [p for t in doc.tables.all for p in t.caption.paragraphs]
    for p in caption_paragraphs:
        assert (int(p.style_id_ref), int(p.para_pr_id_ref), int(p.char_pr_id_ref)) == (
            style.id, style.para_pr_id_ref, style.char_pr_id_ref
        )
    pic_p = pic_caption.find(f".//{HP}p")
    assert (pic_p.get("styleIDRef"), pic_p.get("paraPrIDRef")) == (str(style.id), str(style.para_pr_id_ref))
    assert pic_p.find(f"{HP}run").get("charPrIDRef") == str(style.char_pr_id_ref)


def test_convert_alt_text_captions(tmp_path):
    (tmp_path / "a.png").write_bytes(_png())
    md = tmp_path / "alt.md"
    md.write_text(
        "![대체 텍스트 제목](a.png)\n\n"
        "[그림] 줄로 쓴 제목\n![대체 텍스트](a.png)\n\n"  # the "[그림]" line comes first
        "![](a.png)\n\n"  # no alt text: no caption, not counted
        "![ *기울임* 제목 ](a.png){width=50%}\n\n"
        "# 헤딩 ![헤딩 안 그림](a.png)\n",  # alt text in a heading stays its text
        encoding="utf-8",
    )
    out = tmp_path / "alt.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    pics = [e for p in doc.paragraphs for e in p.element.iter(f"{HP}pic")]
    captions = [pic.find(f"{HP}caption") for pic in pics]
    assert [c is not None and _text(c) for c in captions] == [
        "[그림 1] 대체 텍스트 제목",
        "[그림 2] 줄로 쓴 제목",
        False,
        "[그림 3] 기울임 제목",
    ]
    assert captions[0].get("side") == "BOTTOM"
    italic = [
        run.get("charPrIDRef") for run in captions[3].iter(f"{HP}run") if "".join(run.itertext()) == "기울임"
    ]
    assert italic and "italic" in doc.styles.char_property(italic[0]).child_attributes
    assert "헤딩 헤딩 안 그림" in [p.text for p in doc.paragraphs]


def test_convert_caption_numbers_are_hancoms_own(tmp_path):
    (tmp_path / "a.png").write_bytes(_png())
    md = tmp_path / "numbers.md"
    md.write_text(
        "# 장\n\n[표] 표 캡션\n\n| a |\n|---|\n| 1 |\n\n```\n캡션 없는 코드\n```\n\n"
        "![](a.png)\n\n[그림] 그림 캡션\n\n![](a.png)\n",
        encoding="utf-8",
    )
    out = tmp_path / "numbers.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    tables = [e for p in doc.paragraphs for e in p.element.iter(f"{HP}tbl")]
    pics = [e for p in doc.paragraphs for e in p.element.iter(f"{HP}pic")]
    # The caption's number is an hp:autoNum, as Hancom writes it, holding the count as its cached value.
    auto = tables[0].find(f"{HP}caption").find(f".//{HP}autoNum")
    assert (auto.get("numType"), auto.get("num")) == ("TABLE", "1")
    assert auto.find(f"{HP}autoNumFormat").get("type") == "DIGIT"
    assert pics[1].find(f"{HP}caption").find(f".//{HP}autoNum").get("numType") == "PICTURE"
    # Hancom counts every table and picture: those without a caption are kept out of the count.
    assert [t.get("numberingType") for t in tables] == ["TABLE", "NONE"]
    assert [p.get("numberingType") for p in pics] == ["NONE", "PICTURE"]
    # A chapter starts the table and picture numbers over, on its heading.
    assert _new_numbers(doc.paragraphs[1]) == ["PICTURE", "TABLE"]


def test_convert_numbers_captions_through_the_document(tmp_path):
    (tmp_path / "a.png").write_bytes(_png())
    md = tmp_path / "document.md"
    md.write_text(
        "---\ncaption-numbering: document\n---\n\n"
        "# 첫 장\n\n[표] 하나\n\n| a |\n|---|\n| 1 |\n\n[그림] 하나\n\n![](a.png)\n\n"
        "# 둘째 장\n\n[표] 둘\n\n| b |\n|---|\n| 2 |\n\n[그림] 둘\n\n![](a.png)\n\n"
        "[새 번호 표]\n[표] 다시 하나\n\n| c |\n|---|\n| 3 |\n",
        encoding="utf-8",
    )
    out = tmp_path / "document.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    pics = [e for p in doc.paragraphs for e in p.element.iter(f"{HP}pic")]
    # No chapter number, and a chapter does not start the count over; [새 번호] still does.
    assert [_text(t.caption.element) for t in doc.tables.all] == ["[표 1] 하나", "[표 2] 둘", "[표 1] 다시 하나"]
    assert [_text(pic.find(f"{HP}caption")) for pic in pics] == ["[그림 1] 하나", "[그림 2] 둘"]
    headings = [p for p in doc.paragraphs if p.text in ("첫 장", "둘째 장")]
    assert [_new_numbers(h) for h in headings] == [[], []]


def test_caption_numbering_from_front_matter(tmp_path):
    def md(name: str, text: str) -> Path:
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return path

    plain = md("plain.md", "# 장\n")
    chapter = md("chapter.md", "---\ntitle: 제목\ncaption-numbering: chapter\n---\n")
    document = md("document.md", "---\ncaption-numbering: 'document'\n---\n")
    in_body = md("body.md", "본문\n\ncaption-numbering: document\n")
    unknown = md("unknown.md", "---\ncaption-numbering: section\n---\n")

    assert caption_numbering([plain]) == "chapter"
    assert caption_numbering([chapter]) == "chapter"
    # Quoted as YAML may be; a file that does not say leaves it to the one that does.
    assert caption_numbering([plain, document, document]) == "document"
    # Only the front matter says it, not the body.
    assert caption_numbering([in_body]) == "chapter"
    with pytest.raises(ConversionError, match=r"unknown\.md: caption-numbering .* section"):
        caption_numbering([unknown])
    # Files that disagree: a document has one way, so neither is chosen.
    with pytest.raises(ConversionError, match=r"chapter\.md 는 'chapter', .*document\.md 는 'document'"):
        caption_numbering([chapter, plain, document])


def test_convert_references_read_caption_numbers(tmp_path):
    (tmp_path / "a.png").write_bytes(_png())
    md = tmp_path / "refs.md"
    md.write_text(
        "# 1장\n\n앞의 [[@구조]] 와 [@결과] 를 본다.\n\n"
        "[표 #결과] 실험 결과\n| [@결과] 셀 |\n|---|\n| 1 |\n\n"
        "# 2장 [@구조]\n\n[표] 이름 없는 표\n| b |\n|---|\n\n"
        "[그림 #구조] 시스템 구조\n![](a.png)\n\n"
        "**굵은 [@구조]**, `[@구조]` 코드, [링크 [@결과]](http://x)\n",
        encoding="utf-8",
    )
    out = tmp_path / "refs.hwpx"

    assert convert_markdown(md.read_text(encoding="utf-8"), tmp_path, TEMPLATE, out) == {}

    doc = HwpxDocument.open(out)
    texts = [p.text for p in doc.paragraphs if p.text]
    # Ahead of the caption too; the brackets around one stay as written, inline code stays code.
    assert "앞의 [그림 2-1] 와 표 1-1 를 본다." in texts
    assert "2장 그림 2-1" in texts
    assert "굵은 그림 2-1, [@구조] 코드, 링크 표 1-1" in texts
    # The name is not part of the caption.
    assert [_text(t.caption.element) for t in doc.tables.all] == ["[표 1-1] 실험 결과", "[표 2-1] 이름 없는 표"]
    assert doc.tables.all[0].cell(0, 0).text == "표 1-1 셀"
    pictures = [_text(pic.find(f"{HP}caption")) for p in doc.paragraphs for pic in p.element.iter(f"{HP}pic")]
    assert pictures == ["[그림 2-1] 시스템 구조"]


def test_convert_references_numbered_through_the_document(tmp_path):
    md = tmp_path / "refs.md"
    md.write_text(
        "---\ncaption-numbering: document\n---\n# 1장\n\n[표] 첫 표\n| a |\n|---|\n\n"
        "# 2장\n\n[표 #둘째] 둘째 표\n| b |\n|---|\n\n[@둘째] 참고\n",
        encoding="utf-8",
    )
    out = tmp_path / "refs.hwpx"

    convert(md, TEMPLATE, out)

    assert "표 2 참고" in [p.text for p in HwpxDocument.open(out).paragraphs]


def test_convert_unresolved_references_stay_as_written(tmp_path):
    md = tmp_path / "refs.md"
    md.write_text(
        "[표 #같음] 하나\n| a |\n|---|\n\n[표 #같음] 둘\n| b |\n|---|\n\n"
        "[표 #글] 뒤에 표가 없어 글로 남는 줄\n\n"
        "[@같음], [@없음], [@글]\n",
        encoding="utf-8",
    )
    out = tmp_path / "refs.hwpx"

    unresolved = convert_markdown(md.read_text(encoding="utf-8"), tmp_path, TEMPLATE, out)

    assert unresolved == {"같음": "duplicate", "없음": "missing", "글": "missing"}
    texts = [p.text for p in HwpxDocument.open(out).paragraphs]
    assert "[@같음], [@없음], [@글]" in texts
    assert "[표 #글] 뒤에 표가 없어 글로 남는 줄" in texts


def test_references_lines():
    markdown = (
        "---\ntitle: x\n---\n[@a] 와\n[@b], [@a]\n\n| h |\n|---|\n| [@c] |\n\n"
        "`[@코드]`\n\n```\n[@코드]\n```\n"
    )

    # Front matter counts, a table cell's line is its row's, code is not text.
    assert references(markdown) == [(4, "a"), (5, "b"), (5, "a"), (9, "c")]


def test_convert_table_with_references_sized_by_their_numbers(tmp_path):
    md = tmp_path / "refs.md"
    # A long name in a cell; the second table holds the same text typed out.
    md.write_text(
        "[표 #성능-처리량-실험결과-요약표] 결과\n| 항목 | 참조 |\n|---|---|\n| 처리량 측정값 | [@성능-처리량-실험결과-요약표] |\n\n"
        "| 항목 | 참조 |\n|---|---|\n| 처리량 측정값 | 표 1 |\n",
        encoding="utf-8",
    )
    out = tmp_path / "refs.hwpx"

    convert(md, TEMPLATE, out)

    referenced, typed = HwpxDocument.open(out).tables.all
    def sizes(table):
        return [(c.element.find(f"{HP}cellSz").get("width"), c.element.find(f"{HP}cellSz").get("height"))
                for row in range(2) for c in (table.cell(row, 0), table.cell(row, 1))]

    assert referenced.cell(1, 1).text == "표 1"
    assert sizes(referenced) == sizes(typed)


def test_convert_caption_with_a_line_break_keeps_its_order(tmp_path):
    out = tmp_path / "out.hwpx"

    convert_markdown("[표] 첫 줄\\\n둘째 줄\n\n| a |\n|---|\n| 1 |\n", tmp_path, TEMPLATE, out)

    [table] = HwpxDocument.open(out).tables.all
    # The number comes right after "[표 ", and the line break stays between the title's two lines.
    assert _text(table.caption.element) == "[표 1] 첫 줄둘째 줄"
    last = table.caption.element.findall(f".//{HP}t")[-1]
    assert (last.text, [(child.tag, child.tail) for child in last]) == ("] 첫 줄", [(f"{HP}lineBreak", "둘째 줄")])
