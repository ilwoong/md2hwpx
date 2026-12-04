"""Convert a Markdown file to HWPX using a template document."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

from hwpx import HwpxDocument
from hwpx.oxml import Style
from hwpx.opc.package import HwpxPackageError
from hwpx.oxml.hyperlink_form import hyperlink_char_pr
from markdown_it.tree import SyntaxTreeNode
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.styles import get_style_by_name
from pygments.util import ClassNotFound

from md2hwpx.images import MISSING_IMAGE, ImageError, length, picture_data, picture_size
from md2hwpx.parser import PARSER, custom_style
from md2hwpx.pieces import (
    MATH, Piece, Run, block_kind, caption_line, cell_lines, equation_script, inline_runs, math_source,
    paragraph_pieces, plain_text, resolve_references, strip_runs, unescape,
)
from md2hwpx.source import ConversionError, caption_numbering, read_markdown
from md2hwpx.tables import (
    CELL_MARGIN_LR, CELL_MARGIN_TB, TextStyles, column_widths, fit_rows, line_count, percent_widths, table_cells,
)
from md2hwpx.toc import TocRequest, add_toc, toc_entries, toc_request

_HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
_HP_P = f"{_HP}p"
# Table cell style "text-align:..." -> paragraph alignment; no style keeps the default.
_ALIGN = {"text-align:left": "LEFT", "text-align:center": "CENTER", "text-align:right": "RIGHT"}
# The template that comes with the package: used when no other is given.
DEFAULT_TEMPLATE = Path(__file__).resolve().parent / "template.hwpx"
HEADING_STYLE = "개요 {}"  # .format(level)
BODY_STYLE = "본문"
PLAIN_STYLE = "바탕글"
CAPTION_STYLE = "표그림 제목"
CODE_STYLE = "코드블록"  # optional: without it, code blocks use CODE_FONT, CODE_SIZE and CODE_LINE_SPACING
HEADER_STYLE = "표 헤더"  # optional: without it, a table's header row is in PLAIN_STYLE like the other rows
# optional, .format(level) from 1: without "글머리표 1" (one with a bullet), bullet items are BODY_STYLE with
# python-hwpx's bullets
BULLET_STYLE = "글머리표 {}"
HEADER_FILL = "#D9D9D9"
TABLE_BORDER = {"border_color": "#000000", "border_width": "0.12 mm"}  # the template's table border
TABLE_SIDES = ["LEFT", "RIGHT", "TOP", "BOTTOM"]
LIST_MAX_LEVEL = 3  # deeper items are kept at this level (with 글머리표 styles: at the last of them)
LIST_INDENT = 1000  # HWPUNIT added to the left margin per list level, as the template's 개요 styles step
QUOTE_INDENT = 1000  # HWPUNIT added to the left margin per quote depth
QUOTE_BAR = {"border_color": "#A6A6A6", "border_width": "0.7 mm"}  # left bar of a quote
QUOTE_BAR_GAP = 850  # HWPUNIT between the quote bar and the text
RULE_LINE = {"border_color": "#808080", "border_width": "0.12 mm"}  # thematic break
# Hancom's running numbers (hp:newNum / hp:autoNum numType) a "[새 번호]" line can start over.
NUMBERS = {"쪽": "PAGE", "표": "TABLE", "그림": "PICTURE", "수식": "EQUATION"}
CAPTION_GAP = 850  # HWPUNIT between a table or picture and its caption
# A picture is laid out as a character in its paragraph, so it follows that paragraph's alignment: one
# narrower than the body is centred rather than left at the margin.
PICTURE_REDUCED_ALIGN = "CENTER"
OBJECT_SPACING = 1400  # HWPUNIT outside a table, code block or picture, above and below: about one 10pt line
# A code block's shape when the template has no CODE_STYLE.
CODE_FONT = "D2Coding"
CODE_SIZE = 9  # pt
CODE_LINE_SPACING = 140  # %
# The languages a character shape names a font for (hh:fontRef).
FONT_LANGS = ("HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER")
CODE_HIGHLIGHT_STYLE = "default"  # Pygments style
# A blank page's wording: 11pt, in the body font, one line at 160% spacing.
BLANK_PAGE_FONT_SIZE = 11  # pt
EQUATION_SIZE = 10  # pt: an equation's size in text whose character shape has none
BLANK_PAGE_LINE_SPACING = 160  # %
BLANK_PAGE_MARGIN = {"left": 5660, "right": 5660, "top": 1415, "bottom": 1415}  # 20 mm sides, 5 mm above and below


def _line_height(size: int, spacing: int) -> int:
    """One line's height in HWPUNIT, as Hancom draws it: *size* pt (100 HWPUNIT a point) at *spacing* %."""
    return size * 100 * spacing // 100


def _line_metrics(doc: HwpxDocument, style: Style) -> tuple[int, int]:
    """(size in pt, one line's height in HWPUNIT) of *style*.

    Read from the template rather than written here: a table's rows are sized from it, so the template's
    own size and line spacing have to drive that, or a change to them would leave the rows wrong.
    """
    size = int(doc.styles.char_property(style.char_pr_id_ref).attributes["height"]) // 100
    spacing = doc.styles.paragraph_property(style.para_pr_id_ref).line_spacing.value
    return size, _line_height(size, spacing)


class _Caption(NamedTuple):
    """A numbered caption waiting for the table, code block or picture it goes on."""

    runs: list[Run]  # "[표 2-1] " and the title
    before: str  # the text before the number, "[표 2-"
    number: int  # the object's count, which Hancom's own number (see _auto_number) starts from
    num_type: str  # that number's numType (a NUMBERS value)


@dataclass
class _PageStart:
    """What a paragraph does about its page: start a new one, start numbers over, hide the page number."""

    page_break: bool = False
    restarts: set[str] = field(default_factory=set)  # numTypes (NUMBERS values) that start over at 1 there
    hide: bool = False  # the page shows no page number, header or footer
    hide_number: bool = False  # the page shows no page number (a blank page): its header and footer stay

    def add(self, other: _PageStart) -> None:
        """Do what *other* does too."""
        self.page_break |= other.page_break
        self.restarts |= other.restarts
        self.hide |= other.hide
        self.hide_number |= other.hide_number

    def apply(self, paragraph) -> None:
        if self.page_break:
            paragraph.element.set("pageBreak", "1")
        _new_numbers(paragraph, self.restarts)
        if self.hide or self.hide_number:
            _hide_page(paragraph, header_footer=self.hide)


