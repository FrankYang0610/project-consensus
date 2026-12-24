"""Exercise the offline packager with local Git trees and tiny synthetic data."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts import prepare_catalog_initialization as init


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True).strip()


class InitializationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.backend, self.seed, self.output = root / "backend", root / "seed", root / "release"
        for repo in (self.backend, self.seed):
            repo.mkdir()
            git(repo, "init", "-q")

        (self.seed / "teachers").mkdir()
        (self.seed / "courses").mkdir()
        (self.seed / "teachers/example.json").write_text('{"teachers":[{}]}')
        (self.seed / "courses/courses.json").write_text("[{}]")
        (self.seed / "teacher_fetcher.py").touch()
        git(self.seed, "add", ".")
        self.manifest = {
            "seed_commit": git(self.seed, "write-tree"),
            "file_sha256": {
                p.relative_to(self.seed).as_posix(): init.sha(p)
                for p in self.seed.glob("*/*.json")
            },
            "teacher_source_rows": 1,
            "course_raw_records": 1,
        }

        (self.backend / "config").mkdir()
        (self.backend / "manage.py").touch()
        (self.backend / "config/settings.py").touch()
        scripts = self.backend / "scripts"
        scripts.mkdir()
        self.script = scripts / Path(init.__file__).name
        shutil.copyfile(init.__file__, self.script)
        self.inventory = scripts / "catalog_initial_seed_manifest.json"
        self.inventory.write_text(json.dumps(self.manifest))
        git(self.backend, "add", ".")

    def package(self, *args):
        return subprocess.run(
            [sys.executable, "-B", self.script, "--output", self.output, "--seed-repository", self.seed, *args],
            capture_output=True, text=True,
        )

    def test_default_excludes_untracked_files_and_non_seed_material(self):
        (self.backend / "local-notes.txt").write_text("local")
        (self.backend / "credentials.json").write_text("{}")
        result = self.package()
        self.assertEqual(result.returncode, 0, result.stderr)
        paths = {p.relative_to(self.output).as_posix() for p in self.output.rglob("*") if p.is_file()}
        self.assertSetEqual(paths, {
            "catalog-initialization-manifest.json", "manage.py", "config/settings.py",
            "scripts/catalog_initial_seed_manifest.json", "scripts/prepare_catalog_initialization.py",
            "database/teachers/example.json", "database/courses/courses.json",
        })

    def test_tracked_private_key_path_rejects_package(self):
        (self.backend / "example.key").touch()
        git(self.backend, "add", "-f", "example.key")
        result = self.package()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("example.key", result.stderr)
        self.assertFalse(self.output.exists())

    def test_tracked_file_under_replaced_directory_is_rejected(self):
        outside = self.backend.parent / "outside"
        (self.backend / "config").rename(outside)
        (self.backend / "config").symlink_to(outside, target_is_directory=True)
        result = self.package()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("symbolic link", result.stderr)
        self.assertFalse(self.output.exists())

    def test_code_manifest_pins_exact_non_git_sources(self):
        files = {name: init.sha(self.backend / name) for name in ["manage.py", "config/settings.py"]}
        path = self.backend.parent / "code.json"
        path.write_text(json.dumps({"version": 1, "files": files}))
        (self.backend / ".git").rename(self.backend.parent / "offline-index")
        result = self.package("--code-manifest", path)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads((self.output / "catalog-initialization-manifest.json").read_text())
        self.assertEqual(receipt["code_file_sha256"], files)
        self.assertEqual(receipt["code_manifest_sha256"], init.sha(path))

    def test_lfs_retry_uses_only_the_local_verified_object(self):
        name = "courses/courses.json"
        oid = self.manifest["file_sha256"][name]
        path = self.seed / name
        payload = path.read_bytes()
        path.write_text(f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(payload)}\n")
        git(self.seed, "add", name)
        self.manifest["seed_commit"] = git(self.seed, "write-tree")
        self.inventory.write_text(json.dumps(self.manifest))

        missing = self.package()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("not available locally", missing.stderr)
        self.assertFalse(self.output.exists())

        obj = self.seed / ".git/lfs/objects" / oid[:2] / oid[2:4] / oid
        obj.parent.mkdir(parents=True)
        obj.write_bytes(payload)
        result = self.package()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.output / "database" / name).read_bytes(), payload)

    def test_source_hash_mismatch_does_not_publish(self):
        self.manifest["file_sha256"]["teachers/example.json"] = "0" * 64
        self.inventory.write_text(json.dumps(self.manifest))
        result = self.package()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Historical input hash mismatch", result.stderr)
        self.assertFalse(self.output.exists())
