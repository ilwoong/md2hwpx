"""md2hwpx.sh and md2hwpx-standalone.sh, with a stand-in for docker that shows the command it is given."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def docker(tmp_path, monkeypatch):
    """A docker on PATH that prints its arguments, one a line."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    (bin_dir / "docker").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def _run(*command, cwd) -> subprocess.CompletedProcess:
    return subprocess.run([str(part) for part in command], cwd=cwd, capture_output=True, text=True)


def test_md2hwpx_sh_run_through_a_symlink_mounts_the_repository(tmp_path, docker):
    link = tmp_path / "md2hwpx"
    link.symlink_to(REPO / "md2hwpx.sh")

    result = _run(link, "doc.md", cwd=tmp_path)

    # The code is the repository's, where the script itself is, not the folder of the link.
    assert f"{REPO}:/md2hwpx:ro" in result.stdout.splitlines()


def test_md2hwpx_sh_in_the_root_folder_does_not_mount_it(tmp_path, docker):
    (tmp_path / "doc.md").write_text("본문\n", encoding="utf-8")

    result = _run(REPO / "md2hwpx.sh", tmp_path / "doc.md", cwd="/")

    # "/:/" is no mount Docker takes; the container's own / serves as the working folder.
    arguments = result.stdout.splitlines()
    assert "/:/" not in arguments and f"{tmp_path}:{tmp_path}" in arguments


@pytest.mark.parametrize("script", ["md2hwpx.sh", "md2hwpx-standalone.sh"])
def test_script_run_by_its_bare_name(tmp_path, docker, script):
    shutil.copy(REPO / script, tmp_path / script)

    result = _run("sh", script, "doc.md", cwd=tmp_path)  # "$0" has no slash, and is not on PATH

    assert result.returncode == 0 and "doc.md" in result.stdout.splitlines()


def test_standalone_without_docker_says_so(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("sh", "dirname", "readlink"):
        (bin_dir / tool).symlink_to(shutil.which(tool))
    monkeypatch.setenv("PATH", str(bin_dir))  # no docker on it

    result = _run("sh", REPO / "md2hwpx-standalone.sh", "doc.md", cwd=tmp_path)

    # Not "image not found": there is no docker to have one.
    assert result.returncode == 1 and result.stderr == "md2hwpx-standalone.sh: docker not found\n"
