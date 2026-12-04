import base64
import io
import os
import struct
import zipfile
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from hwpx import HwpxDocument

from helpers import HP, _text
from md2hwpx import web
from md2hwpx.convert import DEFAULT_TEMPLATE as TEMPLATE

client = TestClient(web.app)


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
        + chunk(b"IEND", b"")
    )


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def _hwpx(response, tmp_path: Path) -> HwpxDocument:
    assert response.status_code == 200, response.text
    out = tmp_path / "out.hwpx"
    out.write_bytes(base64.b64decode(response.json()["hwpx"]))
    return HwpxDocument.open(out)


def _filename(response) -> str:
    return response.json()["filename"]


def _error(response, status: int = 400) -> str:
    assert response.status_code == status, response.text
    return response.json()["detail"]


def test_index_page():
    response = client.get("/")
    assert response.status_code == 200
    assert 'action' not in response.text and 'name="source"' in response.text
    assert "코드블록 스타일이 있으면" in response.text  # the template's optional style is explained


def test_files_with_image(tmp_path):
    files = [
        ("files", ("보고서.md", "# 제목\n\n본문\n\n![그림](a.png)\n".encode(), "text/markdown")),
        ("files", ("a.png", _png(), "image/png")),
    ]
    response = client.post("/convert", data={"source": "files"}, files=files)

    assert response.headers["content-type"] == "application/json"
    assert _filename(response) == "보고서.hwpx"
    doc = _hwpx(response, tmp_path)
    assert [p.text for p in doc.paragraphs if p.text][:2] == ["제목", "본문"]
    assert len(doc.media.picture_references()) == 1
    assert response.json()["warnings"] == []


def test_files_missing_image_is_a_placeholder_and_a_warning(tmp_path):
    files = [("files", ("doc.md", b"text\n\n![](missing.png)\n\n![](img/gone.png)\n", "text/markdown"))]
    response = client.post("/convert", data={"source": "files"}, files=files)

    doc = _hwpx(response, tmp_path)
    assert len(doc.media.picture_references()) == 2
    # Named from the upload's root.
    assert response.json()["warnings"] == [
        "doc.md:3: 이미지 파일이 없어 대체 이미지를 넣었습니다: missing.png",
        "doc.md:5: 이미지 파일이 없어 대체 이미지를 넣었습니다: img/gone.png",
    ]


def test_unknown_style_is_a_warning(tmp_path):
    files = [("files", ("doc.md", '::: {custom-style="없는 스타일"}\n글\n:::\n'.encode(), "text/markdown"))]
    response = client.post("/convert", data={"source": "files"}, files=files)

    _hwpx(response, tmp_path)
    assert response.json()["warnings"] == [
        "doc.md:1: 템플릿에 '없는 스타일' 문단 스타일이 없어 본문 스타일로 넣었습니다",
    ]


@pytest.mark.parametrize("src", ["../secret.png", "/etc/hostname", "%2E%2E/secret.png"])
def test_images_outside_the_upload_are_refused(src):
    files = [("files", ("doc.md", f"![]({src})\n".encode(), "text/markdown"))]
    detail = _error(client.post("/convert", data={"source": "files"}, files=files))
    assert detail == "doc.md:1: 업로드한 폴더 밖의 이미지는 쓸 수 없습니다"


def test_files_without_markdown():
    files = [("files", ("a.png", _png(), "image/png"))]
    assert _error(client.post("/convert", data={"source": "files"}, files=files)) == "변환할 .md 파일이 없습니다: /"


def test_zip_of_a_folder_with_subfolder_images(tmp_path):
    archive = _zip({
        "docs/2.md": b"# Two\n",
        "docs/10.md": b"# Ten\n\n![](img/a.png)\n",
        "docs/img/a.png": _png(),
    })
    response = client.post("/convert", data={"source": "zip"}, files={"archive": ("docs.zip", archive)})

    # The zip holds one folder: its .md files are joined in name order, as the command line does.
    assert _filename(response) == "docs.hwpx"
    doc = _hwpx(response, tmp_path)
    assert [p.text for p in doc.paragraphs if p.text] == ["Two", "Ten"]
    assert len(doc.media.picture_references()) == 1


def test_zip_folder_named_like_markdown_is_skipped(tmp_path):
    archive = _zip({"docs/a.md": b"# A\n", "docs/b.md": b"# B\n", "docs/old.md/note.txt": b"x"})
    response = client.post("/convert", data={"source": "zip"}, files={"archive": ("docs.zip", archive)})

    # Only files are joined, as the command line does: the folder "old.md" is not read as Markdown.
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["A", "B"]


