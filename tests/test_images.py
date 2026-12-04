"""Pictures: sizes, placement, other formats, and the placeholder for an image that cannot go in."""

import io
import random
import shutil
import zipfile
from pathlib import Path

import pytest
from hwpx import HwpxDocument
from PIL import Image

from helpers import BODY_HEIGHT, BODY_LEFT, BODY_WIDTH, HP, _paragraph_info, _png, _template_without_bullet_styles, _text
from md2hwpx.convert import DEFAULT_TEMPLATE as TEMPLATE
from md2hwpx.convert import MISSING_IMAGE, convert
from md2hwpx.images import length
from md2hwpx.source import unusable_images


def test_convert_picture_sizes(tmp_path):
    images = {
        "mermaid-0123456789ab.png": _png(10, 5),  # diagram: body width
        "plantuml-0123456789ab.png": _png(10, 100),  # tall diagram: limited by the body height
        "small.png": _png(200, 100),  # natural size at 96 DPI
        "wide.png": _png(4000, 1000),  # wider than the body
        "tall.png": _png(100, 2000),  # taller than the body, with a caption
        "photo.jpg": _image(400, 300, "JPEG"),
        "anim.gif": _image(300, 150, "GIF"),
    }
    for name, data in images.items():
        (tmp_path / name).write_bytes(data)
    md = tmp_path / "pictures.md"
    md.write_text(
        "".join(("[그림] 캡션\n" if name == "tall.png" else "") + f"![]({name})\n\n" for name in images),
        encoding="utf-8",
    )
    out = tmp_path / "pictures.hwpx"

    convert(md, TEMPLATE, out)

    # less a line of space above and below the picture
    body_height = BODY_HEIGHT - 2 * 1400
    doc = HwpxDocument.open(out)
    sizes = [(ref.width, ref.height) for ref in doc.media.picture_references()]
    assert sizes == [
        (BODY_WIDTH, BODY_WIDTH // 2),
        (round(body_height / 10), body_height),
        (200 * 75, 100 * 75),
        (BODY_WIDTH, round(BODY_WIDTH / 4)),
        # less its caption: the gap and one line of 표그림 제목 (10pt at 180%)
        (round((body_height - 2650) / 20), body_height - 2650),
        (400 * 75, 300 * 75),
        (300 * 75, 150 * 75),
    ]
    margins = [pic.find(f"{HP}outMargin").attrib for p in doc.paragraphs for pic in p.element.iter(f"{HP}pic")]
    assert all((m["top"], m["bottom"]) == ("1400", "1400") for m in margins)
    # None at the sides, but for the captioned picture narrower than the body (its caption takes the whole width).
    assert [(m["left"], m["right"]) != ("0", "0") for m in margins] == [name == "tall.png" for name in images]


def test_convert_picture_size_attributes(tmp_path):
    (tmp_path / "a.png").write_bytes(_png(100, 50))  # 7500 x 3750 at 96 DPI
    attributes = [
        "{width=50%}",  # of the body width
        '{width="80mm"}',  # larger than the image: grows
        "{height=40mm}",
        "{width=30mm height=30mm}",  # both: as asked
        "{width=200%}",  # wider than the body: scaled down
        "{height=50%}",  # of the body height, then scaled down to the body width
        "{width=300px .wide #a}",  # no such unit: its own size
    ]
    md = tmp_path / "sizes.md"
    md.write_text("".join(f"![](a.png){a} 뒤\n\n" for a in attributes), encoding="utf-8")
    out = tmp_path / "sizes.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)

    def mm(value):
        return round(value * 7200 / 25.4)

    sizes = [(ref.width, ref.height) for ref in doc.media.picture_references()]
    assert sizes == [
        (BODY_WIDTH // 2, round(BODY_WIDTH / 4)),
        (mm(80), round(mm(80) / 2)),
        (mm(40) * 2, mm(40)),
        (mm(30), mm(30)),
        (BODY_WIDTH, BODY_WIDTH // 2),
        (BODY_WIDTH, BODY_WIDTH // 2),
        (7500, 3750),
    ]
    # The attribute block is not left as text.
    assert [p.text for p in doc.paragraphs if "뒤" in p.text] == ["뒤"] * len(attributes)


def test_convert_reduced_picture_is_centred(tmp_path):
    (tmp_path / "a.png").write_bytes(_png(100, 50))
    (tmp_path / "wide.png").write_bytes(_png(4000, 1000))
    md = tmp_path / "centre.md"
    md.write_text(
        "![](a.png){width=50%}\n\n"  # narrower than the body: centred
        "![](wide.png)\n\n"  # fills the body: nothing to centre
        "> ![](a.png){width=50%}\n",  # inside a quote, still narrower than what is left
        encoding="utf-8",
    )
    out = tmp_path / "centre.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    alignments = []
    for paragraph in doc.paragraphs:
        if list(paragraph.element.iter(f"{HP}pic")):
            alignments.append(doc.styles.paragraph_property(paragraph.para_pr_id_ref).align.horizontal)
    assert alignments == ["CENTER", "JUSTIFY", "CENTER"]
    # The pictures' own size is not touched by the alignment.
    assert [ref.width for ref in doc.media.picture_references()] == [
        BODY_WIDTH // 2,
        BODY_WIDTH,
        BODY_WIDTH // 2,
    ]


def test_convert_missing_image_is_a_placeholder(tmp_path):
    md = tmp_path / "missing.md"
    md.write_text("[그림] 없는 그림\n\n![](nope.png){width=50%}\n", encoding="utf-8")
    out = tmp_path / "missing.hwpx"

    convert(md, TEMPLATE, out)

    # The placeholder takes the image's place: its caption and size attributes still apply.
    with zipfile.ZipFile(out) as hwpx:
        images = [hwpx.read(n) for n in hwpx.namelist() if n.startswith("BinData/")]
    assert images == [MISSING_IMAGE.read_bytes()]
    doc = HwpxDocument.open(out)
    pic = next(e for p in doc.paragraphs for e in p.element.iter(f"{HP}pic"))
    assert _text(pic.find(f"{HP}caption")) == "[그림 1] 없는 그림"
    assert int(pic.find(f"{HP}curSz").get("width")) == BODY_WIDTH // 2


def _image(width: int, height: int, image_format: str) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(data, image_format)
    return data.getvalue()


def _embedded(out: Path) -> list[bytes]:
    with zipfile.ZipFile(out) as hwpx:
        return [hwpx.read(n) for n in sorted(hwpx.namelist()) if n.startswith("BinData/")]


def test_convert_other_image_formats_become_png(tmp_path):
    (tmp_path / "a.bmp").write_bytes(_image(40, 20, "BMP"))
    (tmp_path / "b.webp").write_bytes(_image(40, 20, "WEBP"))
    (tmp_path / "c.tiff").write_bytes(_image(40, 20, "TIFF"))
    (tmp_path / "png.jpg").write_bytes(_png(40, 20))  # named for one format, holding another
    md = tmp_path / "formats.md"
    md.write_text("![](a.bmp)\n\n![](b.webp)\n\n![](c.tiff)\n\n![](png.jpg)\n", encoding="utf-8")
    out = tmp_path / "formats.hwpx"

    assert unusable_images(md.read_text(encoding="utf-8"), tmp_path) == []
    convert(md, TEMPLATE, out)

    # Each goes in as a PNG of its own size, the original one as it is.
    images = _embedded(out)
    assert len(images) == 4 and all(i.startswith(b"\x89PNG") for i in images)
    assert _png(40, 20) in images
    assert all(Image.open(io.BytesIO(i)).size == (40, 20) for i in images)
    pics = [e for p in HwpxDocument.open(out).paragraphs for e in p.element.iter(f"{HP}pic")]
    assert [(int(p.find(f"{HP}curSz").get("width")), int(p.find(f"{HP}curSz").get("height"))) for p in pics] == [
        (40 * 75, 20 * 75)
    ] * 4  # 96 DPI


def test_convert_unreadable_image_is_a_placeholder(tmp_path):
    (tmp_path / "broken.png").write_bytes(b"not an image")
    md = tmp_path / "broken.md"
    md.write_text("본문\n\n![](broken.png)\n\n![](gone.png)\n", encoding="utf-8")
    out = tmp_path / "broken.hwpx"

    assert unusable_images(md.read_text(encoding="utf-8"), tmp_path) == [
        (3, tmp_path / "broken.png", "이미지 형식을 읽을 수 없어"),
        (5, tmp_path / "gone.png", "이미지 파일이 없어"),
    ]
    convert(md, TEMPLATE, out)

    assert _embedded(out) == [MISSING_IMAGE.read_bytes()] * 2


def _image_bytes(image_format: str) -> bytes:
    """A 64x64 image of noise in *image_format*: it does not compress, so part of it is part of the picture."""
    data = io.BytesIO()
    Image.frombytes("RGB", (64, 64), random.Random(0).randbytes(64 * 64 * 3)).save(data, image_format)
    return data.getvalue()


def _png_with_a_chunk_that_is_none() -> bytes:
    """A PNG whose image data is cut short by a chunk no PNG has: Pillow reads the file's start as an image, and
    raises a SyntaxError on reading it whole."""
    data = bytearray(_image_bytes("PNG"))
    at = data.index(b"IDAT")
    data[at - 4 : at] = (100).to_bytes(4, "big")  # the chunk "ends" in the middle of its data
    return bytes(data)


def test_convert_broken_png_jpeg_gif_is_a_placeholder(tmp_path):
    # They start as their format does, so they look like images they are not.
    broken = {
        "junk.png": b"\x89PNG\r\n\x1a\njunk",
        "cut.png": _image_bytes("PNG")[:3000],
        "cut.jpg": _image_bytes("JPEG")[:1500],
        "junk.gif": b"GIF89a junk",
        "chunk.png": _png_with_a_chunk_that_is_none(),
    }
    for name, data in broken.items():
        (tmp_path / name).write_bytes(data)
    (tmp_path / "whole.jpg").write_bytes(_image_bytes("JPEG"))
    md = tmp_path / "broken.md"
    md.write_text("".join(f"![]({name})\n\n" for name in [*broken, "whole.jpg"]), encoding="utf-8")
    out = tmp_path / "broken.hwpx"

    assert unusable_images(md.read_text(encoding="utf-8"), tmp_path) == [
        (1 + 2 * k, tmp_path / name, "이미지 형식을 읽을 수 없어") for k, name in enumerate(broken)
    ]
    convert(md, TEMPLATE, out)

    # A whole one goes in as it is.
    assert _embedded(out) == [MISSING_IMAGE.read_bytes()] * 5 + [_image_bytes("JPEG")]


def test_convert_image_the_system_cannot_read_is_a_placeholder(tmp_path):
    md = tmp_path / "long.md"
    md.write_text(f"![]({'a' * 300}.png)\n", encoding="utf-8")  # longer than a file name can be
    out = tmp_path / "long.hwpx"

    assert [why for _, _, why in unusable_images(md.read_text(encoding="utf-8"), tmp_path)] == ["이미지 파일을 읽을 수 없어"]
    convert(md, TEMPLATE, out)

    assert _embedded(out) == [MISSING_IMAGE.read_bytes()]


SVG =b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20"><rect width="40" height="20" fill="red"/></svg>'


@pytest.mark.skipif(shutil.which("rsvg-convert") is None, reason="rsvg-convert not installed")
def test_convert_svg_becomes_png(tmp_path):
    (tmp_path / "a.svg").write_bytes(SVG)
    md = tmp_path / "svg.md"
    md.write_text("![](a.svg)\n", encoding="utf-8")
    out = tmp_path / "svg.hwpx"

    convert(md, TEMPLATE, out)

    [image] = _embedded(out)
    assert Image.open(io.BytesIO(image)).size == (40, 20)


def test_convert_svg_without_rsvg_convert_is_a_placeholder(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))  # no rsvg-convert on it
    (tmp_path / "a.svg").write_bytes(SVG)
    md = tmp_path / "svg.md"
    md.write_text("![](a.svg)\n", encoding="utf-8")
    out = tmp_path / "svg.hwpx"

    assert unusable_images(md.read_text(encoding="utf-8"), tmp_path) == [
        (1, tmp_path / "a.svg", "SVG 를 변환할 rsvg-convert 가 없어"),
    ]
    convert(md, TEMPLATE, out)

    assert _embedded(out) == [MISSING_IMAGE.read_bytes()]


def test_convert_image_inside_text(tmp_path):
    (tmp_path / "a.png").write_bytes(_png(2, 1))
    md = tmp_path / "inline.md"
    md.write_text("앞 문장 ![](a.png) 뒤 문장\n\n[그림] 캡션\n![](a.png)\n", encoding="utf-8")
    out = tmp_path / "inline.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    assert [p.text for p in doc.paragraphs[1:]] == ["앞 문장", "", "뒤 문장", ""]
    pics = [e for p in doc.paragraphs for e in p.element.iter(f"{HP}pic")]
    assert len(pics) == 2
    assert pics[0].find(f"{HP}caption") is None
    assert _text(pics[1].find(f"{HP}caption")) == "[그림 1] 캡션"


def test_convert_pictures_in_list_items(tmp_path):
    (tmp_path / "a.png").write_bytes(_png(2, 1))
    md = tmp_path / "list-pictures.md"
    md.write_text("1. 단계\n\n   ![](a.png)\n2. ![](a.png)\n", encoding="utf-8")
    out = tmp_path / "list-pictures.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    assert [_paragraph_info(doc, p) for p in doc.paragraphs[1:]] == [
        ("단계", "NUMBER", BODY_LEFT),
        ("", "NONE", BODY_LEFT + 1000),  # picture under the item
        ("", "NUMBER", BODY_LEFT),  # an item holding only a picture keeps its number ...
        ("", "NONE", BODY_LEFT + 1000),  # ... and the picture follows
    ]
    assert len(doc.media.picture_references()) == 2


def test_convert_tall_picture_leaves_room_for_each_caption_line(tmp_path):
    (tmp_path / "tall.png").write_bytes(_png(100, 2000))
    md = tmp_path / "caption.md"
    # One line, and one of 91 characters that Hancom breaks into two at the body width (about 59 to a line).
    md.write_text(
        "[그림] 짧은 캡션\n\n![](tall.png)\n\n[그림] " + "캡션 문장이 " * 12 + "\n\n![](tall.png)\n",
        encoding="utf-8",
    )
    out = tmp_path / "caption.hwpx"

    convert(md, TEMPLATE, out)

    body_height = BODY_HEIGHT - 2 * 1400
    doc = HwpxDocument.open(out)
    # The gap (850) and each line of 표그림 제목 (10pt at 180%: 1800) come off the height.
    assert [ref.height for ref in doc.media.picture_references()] == [
        body_height - 850 - 1800,
        body_height - 850 - 2 * 1800,
    ]


def test_convert_reduced_picture_caption_takes_the_whole_width(tmp_path):
    (tmp_path / "a.png").write_bytes(_png(100, 50))
    (tmp_path / "wide.png").write_bytes(_png(4000, 1000))
    md = tmp_path / "caption.md"
    md.write_text(
        "![절반](a.png){width=50%}\n\n"  # narrower, captioned: the caption is as wide as the body
        "![](a.png){width=50%}\n\n"  # narrower, no caption: margins untouched
        "![가득](wide.png)\n\n"  # fills the body: its caption already does
        "> ![인용](a.png){width=50%}\n",  # inside a quote: as wide as the quote leaves
        encoding="utf-8",
    )
    out = tmp_path / "caption.hwpx"

    convert(md, TEMPLATE, out)

    doc = HwpxDocument.open(out)
    pictures = [pic for p in doc.paragraphs for pic in p.element.iter(f"{HP}pic")]
    found = []
    for pic in pictures:
        margin, caption = pic.find(f"{HP}outMargin"), pic.find(f"{HP}caption")
        found.append((
            int(pic.find(f"{HP}sz").get("width")) + int(margin.get("left")) + int(margin.get("right")),
            None if caption is None else (caption.get("fullSz"), int(caption.get("lastWidth"))),
        ))
    quoted = BODY_WIDTH - 1000
    assert found == [
        (BODY_WIDTH, ("1", BODY_WIDTH)),
        (BODY_WIDTH // 2, None),
        (BODY_WIDTH, ("0", BODY_WIDTH)),
        (quoted, ("1", quoted)),
    ]
    # Split evenly, so the picture stays in the middle.
    margin = pictures[0].find(f"{HP}outMargin")
    assert abs(int(margin.get("left")) - int(margin.get("right"))) <= 1


def test_convert_indented_picture_fits_the_body(tmp_path):
    (tmp_path / "wide.png").write_bytes(_png(2000, 10))
    (tmp_path / "half.png").write_bytes(_png(10, 10))
    md = tmp_path / "indented.md"
    md.write_text("- 항목\n\n  ![](wide.png)\n\n> ![](half.png){width=50%}\n", encoding="utf-8")
    out = tmp_path / "indented.hwpx"

    convert(md, _template_without_bullet_styles(tmp_path), out)

    doc = HwpxDocument.open(out)
    pictures = [(p, pic) for p in doc.paragraphs for pic in p.element.iter(f"{HP}pic")]
    widths = [int(pic.find(f"{HP}sz").get("width")) for _, pic in pictures]
    # Too wide for the body less its indent, it comes down to that; a width asked for is still of the body.
    assert widths == [BODY_WIDTH - 1000, BODY_WIDTH // 2]


def test_length_of_a_size_too_small_to_round_is_kept():
    # Any size above 0 is used, as a 그림크기 marker is checked (see parser.image_length): it does not round to none.
    assert length("0.001mm", 40000) == 1
    assert length("0.001%", 40000) == 1
    assert length("30mm", 40000) == round(30 * 7200 / 25.4)
    assert [length(v, 40000) for v in (None, "0mm", "0%", "50px", "50", "mm")] == [None] * 6


def test_only_images_that_go_in_as_pictures_are_checked(tmp_path):
    # In a heading, table cell, link, emphasis or footnote an image gives its alt text: no placeholder to warn of.
    markdown = (
        "# 제목 ![a](h.png)\n\n| a |\n|---|\n| ![b](cell.png) |\n\n[![c](link.png)](https://example.com)\n\n"
        "**![d](bold.png)** 글[^1]\n\n![e](own.png)\n\n[^1]: 각주 ![f](note.png)\n"
    )
    assert unusable_images(markdown, tmp_path) == [(11, tmp_path / "own.png", "이미지 파일이 없어")]
