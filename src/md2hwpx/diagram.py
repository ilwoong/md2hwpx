"""Render mermaid / plantuml fenced code blocks in Markdown to PNG files."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from md2hwpx.parser import DIAGRAM_LANGS, PARSER, diagram_lang, source_lines

DIAGRAM_TIMEOUT = 60  # seconds for one diagram


class DiagramError(Exception):
    pass


@dataclass(frozen=True)
class DiagramBlock:
    lang: str
    code: str
    start: int  # line of the opening fence (from 0)
    end: int  # line of the closing fence
    prefix: str = ""  # what comes before the fence on its line: indentation, a list marker, "> "


def find_diagram_blocks(markdown: str) -> list[DiagramBlock]:
    """The closed mermaid / plantuml fenced code blocks, found as CommonMark reads them,
    so also inside list items and block quotes."""
    lowered = markdown.lower()
    if not any(lang in lowered for lang in DIAGRAM_LANGS):
        return []  # not worth a parse: most files of a long document have no diagram
    lines = source_lines(markdown)
    blocks = []
    for token in PARSER.parse(markdown):
        lang = diagram_lang(token)
        if lang is None:
            continue
        start, end = token.map[0], token.map[1] - 1
        prefix = lines[start][: lines[start].index(token.markup)]
        blocks.append(DiagramBlock(lang, token.content, start, end, prefix))
    return blocks


def _run(cmd: list[str], code: str) -> subprocess.CompletedProcess[bytes]:
    """Run *cmd* on *code*, for at most DIAGRAM_TIMEOUT seconds.

    In a process group of its own, so a timeout ends what it started too: mmdc's Chromium would outlive it.
    """
    if shutil.which(cmd[0]) is None:
        raise DiagramError(f"'{cmd[0]}' not found in PATH")
    with subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
    ) as process:
        try:
            out, err = process.communicate(code.encode("utf-8"), timeout=DIAGRAM_TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise DiagramError(f"{cmd[0]} timed out after {DIAGRAM_TIMEOUT} s") from None
    return subprocess.CompletedProcess(cmd, process.returncode, out, err)


def _check(result: subprocess.CompletedProcess[bytes], out_path: Path, tool: str) -> None:
    if result.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        out_path.unlink(missing_ok=True)
        stderr = result.stderr.decode("utf-8", "replace").strip()
        raise DiagramError(f"{tool} failed (exit {result.returncode}): {stderr}")


def render_mermaid(code: str, out_path: Path) -> None:
    result = _run(["mmdc", "-i", "-", "-o", str(out_path)], code)
    _check(result, out_path, "mmdc")


def render_plantuml(code: str, out_path: Path) -> None:
    result = _run(["plantuml", "-tpng", "-pipe"], code)
    # plantuml -pipe writes an error image to stdout on syntax errors, so only save on success.
    if result.returncode == 0:
        out_path.write_bytes(result.stdout)
    _check(result, out_path, "plantuml")


_RENDERERS = {"mermaid": render_mermaid, "plantuml": render_plantuml}


def render_diagrams(markdown: str, out_dir: Path, link_base: Path | None = None) -> str:
    blocks = find_diagram_blocks(markdown)
    if not blocks:
        return markdown
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = source_lines(markdown, keepends=True)
    for block in reversed(blocks):
        digest = hashlib.sha256(block.code.encode("utf-8")).hexdigest()[:12]
        out_path = out_dir / f"{block.lang}-{digest}.png"
        if not out_path.exists():
            _RENDERERS[block.lang](block.code, out_path)
        link = out_path.name if link_base is None else os.path.relpath(out_path, link_base)
        newline = "\n" if lines[block.end].endswith("\n") else ""
        # The prefix keeps the image inside the list item or quote the code block was in. A code block is a
        # block of its own whatever is around it; a line of text is not (it joins a paragraph, a table or a
        # list item before it, and takes the line after it), so blank lines, in the quote if it is in one, keep
        # the image apart. None before an image that opens a list item: its marker is in the prefix.
        before = [] if block.prefix.strip(" \t>") else [f"{block.prefix.rstrip()}\n"]
        after = re.match(r"[ \t>]*", lines[block.end])[0].rstrip()
        image = f"{block.prefix}![]({quote(Path(link).as_posix())})\n"  # quoted: a space would end the link
        lines[block.start : block.end + 1] = [*before, image, f"{after}{newline}"]
    return "".join(lines)
