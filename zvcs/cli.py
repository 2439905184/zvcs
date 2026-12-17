from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .app.service import ZVCS
from .domain.errors import (
    DirtyWorkspaceError,
    NothingToCommitError,
    RefNotFoundError,
    RepoAlreadyExistsError,
    RepoNotFoundError,
    ZvcsError,
)


def _print(s: str = "") -> None:
    sys.stdout.write(s + "\n")


def cmd_init(args: argparse.Namespace) -> int:
    repo = ZVCS.create_for_init(Path.cwd())
    try:
        repo.init(default_branch=args.branch)
    finally:
        repo.close()
    _print(f"Initialized empty zvcs repository in {Path.cwd() / '.zvcs'}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        staged = app.add(args.paths)
    if staged:
        for p in staged:
            _print(f"added {p}")
    else:
        _print("No files added.")
    return 0


def cmd_commit(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        commit = app.commit(message=args.message, author_name=args.author_name, author_email=args.author_email)
    _print(f"[{commit.id[:12]}] {commit.message}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        st = app.status()
    if st.detached:
        _print("HEAD: detached")
    else:
        _print(f"On branch {st.branch or '(unknown)'}")

    def section(title: str, items: list[str]):
        if not items:
            return
        _print("")
        _print(title + ":")
        for it in items:
            _print(f"  {it}")

    section("Staged changes", st.staged)
    section("Modified (not staged)", st.modified)
    section("Deleted", st.deleted)
    section("Untracked", st.untracked)
    if not (st.staged or st.modified or st.deleted or st.untracked):
        _print("Working tree clean.")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        commits = app.log(limit=args.limit, ref=args.ref)
    if not commits:
        _print("No commits yet.")
        return 0
    for c in commits:
        _print(f"commit {c.id}")
        if c.parent_id:
            _print(f"parent {c.parent_id}")
        _print(f"Author: {c.author_name}" + (f" <{c.author_email}>" if c.author_email else ""))
        _print(f"Date:   {c.created_at}")
        _print("")
        for line in c.message.splitlines() or [""]:
            _print(f"    {line}")
        _print("")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        if args.staged:
            out = app.diff_index_vs_head(path_filter=args.path)
        else:
            out = app.diff_working_vs_index(path_filter=args.path)
    if out:
        _print(out)
    return 0


def cmd_branch(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        if args.name:
            ref = app.create_branch(args.name, start_ref=args.start_point)
            _print(f"Created branch {args.name} -> {ref.commit_id[:12]}")
        else:
            for name, current in app.list_branches():
                prefix = "*" if current else " "
                _print(f"{prefix} {name}")
    return 0


def cmd_tag(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        if args.name:
            ref = app.create_tag(args.name, target_ref=args.target)
            _print(f"Created tag {args.name} -> {ref.commit_id[:12]}")
        else:
            for name in app.list_tags():
                _print(name)
    return 0


def cmd_checkout(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        commit_id = app.checkout(args.target, force=args.force)
    _print(f"Checked out {args.target} ({commit_id[:12]})")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    with ZVCS.open(Path.cwd()) as app:
        errors = app.verify()
    if errors:
        _print(f"Found {len(errors)} issue(s):")
        for e in errors:
            _print(f"- {e}")
        return 1
    _print("OK: repository verified")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="zvcs", description="Zip+SQLite based code version control tool (MVP)")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize a repository")
    p_init.add_argument("--branch", default="main", help="Default branch name")
    p_init.set_defaults(func=cmd_init)

    p_add = sub.add_parser("add", help="Add files to index")
    p_add.add_argument("paths", nargs="+", help="Files or directories")
    p_add.set_defaults(func=cmd_add)

    p_commit = sub.add_parser("commit", help="Create a commit from index")
    p_commit.add_argument("-m", "--message", required=True, help="Commit message")
    p_commit.add_argument("--author-name", help="Author name override")
    p_commit.add_argument("--author-email", help="Author email override")
    p_commit.set_defaults(func=cmd_commit)

    p_status = sub.add_parser("status", help="Show workspace status")
    p_status.set_defaults(func=cmd_status)

    p_log = sub.add_parser("log", help="Show commit history")
    p_log.add_argument("--limit", type=int, default=20)
    p_log.add_argument("--ref", help="Branch/tag/commit to start from")
    p_log.set_defaults(func=cmd_log)

    p_diff = sub.add_parser("diff", help="Show diffs")
    p_diff.add_argument("--staged", action="store_true", help="Diff index vs HEAD")
    p_diff.add_argument("path", nargs="?", help="Optional path filter")
    p_diff.set_defaults(func=cmd_diff)

    p_branch = sub.add_parser("branch", help="List or create branches")
    p_branch.add_argument("name", nargs="?", help="New branch name")
    p_branch.add_argument("start_point", nargs="?", help="Start commit/ref")
    p_branch.set_defaults(func=cmd_branch)

    p_tag = sub.add_parser("tag", help="List or create tags")
    p_tag.add_argument("name", nargs="?")
    p_tag.add_argument("target", nargs="?")
    p_tag.set_defaults(func=cmd_tag)

    p_checkout = sub.add_parser("checkout", help="Switch to branch/commit")
    p_checkout.add_argument("target", help="Branch name, tag, or commit")
    p_checkout.add_argument("--force", action="store_true", help="Discard local changes")
    p_checkout.set_defaults(func=cmd_checkout)

    p_verify = sub.add_parser("verify", help="Verify repository integrity")
    p_verify.set_defaults(func=cmd_verify)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RepoNotFoundError, RepoAlreadyExistsError, NothingToCommitError, DirtyWorkspaceError, RefNotFoundError, FileNotFoundError, ValueError, ZvcsError) as e:
        _print(f"error: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
