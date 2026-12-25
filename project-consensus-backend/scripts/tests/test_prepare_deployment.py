"""Exercise real merges locally, with separate upstream, web and API histories."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import prepare_deployment as deploy


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


def write(repo, name, content):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def commit(repo, message):
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def init(repo):
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "commit.gpgsign", "false")


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        repo = self.repo = self.root / "downstream"
        data = self.root / "data"
        init(repo)
        init(data)
        self.release = write(data, "releases/update.json", b'{"schema":"teacher-update-v1","teachers":[{}]}')
        self.raw = self.release.read_bytes()
        self.sha = hashlib.sha256(self.raw).hexdigest()
        git(data, "add", ".")
        self.pin = commit(data, "frozen teacher update")

        db = deploy.DATABASE
        write(repo, ".gitmodules", f'[submodule "data"]\n    path = {db}\n    url = https://example.org/data\n'.encode())
        write(repo, "app", b"original")
        git(repo, "add", ".")
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1'*40},{db}")
        original = commit(repo, "initial public version")

        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'2'*40},{db}")
        self.web = commit(repo, "old downstream pointer")
        self.ref("origin/main", self.web)
        git(repo, "switch", "--detach", "-q", original)
        git(repo, "update-index", "--force-remove", "--", db)
        write(repo, ".gitmodules", b"")
        write(repo, db + "/courses/courses.json", b"[1, 2]")
        write(repo, db + "/teachers/legacy.json", b'{"teachers":[]}')
        write(repo, deploy.UPDATES + "/previous.json", b"{}")
        git(repo, "add", ".")
        self.api = commit(repo, "existing API release")
        self.ref("origin/prod", self.api)

        git(repo, "switch", "--detach", "-q", original)
        write(repo, "app", b"approved")
        write(repo, deploy.COMMAND, b"# released command")
        git(repo, "add", "app", deploy.COMMAND)
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{self.pin},{db}")
        self.public = commit(repo, "approved upstream")
        self.ref("upstream/main", self.public)

    def ref(self, name, oid):
        git(self.repo, "update-ref", "refs/remotes/" + name, oid)

    def prepare(self, target, name, **kwargs):
        worktree = self.root / name
        report = deploy.run(self.repo, target, worktree=worktree, **kwargs)
        self.assertEqual(git(worktree, "write-tree"), report["tree"])
        return worktree

    def publish_web_locally(self):
        tree = self.prepare("main", "web")
        head = commit(tree, "frontend candidate")
        deploy.run(self.repo, "main", verify=head)
        self.ref("origin/main", head)
        return head

    def test_two_stages_avoid_pointer_conflict_and_protect_existing_worktree(self):
        write(self.repo, "app", b"pending local edits")
        head = self.publish_web_locally()
        self.assertFalse((self.root / "web" / deploy.DATABASE / "teachers").exists())
        self.assertEqual(git(self.repo, "ls-tree", head, deploy.DATABASE, deploy.UPDATES), "")
        self.assertEqual(git(self.repo, "show", f"{head}:.gitmodules"), "")
        work = self.prepare("prod", "api", teacher=self.release, sha=self.sha)
        tip = commit(work, "API candidate")
        result = deploy.run(self.repo, "prod", verify=tip, teacher=self.release, sha=self.sha)
        self.assertEqual(result["upstream"], self.public)
        self.assertEqual(result["data_commit"], self.pin)
        self.assertEqual(result["sha256"], self.sha)
        self.assertEqual((work / deploy.UPDATES / self.release.name).read_bytes(), self.raw)
        self.assertEqual((work / deploy.UPDATES / "previous.json").read_bytes(), b"{}")
        self.assertEqual(git(self.repo, "rev-parse", f"{tip}:{deploy.DATABASE}"),
                         git(self.repo, "rev-parse", f"{self.api}:{deploy.DATABASE}"))
        self.assertEqual((self.repo / "app").read_bytes(), b"pending local edits")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.public)
        self.assertEqual(git(self.repo, "rev-parse", "origin/prod"), self.api)

    def test_code_only_and_repeated_upstream_pointer_changes(self):
        self.publish_web_locally()
        work = self.prepare("prod", "api")
        tip = commit(work, "code only")
        self.ref("origin/prod", tip)
        self.assertEqual(git(self.repo, "diff", self.api, tip, "--", deploy.UPDATES), "")
        git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{'3'*40},{deploy.DATABASE}")
        write(self.repo, "app", b"next change")
        git(self.repo, "add", "app")
        self.ref("upstream/main", commit(self.repo, "second release"))
        next_web = self.prepare("main", "next")
        self.ref("origin/main", commit(next_web, "web two"))
        next_api = self.prepare("prod", "next-api")
        self.assertEqual((next_api / "app").read_bytes(), b"next change")
        self.assertEqual(git(next_api, "diff", "--cached", "--name-only"), "app")

    def test_pin_only_change_preserves_history_even_if_the_web_tree_is_identical(self):
        first = self.publish_web_locally()
        git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{'3'*40},{deploy.DATABASE}")
        self.ref("upstream/main", commit(self.repo, "pin only"))
        web = self.prepare("main", "pin-only")
        second = commit(web, "record new upstream")
        self.assertEqual(git(self.repo, "diff", first, second), "")
        result = deploy.run(self.repo, "main", verify=second)
        self.assertEqual(result["data_commit"], "3" * 40)

    def test_rejects_other_submodules(self):
        git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{'4'*40},other")
        self.ref("upstream/main", commit(self.repo, "another submodule"))
        with self.assertRaisesRegex(ValueError, "cannot contain submodules"):
            self.prepare("main", "web")

    def test_prod_uses_the_deployed_web_version_as_upstream_moves(self):
        self.publish_web_locally()
        write(self.repo, "app", b"not released yet")
        git(self.repo, "add", "app")
        self.ref("upstream/main", commit(self.repo, "new public commit"))
        work = self.prepare("prod", "api", teacher=self.release, sha=self.sha)
        self.assertEqual((work / "app").read_bytes(), b"approved")

    def test_rejects_old_frontend_layout_or_teacher_upload_to_web(self):
        with self.assertRaisesRegex(ValueError, "layout"):
            self.prepare("prod", "api")
        with self.assertRaisesRegex(ValueError, "Only prod"):
            self.prepare("main", "web", teacher=self.release, sha=self.sha)

    def test_release_must_be_both_pinned_and_approved(self):
        self.publish_web_locally()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.prepare("prod", "api", teacher=self.release, sha="0" * 64)
        self.release.write_bytes(self.raw + b"\n")
        changed = hashlib.sha256(self.release.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "pinned"):
            self.prepare("prod", "api", teacher=self.release, sha=changed)

    def test_keep_candidates_outside_other_checkouts(self):
        with self.assertRaisesRegex(ValueError, "outside all checkouts"):
            self.prepare("main", "data/nested")
        self.assertFalse((self.root / "data/nested").exists())

    def test_refuses_unmerged_downstream_code_and_obsolete_web_candidates(self):
        work = self.prepare("main", "web")
        tip = commit(work, "web candidate")
        self.ref("origin/main", tip)
        write(work, "app", b"private change")
        git(work, "add", "app")
        self.ref("origin/main", commit(work, "downstream hotfix"))
        with self.assertRaisesRegex(ValueError, "Unexpected changes"):
            self.prepare("prod", "api")
        self.ref("origin/main", tip)
        write(self.repo, "app", b"new upstream")
        git(self.repo, "add", "app")
        self.ref("upstream/main", commit(self.repo, "change after review"))
        with self.assertRaisesRegex(ValueError, "current base"):
            deploy.run(self.repo, "main", verify=tip)

    def test_rejects_changed_or_unapproved_update_files(self):
        self.publish_web_locally()
        work = self.prepare("prod", "api", teacher=self.release, sha=self.sha)
        candidate = commit(work, "with teacher update")
        with self.assertRaisesRegex(ValueError, "Unexpected change"):
            deploy.run(self.repo, "prod", verify=candidate)
        write(work, deploy.UPDATES + "/update.json", b"version https://git-lfs.github.com/spec/v1\n")
        git(work, "add", deploy.UPDATES)
        changed = commit(work, "LFS pointer instead of JSON")
        with self.assertRaisesRegex(ValueError, "bytes changed"):
            deploy.run(self.repo, "prod", verify=changed, teacher=self.release, sha=self.sha)
        self.ref("origin/prod", changed)
        with self.assertRaisesRegex(ValueError, "Cannot replace"):
            self.prepare("prod", "replacement", teacher=self.release, sha=self.sha)

    def test_refuses_stale_or_modified_candidates(self):
        self.publish_web_locally()
        work = self.prepare("prod", "api")
        candidate = commit(work, "initial candidate")
        write(work, deploy.DATABASE + "/courses/courses.json", b"[]")
        git(work, "add", deploy.DATABASE)
        changed = commit(work, "unapproved course change")
        with self.assertRaisesRegex(ValueError, "database directory"):
            deploy.run(self.repo, "prod", verify=changed)
        self.ref("origin/prod", changed)
        with self.assertRaisesRegex(ValueError, "current base"):
            deploy.run(self.repo, "prod", verify=candidate)