def test_zip_path_picks_a_file(tmp_path):
    archive = _zip({"a.md": b"# A\n", "sub/b.md": b"# B\n"})
    response = client.post(
        "/convert", data={"source": "zip", "path": "sub/b.md"}, files={"archive": ("x.zip", archive)}
    )
    assert _filename(response) == "b.hwpx"
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["B"]



def test_zip_leaves_out_drafts_unless_asked(tmp_path):
    archive = _zip({"a.md": b"# A\n", "b.md": b"---\ndraft: true\n---\n# B\n"})
    response = client.post("/convert", data={"source": "zip"}, files={"archive": ("x.zip", archive)})
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["A"]

    response = client.post(
        "/convert", data={"source": "zip", "include_draft": "true"}, files={"archive": ("x.zip", archive)}
    )
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["A", "B"]


def test_zip_of_drafts_only():
    archive = _zip({"b.md": b"---\ndraft: true\n---\n# B\n"})
    detail = _error(client.post("/convert", data={"source": "zip"}, files={"archive": ("x.zip", archive)}))
    assert detail == "변환할 .md 파일이 모두 draft 입니다 ('draft 파일도 변환' 을 켜세요): b.md"


def test_zip_include_patterns_and_chapter_start(tmp_path):
    archive = _zip({
        "book/ch_1.md": b"# A\n",
        "book/ch_2.md": "# B\n\n[표] t\n| a |\n|---|\n| 1 |\n".encode(),
        "book/ch_3.md": b"# C\n",
    })
    response = client.post(
        "/convert",
        data={"source": "zip", "include": " ch_2*.md, ch_3* ", "chapter_start": "2"},
        files={"archive": ("x.zip", archive)},
    )
    doc = _hwpx(response, tmp_path)
    assert [p.text for p in doc.paragraphs if p.text in ("A", "B", "C")] == ["B", "C"]
    assert [_text(t.caption.element) for t in doc.tables.all] == ["[표 2-1] t"]

    detail = _error(client.post("/convert", data={"source": "zip", "include": "x*"}, files={"archive": ("x.zip", archive)}))
    assert detail == "'x*' 에 맞는 .md 파일이 없습니다: book"


@pytest.mark.parametrize("value", ["0", "-1", "a"])
def test_chapter_start_must_be_a_number(value):
    files = [("files", ("a.md", b"# A\n"))]
    detail = _error(client.post("/convert", data={"source": "files", "chapter_start": value}, files=files))
    assert detail == f"시작 장 번호는 1 이상의 정수여야 합니다: {value}"


def test_files_convert_drafts(tmp_path):
    # Files uploaded one by one are chosen: a draft among them is converted.
    files = [("files", ("b.md", b"---\ndraft: true\n---\n# B\n"))]
    response = client.post("/convert", data={"source": "files"}, files=files)
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["B"]


def test_zip_path_outside_is_refused():
    archive = _zip({"a.md": b"# A\n"})
    response = client.post("/convert", data={"source": "zip", "path": "../"}, files={"archive": ("x.zip", archive)})
    assert _error(response) == "변환할 경로가 없습니다: .."


def test_zip_slip_is_refused():
    archive = _zip({"../evil.md": b"# x\n"})
    detail = _error(client.post("/convert", data={"source": "zip"}, files={"archive": ("x.zip", archive)}))
    assert detail == "zip 안의 경로가 올바르지 않습니다: ../evil.md"


def test_zip_with_cp949_names(tmp_path):
    # A zip from Korean Windows: cp949 names, no UTF-8 flag.
    class Cp949Info(zipfile.ZipInfo):
        def _encodeFilenameFlags(self):
            return self.filename.encode("cp949"), self.flag_bits & ~0x800

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in {"문서.md": "![](그림.png)\n".encode(), "그림.png": _png()}.items():
            zf.writestr(Cp949Info(name), data)
    response = client.post("/convert", data={"source": "zip"}, files={"archive": ("x.zip", buffer.getvalue())})
    assert _filename(response) == "문서.hwpx"
    assert len(_hwpx(response, tmp_path).media.picture_references()) == 1


def test_not_a_zip():
    response = client.post("/convert", data={"source": "zip"}, files={"archive": ("x.zip", b"not a zip")})
    assert _error(response).startswith("zip 파일을 열 수 없습니다")


