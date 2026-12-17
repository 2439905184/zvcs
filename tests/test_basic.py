from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def run(cmd, cwd: Path, check=True):
    r = subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=True)
    if check and r.returncode != 0:
        raise AssertionError(f"Command failed: {cmd}\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
    return r


def test_basic_flow(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "hello.txt").write_text("hello\n", encoding="utf-8")
    (root / "sub").mkdir()
    (root / "sub" / "a.txt").write_text("a1\n", encoding="utf-8")

    py = sys.executable

    r = run([py, "-m", "zvcs", "init"], cwd=root)
    assert "Initialized empty zvcs repository" in r.stdout

    r = run([py, "-m", "zvcs", "add", "."], cwd=root)
    assert "added hello.txt" in r.stdout

    r = run([py, "-m", "zvcs", "commit", "-m", "first", "--author-name", "Tester", "--author-email", "t@example.com"], cwd=root)
    assert "] first" in r.stdout

    # modify and detect status
    (root / "hello.txt").write_text("hello2\n", encoding="utf-8")
    r = run([py, "-m", "zvcs", "status"], cwd=root)
    assert "Modified (not staged)" in r.stdout
    assert "hello.txt" in r.stdout

    # stage and commit second
    run([py, "-m", "zvcs", "add", "hello.txt"], cwd=root)
    r = run([py, "-m", "zvcs", "commit", "-m", "second", "--author-name", "Tester"], cwd=root)
    assert "] second" in r.stdout

    # log
    r = run([py, "-m", "zvcs", "log", "--limit", "5"], cwd=root)
    assert "second" in r.stdout and "first" in r.stdout

    # branch and checkout
    run([py, "-m", "zvcs", "branch", "dev"], cwd=root)
    r = run([py, "-m", "zvcs", "checkout", "dev"], cwd=root)
    assert "Checked out dev" in r.stdout

    # change on dev
    (root / "sub" / "a.txt").write_text("a2\n", encoding="utf-8")
    run([py, "-m", "zvcs", "add", "sub/a.txt"], cwd=root)
    run([py, "-m", "zvcs", "commit", "-m", "dev change", "--author-name", "Tester"], cwd=root)

    # checkout main should restore file
    run([py, "-m", "zvcs", "checkout", "main"], cwd=root)
    assert (root / "sub" / "a.txt").read_text(encoding="utf-8") == "a1\n"

    # verify
    r = run([py, "-m", "zvcs", "verify"], cwd=root)
    assert "OK: repository verified" in r.stdout
