#!/usr/bin/env python3
"""Prepare or verify a downstream PR using local Git refs. Never commit, push or deploy."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

BACKEND = "project-consensus-backend"
DATABASE = f"{BACKEND}/database"
UPDATES = f"{BACKEND}/catalog_updates"
COMMAND = f"{BACKEND}/teachers/management/commands/sync_teacher_release.py"


def git(repo, *args, check=True):
    return subprocess.run(
        ["git", "-c", "submodule.recurse=false", "-C", repo, *args],
        stdout=subprocess.PIPE, check=check,
    )


def output(repo, *args):
    return git(repo, *args).stdout.decode().strip()


def entry(repo, ref, path):
    """Return the mode and object ID without opening the submodule or its files."""
    line = output(repo, "ls-tree", ref, "--", path)
    if not line:
        return None, None
    mode, _, oid = line.split("\t")[0].split()
    return mode, oid


def same_except(repo, left, right, *exceptions):
    paths = [f":(top,exclude,literal){path}" for path in exceptions]
    changed = output(repo, "diff", "--no-renames", "--ignore-submodules=none",
                     "--name-only", left, right, "--", ".", *paths)
    if changed:
        raise ValueError(f"Unexpected changes between {left} and {right}:\n{changed}")


def check_layout(repo, ref, *, database):
    if entry(repo, ref, DATABASE)[0] != ("040000" if database else None):
        raise ValueError(f"Unexpected database layout at {ref}")
    entries = git(repo, "ls-tree", "-rz", ref).stdout.split(b"\0")
    if any(row.startswith(b"160000 ") for row in entries):
        raise ValueError("Deployment trees cannot contain submodules")
    if output(repo, "cat-file", "-s", f"{ref}:.gitmodules") != "0":
        raise ValueError("The downstream .gitmodules must be empty")
    allowed = (None, "040000") if database else (None,)
    if entry(repo, ref, UPDATES)[0] not in allowed:
        raise ValueError(f"Unexpected catalog_updates layout at {ref}")


def teacher_file(repo, upstream, prod, path, sha):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.json", path.name) or path.parent.name != "releases":
        raise ValueError("Use a JSON file in the data repository's releases directory")
    if entry(repo, upstream, COMMAND)[0] != "100644":
        raise ValueError("The released code does not contain sync_teacher_release")
    pin = entry(repo, upstream, DATABASE)[1]
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("Release SHA-256 mismatch")
    name = f"releases/{path.name}"
    data = path.parent.parent
    mode, oid = entry(data, pin, name)
    if mode != "100644" or git(data, "cat-file", "blob", oid).stdout != raw:
        raise ValueError("Release does not match the pinned data commit")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("schema") != "teacher-update-v1" or not payload.get("teachers"):
        raise ValueError("Expected a nonempty teacher release JSON")
    destination = f"{UPDATES}/{path.name}"
    if entry(repo, prod, destination)[1] not in (None, oid):
        raise ValueError("Cannot replace an existing release")
    return destination, raw


def in_checkout(directory):
    probe = subprocess.run(
        ["git", "-C", directory, "rev-parse", "--git-dir"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return probe.returncode == 0


def prepare(repo, worktree, branch, base, source, prod, web, release):
    if worktree.exists() or not worktree.parent.is_dir() or in_checkout(worktree.parent):
        raise ValueError("Choose a new worktree in an existing directory outside all checkouts")
    git(repo, "worktree", "add", "--no-track", "-b", branch, worktree, base)
    merge = git(worktree, "-c", "advice.submoduleMergeConflict=false", "merge",
                "--no-ff", "--no-commit", "--no-autostash", source, check=False)
    if merge.returncode:
        conflicts = output(worktree, "ls-files", "--unmerged").splitlines()
        only_pin = conflicts and all(
            row.startswith("160000 ") and row.endswith("\t" + DATABASE) for row in conflicts
        )
        if not web or merge.returncode != 1 or not only_pin:
            raise ValueError(f"Unresolved merge in {worktree}. Inspect git status before proceeding.")
    if web:
        # Strip only the upstream gitlink in this new worktree. Match prod's empty config.
        git(worktree, "update-index", "--force-remove", "--", DATABASE)
        git(worktree, "restore", "--source", prod, "--staged", "--worktree", "--", ".gitmodules")
    if release:
        dest, raw = release
        path = worktree / dest
        path.parent.mkdir(exist_ok=True, mode=0o700)
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(raw)
            git(worktree, "add", "--", dest)
    return output(worktree, "write-tree")


def verify_data(repo, prod, tree, release):
    if entry(repo, prod, DATABASE) != entry(repo, tree, DATABASE):
        raise ValueError("Production database directory changed")
    allowed = {release[0]} if release else set()
    changed = output(repo, "diff", "--no-renames", "--name-only", prod, tree, "--", UPDATES)
    if set(changed.splitlines()) - allowed:
        raise ValueError("Unexpected change to existing catalog updates")
    if release:
        dest, raw = release
        if entry(repo, tree, dest)[0] != "100644" or git(repo, "cat-file", "blob", f"{tree}:{dest}").stdout != raw:
            raise ValueError("Release bytes changed during staging")


def run(repo, target, *, worktree=None, verify=None, teacher=None, sha=None):
    if bool(teacher) != bool(sha) or (teacher and target != "prod"):
        raise ValueError("Only prod accepts --teacher-release with --expected-sha256")
    if Path(output(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("--repo must point to the downstream checkout root")
    web = target == "main"
    upstream, main, prod = (output(repo, "rev-parse", "--verify", f"refs/remotes/{ref}^{{commit}}")
                            for ref in ("upstream/main", "origin/main", "origin/prod"))
    base, source = (main, upstream) if web else (prod, main)
    # The public branch may advance while the frontend is being verified.
    shared = output(repo, "merge-base", "--all", upstream, main).splitlines()
    if len(shared) != 1:
        raise ValueError("Expected one public baseline for downstream main")
    approved = upstream if web else shared[0]
    if entry(repo, approved, DATABASE)[0] != "160000" or entry(repo, approved, UPDATES)[0]:
        raise ValueError("Expected a public source with the database gitlink and no update files")
    check_layout(repo, prod, database=True)
    same_except(repo, shared[0], main, DATABASE, ".gitmodules")
    if web:
        if entry(repo, main, DATABASE)[0] not in (None, "160000"):
            raise ValueError("Cannot remove ordinary files from main")
    else:
        check_layout(repo, main, database=False)
        previous = output(repo, "merge-base", prod, main)
        same_except(repo, previous, prod, DATABASE, ".gitmodules", UPDATES)
    release = teacher_file(repo, approved, prod, teacher, sha) if teacher else None
    if verify is not None:
        tip = output(repo, "rev-parse", "--verify", "--end-of-options", f"{verify}^{{commit}}")
        for parent in (source, base):
            if git(repo, "merge-base", "--is-ancestor", parent, tip, check=False).returncode:
                raise ValueError("Candidate does not include the current base and source")
        tree = output(repo, "rev-parse", f"{tip}^{{tree}}")
    else:
        branch = f"review/{target}-{worktree.name}"
        tree = prepare(repo, worktree, branch, base, source, prod, web, release)

    check_layout(repo, tree, database=not web)
    same_except(repo, approved, tree, DATABASE, ".gitmodules", UPDATES)
    result = dict(target=target, base=base, source=source, upstream=approved, tree=tree)
    result["data_commit"] = entry(repo, approved, DATABASE)[1]
    if not web:
        verify_data(repo, prod, tree, release)
        result["database_tree"] = entry(repo, tree, DATABASE)[1]
    if release:
        result.update(teacher_release=release[0], sha256=sha)
    if verify is None:
        result.update(branch=branch, worktree=str(worktree))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("main", "prod"))
    parser.add_argument("--repo", type=Path, required=True, help="Downstream checkout")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--worktree", type=Path, help="New review worktree")
    action.add_argument("--verify", help="Check a committed candidate against the fetched refs")
    parser.add_argument("--teacher-release", type=Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    try:
        result = run(args.repo.resolve(), args.target, verify=args.verify,
                     worktree=args.worktree and args.worktree.resolve(),
                     teacher=args.teacher_release and args.teacher_release.resolve(), sha=args.expected_sha256)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        sys.exit(f"Deployment preparation stopped: {exc}")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