@pytest.mark.parametrize("repo", ["file:///etc", "git@github.com:a/b.git", "/srv/repo", "ftp://example.com/a.git"])
def test_git_needs_http(repo):
    assert _error(client.post("/convert", data={"source": "git", "repo": repo})) == (
        "git 저장소 주소는 http:// 또는 https:// 로 시작해야 합니다."
    )


def test_git_clone_over_http(tmp_path, monkeypatch):
    # A repository on a closed network may have only http.
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        (Path(command[-1]) / "guide.md").write_text("# 안내\n", encoding="utf-8")
        return web.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    response = client.post("/convert", data={"source": "git", "repo": "http://git.internal/docs/manual.git"})

    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["안내"]
    assert commands[0][-2] == "http://git.internal/docs/manual.git"
    assert "protocol.http.allow=always" in commands[0] and "protocol.allow=never" in commands[0]


def test_git_ref_must_not_be_an_option():
    response = client.post("/convert", data={"source": "git", "repo": "https://example.com/a.git", "ref": "--upload-pack=x"})
    assert _error(response) == "브랜치·태그 이름이 올바르지 않습니다: --upload-pack=x"


def test_git_clone(tmp_path, monkeypatch):
    # No network in tests: stand in for git, checking the command it is given.
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        root = Path(command[-1])
        (root / "docs").mkdir()
        (root / "docs" / "guide.md").write_text("# 안내\n", encoding="utf-8")
        (root / ".git").mkdir()
        return web.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    response = client.post(
        "/convert",
        data={"source": "git", "repo": "https://example.com/user/manual.git", "ref": "v1.0", "path": "docs"},
    )

    assert _filename(response) == "docs.hwpx"  # a folder given as the path names the HWPX
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["안내"]
    command = commands[0]
    assert command[command.index("--branch") + 1] == "v1.0"
    assert command[-3:-1] == ["--", "https://example.com/user/manual.git"]
    assert "protocol.allow=never" in command and "core.symlinks=false" in command



@pytest.mark.parametrize("include_draft, texts", [("false", ["안내"]), ("true", ["안내", "초안"])])
def test_git_leaves_out_drafts_unless_asked(tmp_path, monkeypatch, include_draft, texts):
    def fake_run(command, **kwargs):
        root = Path(command[-1])
        root.mkdir(exist_ok=True)
        (root / "1.md").write_text("# 안내\n", encoding="utf-8")
        (root / "2.md").write_text("---\ndraft: true\n---\n# 초안\n", encoding="utf-8")
        return web.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    response = client.post(
        "/convert",
        data={"source": "git", "repo": "https://example.com/manual.git", "include_draft": include_draft},
    )
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == texts


def test_git_commit(tmp_path, monkeypatch):
    # clone --branch takes no commit: the commit is fetched alone into a new repository and checked out.
    commit = "661269C46C5859FD1A3B2476C6D792B0988975E3"
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        if "checkout" in command:
            root = Path(command[command.index("-C") + 1])
            (root / "guide.md").write_text("# 안내\n", encoding="utf-8")
        return web.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    response = client.post("/convert", data={"source": "git", "repo": "https://example.com/manual.git", "ref": commit})

    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["안내"]
    init, fetch, checkout = commands
    assert init[-3:-1] == ["init", "--quiet"]
    assert fetch[fetch.index("fetch"):] == ["fetch", "--depth", "1", "--quiet", "--", "https://example.com/manual.git", commit.lower()]
    assert checkout[-3:] == ["checkout", "--quiet", "FETCH_HEAD"]
    assert all("protocol.allow=never" in c and "core.symlinks=false" in c for c in commands)


@pytest.mark.parametrize("ref, hint", [("661269c", True), ("20261031", True), ("main", False)])
def test_git_short_commit_asks_for_the_full_hash(monkeypatch, ref, hint):
    # A server does not fetch an abbreviated hash; a tag named like one ("20261031") is still tried as a tag.
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        return web.subprocess.CompletedProcess(command, 128, "", f"fatal: Remote branch {ref} not found")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    response = client.post("/convert", data={"source": "git", "repo": "https://example.com/manual.git", "ref": ref})

    assert commands[0][commands[0].index("--branch") + 1] == ref
    assert _error(response).startswith(f"git 저장소를 받지 못했습니다: fatal: Remote branch {ref} not found")
    assert _error(response).endswith("\n커밋은 전체 해시(40자)로 지정하세요.") == hint


