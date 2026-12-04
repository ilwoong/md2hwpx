"""Web service: upload Markdown (files, a zip or a git repository) and download it as HWPX.

Run with: uvicorn md2hwpx.web:app
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from hwpx.errors import HwpxError
from hwpx.opc.package import HwpxPackageError

from md2hwpx import oauth
from md2hwpx.cli import CONVERSION_ERRORS, NoInputFiles, chapter_number, convert_input, input_files
from md2hwpx.convert import DEFAULT_TEMPLATE
from md2hwpx.source import ConversionError, image_paths, read_text

INDEX = Path(__file__).resolve().parent / "static" / "index.html"
REMOTE = INDEX.with_name("md2hwpx-remote.py")  # the script that sends Markdown here from a command line
BUILD_DATE = INDEX.with_name("build-date")  # the day the web image was built, written by the Dockerfile
# bytes: all uploads of a request, and a zip's extracted files. Set in megabytes by the environment (see
# .env.example).
MAX_UPLOAD = int(os.environ.get("MD2HWPX_MAX_UPLOAD_MB", "").strip() or 50) * 1024 * 1024
MAX_ZIP_FILES = 2000
GIT_TIMEOUT = 120  # seconds
# Only http(s), http for repositories on a closed network: file://, ssh and local paths would let a request
# read the server's own files. No control character: git cannot be given a NUL.
_REPO = re.compile(r"https?://[^\s\x00-\x1f\x7f]+")
_REF = re.compile(r"[\w][\w./-]*")
_COMMIT = re.compile(r"[0-9a-fA-F]{40}")
# What may be a commit's abbreviated hash, which a server will not fetch: only a failed ref is taken for one,
# as a tag or branch may be named like it ("20261031").
_SHORT_COMMIT = re.compile(r"[0-9a-fA-F]{4,39}")
HWPX_TYPE = "application/hwp+zip"
FIELD_HEADER = "X-Md2hwpx-Field"  # the form field an error is about, for the page to show the error at it

app = FastAPI(title="md2hwpx")
app.include_router(oauth.router)


class _Budget:
    """The bytes a request may still write to disk (MAX_UPLOAD)."""

    def __init__(self) -> None:
        self.left = MAX_UPLOAD

    def copy(self, source, dest: Path) -> None:
        with dest.open("wb") as out:
            while chunk := source.read(1024 * 1024):
                self.left -= len(chunk)
                if self.left < 0:
                    raise HTTPException(413, f"올린 파일이 너무 큽니다 (최대 {MAX_UPLOAD // 1024 // 1024} MB).")
                out.write(chunk)


def _error(message: str, field: str) -> HTTPException:
    """A 400 about the form field *field*."""
    return HTTPException(400, message, headers={FIELD_HEADER: field})


@contextmanager
def _about(field: str):
    """Say that an error raised inside is about the form field *field*, unless it names its own."""
    try:
        yield
    except HTTPException as error:
        error.headers = error.headers or {FIELD_HEADER: field}
        raise


def _inside(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root)
    except ValueError:  # a NUL in it: a path of no file
        return False


def _save_files(files: list[UploadFile], root: Path, budget: _Budget) -> str:
    """Save the uploaded Markdown and image files side by side in *root*; the name of the first .md."""
    if not files:
        raise HTTPException(400, "파일을 선택하세요.")
    for upload in files:
        name = Path(upload.filename or "").name
        if name in ("", ".", ".."):
            raise HTTPException(400, f"파일 이름이 올바르지 않습니다: {upload.filename}")
        try:
            budget.copy(upload.file, root / name)
        except OSError:  # a name longer than a file's can be
            raise HTTPException(400, f"파일 이름이 올바르지 않습니다: {upload.filename}") from None
    return next((Path(f.filename).stem for f in files if f.filename.endswith(".md")), "document")


def _zip_name(info: zipfile.ZipInfo) -> str:
    """The entry's name. Without the UTF-8 flag zipfile reads it as cp437, but a zip made on Korean
    Windows holds cp949. Some Windows tools part its folders with "\\"."""
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("cp949")
        except UnicodeError:
            pass
    return name.replace("\\", "/")


def _extract_zip(upload: UploadFile | None, root: Path, work: Path, budget: _Budget) -> str:
    """Extract the uploaded zip into *root*, refusing entries that would land outside it."""
    if upload is None or not upload.filename:
        raise HTTPException(400, "zip 파일을 선택하세요.")
    archive = work / "upload.zip"
    budget.copy(upload.file, archive)
    try:
        with zipfile.ZipFile(archive) as zf:
            entries = [info for info in zf.infolist() if not info.is_dir()]
            if len(entries) > MAX_ZIP_FILES:
                raise HTTPException(400, f"zip 안의 파일이 너무 많습니다 (최대 {MAX_ZIP_FILES}개).")
            for info in entries:
                # zipfile gives a bzip2 or LZMA entry out whole, however much is asked for: the budget, which
                # counts what it is given, would come too late.
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise HTTPException(400, f"zip 을 Deflate 가 아닌 방식으로 압축해 쓸 수 없습니다: {_zip_name(info)}")
                target = root / _zip_name(info)
                if not _inside(target, root):
                    raise HTTPException(400, f"zip 안의 경로가 올바르지 않습니다: {_zip_name(info)}")
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as source:
                        budget.copy(source, target)
                except OSError:  # a file where a folder of the name is, the folder itself, a name too long
                    raise HTTPException(400, f"zip 안의 경로가 올바르지 않습니다: {_zip_name(info)}") from None
    # RuntimeError: an encrypted entry. zlib.error: data that is not what Deflate writes.
    except (zipfile.BadZipFile, RuntimeError, zlib.error):
        raise HTTPException(400, "zip 파일을 열 수 없습니다 (암호가 걸린 zip 은 쓸 수 없습니다).") from None
    archive.unlink()
    return Path(upload.filename).stem


def _clone(repo: str, ref: str, root: Path, request: Request) -> str:
    """Shallow-clone the http(s) git *repo* (at branch, tag or full commit hash *ref*, if given) into *root*,
    as the user if they are signed in to the server it is on (see oauth)."""
    if not _REPO.fullmatch(repo):
        raise HTTPException(400, "git 저장소 주소는 http:// 또는 https:// 로 시작해야 합니다.")
    if ref and not _REF.fullmatch(ref):
        raise _error(f"브랜치·태그 이름이 올바르지 않습니다: {ref}", "ref")
    git = [
        "git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-c", "protocol.http.allow=always",
        "-c", "core.symlinks=false",
    ]
    if _COMMIT.fullmatch(ref):
        # clone --branch takes no commit: fetch that one commit into a new repository and check it out.
        commands = [
            [*git, "init", "--quiet", str(root)],
            [*git, "-C", str(root), "fetch", "--depth", "1", "--quiet", "--", repo, ref.lower()],
            [*git, "-C", str(root), "checkout", "--quiet", "FETCH_HEAD"],
        ]
    else:
        commands = [[*git, "clone", "--depth", "1", "--quiet", *(["--branch", ref] if ref else []), "--", repo, str(root)]]
    # No prompt for a user name: a private repository fails instead of waiting.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    server = oauth.server_for(repo)
    auth = oauth.git_header(request, server) if server else None
    if auth:
        # In the environment, not the command line, which other processes can list. Only for this server's
        # address (server_for): a token sent to any address given would be handed to whoever runs it.
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraHeader", GIT_CONFIG_VALUE_0=auth)
    for command in commands:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=GIT_TIMEOUT, env=env)
        except subprocess.TimeoutExpired:
            raise HTTPException(400, f"git 저장소를 {GIT_TIMEOUT}초 안에 받지 못했습니다.") from None
        if result.returncode != 0:
            # The repository is given out, only not at this ref: the ref is what is wrong, not the address or
            # the sign-in. Asked of the server rather than read from git's message, which is not ours to rely on.
            wrong_ref = bool(ref) and _answers(git, repo, env)
            hint = f"\n비공개 저장소라면 {server.provider.label} 에 로그인하세요." if server and not auth and not wrong_ref else ""
            if _SHORT_COMMIT.fullmatch(ref):
                hint += "\n커밋은 전체 해시(40자)로 지정하세요."
            raise _error(f"git 저장소를 받지 못했습니다: {result.stderr.strip()}{hint}", "ref" if wrong_ref else "repo")
    shutil.rmtree(root / ".git", ignore_errors=True)
    return repo.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") or "document"


def _answers(git: list[str], repo: str, env: dict[str, str]) -> bool:
    """Whether the server gives out *repo* at all, to the *git* command with *env* that a clone was tried with."""
    command = [*git, "ls-remote", "--quiet", "--", repo, "HEAD"]
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=GIT_TIMEOUT, env=env).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def _remove_symlinks(root: Path) -> None:
    """Drop symbolic links, which could point the conversion at the server's own files."""
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(folder) / name
            if path.is_symlink():
                path.unlink()