def _blank_page_width(text: str, size: int) -> int:
    """The wording's width for a blank page, in HWPUNIT.

    A character the size of the font itself (1pt = 100 HWPUNIT), a space and other narrow ones half of
    that, and one more character of room. A table sized to the text exactly wraps its last character as
    soon as the face draws a hair wider than the count, which is how a one-line wording came out as two;
    the spare character absorbs it.
    """
    full = size * 100
    width = sum(full if ord(char) > 0x2000 else full // 2 for char in text)
    return max(width, full) + full


def _space_above_below(obj) -> None:
    """Keep about a line of space above and below the table or picture *obj*. Its sides are left as they are:
    none, but for a captioned picture narrower than the body (see _Writer.picture)."""
    margin = obj.element.find(f"{_HP}outMargin")
    margin.set("top", str(OBJECT_SPACING))
    margin.set("bottom", str(OBJECT_SPACING))


def _highlight(code: list[str], lang: str) -> list[list[tuple[str, dict]]]:
    """Split *code* into per-line (text, Pygments token style) runs."""
    try:
        lexer = get_lexer_by_name(lang, stripnl=False, ensurenl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    style = get_style_by_name(CODE_HIGHLIGHT_STYLE)
    lines: list[list[tuple[str, dict]]] = [[]]
    # The shell session lexers split their input by lines ending in "\n", so a final line without one
    # (as code blocks have) is left unhighlighted. The trailing newline's own empty line is dropped below.
    for token, value in lexer.get_tokens("\n".join(code) + "\n"):
        # A style has no entry for every token the lexers make (Generic.Prompt.VirtualEnv, say):
        # take the nearest parent it does have, as Pygments' own formatters do.
        while token.parent is not None and not style.styles_token(token):
            token = token.parent
        for k, part in enumerate(value.split("\n")):
            if k:
                lines.append([])
            if part:
                lines[-1].append((part, style.style_for_token(token)))
    lines = lines[:-1]
    # A lexer that does not give its input back as it is (robotframework's writes a tab as two spaces): the code
    # as written, without the colours.
    if code and lang != "text" and ["".join(text for text, _ in line) for line in lines] != code:
        return _highlight(code, "text")
    return lines


def _paragraph_styles(doc: HwpxDocument) -> dict[str, Style]:
    """The document's paragraph styles by name: what a custom-style div can name."""
    return {style.name: style for style in doc.styles.values() if style.type == "PARA"}


class _Writer:
    """Writes the block tree of a Markdown document into an HWPX document."""

    def __init__(self, doc: HwpxDocument, base_dir: Path, by_chapter: bool, chapter_start: int = 1):
        self.doc = doc
        self.base_dir = base_dir
        self.by_chapter = by_chapter  # captions are numbered within each chapter, else through the document
        self.chapter_start = chapter_start  # the number of the first chapter in captions
        # Styles are resolved once: python-hwpx looks a style name up by walking all of header.xml,
        # which grows with every character and paragraph shape the conversion adds.
        self.body_style = doc.styles.resolve(BODY_STYLE)
        self.plain_style = doc.styles.resolve(PLAIN_STYLE)
        self.caption_style = doc.styles.resolve(CAPTION_STYLE)
        self.heading_styles: dict[int, Style] = {}
        self.paragraph_styles = _paragraph_styles(doc)
        # Code blocks take the template's 코드블록 style if it has one, else D2Coding 9pt at 140%.
        self.code_style = self.paragraph_styles.get(CODE_STYLE)
        if self.code_style is None:
            self.code_line_height = _line_height(CODE_SIZE, CODE_LINE_SPACING)
        else:
            self.code_line_height = _line_metrics(doc, self.code_style)[1]
        # Inline code takes the 코드블록 style's font for each language, not its size; without it, D2Coding.
        style_fonts = {} if self.code_style is None else {
            lang: face for lang in FONT_LANGS if (face := doc.styles.font_face(self.code_style.char_pr_id_ref, lang))
        }
        self.code_fonts = style_fonts or {lang: CODE_FONT for lang in FONT_LANGS}
        self.text_style = self.body_style  # of text paragraphs: 본문, or the custom-style div's they are in
        # add_table / add_picture take only the style id from style=, so pass its paragraph shape too.
        self.body = {"style": self.body_style, "para_pr_id_ref": self.body_style.para_pr_id_ref}
        # A picture is laid out as a character in its paragraph, so it takes the plain 바탕글 style:
        # 본문 indents its first line, which would push the picture in from the left.
        self.picture_body = {"style": self.plain_style, "para_pr_id_ref": self.plain_style.para_pr_id_ref}
        # The template's 바탕글 size and line height: a table's columns and rows are sized from them.
        self.plain_size, self.plain_line_height = _line_metrics(doc, self.plain_style)
        # A table's header row takes the template's 표 헤더 style if it has one, its rows that line height.
        self.header_style = self.paragraph_styles.get(HEADER_STYLE, self.plain_style)
        self.header_line_height = _line_metrics(doc, self.header_style)[1]
        # Bullet items take the template's 글머리표 1, 글머리표 2, ... styles, as many as it has in a row from 1,
        # each with the left margin its paragraph shape gives (none: 0). One whose shape has no bullet is some
        # other style of that name: it and those after it are not used.
        self.bullet_styles: list[tuple[Style, int]] = []
        while style := self.paragraph_styles.get(BULLET_STYLE.format(len(self.bullet_styles) + 1)):
            shape = doc.styles.paragraph_property(style.para_pr_id_ref)
            if shape.heading.type != "BULLET":
                break
            self.bullet_styles.append((style, int(shape.margin.left or 0)))
        # The 표그림 제목 size and line height: a picture leaves room below it for its caption's lines.
        self.caption_size, self.caption_line_height = _line_metrics(doc, self.caption_style)
        # The page body a 본문 paragraph can fill.
        margin = doc.styles.paragraph_property(self.body_style.para_pr_id_ref).margin
        size, page = doc.page.size(), doc.page.margins()
        self.body_left = int(margin.left)
        self.body_width = size.width - page.left - page.right - page.gutter - int(margin.left) - int(margin.right)
        self.body_height = size.height - page.top - page.bottom - page.header - page.footer
        # python-hwpx compares each requested shape with every one in the document, and lists all
        # paragraphs to find one by index; with hundreds of pages that adds up, so remember results.
        self._formats: dict[tuple, str] = {}
        self._link_shapes: dict[str | None, str] = {}  # a run's character shape -> the link's on top of it
        self.text_styles = TextStyles(doc)  # shapes' layout settings, for measuring lines
        self._list_headings: dict[tuple, dict] = {}  # (bullet level) / (numbering, level) -> hh:heading
        self._section = doc.sections[-1]  # where new paragraphs go
        self._paragraphs_before = len(doc.paragraphs) - len(self._section.element.findall(_HP_P))
        self.notes: dict[int, SyntaxTreeNode] = {}  # footnote definitions by id, of the Markdown being written
        self.caption: _Caption | None = None  # for the next table, code block or picture
        # Caption numbers count within the chapter: "표 2-1" is the first table of the second level 1 heading.
        self.chapter = 0  # the level 1 heading being written, 0 before the first one
        self.numbers = {"표": 0, "그림": 0}  # within that chapter, or since a "[새 번호 표]" / "[새 번호 그림]"
        # "[표 #이름]" captions by name: what a "[@이름]" reference reads, "표 2-1", or None if two are named so.
        self.names: dict[str, str | None] = {}
        # The references left as they are written, by name: "missing" (no caption is named so) or "duplicate".
        self.unresolved: dict[str, str] = {}
        # Tables, with their width, cell texts and the column percents a "[cols: ...]" comment gave (or None),
        # sized in finish(): a reference in a cell reads its number only then.
        self.tables: list[tuple[object, int, list[list[str]], list[float] | None]] = []
        # Each [TOC] marker: its paragraph index, what it asks for, and what its position asked for (a page
        # break, restart or hiding), done by the TOC's title.
        self.tocs: list[tuple[int, TocRequest, _PageStart]] = []
        self.page_starts: dict[int, _PageStart] = {}  # paragraph index -> what it does about its page
        # Paragraphs already there when the conversion starts (see has_content).
        self._first_content = self.paragraph_count()

    # --- shapes -----------------------------------------------------------------------------

    def _ensure(self, kind: str, **request) -> str:
        key = (kind, repr(sorted(request.items())))
        if key not in self._formats:
            ensure = {
                "para": self.doc.styles.ensure_paragraph_format,
                "char": self.doc.styles.ensure_run,
                "border": self.doc.styles.ensure_border_fill,
            }[kind]
            self._formats[key] = ensure(**request)
        return self._formats[key]

    def para_format(self, base: str | None, **changes) -> str:
        """The paragraph shape *base* with *changes* (doc.styles.ensure_paragraph_format), remembered."""
        return self._ensure("para", base_para_pr_id=base, **changes)

    def char_format(self, base: str | None, **changes) -> str:
        """The character shape *base* with *changes* (doc.styles.ensure_run), remembered."""
        return self._ensure("char", base_char_pr_id=base, **changes)

    def border_fill(self, **request) -> str:
        """doc.styles.ensure_border_fill, remembered."""
        return self._ensure("border", **request)

    def paragraph_count(self) -> int:
        """len(doc.paragraphs), counted in the section XML instead of wrapping every paragraph."""
        return self._paragraphs_before + len(self._section.element.findall(_HP_P))

    def has_content(self) -> bool:
        """Whether anything is written yet. A [TOC] marker counts, though its paragraphs go in only in finish()."""
        return self.paragraph_count() > self._first_content or bool(self.tocs)

    def page_start(self) -> _PageStart:
        """What the next paragraph does about its page."""
        return self.page_starts.setdefault(self.paragraph_count(), _PageStart())

    def new_page(self) -> None:
        """Start a new page at the next paragraph, unless nothing is written yet: the first page is new."""
        if self.has_content():
            self.page_start().page_break = True

    # --- runs -------------------------------------------------------------------------------

    def write_runs(self, paragraph, runs: list[Run], footnotes: bool = True) -> None:
        """Rewrite *paragraph* (holding the plain text of *runs* in one run) with *runs*:
        a run per change of marks, links as hyperlinks, equations, footnotes (dropped if not *footnotes*)."""
        merged: list[Run] = []
        for run in runs:
            if run.note is None and not run.text:
                continue  # markdown-it leaves empty text around emphasis
            if run.note is not None and not footnotes:
                continue
            last = merged[-1] if merged else None
            apart = run.note is not None or MATH in run.marks  # on its own, not text that joins the run before
            if last and last.note is None and not apart and (last.marks, last.url) == (run.marks, run.url):
                merged[-1] = last._replace(text=last.text + run.text)
            else:
                merged.append(run)
        if all(not run.marks and run.url is None and run.note is None for run in merged):
            return
        base = paragraph.char_pr_id_ref
        paragraph.clear_text()
        for run in merged:
            if run.note is not None:
                self.add_footnote(paragraph, run.note)
            elif MATH in run.marks:
                # An equation Hancom's editor opens, laid out as a character, at the size of the text around it.
                size = self.text_styles.font_pt(base) if base is not None else None
                equation = paragraph.add_equation(
                    run.text, base_unit=round((size or EQUATION_SIZE) * 100),
                    char_pr_id_ref=self.run_char_pr(base, run.marks),
                )
                # Out of Hancom's count of equations, as a table or picture without a caption is.
                equation.element.set("numberingType", "NONE")
            elif run.url is None:
                paragraph.add_run(run.text, char_pr_id_ref=self.run_char_pr(base, run.marks))
            else:
                # Hancom's link look (blue, underlined) on top of the run's own marks. Remembered:
                # hyperlink_char_pr compares the shape with every one in the document.
                shape = self.run_char_pr(base, run.marks)
                if shape not in self._link_shapes:
                    self._link_shapes[shape] = hyperlink_char_pr(paragraph.section, None, shape)
                # add_hyperlink writes a line break in the text as it is, not as Hancom's: a link a line, the
                # break between them.
                for k, line in enumerate(run.text.split("\n")):
                    if k:
                        paragraph.add_run("\n", char_pr_id_ref=shape)
                    if line:
                        paragraph.add_hyperlink(run.url, line, char_pr_id_ref=self._link_shapes[shape])

    def run_char_pr(self, base: str | None, marks: frozenset[str]) -> str | None:
        """The character shape of a run with *marks* in a paragraph whose own is *base*."""
        if not marks - {MATH}:
            return base
        # None keeps the base's bold / italic / strike, so a bold header cell stays bold.
        return self.char_format(
            base,
            bold=True if "bold" in marks else None,
            italic=True if "italic" in marks else None,
            strike=True if "strike" in marks else None,
            font_by_lang=self.code_fonts if "code" in marks else None,
        )

    def add_footnote(self, paragraph, note_id: int) -> None:
        """A Hancom footnote at the end of *paragraph*; the definition's paragraphs become lines."""
        runs: list[Run] = []
        for block in self.notes[note_id].children:
            if block.type == "paragraph":
                if runs:
                    runs.append(Run("\n"))
                runs += inline_runs(block.children[0].children)
        runs = strip_runs(runs)
        note = self.doc.notes.add_footnote(plain_text(runs), paragraph)
        self.write_runs(note.body_paragraph, runs, footnotes=False)

    def plain(self, paragraph, size: int | None = None, with_runs: bool = True, style: Style | None = None) -> None:
        """Put *paragraph* on 바탕글 (휴먼명조), the style table cells and pictures are set in.

        The 본문 style indents its first line, which would shift a cell's text in from its left edge and
        push a picture in from the left. *size* overrides the style's own size, for the blank page's
        wording. *with_runs* brings the runs already in *paragraph* along, for a paragraph whose text came
        from set_text; a paragraph holding a table instead keeps its own. *style* takes the place of
        바탕글, for a table's header row.
        """
        style = style or self.plain_style
        paragraph.style_id_ref = style.id
        paragraph.para_pr_id_ref = style.para_pr_id_ref
        if not with_runs:
            return
        paragraph.char_pr_id_ref = (
            style.char_pr_id_ref if size is None
            else self.char_format(style.char_pr_id_ref, size=size)
        )
        for run in paragraph.runs:
            run.char_pr_id_ref = paragraph.char_pr_id_ref

    def add_paragraph(self, text: str, style: Style):
        """A new paragraph of *text* in *style*. inherit_style=False: its shapes are the style's, and python-hwpx
        would still list every paragraph of the section to read the last one's, at each paragraph added."""
        return self.doc.add_paragraph(text, style=style, inherit_style=False)

    def text_paragraph(self, runs: list[Run], quote: int, indent: int):
        paragraph = self.add_paragraph(plain_text(runs), self.text_style)
        self.write_runs(paragraph, runs)
        self.place(paragraph, quote, indent)
        return paragraph

    @staticmethod
    def indent_width(quote: int, indent: int) -> int:
        """How far a paragraph at quote depth *quote* and *indent* is indented, in HWPUNIT (see place)."""
        return quote * QUOTE_INDENT + indent

    def width_at(self, quote: int, indent: int) -> int:
        """The body width left for a table or picture at quote depth *quote* and *indent*: it ends where the
        body does, however far its paragraph is indented."""
        return self.body_width - self.indent_width(quote, indent)

    def place(self, paragraph, quote: int, indent: int, bar: bool = True) -> None:
        """Indent *paragraph* by its quote depth and *indent*, with the quote bar on the left."""
        if not quote and not indent:
            return
        layout: dict = {"margins": {"left": self.body_left + self.indent_width(quote, indent)}}
        if quote and bar:
            line = self.border_fill(active_borders=["LEFT"], **QUOTE_BAR)
            # connect: one bar along consecutive quote paragraphs
            layout["border"] = {"borderFillIDRef": line, "offsetLeft": QUOTE_BAR_GAP, "connect": "1"}
        paragraph.para_pr_id_ref = self.para_format(paragraph.para_pr_id_ref, **layout)

    def set_caption(self, obj, side: str) -> None:
        if self.caption is None:
            # Hancom numbers every table and picture, captioned or not: keep this one out of the count.
            obj.element.set("numberingType", "NONE")
            return
        style, caption = self.caption_style, self.caption
        made = obj.set_caption(
            plain_text(caption.runs), side=side, gap=CAPTION_GAP, char_pr_id_ref=style.char_pr_id_ref
        )
        for paragraph in made.paragraphs:
            paragraph.style_id_ref = style.id
            paragraph.para_pr_id_ref = style.para_pr_id_ref
            self.write_runs(paragraph, caption.runs, footnotes=False)
        _auto_number(made.paragraphs[0], caption.before, caption.number, caption.num_type)
        self.caption = None

    def caption_height(self, width: int) -> int:
        """The room the waiting caption takes below a picture when it is *width* wide: the gap and its lines,
        counted as Hancom breaks them (see line_count) at the 표그림 제목 style's line height."""
        style = self.caption_style
        # As set_caption writes it: footnotes dropped, each run in the shape its marks give.
        runs = [
            (unescape(run.text), self.run_char_pr(style.char_pr_id_ref, run.marks))
            for run in self.caption.runs if run.text
        ]
        lines = line_count(
            self.text_styles, style.para_pr_id_ref, "".join(text for text, _ in runs), runs, width, self.caption_size,
            self.text_styles.style(style.para_pr_id_ref, [style.char_pr_id_ref]),
        )
        return CAPTION_GAP + lines * self.caption_line_height

    def take_caption(self, runs: list[Run], following: str | None) -> bool:
        """If *runs* is a "[표] ..." / "[그림] ..." line and *following* (the kind of what comes
        next: a block type or "image") is what it captions, keep it as the next caption."""
        found = caption_line(runs)
        if found is None:
            return False
        kind, name, title = found
        captioned = ("table", "fence", "code_block") if kind == "표" else ("image",)
        if following not in captioned:
            return False
        self.number_caption(kind, title, name)
        return True

    def number_caption(self, kind: str, title: list[Run], name: str | None = None) -> None:
        """Keep "[표 2-1] *title*" / "[그림 2-1] *title*" as the next caption: the number is the chapter
        (the level 1 heading it is under) and, after it, the object's own count within that chapter.
        Numbered through the document (not by_chapter), it is the count alone: "[표 7] *title*".

        The count becomes Hancom's own number (see _auto_number), which starts over where the count does.
        A *name* lets "[@name]" references read the number, "표 2-1".
        """
        self.numbers[kind] += 1
        number = self.numbers[kind]
        before = f"[{kind} {self.chapter_start + self.chapter - 1}-" if self.chapter and self.by_chapter else f"[{kind} "
        if name is not None:
            self.names[name] = None if name in self.names else f"{before[1:]}{number}"
        self.caption = _Caption([Run(f"{before}{number}] "), *title], before, number, NUMBERS[kind])

    def restart(self, names: Iterable[str]) -> None:
        """Start the numbers *names* (keys of NUMBERS) over at 1 from the next paragraph."""
        for name in names:
            self.page_start().restarts.add(NUMBERS[name])
            if name in self.numbers:
                self.numbers[name] = 0

    def add_table(self, rows: int, columns: int, quote: int, indent: int):
        """A new table (a code block is one too) that runs on to the next pages, placed like a paragraph."""
        table = self.doc.add_table(rows, columns, width=self.width_at(quote, indent), **self.body)
        # Hancom never breaks a table laid out as a character (python-hwpx's default): rows past the page
        # are left off. Placed from the paragraph, not the column, it keeps the paragraph's indent.
        table.set_treat_as_char(False)
        table.element.find(f"{_HP}pos").set("horzRelTo", "PARA")
        _space_above_below(table)
        # Cell padding: a cell without hasMargin uses the table's inMargin, whatever the template has there.
        # The height each row needs for its text is set by the caller, once the text is in (see fit_rows).
        padding = table.element.find(f"{_HP}inMargin")
        for side, value in (("left", CELL_MARGIN_LR), ("right", CELL_MARGIN_LR),
                            ("top", CELL_MARGIN_TB), ("bottom", CELL_MARGIN_TB)):
            padding.set(side, str(value))
        self.place(table.paragraph, quote, indent)
        return table

    # --- blocks -----------------------------------------------------------------------------

    def heading(self, node: SyntaxTreeNode) -> None:
        """Write a heading, with the caption number reset its level asks for. Whether a heading starts a page
        is the template's to say, in its 개요 style's paragraph shape."""
        # Stripped as a paragraph's are: a comment at the start leaves the space after it (see parser._comment_inline).
        runs = strip_runs(inline_runs(node.children[0].children))
        depth = int(node.tag[1])
        if depth not in self.heading_styles:
            self.heading_styles[depth] = self.doc.styles.resolve(HEADING_STYLE.format(depth))
        has_content = self.has_content()  # before the heading adds to it
        if depth == 1:
            self.chapter += 1
            if self.by_chapter:
                # A new chapter starts the caption numbers over: 표 2-1 follows 표 1-4.
                self.restart(self.numbers)
        heading = self.doc.add_heading(plain_text(runs), level=depth, style=self.heading_styles[depth])
        if not has_content:
            # The first page is new already: a style that breaks the page before the heading would leave it
            # empty, as the template's own first paragraph comes before.
            heading.para_pr_id_ref = self.para_format(heading.para_pr_id_ref, break_setting={"page_break_before": False})
        self.write_runs(heading, runs)

    def blocks(self, nodes: list[SyntaxTreeNode], quote: int = 0, indent: int = 0, level: int = 0,
               numbering: str | None = None, lists_at: int | None = None) -> None:
        """Write *nodes* at *indent*, inside *quote* quotes and *level* list items.

        *numbering* is the numbering id of the numbered list item holding them, if any. A list among them
        starts at *lists_at*: *indent*, but in an item as deep as lists go, where that item is.
        """
        lists_at = indent if lists_at is None else lists_at
        for k, node in enumerate(nodes):
            following = nodes[k + 1] if k + 1 < len(nodes) else None
            if node.type == "heading":
                self.heading(node)
            elif node.type == "paragraph":
                self.pieces(paragraph_pieces(node.children[0]), block_kind(following), quote, indent)
            elif node.type == "hwpx_marker":
                # A comment marker does what the marker line it stands for does (see parser._read_marker).
                self.pieces([Piece(node.meta["marker"], text=node.meta["words"])], None, quote, indent)
            elif node.type in ("fence", "code_block"):
                lang = node.info.split()[0] if node.info.strip() else ""
                code = node.content.split("\n")
                if not code[-1]:  # after the last line's newline; a block never closed may end without one
                    code.pop()
                self.code_block(code, lang, quote, indent)
            elif node.type == "table":
                self.table(node, quote, indent)
            elif node.type == "math_block":
                self.equation(node, quote, indent)
            elif node.type == "hr":
                self.rule(quote, indent)
            elif node.type in ("bullet_list", "ordered_list"):
                self.list_items(node, quote, lists_at, level + 1, numbering)
            elif node.type == "blockquote":
                self.blocks(node.children, quote + 1, indent, level, lists_at=lists_at)
            elif node.type == "container_div":
                # Its text paragraphs take the style it names; one the template lacks leaves them 본문
                # (the caller warns about it, see unknown_styles). Inside another div, this one's style wins.
                outer = self.text_style
                self.text_style = self.paragraph_styles.get(custom_style(node.info), self.body_style)
                self.blocks(node.children, quote, indent, level, numbering, lists_at)
                self.text_style = outer

    def pieces(self, pieces: list[Piece], following: str | None, quote: int, indent: int) -> None:
        """A paragraph's pieces become text paragraphs, pictures, captions, the TOC position and page breaks.

        *following* is the kind of the block after the paragraph (see block_kind).
        """
        for k, piece in enumerate(pieces):
            if piece.kind == "toc":
                self.toc_marker(piece.text)
            elif piece.kind == "page_break":
                self.new_page()
            elif piece.kind == "restart":
                self.restart(piece.text.split())
            elif piece.kind == "hide_page":
                self.page_start().hide = True
            elif piece.kind == "blank_page":
                self.blank_page(piece.text)
            elif piece.kind == "blank_lines":
                for _ in range(int(piece.text or 1)):
                    self.text_paragraph([], quote, indent)
            elif piece.kind == "image":
                self.picture(piece.image, quote, indent)
            else:
                # What a caption line would caption: the next piece of this paragraph, or the next block.
                next_kind = pieces[k + 1].kind if k + 1 < len(pieces) else following
                if not self.take_caption(piece.runs, next_kind):
                    self.text_paragraph(piece.runs, quote, indent)

    def toc_marker(self, words: str) -> None:
        """Keep a TOC's place, at a [TOC] marker, and what its *words* ask for (see toc_request)."""
        at = self.paragraph_count()
        # A page break, restart or hiding asked for here goes on the TOC's title.
        self.tocs.append((at, toc_request(words), self.page_starts.pop(at, _PageStart())))

    def picture(self, node: SyntaxTreeNode, quote: int, indent: int) -> None:
        image_path = self.base_dir / unquote(node.attrs["src"])
        try:
            data, image_format = picture_data(image_path)
        except ImageError:  # the caller warns about it (unusable_images)
            image_path = MISSING_IMAGE
            data, image_format = picture_data(image_path)
        if self.caption is None:  # without a "[그림] ..." line, the alt text (if any) is the caption
            alt = strip_runs(inline_runs(node.children))
            if alt:
                self.number_caption("그림", alt)
        max_width = self.width_at(quote, indent)
        # The caption takes the whole width, whatever the picture's (see below).
        max_height = self.body_height - 2 * OBJECT_SPACING - (
            self.caption_height(max_width) if self.caption is not None else 0
        )
        width, height = picture_size(
            image_path,
            data,
            max_width,
            max_height,
            length(node.attrs.get("width"), self.body_width),
            length(node.attrs.get("height"), self.body_height),
        ) or (None, None)
        picture = self.doc.add_picture(data, image_format, width=width, height=height, **self.picture_body)
        _space_above_below(picture)
        self.place(picture.paragraph, quote, indent)
        narrower = width is not None and width < max_width
        # A picture narrower than the body sits at the left margin and leaves a gap at the right; centred,
        # the gap is shared. The picture is laid out as a character, so the paragraph's own alignment is
        # what moves it. A picture that fills the body has nothing to centre, and keeps its style.
        if narrower:
            picture.paragraph.para_pr_id_ref = self.para_format(
                picture.paragraph.para_pr_id_ref, alignment=PICTURE_REDUCED_ALIGN
            )
        self.set_caption(picture, "BOTTOM")
        # A caption is as wide as its picture, or with fullSz, as the picture and its outer margins: a narrower
        # picture's side margins fill the rest of the width, centring it, so its caption takes the whole width.
        caption = picture.element.find(f"{_HP}caption")
        if caption is not None and narrower:
            margin = picture.element.find(f"{_HP}outMargin")
            left = (max_width - width) // 2
            margin.set("left", str(left))
            margin.set("right", str(max_width - width - left))
            caption.set("fullSz", "1")
            caption.set("lastWidth", str(max_width))

    def blank_page(self, text: str) -> None:
        """A page kept as margin: a 1x1 table just big enough for *text*, centred on its own page.

        The table is not laid out as a character — that would follow the text flow and ignore the centring —
        and carries numberingType NONE so Hancom's table of contents leaves it out. The next block starts on
        the page after it, so the page break goes on the next paragraph (see the piece after this one).
        """
        line = _line_height(BLANK_PAGE_FONT_SIZE, BLANK_PAGE_LINE_SPACING)
        margin = BLANK_PAGE_MARGIN
        width = _blank_page_width(text, BLANK_PAGE_FONT_SIZE) + margin["left"] + margin["right"]
        height = line + margin["top"] + margin["bottom"]
        self.new_page()  # on a page of its own: the table's paragraph comes next
        self.page_start().hide_number = True  # a page kept as margin shows no page number
        table = self.doc.add_table(1, 1)
        size = table.element.find(f"{_HP}sz")
        size.set("width", str(width))
        size.set("height", str(height))
        cell = table.cell(0, 0)
        cell.set_size(width=width, height=height)
        cell.set_margins(**margin)
        cell.text = text
        paragraph = cell.paragraphs[0]
        # 바탕글 (휴먼명조), at the blank page's own size: set_size and _blank_page_width above are measured
        # at it, so the box holds the wording on one line.
        self.plain(paragraph, size=BLANK_PAGE_FONT_SIZE)
        table.element.set("numberingType", "NONE")
        # Centred on the page: an inline table would follow the paragraph's flow instead.
        position = table.element.find(f"{_HP}pos")
        position.set("treatAsChar", "0")
        position.set("vertRelTo", "PAGE")
        position.set("vertAlign", "CENTER")
        position.set("horzRelTo", "PAGE")
        position.set("horzAlign", "CENTER")
        _space_above_below(table)
        self.plain(table.paragraph, with_runs=False)  # holds the table, not text: its run is the table's own
        # The next block — a piece of this paragraph or the following one — starts on the page after it.
        # A break with nothing after it is dropped in finish().
        self.page_start().page_break = True

    def table(self, node: SyntaxTreeNode, quote: int, indent: int) -> None:
        rows = [tr for section in node.children for tr in section.children]
        # Each cell as its lines (see cell_lines), each line the runs of one of its paragraphs.
        cells = [
            [cell_lines(inline_runs(cell.children[0].children)) if cell.children else [[]] for cell in tr.children]
            for tr in rows
        ]
        aligns = [_ALIGN.get(cell.attrs.get("style", "")) for cell in rows[0].children]
        table = self.add_table(len(cells), len(cells[0]), quote, indent)
        # The header row's cells ("header") come again at the top of each page the table runs on to.
        table.element.set("repeatHeader", "1")
        texts = [["\n".join(plain_text(line) for line in lines) for lines in row] for row in cells]
        # A "[cols: ...]" comment's percents, one for each column (see parser._table_columns), or None.
        percents = node.meta.get("column_percents")
        self.tables.append((table, self.width_at(quote, indent), texts, percents))  # sized in finish()
        self.set_caption(table, "TOP")
        grid = table_cells(table)
        for r, row in enumerate(cells):
            for c, lines in enumerate(row):
                cell = grid[r][c]
                cell.set_text(texts[r][c], split_paragraphs=len(lines) > 1)  # a paragraph a line
                if r == 0:
                    cell.element.set("header", "1")
                    # Shaded, keeping the table's own border: set_cell_shading looks a border fill up by
                    # fill colour alone, and the template's #D9D9D9 one has no borders at all.
                    cell.element.set(
                        "borderFillIDRef",
                        self.border_fill(fill_color=HEADER_FILL, active_borders=TABLE_SIDES, **TABLE_BORDER),
                    )
                for paragraph, runs in zip(cell.paragraphs, lines):
                    # 바탕글 (휴먼명조): a table's text is not body text, and the 본문 style's first-line
                    # indent would shift every cell in from its left edge. The header row: 표 헤더.
                    self.plain(paragraph, style=self.header_style if r == 0 else None)
                    if aligns[c]:
                        paragraph.para_pr_id_ref = self.para_format(paragraph.para_pr_id_ref, alignment=aligns[c])
                    self.write_runs(paragraph, runs)

    def code_block(self, code: list[str], lang: str, quote: int, indent: int) -> None:
        table = self.add_table(1, 1, quote, indent)
        self.set_caption(table, "TOP")
        cell = table.cell(0, 0)
        cell.set_text("\n".join(code), split_paragraphs=True)

        # The code's style, paragraph shape and character shape: the 코드블록 style's, or else the cell's own
        # with D2Coding 9pt at 140%.
        if self.code_style is not None:
            style = self.code_style
            style_id, para_pr, char_base = style.id, style.para_pr_id_ref, style.char_pr_id_ref
        else:
            first = cell.paragraphs[0]
            style_id = first.style_id_ref
            para_pr = self.para_format(first.para_pr_id_ref, line_spacing_percent=CODE_LINE_SPACING)
            char_base = self.char_format(first.char_pr_id_ref, font=CODE_FONT, size=CODE_SIZE)

        def char_pr(color: str | None, bold: bool, italic: bool) -> str:
            # A token only adds its colour, bold and italic.
            return self.char_format(char_base, color=color and f"#{color}", bold=bold or None, italic=italic or None)

        for paragraph, runs in zip(cell.paragraphs, _highlight(code, lang)):
            paragraph.clear_text()
            if not runs:
                paragraph.add_run("", char_pr_id_ref=char_pr(None, False, False))
            for text, token_style in runs:
                paragraph.add_run(
                    text, char_pr_id_ref=char_pr(token_style["color"], token_style["bold"], token_style["italic"])
                )
            paragraph.style_id_ref = style_id
            paragraph.para_pr_id_ref = para_pr
        # Every line of code, and any too wide for the cell that wraps, at the code's own line height.
        fit_rows(table, self.text_styles, self.code_line_height)

    def equation(self, node: SyntaxTreeNode, quote: int, indent: int) -> None:
        """A "$$...$$" block: its equation in a paragraph of its own, in the middle of the line. On 바탕글, as a
        picture is: the 본문 style's first-line indent would push it off the middle. One that cannot be an
        equation is a text paragraph of what is written (see pieces.equation_script)."""
        script = equation_script(node.content)
        if script is None:
            self.text_paragraph([Run(math_source(node))], quote, indent)
            return
        paragraph = self.add_paragraph("", self.plain_style)
        self.write_runs(paragraph, [Run(script, frozenset({MATH}))])
        self.place(paragraph, quote, indent)
        paragraph.para_pr_id_ref = self.para_format(paragraph.para_pr_id_ref, alignment="CENTER")

    def rule(self, quote: int, indent: int) -> None:
        """A thematic break: an empty 본문 paragraph with a bottom border."""
        paragraph = self.add_paragraph("", self.body_style)
        line = self.border_fill(active_borders=["BOTTOM"], **RULE_LINE)
        paragraph.para_pr_id_ref = self.para_format(paragraph.para_pr_id_ref, border={"borderFillIDRef": line})
        self.place(paragraph, quote, indent, bar=False)

    def list_items(self, node: SyntaxTreeNode, quote: int, indent: int, level: int, numbering: str | None) -> None:
        """Each item's first paragraph gets the bullet or number, at *indent*: where the item holding the
        list has its other blocks (0 outside a list). Its own other blocks follow, a step further in.

        A numbered list starts its own numbering, or numbers on within the *numbering* of the
        numbered item holding it (Hancom numbers sub-levels within one definition).

        A bullet item is in the template's 글머리표 style of its level, if the template has them: the bullet
        is that style's. A list in no other starts at the first style's margin, and a step is from one
        style's margin to the next's, so bullets in bullets are each at their style's own margin. Levels
        deeper than the styles go take the last one, and lists of any kind stay where that level is: without
        the styles, LIST_MAX_LEVEL is as deep as they go.
        """
        styles = self.bullet_styles
        deepest = len(styles) or LIST_MAX_LEVEL
        list_level = min(level, LIST_MAX_LEVEL)  # of python-hwpx's bullets and of the numbers
        position, step = indent, LIST_INDENT
        style: Style | None = None
        if node.type == "bullet_list" and styles:
            at = min(level, len(styles)) - 1
            style, left = styles[at]
            if level == 1:
                position = left - self.body_left
            if at + 1 < len(styles):
                step = styles[at + 1][1] - left
        content = position + step
        start = int(node.attrs.get("start", 1))
        own: str | None = None  # this list's numbering id
        for k, item in enumerate(node.children):
            item_blocks = list(item.children)
            # The item text is the first text of its first paragraph; the rest of that paragraph
            # (pictures, more text) follows it like the item's other blocks.
            rest: list[Piece] = []
            if item_blocks and item_blocks[0].type == "paragraph":
                rest = paragraph_pieces(item_blocks.pop(0).children[0])
            first = rest.pop(0).runs if rest and rest[0].kind == "runs" else []
            paragraph = self.add_paragraph(plain_text(first), style or self.body_style)
            self.write_runs(paragraph, first)
            if style is not None:
                # At its style's own margin the paragraph keeps the style's shape as it is.
                if quote or self.body_left + position != left:
                    self.place(paragraph, quote, position)
            else:
                if node.type == "bullet_list":
                    self.list_format(paragraph, "bullet", list_level)
                else:
                    own = self.list_format(paragraph, "number", list_level, own if k else numbering, start)
                self.place(paragraph, quote, position)
            following = block_kind(item_blocks[0] if item_blocks else None)
            self.pieces(rest, following, quote, content)
            self.blocks(
                item_blocks, quote, content, level, own if node.type == "ordered_list" else None,
                lists_at=content if level < deepest else position,
            )

    def list_format(self, paragraph, kind: str, level: int, numbering: str | None = None, start: int = 1) -> str:
        """Give *paragraph*, the last one, a bullet or a number at *level* and return the numbering id.

        A number goes on in *numbering*, or starts a new numbering from *start* if it is None.
        apply_list_format lists every paragraph, so once a bullet level, or a level of a numbering,
        is set up, later items get the same heading directly.
        """
        if kind == "bullet" or numbering is not None:
            heading = self._list_headings.get(("bullet", level) if kind == "bullet" else (numbering, level))
            if heading is not None:
                paragraph.para_pr_id_ref = self.para_format(paragraph.para_pr_id_ref, heading=heading)
                return heading["idRef"]
        styles = self.doc.styles
        styles.apply_list_format(
            paragraph_index=self.paragraph_count() - 1, kind=kind, level=level,
            continue_list=numbering is not None, start=None if numbering is not None or start == 1 else start,
        )
        heading = styles.paragraph_property(paragraph.para_pr_id_ref).heading
        if numbering is not None and str(heading.id_ref) != numbering:
            # continue_list goes on with the last numbered paragraph, which may sit in a
            # nested list: point the item back at its own list's numbering.
            paragraph.para_pr_id_ref = self.para_format(
                paragraph.para_pr_id_ref, heading={"type": "NUMBER", "idRef": numbering, "level": level - 1}
            )
            heading = styles.paragraph_property(paragraph.para_pr_id_ref).heading
        id_ref = str(heading.id_ref)
        self._list_headings[("bullet", level) if kind == "bullet" else (id_ref, level)] = {
            "type": heading.type, "idRef": id_ref, "level": heading.level,
        }
        return id_ref

    # --- document ---------------------------------------------------------------------------

    def markdown(self, root: SyntaxTreeNode) -> None:
        """Write the blocks of one Markdown text, *root*. Its footnotes are its own: the definitions come from
        the block the footnote plugin puts at its end."""
        self.notes = {
            note.meta["id"]: note for block in root.children if block.type == "footnote_block" for note in block.children
        }
        self.blocks(root.children)

    def number(self, name: str) -> str:
        """What a "[@name]" reference reads, now that all captions are numbered: the number of the caption
        named so, or "[@name]" as written if no caption is, or two are (see self.unresolved)."""
        if self.names.get(name) is None:
            self.unresolved[name] = "duplicate" if name in self.names else "missing"
            return f"[@{name}]"
        return self.names[name]

    def references(self) -> None:
        """Write each "[@name]" reference in the document as what it reads (see number), and each escaped
        character as itself (see unescape)."""
        for text in self._section.element.iter(f"{_HP}t"):
            # A line break or tab in the text is an element: the text goes on in its tail.
            for holder, attribute in [(text, "text"), *((child, "tail") for child in text)]:
                if getattr(holder, attribute):
                    setattr(holder, attribute, unescape(resolve_references(getattr(holder, attribute), self.number)))

    def finish(self) -> None:
        """Page breaks, references and the table of contents, which go in once all paragraphs are there."""
        # Before the TOC copies the headings, which may hold references.
        self.references()
        # Once their cells read their references' numbers, not the names.
        for table, width, texts, percents in self.tables:
            texts = [[unescape(resolve_references(text, self.number)) for text in row] for row in texts]
            if percents is None:
                table.set_column_widths(column_widths(texts, width, self.plain_size))
            else:
                table.set_column_widths(percent_widths(percents, width))
            fit_rows(table, self.text_styles, self.plain_line_height, self.header_line_height)
        # Collected before any TOC goes in, and added last first, so the indexes still hold. Markers at the same
        # place keep their order: the later one goes in first, and the earlier one ahead of it.
        tocs = [(at, request, start, toc_entries(self.doc, request, self.paragraph_styles))
                for at, request, start in self.tocs]
        # python-hwpx makes a TOC in the first section only, and the document is written in the last.
        if len(self.doc.sections) > 1 and any(headings for *_, headings in tocs):
            raise ConversionError("구역이 둘 이상인 템플릿에는 차례를 넣을 수 없습니다")
        # A TOC left out, with nothing to list, leaves what its place asked for to the paragraph there instead.
        for at, _, start, headings in tocs:
            if not headings:
                self.page_starts.setdefault(at, _PageStart()).add(start)
        # Before the TOC goes in, while the indexes still hold. A break with nothing after it is dropped.
        paragraphs = self.doc.paragraphs
        for index, start in self.page_starts.items():
            if index < len(paragraphs):
                start.apply(paragraphs[index])

        for at, request, start, headings in reversed(tocs):
            if headings:
                add_toc(self.doc, at, request, headings, self.paragraph_styles)
                start.apply(self.doc.paragraphs[at])


def _new_numbers(paragraph, num_types: Iterable[str]) -> None:
    """Start Hancom's running numbers *num_types* over at 1 from *paragraph* (hp:newNum)."""
    first_run = paragraph.element.find(f"{_HP}run")
    for num_type in sorted(num_types):
        ctrl = paragraph.add_new_num(number=1, kind=num_type)
        # Ahead of what the paragraph holds: a table in it is numbered after the restart.
        first_run.addprevious(ctrl.element.getparent())


def _hide_page(paragraph, header_footer: bool = True) -> None:
    """Hide the page number, and the header and footer unless *header_footer* is false, on *paragraph*'s
    page only (hp:pageHiding)."""
    first_run = paragraph.element.find(f"{_HP}run")
    ctrl = paragraph.add_page_hiding(header=header_footer, footer=header_footer, page_num=True)
    first_run.addprevious(ctrl.element.getparent())  # with the paragraph's other page controls, up front


def _auto_number(paragraph, before: str, number: int, num_type: str) -> None:
    """Make *number*, right after *before* at the start of *paragraph*, Hancom's own running number
    (hp:autoNum *num_type*), as Hancom writes a caption's number; *number* is its cached value."""
    text = paragraph.element.find(f"{_HP}run/{_HP}t")
    rest = text.text[len(before) + len(str(number)) :]
    text.text = before
    ctrl = text.makeelement(f"{_HP}ctrl", {})
    auto = ctrl.makeelement(f"{_HP}autoNum", {"num": str(number), "numType": num_type})
    auto.append(auto.makeelement(f"{_HP}autoNumFormat", {
        "type": "DIGIT", "userChar": "", "prefixChar": "", "suffixChar": "", "supscript": "0",
    }))
    ctrl.append(auto)
    after = text.makeelement(f"{_HP}t", {})
    after.text = rest
    after.extend(list(text))  # a line break or tab in the title, with the text after it
    text.addnext(ctrl)
    ctrl.addnext(after)


def paragraph_styles(template_path: Path) -> set[str]:
    """The names of the template's paragraph styles, which a custom-style div can name."""
    return set(_paragraph_styles(HwpxDocument.open(template_path)))


def convert(md_path: Path, template_path: Path, out_path: Path) -> None:
    convert_markdown(read_markdown(md_path), md_path.parent, template_path, out_path, caption_numbering([md_path]))


def convert_markdown(
    markdown: str | Sequence[str], base_dir: Path, template_path: Path, out_path: Path,
    caption_numbering: str = "chapter", chapter_start: int = 1,
) -> dict[str, str]:
    """Convert *markdown*, whose image paths are relative to *base_dir*, its captions numbered
    *caption_numbering* (see the function of that name), the first chapter as *chapter_start*. Return the
    "[@name]" references left as they are written, by name: "missing" (no caption is named so) or "duplicate"
    (two are).

    Several texts (a folder's files) make one document, one after the other. Each is read on its own: its
    footnotes and link definitions are its own, and no block of it runs on into the next. Chapters, caption
    numbers and "[@name]" references go across them."""
    doc = HwpxDocument.open(template_path)
    writer = _Writer(doc, base_dir, by_chapter=caption_numbering == "chapter", chapter_start=chapter_start)
    for text in [markdown] if isinstance(markdown, str) else markdown:
        writer.markdown(SyntaxTreeNode(PARSER.parse(text)))
    writer.finish()

    # Saving validates what it is about to write, the header and section XML against the schemas as
    # doc.validate() does, and writes nothing that fails. doc.validate() before it wrote the whole document
    # out once more and checked it twice, a third of a long conversion's time.
    try:
        doc.save_to_path(out_path)
    except HwpxPackageError as error:
        raise ConversionError(f"변환한 문서가 HWPX 검증에 실패해 저장하지 않았습니다:\n{error}") from None
    return writer.unresolved