def test_symlinks_are_removed(tmp_path):
    (tmp_path / "doc.md").write_text("x", encoding="utf-8")
    os.symlink("/etc/hostname", tmp_path / "link.png")
    os.symlink("/etc", tmp_path / "folder")

    web._remove_symlinks(tmp_path)

    assert sorted(p.name for p in tmp_path.iterdir()) == ["doc.md"]


def test_uploaded_template(tmp_path):
    files = [("files", ("doc.md", b"# A\n", "text/markdown")), ("template", ("t.hwpx", TEMPLATE.read_bytes()))]
    response = client.post("/convert", data={"source": "files"}, files=files)
    assert [p.text for p in _hwpx(response, tmp_path).paragraphs if p.text] == ["A"]


def test_default_template_download():
    response = client.get("/template")
    assert response.status_code == 200
    assert response.content == TEMPLATE.read_bytes()
    assert response.headers["content-type"] == "application/hwp+zip"
    assert response.headers["content-disposition"] == 'attachment; filename="template.hwpx"'
    assert 'href="template"' in client.get("/").text


def test_uploaded_template_that_is_not_hwpx():
    files = [("files", ("doc.md", b"# A\n", "text/markdown")), ("template", ("t.hwpx", b"not a template"))]
    assert _error(client.post("/convert", data={"source": "files"}, files=files))


def test_upload_size_limit(monkeypatch):
    monkeypatch.setattr(web, "MAX_UPLOAD", 10)
    files = [("files", ("doc.md", b"# 0123456789\n", "text/markdown"))]
    assert _error(client.post("/convert", data={"source": "files"}, files=files), 413).startswith("올린 파일이 너무 큽니다")


def test_page_tells_the_upload_size_limit(monkeypatch):
    monkeypatch.setattr(web, "MAX_UPLOAD", 80 * 1024 * 1024)
    page = client.get("/").text
    assert "모두 합쳐 80 MB 까지" in page and "const MAX_MB = 80;" in page
    assert "{{" not in page


@pytest.mark.parametrize("answers, field", [(True, "ref"), (False, "repo")])
def test_git_failure_is_about_the_ref_if_the_repository_answers(monkeypatch, answers, field):
    def fake_run(command, **kwargs):
        if "ls-remote" in command:
            assert command[command.index("ls-remote"):] == ["ls-remote", "--quiet", "--", "https://example.com/manual.git", "HEAD"]
            return web.subprocess.CompletedProcess(command, 0 if answers else 128, "", "")
        return web.subprocess.CompletedProcess(command, 128, "", "fatal: Remote branch none not found")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    data = {"source": "git", "repo": "https://example.com/manual.git"}
    assert _field(client.post("/convert", data={**data, "ref": "none"})) == field
    # Without a ref, the repository is all there is to be wrong.
    assert _field(client.post("/convert", data=data)) == "repo"


def test_page_shows_the_day_the_image_was_built(tmp_path, monkeypatch):
    assert "<h1>md2hwpx<small></small></h1>" in client.get("/").text  # not in an image: no date
    (tmp_path / "build-date").write_text("2026-11-17\n", encoding="utf-8")
    monkeypatch.setattr(web, "BUILD_DATE", tmp_path / "build-date")
    assert "<h1>md2hwpx<small>2026-11-17 빌드</small></h1>" in client.get("/").text


def _field(response) -> str | None:
    """The form field the error is about, for the page to show it there."""
    assert response.status_code in (400, 413), response.text
    return response.headers.get(web.FIELD_HEADER)