def _input_path(root: Path, path: str, name: str) -> tuple[Path, str]:
    """The Markdown file or folder to convert, and the name of the HWPX to save.

    *path* is relative to *root*. Without it, the root's only .md file, or else the root folder (its .md
    files in name order, as the command line takes a folder).
    """
    target = root / path
    if path and not (_inside(target, root) and target.exists()):
        raise _error(f"변환할 경로가 없습니다: {path}", "path")
    # "." is the root, as no path is: its name is the temporary folder's, not the upload's.
    if path and target.resolve() != root:
        target = target.resolve()
        return target, (target.stem if target.is_file() else target.name)
    entries = list(root.iterdir())
    # A zip of a folder holds that folder: look inside it.
    if len(entries) == 1 and entries[0].is_dir():
        root = entries[0]
    markdown = sorted(root.glob("*.md"))
    if len(markdown) == 1:
        return markdown[0], markdown[0].stem
    return root, name


def _check_images(input_path: Path, root: Path, include_draft: bool, patterns: list[str], chosen: str) -> None:
    """Refuse images outside *root*: "../x.png" or "/etc/x" would put the server's files in the HWPX.

    *chosen* is the form field that chose the files to convert, which an error for having none is about
    unless the patterns or the drafts left none."""
    try:
        files = input_files(input_path, include_draft, patterns)
        texts = [(md, read_text(md)) for md in files]
    except NoInputFiles as error:
        what = {
            "folder": "변환할 .md 파일이 없습니다",
            "draft": f"{error.what} ('draft 파일도 변환' 을 켜세요)",
        }.get(error.reason, error.what)
        field = {"pattern": "include", "draft": "include_draft"}.get(error.reason, chosen)
        raise _error(f"{what}: {_relative(input_path, root) or '/'}", field) from None
    except ConversionError as error:  # a file that is not UTF-8, named from the upload's root
        raise HTTPException(400, str(error).replace(f"{root}/", "")) from None
    for md, text in texts:
        for line, image in image_paths(text, md.parent):
            if not _inside(image, root):
                raise HTTPException(400, f"{_relative(md, root)}:{line}: 업로드한 폴더 밖의 이미지는 쓸 수 없습니다")


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix() if path != root else ""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    # Outside the image there is no build date, and the page shows none.
    build = f"{BUILD_DATE.read_text(encoding='utf-8').strip()} 빌드" if BUILD_DATE.is_file() else ""
    page = INDEX.read_text(encoding="utf-8").replace("{{BUILD}}", build)
    return page.replace("{{MAX_UPLOAD_MB}}", str(MAX_UPLOAD // 1024 // 1024))


@app.get("/template")
def template() -> FileResponse:
    """The template a conversion uses when none is uploaded, to download and change."""
    return FileResponse(DEFAULT_TEMPLATE, media_type=HWPX_TYPE, filename="template.hwpx")


@app.get("/md2hwpx-remote.py")
def remote() -> FileResponse:
    """The command-line script that has this service convert, to download from the page."""
    return FileResponse(REMOTE, media_type="text/x-python", filename=REMOTE.name)


@app.post("/convert")
def convert(
    request: Request,
    source: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    archive: UploadFile | None = File(default=None),
    repo: str = Form(default=""),
    ref: str = Form(default=""),
    path: str = Form(default=""),
    template: UploadFile | None = File(default=None),
    include_draft: bool = Form(default=False),
    include: str = Form(default=""),
    chapter_start: str = Form(default=""),
) -> dict:
    """Convert the uploaded *source* ("files", "zip" or "git") and send the HWPX back: its "filename", the file
    itself in base64 ("hwpx") and the "warnings", what it was made despite. In the body, not headers: there is
    no knowing how many warnings a document gives, and a proxy takes only so much header.

    A zip or repository leaves out its drafts (see cli.input_files) unless *include_draft*, and converts only the
    files whose names match one of the comma-separated patterns *include*, if any; files uploaded one by one are
    all chosen, drafts too. *chapter_start* is the first chapter's number in captions (empty: 1)."""
    patterns = [p.strip() for p in include.split(",") if p.strip()]
    try:
        first_chapter = chapter_number(chapter_start.strip() or "1")
    except ValueError as error:
        raise _error(f"시작 장 번호는 {error}", "chapter_start") from None
    budget = _Budget()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        root = work / "input"
        root.mkdir()
        if source == "files":
            with _about("files"):
                name = _save_files(files, root, budget)
            # The user chose each file: no patterns pick among them, and drafts go in too.
            patterns, include_draft = [], True
        elif source == "zip":
            with _about("archive"):
                name = _extract_zip(archive, root, work, budget)
        elif source == "git":
            with _about("repo"):
                name = _clone(repo.strip(), ref.strip(), root, request)
        else:
            raise HTTPException(400, f"알 수 없는 입력 방식입니다: {source}")
        _remove_symlinks(root)
        input_path, name = _input_path(root, path.strip().strip("/"), name)
        _check_images(input_path, root, include_draft, patterns, "files" if source == "files" else "path")

        template_path = DEFAULT_TEMPLATE
        if template is not None and template.filename:
            template_path = work / "template.hwpx"
            with _about("template"):
                budget.copy(template.file, template_path)
        output = work / "output.hwpx"
        try:
            found = convert_input(input_path, template_path, output, include_draft, patterns, first_chapter)
        except CONVERSION_ERRORS as error:
            # Paths in the message are the request's temporary folder: show them from the upload's root.
            message = str(error).replace(f"{root}/", "").replace(f"{work}/", "")
            # An uploaded template that is not HWPX. Anything else is about the documents, and names their lines.
            if template_path != DEFAULT_TEMPLATE and isinstance(error, (HwpxError, HwpxPackageError, zipfile.BadZipFile)):
                raise _error(message, "template") from None
            raise HTTPException(400, message) from None
        data = output.read_bytes()
        # Every image is inside root (_check_images): name them from there.
        warnings = [
            str(w._replace(file=_relative(w.file, root), path=w.path and _relative(w.path.resolve(), root)))
            for w in found
        ]
    return {"filename": f"{name}.hwpx", "warnings": warnings, "hwpx": base64.b64encode(data).decode("ascii")}
