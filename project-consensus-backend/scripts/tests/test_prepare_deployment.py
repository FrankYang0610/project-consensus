"""Exercise the downstream conversion and the actual main → prod merge with local Git."""
from pathlib import Path
import tempfile
import unittest

from scripts import prepare_deployment as deploy


def git(repo, *args):
    return deploy.git(repo, *args).decode().strip()


def put(repo, name, content):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def commit(repo, *args):
    git(repo, "commit", "-qm", "fixture", *args)
    return git(repo, "rev-parse", "HEAD")


DB = deploy.DATABASE
FILE = "releases/one.json"
RAW = b'{"schema":"teacher-update-v1","teachers":[{}]}'
OUTPUT = f"{DB}/{FILE}"
DOC = "documentations/production-plan.md"


class CourseHistoryReleaseTest(unittest.TestCase):
    def test_supplement_requires_base_and_consolidation_inventory(self):
        header = (b'{"schema":"course-update-v3","teachers":{},"terms":{"20261":{"subjects":[{}]}},'
                  b'"history":[{}]')
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q")
            for extra in (b'', b',"base":{}', b',"consolidations":[{}]'):
                put(repo, FILE, header + extra + b'}')
                git(repo, "add", FILE)
                with self.assertRaisesRegex(ValueError, "Unsupported or empty"):
                    deploy.pinned_releases(repo, repo, git(repo, "write-tree"))
            put(repo, FILE, header + b',"base":{"sha256":"' + b'a' * 64 + b'"},"consolidations":[{}]}')
            git(repo, "add", FILE)
            self.assertIn(OUTPUT, deploy.pinned_releases(repo, repo, git(repo, "write-tree")))

    def test_history_must_be_present_and_nonempty(self):
        header = b'{"schema":"course-update-v2","teachers":{},"terms":{"20261":{"subjects":[{}]}}'
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q")
            for suffix in (b'}', b',"history":[]}', b',"history":[{}]}'):
                put(repo, FILE, header + suffix)
                git(repo, "add", FILE)
                tree = git(repo, "write-tree")
                if suffix == b',"history":[{}]}':
                    self.assertIn(OUTPUT, deploy.pinned_releases(repo, repo, tree))
                else:
                    with self.assertRaisesRegex(ValueError, "Unsupported or empty"):
                        deploy.pinned_releases(repo, repo, tree)


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo, self.data = repo, data = root / "downstream", root / "data"
        for path in (repo, data):
            deploy.git(root, "init", "-q", "-b", "main", path)
            git(path, "config", "user.name", "Test")
            git(path, "config", "user.email", "test@example.org")
            git(path, "config", "commit.gpgsign", "false")

        put(data, FILE, RAW)
        put(data, "teacher_refresh/private.txt", b"excluded")
        put(data, "courses/courses.json", b"not the original courses")
        git(data, "add", ".")
        self.pin = commit(data)

        put(repo, ".gitmodules", b'[submodule "database"]\n')
        put(repo, "app", b"old")
        put(repo, DOC, b"upstream")
        git(repo, "add", ".")
        self.publish("1" * 40)
        base = self.public
        git(repo, "switch", "-q", "-c", "prod")
        git(repo, "update-index", "--force-remove", "--", DB)
        put(repo, ".gitmodules", b"")
        put(repo, f"{DB}/courses/courses.json", b"initial courses")
        put(repo, f"{DB}/teachers/T.json", b"initial teachers")
        put(repo, f"{DB}/teachers-old/T.json", b"history")
        git(repo, "add", ".")
        self.prod = commit(repo)
        self.ref("origin/prod", self.prod)
        git(repo, "switch", "-q", "main")
        put(repo, "app", b"new")
        git(repo, "add", "app")
        self.publish(self.pin)
        git(repo, "branch", "-m", "main", "public")
        git(repo, "switch", "-q", "-c", "main", base)
        git(repo, "update-index", "--force-remove", "--", DB)
        put(repo, ".gitmodules", b"")
        put(repo, DOC, b"downstream")
        git(repo, "add", ".gitmodules", DOC)
        self.ref("origin/main", commit(repo))

    def ref(self, name, commit_id):
        git(self.repo, "update-ref", f"refs/remotes/{name}", commit_id)

    def publish(self, pin):
        git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{pin},{DB}")
        self.public = commit(self.repo)
        self.ref("upstream/main", self.public)

    def sync(self):
        deploy.run(self.repo, self.data)
        head = commit(self.repo)
        deploy.run(self.repo, self.data, verify=head)
        self.ref("origin/main", head)
        return head

    def change_pin(self, path, content):
        put(self.data, path, content)
        git(self.data, "add", path)
        pin = commit(self.data)
        git(self.repo, "switch", "-q", "public")
        self.publish(pin)
        git(self.repo, "switch", "-q", "main")

    def test_pinned_course_release_keeps_original_seed_and_excludes_raw_archive(self):
        path = "releases/course.json"
        content = b'{"schema":"course-update-v1","teachers":{},"terms":{"20261":{"subjects":[{}]}}}'
        put(self.data, "courses/sources/fixture.zip", b"private archive")
        git(self.data, "add", "courses/sources/fixture.zip")
        self.change_pin(path, content)
        head = self.sync()
        self.assertEqual(deploy.git(self.repo, "show", f"{head}:{DB}/{path}"), content)
        self.assertEqual(deploy.git(self.repo, "show", f"{head}:{OUTPUT}"), RAW)
        self.assertEqual(git(self.repo, "show", f"{head}:{DB}/courses/courses.json"), "initial courses")
        self.assertNotIn("courses/sources", git(self.repo, "ls-tree", "-r", "--name-only", head))

    def test_empty_course_release_is_rejected(self):
        self.change_pin("releases/bad.json", b'{"schema":"course-update-v1","teachers":{},"terms":{}}')
        with self.assertRaisesRegex(ValueError, "Unsupported or empty"):
            deploy.run(self.repo, self.data)

    def test_pinned_release_not_tip_or_worktree_and_production_files_unchanged(self):
        put(self.data, FILE, b"unapproved newer data")
        commit(self.data, "-a")
        put(self.data, FILE, b"uncommitted changes")
        head = self.sync()
        self.assertEqual(git(self.repo, "rev-parse", "HEAD^2"), self.public)
        self.assertEqual(git(self.repo, "show", "HEAD:app"), "new")
        self.assertEqual(git(self.repo, "show", f"HEAD:{DOC}"), "downstream")
        self.assertEqual((self.repo / OUTPUT).read_bytes(), RAW)
        self.assertEqual(git(self.repo, "rev-parse", f"HEAD:{DB}/releases"),
                         git(self.data, "rev-parse", f"{self.pin}:releases"))
        self.assertEqual(git(self.repo, "diff", "--name-status", self.prod, head, "--", DB), "A\t" + OUTPUT)
        self.assertEqual(git(self.repo, "rev-parse", "origin/prod"), self.prod)
        deploy.run(self.repo, self.data)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertFalse((self.repo / ".git/MERGE_HEAD").exists())

    def test_new_pin_with_and_without_new_releases(self):
        first = self.sync()
        self.change_pin("teacher_refresh/notes", b"local evidence")
        second = self.sync()
        self.assertEqual(git(self.repo, "diff", first, second), "")
        self.change_pin("releases/two.json", RAW)
        third = self.sync()
        self.assertEqual(git(self.repo, "diff", "--name-only", first, third), f"{DB}/releases/two.json")

    def test_changed_published_file(self):
        self.sync()
        self.change_pin(FILE, RAW + b" ")
        with self.assertRaisesRegex(ValueError, "remove or replace"):
            deploy.run(self.repo, self.data)

    def test_removed_published_file(self):
        self.sync()
        git(self.data, "rm", "-q", FILE)
        self.change_pin("releases/other.json", RAW)
        with self.assertRaisesRegex(ValueError, "remove or replace"):
            deploy.run(self.repo, self.data)

    def test_reject_incompatible_releases_before_staging(self):
        for raw in (b"version https://git-lfs.github.com/spec/v1\n", b"{}", b"bad JSON"):
            with self.subTest(raw=raw):
                self.change_pin(FILE, raw)
                with self.assertRaises(ValueError):
                    deploy.run(self.repo, self.data)
                self.assertEqual(git(self.repo, "status", "--porcelain"), "")
                self.assertFalse((self.repo / ".git/MERGE_HEAD").exists())

    def test_reject_non_release_files(self):
        self.change_pin("releases/extra.txt", b"private")
        with self.assertRaisesRegex(ValueError, "regular release JSON"):
            deploy.run(self.repo, self.data)

    def test_protect_local_changes(self):
        for path in ("app", "untracked"):
            put(self.repo, path, b"mine")
            with self.assertRaisesRegex(ValueError, "clean private main"):
                deploy.run(self.repo, self.data)
            self.assertEqual((self.repo / path).read_bytes(), b"mine")
        git(self.repo, "add", "app")
        with self.assertRaisesRegex(ValueError, "clean private main"):
            deploy.run(self.repo, self.data)

    def test_private_code_drift_needs_review(self):
        put(self.repo, "app", b"private work")
        self.ref("origin/main", commit(self.repo, "-a"))
        with self.assertRaisesRegex(ValueError, "divergent code"):
            deploy.run(self.repo, self.data)

    def test_tampered_seed_or_release_and_unrelated_code(self):
        self.sync()
        for name in (f"{DB}/courses/courses.json", OUTPUT, "app"):
            old = (self.repo / name).read_bytes()
            put(self.repo, name, b"wrong")
            commit(self.repo, "-a")
            with self.assertRaises(ValueError):
                deploy.run(self.repo, self.data, verify="HEAD")
            put(self.repo, name, old)
            commit(self.repo, "-a")

    def test_unexpected_production_change_is_not_discarded(self):
        self.sync()
        git(self.repo, "switch", "-q", "prod")
        put(self.repo, "hotfix", b"production only")
        git(self.repo, "add", "hotfix")
        self.ref("origin/prod", commit(self.repo))
        git(self.repo, "switch", "-q", "main")
        with self.assertRaisesRegex(ValueError, "merge differs"):
            deploy.run(self.repo, self.data, verify="HEAD")

    def test_public_and_private_tooling_both_changed(self):
        git(self.repo, "switch", "-q", "public")
        put(self.repo, DOC, b"updated upstream")
        self.ref("upstream/main", commit(self.repo, "-a"))
        git(self.repo, "switch", "-q", "main")
        with self.assertRaisesRegex(ValueError, "divergent code"):
            deploy.run(self.repo, self.data)

    def test_reject_wrong_branch_or_stale_checked_out_main(self):
        git(self.repo, "switch", "-q", "prod")
        with self.assertRaisesRegex(ValueError, "clean private main"):
            deploy.run(self.repo, self.data)
        git(self.repo, "switch", "-q", "main")
        self.ref("origin/main", self.prod)
        with self.assertRaisesRegex(ValueError, "clean private main"):
            deploy.run(self.repo, self.data)

    def test_public_code_update_after_previous_main_to_prod_merge(self):
        head = self.sync()
        git(self.repo, "switch", "-q", "prod")
        git(self.repo, "merge", "--no-ff", "-qm", "approved", head)
        self.ref("origin/prod", git(self.repo, "rev-parse", "HEAD"))
        git(self.repo, "switch", "-q", "public")
        put(self.repo, "app", b"next public version")
        self.ref("upstream/main", commit(self.repo, "-a"))
        git(self.repo, "switch", "-q", "main")
        next_head = self.sync()
        self.assertEqual(git(self.repo, "diff", "--name-only", head, next_head), "app")

    def test_unexpected_submodule(self):
        git(self.repo, "switch", "-q", "public")
        git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{self.pin},other")
        self.ref("upstream/main", commit(self.repo))
        git(self.repo, "switch", "-q", "main")
        with self.assertRaisesRegex(ValueError, "only the public database"):
            deploy.run(self.repo, self.data)