def test_error_names_the_field_it_is_about():
    md = ("files", ("doc.md", b"# A\n", "text/markdown"))
    draft = ("files", ("doc.md", b"---\ndraft: true\n---\n# A\n", "text/markdown"))
    assert _field(client.post("/convert", data={"source": "files"})) == "files"
    assert _field(client.post("/convert", data={"source": "files"}, files=[("files", ("a.png", b"x"))])) == "files"
    assert _field(client.post("/convert", data={"source": "zip"})) == "archive"
    assert _field(client.post("/convert", data={"source": "zip"}, files=[("archive", ("a.zip", b"x"))])) == "archive"
    assert _field(client.post("/convert", data={"source": "git", "repo": "ssh://host/a.git"})) == "repo"
    assert _field(client.post("/convert", data={"source": "git", "repo": "http://h/a.git", "ref": "-x"})) == "ref"
    assert _field(client.post("/convert", data={"source": "files", "chapter_start": "0"}, files=[md])) == "chapter_start"
    template = ("template", ("t.hwpx", b"not a template"))
    assert _field(client.post("/convert", data={"source": "files"}, files=[md, template])) == "template"
    template = ("template", ("t.hwpx", _zip({"word/document.xml": b"<w/>"})))  # a zip, but not HWPX
    assert _field(client.post("/convert", data={"source": "files"}, files=[md, template])) == "template"

    archive = ("archive", ("docs.zip", _zip({"doc.md": "---\ndraft: true\n---\n# A\n"}), "application/zip"))
    assert _field(client.post("/convert", data={"source": "zip", "path": "none"}, files=[archive])) == "path"
    assert _field(client.post("/convert", data={"source": "zip", "include": "x*.md"}, files=[archive])) == "include"
    assert _field(client.post("/convert", data={"source": "zip"}, files=[archive])) == "include_draft"
    # Drafts chosen one by one are converted: what is wrong in a document is about no field.
    assert client.post("/convert", data={"source": "files"}, files=[draft]).status_code == 200
    broken = ("files", ("doc.md", b"![x](../out.png)\n", "text/markdown"))
    assert _field(client.post("/convert", data={"source": "files"}, files=[broken])) is None


def test_upload_over_the_limit_names_its_field(monkeypatch):
    monkeypatch.setattr(web, "MAX_UPLOAD", 10)
    files = [("files", ("doc.md", b"# 0123456789\n", "text/markdown"))]
    assert _field(client.post("/convert", data={"source": "files"}, files=files)) == "files"


def test_unknown_source():
    assert _error(client.post("/convert", data={"source": "ftp"})) == "알 수 없는 입력 방식입니다: ftp"


def test_file_that_is_not_utf8_is_refused():
    files = [("files", ("doc.md", "# 제목\n".encode("cp949"), "text/markdown"))]
    detail = _error(client.post("/convert", data={"source": "files"}, files=files))
    assert detail == "doc.md: UTF-8 로 저장한 파일이 아닙니다"


def test_image_outside_the_upload_that_is_only_alt_text_is_not_read():
    # A table cell's image gives its alt text: its file is not read, so it is not refused.
    files = [("files", ("doc.md", "| a |\n|---|\n| ![alt](../secret.png) |\n".encode(), "text/markdown"))]
    assert client.post("/convert", data={"source": "files"}, files=files).status_code == 200


def test_many_warnings_all_come_back(tmp_path):
    # More than a header would hold (a proxy takes a few kilobytes of it).
    markdown = "".join(f"![](없는-그림-{k}.png)\n\n" for k in range(300))
    files = [("files", ("doc.md", markdown.encode(), "text/markdown"))]
    response = client.post("/convert", data={"source": "files"}, files=files)

    _hwpx(response, tmp_path)
    warnings = response.json()["warnings"]
    assert len(warnings) == 300 and warnings[-1] == "doc.md:599: 이미지 파일이 없어 대체 이미지를 넣었습니다: 없는-그림-299.png"
    assert all(len(value) < 200 for value in response.headers.values())


def test_each_file_has_its_own_footnotes_and_link_definitions(tmp_path):
    archive = _zip({
        "1.md": "하나[^1]\n\n![][pic]\n\n[^1]: 첫 파일의 각주\n".encode(),
        "2.md": "둘[^1]\n\n[^1]: 둘째 파일의 각주\n\n[pic]: ../secret.png\n".encode(),
    })
    response = client.post("/convert", data={"source": "zip"}, files={"archive": ("x.zip", archive)})

    doc = _hwpx(response, tmp_path)
    notes = [_text(note) for p in doc.paragraphs for note in p.element.iter(f"{HP}footNote")]
    assert notes == ["1첫 파일의 각주", "2둘째 파일의 각주"]  # each with its number
    # 2.md's definition names no image of 1.md: nothing outside the upload is read.
    assert len(doc.media.picture_references()) == 0


def _convert_zip(archive: bytes, name: str = "docs.zip", **data):
    return client.post("/convert", data={"source": "zip", **data}, files={"archive": (name, archive)})


def test_zip_packed_another_way_than_deflate_is_refused():
    # zipfile gives a bzip2 or LZMA entry out whole, however large, whatever is asked of it: the size limit
    # on what a zip extracts to cannot hold for one.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_LZMA) as zf:
        zf.writestr("doc.md", "# A\n")

    response = _convert_zip(buffer.getvalue())

    assert _error(response) == "zip 을 Deflate 가 아닌 방식으로 압축해 쓸 수 없습니다: doc.md"
    assert _field(response) == "archive"


