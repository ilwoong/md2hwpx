import os
import shutil
import time
from pathlib import Path

import pytest

from md2hwpx import diagram
from md2hwpx.diagram import (
    DiagramError,
    find_diagram_blocks,
    render_diagrams,
    render_mermaid,
    render_plantuml,
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
needs_mmdc = pytest.mark.skipif(shutil.which("mmdc") is None, reason="mmdc not installed")
needs_plantuml = pytest.mark.skipif(shutil.which("plantuml") is None, reason="plantuml not installed")

MERMAID = "graph TD\n  A --> B\n"
PLANTUML = "@startuml\nA -> B: hi\n@enduml\n"


def test_find_backtick_and_tilde_blocks():
    md = f"# T\n```mermaid\n{MERMAID}```\ntext\n~~~plantuml\n{PLANTUML}~~~\n"
    blocks = find_diagram_blocks(md)
    assert [(b.lang, b.code, b.start, b.end) for b in blocks] == [
        ("mermaid", MERMAID, 1, 4),
        ("plantuml", PLANTUML, 6, 10),
    ]


def test_find_info_string_case_and_extra_words():
    blocks = find_diagram_blocks("```Mermaid title=x\ngraph TD\n```\n")
    assert [b.lang for b in blocks] == ["mermaid"]


def test_find_indented_and_long_fence():
    md = "   ````mermaid\ngraph TD\n```\nstill code\n````\n"
    blocks = find_diagram_blocks(md)
    assert len(blocks) == 1
    assert blocks[0].code == "graph TD\n```\nstill code\n"


def test_ignores_four_space_indent_unclosed_and_other_langs():
    md = "    ```mermaid\n    x\n    ```\n```python\n```mermaid\n```\n```plantuml\nnever closed\n"
    assert find_diagram_blocks(md) == []


def test_render_diagrams_without_blocks_returns_input(tmp_path):
    md = "hello\n```python\nprint(1)\n```\n"
    assert render_diagrams(md, tmp_path / "img") == md
    assert not (tmp_path / "img").exists()


def test_missing_tool_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(DiagramError, match="not found"):
        render_mermaid(MERMAID, tmp_path / "a.png")


@needs_mmdc
def test_render_mermaid(tmp_path):
    out = tmp_path / "m.png"
    render_mermaid(MERMAID, out)
    assert out.read_bytes().startswith(PNG_SIGNATURE)


@needs_mmdc
def test_render_mermaid_syntax_error(tmp_path):
    out = tmp_path / "m.png"
    with pytest.raises(DiagramError):
        render_mermaid("graph TD\n  A -->\n", out)
    assert not out.exists()


@needs_plantuml
def test_render_plantuml(tmp_path):
    out = tmp_path / "p.png"
    render_plantuml(PLANTUML, out)
    assert out.read_bytes().startswith(PNG_SIGNATURE)


@needs_plantuml
def test_render_plantuml_syntax_error(tmp_path):
    out = tmp_path / "p.png"
    with pytest.raises(DiagramError):
        render_plantuml("@startuml\nA -> : \n???\n@enduml\n", out)
    assert not out.exists()


@needs_mmdc
@needs_plantuml
def test_render_diagrams_replaces_blocks(tmp_path):
    md = f"# T\n```mermaid\n{MERMAID}```\nmid\n```plantuml\n{PLANTUML}```\nend"
    out_dir = tmp_path / "doc" / "images"
    result = render_diagrams(md, out_dir, link_base=tmp_path / "doc")
    # Each picture is a paragraph of its own, as the code block was a block of its own: blank lines around it.
    lines = result.split("\n")
    assert [lines[k] for k in (0, 1, 3, 4, 5, 7, 8)] == ["# T", "", "", "mid", "", "", "end"]
    assert lines[2].startswith("![](images/mermaid-") and lines[2].endswith(".png)")
    assert lines[6].startswith("![](images/plantuml-") and lines[6].endswith(".png)")
    assert len(list(out_dir.glob("*.png"))) == 2


def test_find_blocks_in_list_items_and_quotes():
    md = f"- 항목\n\n  ```mermaid\n  graph TD\n  ```\n\n> ```plantuml\n> {PLANTUML.splitlines()[0]}\n> ```\n\n- ```mermaid\n  never closed\n"
    blocks = find_diagram_blocks(md)
    assert [(b.lang, b.code, b.start, b.end, b.prefix) for b in blocks] == [
        ("mermaid", "graph TD\n", 2, 4, "  "),
        ("plantuml", "@startuml\n", 6, 8, "> "),
    ]


def test_render_diagrams_keeps_list_and_quote_prefix(tmp_path, monkeypatch):
    from md2hwpx import diagram

    monkeypatch.setitem(diagram._RENDERERS, "mermaid", lambda code, out: out.write_bytes(PNG_SIGNATURE))
    md = "1. 단계\n\n   ```mermaid\n   graph TD\n   ```\n2. 다음\n\n> ```mermaid\n> graph LR\n> ```\n"

    result = render_diagrams(md, tmp_path)

    # The blank lines around a picture are in the quote too.
    lines = result.split("\n")
    assert [lines[k] for k in (0, 1, 2, 4, 5, 6, 7, 9, 10)] == ["1. 단계", "", "", "", "2. 다음", "", ">", ">", ""]
    assert lines[3].startswith("   ![](mermaid-") and lines[8].startswith("> ![](mermaid-")
    # A picture that opens a list item has no blank line before it: that would be an item of its own.
    assert render_diagrams("- ```mermaid\n  graph TD\n  ```\n", tmp_path).startswith("- ![](mermaid-")


@pytest.mark.parametrize("around, kinds", [
    # What a code block ends or leaves alone, a picture's line would join: each stays what it was.
    ("{}---\n", ["paragraph", "hr"]),  # not a heading underlined with "---"
    ("{}===\n", ["paragraph", "paragraph"]),
    ("{}    코드\n", ["paragraph", "code_block"]),  # not a line of the picture's paragraph
    ("| a | b |\n|---|---|\n| 1 | 2 |\n{}", ["table", "paragraph"]),  # not a row of the table
    ("- 항목\n{}", ["bullet_list", "paragraph"]),  # not in the list item
    ("> 인용\n> {}", ["blockquote"]),
])
def test_render_diagrams_leaves_the_blocks_around_as_they_are(tmp_path, monkeypatch, around, kinds):
    from md2hwpx.parser import PARSER

    monkeypatch.setitem(diagram._RENDERERS, "mermaid", lambda code, out: out.write_bytes(PNG_SIGNATURE))
    fence = "```mermaid\ngraph TD\n```\n".replace("\n", "\n> ") if around.startswith(">") else "```mermaid\ngraph TD\n```\n"
    md = around.format(fence)

    result = render_diagrams(md, tmp_path)

    blocks = [token.type.removesuffix("_open") for token in PARSER.parse(result) if token.level == 0 and token.nesting >= 0]
    assert blocks == kinds
    assert result.count("![](mermaid-") == 1


def test_render_diagrams_link_to_a_folder_with_a_space(tmp_path, monkeypatch):
    from md2hwpx.source import image_paths

    monkeypatch.setitem(diagram._RENDERERS, "mermaid", lambda code, out: out.write_bytes(PNG_SIGNATURE))
    out_dir = tmp_path / "out dir (1)"

    result = render_diagrams("```mermaid\ngraph TD\n```\n", out_dir, link_base=tmp_path)

    # A link Markdown reads as one, to the file as it is named.
    [(_, path)] = image_paths(result, tmp_path)
    assert path.is_file() and path.parent == out_dir


def test_fence_closed_only_by_its_own_closing_line():
    # Indented four columns, the "```" is a line of the code: the block is not closed, and stays code.
    assert find_diagram_blocks("```mermaid\ngraph TD\n    ```\n") == []


def test_render_times_out_and_ends_what_the_tool_started(tmp_path, monkeypatch):
    # A tool that hangs, with a child of its own (as mmdc starts Chromium) that writes its pid.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    child = tmp_path / "child.pid"
    tool = bin_dir / "mmdc"
    tool.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {child}\nwait\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(diagram, "DIAGRAM_TIMEOUT", 1)

    start = time.monotonic()
    with pytest.raises(DiagramError, match="mmdc timed out after 1 s"):
        render_mermaid(MERMAID, tmp_path / "out.png")

    assert time.monotonic() - start < 10
    # Gone, or a zombie where nothing reaps orphans (a container whose PID 1 is pytest): not running.
    stat = Path(f"/proc/{int(child.read_text())}/stat")
    deadline = time.monotonic() + 5
    while stat.exists() and stat.read_text().rsplit(")", 1)[1].split()[0] != "Z" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"
    assert not (tmp_path / "out.png").exists()


@pytest.mark.parametrize("char", ["\u2028", "\x0c", "\x85"])
def test_find_blocks_after_a_character_only_python_ends_a_line_at(char):
    # markdown-it counts lines by "\n" alone: the block's lines are read as it counts them.
    md = f"앞{char}뒤\n\n```mermaid\ngraph TD\n```\n"
    assert [(b.start, b.end) for b in find_diagram_blocks(md)] == [(2, 4)]


def test_render_diagrams_names_a_picture_by_its_code_and_draws_it_once(tmp_path, monkeypatch):
    import hashlib

    from md2hwpx import images

    drawn = []
    monkeypatch.setitem(diagram._RENDERERS, "mermaid", lambda code, out: (drawn.append(code), out.write_bytes(PNG_SIGNATURE)))
    block = f"```mermaid\n{MERMAID}```\n"

    result = render_diagrams(f"{block}\n{block}", tmp_path)

    name = f"mermaid-{hashlib.sha256(MERMAID.encode('utf-8')).hexdigest()[:12]}.png"
    assert result.count(f"![]({name})") == 2 and drawn == [MERMAID]
    # By this name a picture is known for a diagram, and made as wide as the body (images.picture_size).
    assert images._DIAGRAM_IMAGE.match(name)
