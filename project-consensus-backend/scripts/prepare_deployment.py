"""Stage the public project and its pinned releases on a clean private main."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

DATABASE = "project-consensus-backend/database"
RELEASES = f"{DATABASE}/releases"
# These are the only deployment-specific files outside the data directory.
MAINTENANCE = {
    "documentations/production-plan.md",
    "project-consensus-backend/teachers/INCREMENTAL_SYNC.md",
    "project-consensus-backend/scripts/prepare_deployment.py",
    "project-consensus-backend/scripts/tests/test_prepare_deployment.py",
}


def git(repo, *args, **kwargs):
    return subprocess.check_output(["git", "-c", "submodule.recurse=false", "-C", repo, *args], **kwargs)


def oid(repo, ref):
    return git(repo, "rev-parse", "--verify", "--end-of-options", ref).decode().strip()


def files(repo, ref, *paths):
    result = {}
    for row in git(repo, "ls-tree", "-rz", "--full-tree", ref, "--", *paths).split(b"\0"):
        if row:
            meta, name = row.split(b"\t", 1)
            mode, _, blob = meta.decode().split()
            result[name.decode()] = (mode, blob)
    return result


def seed(repo, ref):
    return {path: value for path, value in files(repo, ref, DATABASE).items()
            if not path.startswith(RELEASES + "/")}


def pinned_releases(repo, data, pin):
    """Read committed blobs, never a mutable checkout or the data branch tip."""
    releases = {}
    for path, (mode, blob) in files(data, pin, "releases").items():
        if mode != "100644" or not re.fullmatch(r"releases/[A-Za-z0-9][A-Za-z0-9._-]*\.json", path):
            raise ValueError(f"Expected a regular release JSON: {path}")
        raw = git(data, "cat-file", "blob", blob)
        if raw.startswith(b"version https://git-lfs.github.com/spec/"):
            raise ValueError(f"Release must not be an LFS pointer: {path}")
        document = json.loads(raw)
        schema = document.get("schema") if isinstance(document, dict) else None
        if schema in ("course-update-v1", "course-update-v2", "course-update-v3"):
            valid = (isinstance(document.get("teachers"), dict)
                     and (schema == "course-update-v1" or
                          (isinstance(document.get("history"), list) and document["history"]))
                     and (schema != "course-update-v3" or
                          (isinstance(document.get("base"), dict)
                           and re.fullmatch(r"[0-9a-f]{64}", str(document["base"].get("sha256", "")))
                           and isinstance(document.get("consolidations"), list) and document["consolidations"]))
                     and isinstance(document.get("terms"), dict) and document["terms"]
                     and all(isinstance(term, dict) and isinstance(term.get("subjects"), list)
                             and term["subjects"] for term in document["terms"].values()))
        else:
            valid = (schema == "teacher-update-v1" and isinstance(document.get("teachers"), list)
                     and document["teachers"])
        if not valid:
            raise ValueError(f"Unsupported or empty release: {path}")
        if git(repo, "hash-object", "-w", "--stdin", input=raw).decode().strip() != blob:
            raise ValueError(f"Release bytes changed: {path}")
        releases[f"{DATABASE}/{path}"] = (mode, blob)
        print(f"{path}  sha256={hashlib.sha256(raw).hexdigest()}")
    if not releases:
        raise ValueError("Pinned data commit has no releases")
    return releases


def deployment_tree(repo, data, upstream, main, prod):
    public = files(repo, upstream)
    mode, pin = public.pop(DATABASE, (None, None))
    if mode != "160000" or any(m == "160000" for m, _ in public.values()):
        raise ValueError("Expected only the public database submodule")
    current = files(repo, main)
    original = seed(repo, prod)
    if (f"{DATABASE}/courses/courses.json" not in original
            or not any(p.startswith(f"{DATABASE}/teachers/") for p in original)
            or any(m != "100644" for m, _ in original.values())):
        raise ValueError("Expected the production initialization files")
    if DATABASE in current or (files(repo, main, DATABASE) and seed(repo, main) != original):
        raise ValueError("Private main and prod have different initialization files")

    # Never discard private code or silently undo changes to the deployment tools.
    base = git(repo, "merge-base", "--all", main, upstream).decode().splitlines()
    if len(base) != 1:
        raise ValueError("Expected one shared public baseline")
    previous = files(repo, base[0])
    for path in sorted(previous.keys() | current.keys()):
        if path == ".gitmodules" or path == DATABASE or path.startswith(DATABASE + "/"):
            continue
        old, local, new = previous.get(path), current.get(path), public.get(path)
        if old == local:
            continue
        if path not in MAINTENANCE or not local or new not in (old, local):
            raise ValueError(f"Review divergent code before syncing: {path}")
        public[path] = local

    releases = pinned_releases(repo, data, pin)
    for ref in (main, prod):
        for path, entry in files(repo, ref, RELEASES).items():
            if releases.get(path) != entry:
                raise ValueError(f"Cannot remove or replace a published release: {path}")
    if any(git(repo, "cat-file", "blob", f"{ref}:.gitmodules") for ref in (prod, main)):
        raise ValueError("Expected empty downstream .gitmodules")
    public[".gitmodules"] = current[".gitmodules"]
    target = public | original | releases

    # Build an isolated index, so validation never stages a partial data directory.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        records = b"".join(f"{m} {o}\t{p}\0".encode() for p, (m, o) in target.items())
        git(repo, "update-index", "-z", "--index-info", env=env, input=records)
        tree = git(repo, "write-tree", env=env).decode().strip()
    if oid(repo, f"{tree}:{RELEASES}") != oid(data, f"{pin}:releases"):
        raise ValueError("Release tree mismatch")
    print(f"upstream={upstream} data={pin} prod={prod} seed={len(original)} tree={tree}")
    return tree


def run(repo, data, *, verify=None):
    if Path(git(repo, "rev-parse", "--show-toplevel").decode().strip()).resolve() != repo.resolve():
        raise ValueError("Run at the private deployment repository root")
    upstream, main, prod = [oid(repo, f"refs/remotes/{name}^{{commit}}")
                            for name in ("upstream/main", "origin/main", "origin/prod")]
    if verify:
        tip = oid(repo, f"{verify}^{{commit}}")
        for parent in (main, upstream):
            git(repo, "merge-base", "--is-ancestor", parent, tip)
        expected = deployment_tree(repo, data, upstream, tip, prod)
        if (oid(repo, f"{tip}^{{tree}}") != expected or
                git(repo, "merge-tree", "--write-tree", prod, tip).decode().strip() != expected):
            raise ValueError("Candidate or main-to-prod merge differs from the deployment tree")
        return
    merge_head = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "MERGE_HEAD").decode().strip()
    if (git(repo, "branch", "--show-current").strip() != b"main" or oid(repo, "HEAD") != main
            or Path(merge_head).exists() or git(repo, "status", "--porcelain", "--untracked-files=all")):
        raise ValueError("Start on clean private main at origin/main")
    tree = deployment_tree(repo, data, upstream, main, prod)
    # A normal merge confuses the public gitlink with the private directory.
    # Keep the upstream parent, then load the validated tree without committing.
    if (oid(repo, f"{main}^{{tree}}") == tree
            and git(repo, "merge-base", main, upstream).decode().strip() == upstream):
        print("Already synchronized")
        return
    git(repo, "read-tree", "--dry-run", "-m", "-u", main, tree)
    git(repo, "merge", "--no-ff", "--no-commit", "--no-autostash", "-s", "ours", upstream)
    git(repo, "read-tree", "-m", "-u", main, tree)
    if git(repo, "write-tree").decode().strip() != tree:
        raise ValueError("Staged tree mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Private deployment checkout")
    parser.add_argument("--data", type=Path, required=True, help="Local data Git repository")
    parser.add_argument("--verify", metavar="COMMIT", help="Check a prepared commit and simulate its PR")
    args = parser.parse_args()
    try:
        run(args.repo.resolve(), args.data.resolve(), verify=args.verify)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Deployment preparation stopped: {error}\n")