@pytest.mark.parametrize("entries, detail", [
    ({"a": b"x", "a/b.md": b"# A\n"}, "zip 안의 경로가 올바르지 않습니다: a/b.md"),  # a file where a folder is
    ({"doc.md": b"# A\n", "x/..": b"x"}, "zip 안의 경로가 올바르지 않습니다: x/.."),  # the folder itself
    ({"doc.md": b"# A\n", "가" * 100 + ".png": b"x"}, "zip 안의 경로가 올바르지 않습니다: " + "가" * 100 + ".png"),
])
def test_zip_entries_that_cannot_be_files_are_refused(entries, detail):
    assert _error(_convert_zip(_zip(entries))) == detail


def test_zip_with_broken_data_is_refused():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.md", "# 제목\n" * 1000)
    archive = bytearray(buffer.getvalue())
    start = 30 + len("doc.md")  # past the entry's header
    archive[start : start + 8] = b"\xff" * 8

    assert _error(_convert_zip(bytes(archive))).startswith("zip 파일을 열 수 없습니다")


def test_zip_made_on_windows_with_backslashes_in_names(tmp_path):
    archive = _zip({"docs\\guide.md": b"# A\n\n![](img/a.png)\n", "docs\\img\\a.png": _png()})

    response = _convert_zip(archive)

    assert _filename(response) == "guide.hwpx" and response.json()["warnings"] == []
    assert len(_hwpx(response, tmp_path).media.picture_references()) == 1


def test_path_of_the_root_itself_names_the_file_after_the_zip():
    archive = _zip({"1.md": b"# A\n", "2.md": b"# B\n"})
    assert _filename(_convert_zip(archive, "manual.zip", path=".")) == "manual.hwpx"


def test_names_the_system_refuses_are_errors_of_the_request():
    md = ("files", ("doc.md", b"# A\n", "text/markdown"))
    long_name = ("files", ("가" * 100 + ".png", _png(), "image/png"))  # longer than a file name can be
    assert _error(client.post("/convert", data={"source": "files"}, files=[md, long_name])).startswith("파일 이름이 올바르지 않습니다")
    nul = ("files", ("doc.md", b"![](a%00.png)\n", "text/markdown"))
    assert _error(client.post("/convert", data={"source": "files"}, files=[nul])) == "doc.md:1: 업로드한 폴더 밖의 이미지는 쓸 수 없습니다"
    assert _error(client.post("/convert", data={"source": "git", "repo": "https://example.com/a\x00.git"})) == (
        "git 저장소 주소는 http:// 또는 https:// 로 시작해야 합니다."
    )


def test_git_neither_asks_for_a_password_nor_waits_long(monkeypatch):
    runs = []

    def fake_run(command, **kwargs):
        runs.append(kwargs)
        (Path(command[-1]) / "guide.md").write_text("# 안내\n", encoding="utf-8")
        return web.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    response = client.post("/convert", data={"source": "git", "repo": "https://example.com/manual.git"})

    assert response.status_code == 200
    assert runs[0]["env"]["GIT_TERMINAL_PROMPT"] == "0" and runs[0]["timeout"] == web.GIT_TIMEOUT == 120


def test_symlink_in_a_repository_is_not_followed(tmp_path, monkeypatch):
    def fake_run(command, **kwargs):
        root = Path(command[-1])
        (root / "guide.md").write_text("![](link.png)\n", encoding="utf-8")
        os.symlink(web.INDEX.with_name("missing-image.png"), root / "link.png")  # to a file outside the repository
        return web.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(web.subprocess, "run", fake_run)
    response = client.post("/convert", data={"source": "git", "repo": "https://example.com/manual.git"})

    # The link is gone before anything is read: its image is one that is not there.
    assert response.json()["warnings"] == ["guide.md:1: 이미지 파일이 없어 대체 이미지를 넣었습니다: link.png"]


def test_zip_limits(monkeypatch):
    monkeypatch.setattr(web, "MAX_ZIP_FILES", 3)
    many = _zip({f"{k}.md": b"# A\n" for k in range(4)})
    assert _error(_convert_zip(many)) == "zip 안의 파일이 너무 많습니다 (최대 3개)."

    # Within the limit as a zip, past it extracted.
    monkeypatch.setattr(web, "MAX_UPLOAD", 2000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.md", "가" * 10000)
    assert len(buffer.getvalue()) < 2000
    assert _error(_convert_zip(buffer.getvalue()), 413).startswith("올린 파일이 너무 큽니다")
