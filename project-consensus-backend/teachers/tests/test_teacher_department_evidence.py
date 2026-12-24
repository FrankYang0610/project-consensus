"""Byte-preserved department archives: pure unittest, no database or network."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock


# teachers.services.__init__ imports Django services. Load this deliberately
# standalone stdlib helper without initializing that unrelated application.
_SPEC = importlib.util.spec_from_file_location(
    "standalone_teacher_department_evidence",
    Path(__file__).resolve().parents[1] / "services" / "teacher_department_evidence.py",
)
_HELPER = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_HELPER)
DepartmentEvidenceError = _HELPER.DepartmentEvidenceError
collect_department_evidence_inputs = _HELPER.collect_department_evidence_inputs
verify_department_evidence = _HELPER.verify_department_evidence
safe_package_file = _HELPER.safe_package_file
collect_body_evidence_inputs = _HELPER.collect_body_evidence_inputs
evidence_body_reference = _HELPER.evidence_body_reference
collect_receipt_evidence_inputs = _HELPER.collect_receipt_evidence_inputs


def sha(content):
    return hashlib.sha256(content).hexdigest()


class TeacherBodyEvidenceTests(unittest.TestCase):
    """The same body contract protects teacher compilation and sync loading."""
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.path = self.root / "evidence/official.html"
        self.path.parent.mkdir()
        self.body = b"<html>Exact frozen official response</html>\r\n"
        self.path.write_bytes(self.body)
        self.item = {"body_file": "evidence/official.html", "body_sha256": sha(self.body),
                     "source_url": "https://www.polyu.edu.hk/people/example/", "excerpt": "Reviewed DOM summary"}

    def test_many_references_read_each_unique_body_once_and_separate_legacy_excerpts(self):
        legacy = {"source_url": self.item["source_url"], "excerpt": "Old reviewed excerpt"}
        with mock.patch.object(_HELPER, "_read", wraps=_HELPER._read) as read:
            inputs, counts = collect_body_evidence_inputs([self.item] * 11594 + [legacy], self.root)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(inputs, {self.item["body_file"]: (self.path, sha(self.body))})
        self.assertEqual(counts, {"body_references": 11594, "body_files": 1, "excerpt_only_references": 1})

    def test_body_reference_rejects_unsafe_paths_and_incomplete_hashes(self):
        for name in ("../outside.html", "/absolute.html", "a/../b.html", "a//b", "a/./b", "C:/body", "a\\b", " evidence.html", "a\x00b"):
            with self.subTest(name=name), self.assertRaises(DepartmentEvidenceError):
                evidence_body_reference({**self.item, "body_file": name})
        for checksum in (None, "a" * 63, "A" * 64, "g" * 64, "a" * 65, 123):
            with self.subTest(checksum=checksum), self.assertRaises(DepartmentEvidenceError):
                evidence_body_reference({**self.item, "body_sha256": checksum})
        self.assertIsNone(evidence_body_reference({"body_sha256": "a" * 64}))

    def test_missing_and_changed_bodies_fail(self):
        self.path.unlink()
        with self.assertRaisesRegex(DepartmentEvidenceError, "absent"):
            collect_body_evidence_inputs([self.item], self.root)
        self.path.write_bytes(b"Corrupted body")
        with self.assertRaisesRegex(DepartmentEvidenceError, "hash differs"):
            collect_body_evidence_inputs([self.item], self.root)

    def test_symlink_file_directory_and_package_root_fail(self):
        real = self.root / "real.html"
        real.write_bytes(self.body)
        self.path.unlink()
        self.path.symlink_to(real)
        with self.assertRaisesRegex(DepartmentEvidenceError, "symbolic"):
            collect_body_evidence_inputs([self.item], self.root)
        self.path.unlink()
        self.path.parent.rmdir()
        directory = self.root / "real-directory"
        directory.mkdir()
        (directory / "official.html").write_bytes(self.body)
        self.path.parent.symlink_to(directory, target_is_directory=True)
        with self.assertRaisesRegex(DepartmentEvidenceError, "symbolic"):
            collect_body_evidence_inputs([self.item], self.root)
        alias = self.root / "package-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(DepartmentEvidenceError, "symbolic"):
            collect_body_evidence_inputs([self.item], alias)

    def test_same_path_conflicting_hashes_fail_before_read(self):
        with mock.patch.object(_HELPER, "_read") as read:
            with self.assertRaisesRegex(DepartmentEvidenceError, "Conflicting"):
                collect_body_evidence_inputs([self.item, {**self.item, "body_sha256": "a" * 64}], self.root)
        read.assert_not_called()

    def test_case_aliases_and_file_directory_collisions_fail(self):
        for other in ("Evidence/official.html", "evidence/official.html/child", "Evidence/official.html/child"):
            with self.subTest(other=other), self.assertRaises(DepartmentEvidenceError):
                collect_body_evidence_inputs([self.item, {**self.item, "body_file": other}], self.root)

    def test_body_cannot_replace_manifest_or_source_paths(self):
        for reserved in ("evidence", "evidence/official.html", "evidence/official.html/child"):
            with self.subTest(reserved=reserved), self.assertRaisesRegex(DepartmentEvidenceError, "collides"):
                collect_body_evidence_inputs([self.item], self.root, reserved_paths=(reserved,))

    def test_compiled_inventory_must_exactly_cover_body_references(self):
        inventory = [{"path": self.item["body_file"], "sha256": self.item["body_sha256"]}]
        inputs, _ = collect_body_evidence_inputs([self.item], self.root, inventory=inventory)
        self.assertEqual(len(inputs), 1)
        for changed in ([], [{"path": "extra.html", "sha256": "a" * 64}],
                        [{"path": self.item["body_file"], "sha256": "a" * 64}], inventory * 2):
            with self.subTest(changed=changed), self.assertRaises(DepartmentEvidenceError):
                collect_body_evidence_inputs([self.item], self.root, inventory=changed)
        with self.assertRaises(DepartmentEvidenceError):
            collect_body_evidence_inputs([], self.root, inventory=inventory)
        self.assertEqual(collect_body_evidence_inputs([{"source_url": "official", "excerpt": "legacy"}], self.root, inventory=[])[1],
                         {"body_references": 0, "body_files": 0, "excerpt_only_references": 1})


class TeacherReceiptEvidenceTests(unittest.TestCase):
    """Original portable receipt bytes remain separate from body proof."""
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.body = b"Frozen official response"
        (self.root / "body.html").write_bytes(self.body)
        self.item = {"body_file": "body.html", "body_sha256": sha(self.body),
                     "receipt_file": "receipt.json"}
        self.receipt = {"body_file": "body.html", "body_sha256": sha(self.body),
                        "source_url": "https://www.polyu.edu.hk/people/example/",
                        "observed_at": "2026-10-07T06:00:00+00:00", "http_status": 200}
        self.write_receipt()

    def write_receipt(self):
        self.path = self.root / "receipt.json"
        self.path.write_text(json.dumps(self.receipt))

    def collect(self, items=None, **kwargs):
        items = [self.item] if items is None else items
        bodies, _ = collect_body_evidence_inputs(items, self.root)
        return collect_receipt_evidence_inputs(items, self.root, body_inputs=bodies, **kwargs)

    def test_original_unhashed_receipt_is_sealed_from_actual_bytes_not_filename(self):
        inputs, counts = self.collect([self.item] * 23)
        expected = sha(self.path.read_bytes())
        self.assertEqual(inputs, {"receipt.json": (self.path, expected)})
        self.assertEqual(counts, {"receipt_references": 23, "receipt_files": 1,
                                 "receipt_hash_declared_references": 0,
                                 "receipt_legacy_unhashed_references": 23})
        inventory = [{"path": "receipt.json", "sha256": expected}]
        self.assertEqual(self.collect(inventory=inventory)[0], inputs)
        self.path.write_text(json.dumps({**self.receipt, "http_status": 404}))
        with self.assertRaisesRegex(DepartmentEvidenceError, "receipt hash differs"):
            self.collect(inventory=inventory)

    def test_declared_hash_is_verified_and_conflicting_hashes_refuse(self):
        item = {**self.item, "receipt_sha256": sha(self.path.read_bytes())}
        self.assertEqual(self.collect([item])[1]["receipt_hash_declared_references"], 1)
        with self.assertRaisesRegex(DepartmentEvidenceError, "Conflicting receipt hashes"):
            self.collect([item, {**item, "receipt_sha256": "a" * 64}])
        with self.assertRaisesRegex(DepartmentEvidenceError, "receipt hash differs"):
            self.collect([{**item, "receipt_sha256": "a" * 64}])
        for value in (None, "A" * 64, "a" * 63, 123):
            with self.subTest(value=value), self.assertRaises(DepartmentEvidenceError):
                self.collect([{**item, "receipt_sha256": value}])

    def test_inventory_requires_exact_paths_and_hashes(self):
        correct = [{"path": "receipt.json", "sha256": sha(self.path.read_bytes())}]
        for inventory in ([], correct * 2, [{"path": "extra.json", "sha256": "a" * 64}],
                          [{"path": "receipt.json", "sha256": "a" * 64}]):
            with self.subTest(inventory=inventory), self.assertRaises(DepartmentEvidenceError):
                self.collect(inventory=inventory)
        with self.assertRaisesRegex(DepartmentEvidenceError, "inventory differs"):
            self.collect([], inventory=correct)

    def test_missing_receipt_and_bad_json_refuse(self):
        self.path.unlink()
        with self.assertRaisesRegex(DepartmentEvidenceError, "absent"):
            self.collect()
        for content in (b"not JSON", b"[]", b'{"body_file":"a","body_file":"b"}', b"\xff"):
            self.path.write_bytes(content)
            with self.subTest(content=content), self.assertRaises(DepartmentEvidenceError):
                self.collect()

    def test_receipt_body_coupling_requires_exact_verified_path_and_sha(self):
        for edit in ({"body_file": "other.html"}, {"body_sha256": "a" * 64},
                     {"body_file": "../outside.html"}, {"body_sha256": ""}):
            self.path.write_text(json.dumps({**self.receipt, **edit}))
            with self.subTest(edit=edit), self.assertRaises(DepartmentEvidenceError):
                self.collect()
        self.write_receipt()
        item = {"receipt_file": "receipt.json"}
        with self.assertRaisesRegex(DepartmentEvidenceError, "requires its evidence body"):
            self.collect([item])
        with self.assertRaisesRegex(DepartmentEvidenceError, "body was not verified"):
            collect_receipt_evidence_inputs([self.item], self.root, body_inputs={})

    def test_receipt_path_aliases_reserved_paths_and_symlinks_refuse(self):
        for name in ("../receipt.json", "/receipt.json", "a/../receipt.json", "a\\receipt.json"):
            with self.subTest(name=name), self.assertRaises(DepartmentEvidenceError):
                self.collect([{**self.item, "receipt_file": name}])
        for name in ("Receipt.json", "receipt.json/child", "BODY.html"):
            with self.subTest(name=name), self.assertRaises(DepartmentEvidenceError):
                self.collect([self.item, {**self.item, "receipt_file": name}])
        for reserved in ("receipt.json", "receipt.json/child"):
            with self.subTest(reserved=reserved), self.assertRaisesRegex(DepartmentEvidenceError, "collides"):
                self.collect(reserved_paths=(reserved,))
        target = self.root / "actual.json"
        self.path.rename(target)
        self.path.symlink_to(target)
        with self.assertRaisesRegex(DepartmentEvidenceError, "symbolic"):
            self.collect()

    def test_no_declared_receipt_keeps_excerpt_only_compatibility(self):
        inputs, counts = self.collect([{"source_url": "official", "excerpt": "Old reviewed summary"}], inventory=[])
        self.assertEqual(inputs, {})
        self.assertEqual(counts["receipt_references"], 0)


class DepartmentEvidenceArchiveTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.body_name = "authority/bodies/official.html"
        self.receipt_name = "authority/receipts/official.json"
        self.body = b"<html>\r\n<h1>Ada\r\nNew unit</h1>\r\n</html>\r\n"
        self.write(self.body_name, self.body)
        self.receipt = {"url": "https://www.polyu.edu.hk/unit/people/", "acquired_at": "2026-10-07T00:00:00+00:00",
                        "actual_http_status": 200, "body_complete": True,
                        "body_file": self.body_name, "body_sha256": sha(self.body)}
        self.write(self.receipt_name, self.json_bytes(self.receipt))
        excerpt = "<h1>Ada\r\nNew unit</h1>"
        self.official = {"body_file": self.body_name, "body_sha256": sha(self.body),
                         "receipt_file": self.receipt_name,
                         "excerpt": excerpt, "excerpt_sha256": sha(excerpt.encode("utf-8"))}
        self.review = {"version": 1, "release": "department-evidence-test", "source_commit": "a" * 40,
                       "source_manifest_sha256": "b" * 64,
                       "authority_files": [self.entry(self.body_name), self.entry(self.receipt_name)],
                       "decisions": [{"decision_id": "ada-department", "evidence": {
                           "official": [self.official], "publication_contexts": [{"receipt_file": self.receipt_name}]}}]}
        self.review_path = self.root / "review.json"
        self.write_review()

    @staticmethod
    def json_bytes(value):
        return (json.dumps(value, ensure_ascii=False, indent=2).replace("\n", "\r\n") + "\r\n").encode("utf-8")

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def entry(self, name):
        return {"path": name, "sha256": sha((self.root / name).read_bytes())}

    def write_review(self, value=None):
        self.review_path.write_bytes(self.json_bytes(self.review if value is None else value))

    def verify(self, **kwargs):
        return verify_department_evidence(self.root, **kwargs)

    def test_collection_preserves_original_relative_paths_and_every_byte(self):
        original = self.review_path.read_bytes()
        result = collect_department_evidence_inputs(self.review_path)
        self.assertEqual(set(result), {self.body_name, self.receipt_name})
        self.assertEqual(result[self.body_name], (self.root / self.body_name, sha(self.body)))
        self.assertFalse(any(name.startswith("authority/authority/") for name in result))
        self.assertEqual(self.review_path.read_bytes(), original)
        self.assertEqual((self.root / self.body_name).read_bytes(), self.body)
        counts = self.verify()["counts"]
        self.assertEqual((counts["body_references"], counts["receipt_references"], counts["exact_literal_excerpts"]), (2, 2, 1))

    def test_complete_compiled_archive_moves_without_rewriting_original_review(self):
        archive = self.root / "compiled"
        archive.mkdir()
        original = self.review_path.read_bytes()
        shutil.copyfile(self.review_path, archive / "review.json")
        for name, (path, _) in collect_department_evidence_inputs(self.review_path).items():
            (archive / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, archive / name)
        (archive / "source").mkdir()
        # Other inventory files are hashed, but are not mistaken for the review's
        # own receipt schema or references (source conversion validates them).
        (archive / "source/manifest.json").write_bytes(b'{"unrelated_file":"source-owned-reference"}')
        inventory = [{"path": str(p.relative_to(archive)), "sha256": sha(p.read_bytes())}
                     for p in archive.rglob("*") if p.is_file()]
        before = verify_department_evidence(archive, expected_review_sha256=sha(original), authority_files=inventory)
        moved = self.root / "relocated"
        shutil.move(archive, moved)
        after = verify_department_evidence(moved, expected_review_sha256=sha(original), authority_files=inventory)
        self.assertEqual(after, before)
        self.assertEqual((moved / "review.json").read_bytes(), original)
        self.assertEqual((moved / self.body_name).read_bytes(), self.body)
        self.assertEqual(safe_package_file(moved, self.body_name), moved / self.body_name)

    def test_sealed_inventory_requires_unchanged_original_review_and_all_authorities(self):
        inventory = [*deepcopy(self.review["authority_files"]), self.entry("review.json")]
        self.verify(authority_files=inventory)
        for mutation in (lambda values: values.pop(), lambda values: values[0].update(sha256="c" * 64)):
            changed = deepcopy(inventory); mutation(changed)
            with self.subTest(changed=changed), self.assertRaises(DepartmentEvidenceError):
                self.verify(authority_files=changed)
        original_sha = sha(self.review_path.read_bytes())
        self.review_path.write_bytes(self.review_path.read_bytes() + b" ")
        with self.assertRaisesRegex(DepartmentEvidenceError, "review hash differs"):
            self.verify(expected_review_sha256=original_sha)

    def test_unlisted_body_and_receipt_cannot_be_used_even_when_present_on_disk(self):
        for field in ("body_file", "receipt_file"):
            changed = deepcopy(self.review)
            name = "authority/unlisted.html" if field == "body_file" else "authority/unlisted.json"
            self.write(name, self.body if field == "body_file" else self.json_bytes(self.receipt))
            changed["decisions"][0]["evidence"]["official"][0][field] = name
            self.write_review(changed)
            with self.subTest(field=field), self.assertRaisesRegex(DepartmentEvidenceError, "not listed"):
                self.verify()

    def test_body_reference_hash_and_receipt_body_must_agree(self):
        changed = deepcopy(self.review)
        changed["decisions"][0]["evidence"]["official"][0]["body_sha256"] = "c" * 64
        self.write_review(changed)
        with self.assertRaisesRegex(DepartmentEvidenceError, "Body reference hash differs"):
            self.verify()
        other = "authority/bodies/different.html"
        self.write(other, b"different official body")
        receipt = {**self.receipt, "body_file": other, "body_sha256": sha(b"different official body")}
        self.write(self.receipt_name, self.json_bytes(receipt))
        changed = deepcopy(self.review)
        changed["authority_files"] = [self.entry(self.body_name), self.entry(self.receipt_name), self.entry(other)]
        self.write_review(changed)
        with self.assertRaisesRegex(DepartmentEvidenceError, "different bodies"):
            self.verify()

    def test_missing_and_changed_inventory_files_are_rejected(self):
        (self.root / self.body_name).unlink()
        with self.assertRaisesRegex(DepartmentEvidenceError, "absent"):
            self.verify()
        self.write(self.body_name, b"not the frozen body")
        with self.assertRaisesRegex(DepartmentEvidenceError, "hash differs"):
            self.verify()

    def test_duplicate_noncanonical_paths_and_invalid_hashes_are_rejected(self):
        for mutate in (
            lambda values: values.append(deepcopy(values[0])),
            lambda values: values.append({**values[0], "path": self.body_name.upper()}),
            lambda values: values[0].update(path="authority//bodies/official.html"),
            lambda values: values[0].update(sha256="A" * 64),
            lambda values: values[0].update(sha256=True),
            lambda values: values.append({"path": "authority", "sha256": "c" * 64}),
        ):
            changed = deepcopy(self.review); mutate(changed["authority_files"]);self.write_review(changed)
            with self.subTest(changed=changed), self.assertRaises(DepartmentEvidenceError):
                self.verify()

    def test_reference_traversal_absolute_windows_and_unknown_paths_are_rejected(self):
        for name in ("../escape.html", "/etc/hosts", "C:/Windows/file", "authority\\body.html", "authority/./body.html"):
            changed = deepcopy(self.review)
            changed["decisions"][0]["evidence"]["official"][0]["body_file"] = name
            self.write_review(changed)
            with self.subTest(name=name), self.assertRaises(DepartmentEvidenceError):
                self.verify()
        changed = deepcopy(self.review)
        changed["decisions"][0]["evidence"]["unverified_file"] = "not-in-inventory"
        self.write_review(changed)
        with self.assertRaisesRegex(DepartmentEvidenceError, "Unsupported"):
            self.verify()

    def test_compilation_owned_paths_cannot_be_overwritten_by_authorities(self):
        for name in ("source/manifest.json", "compilation.json"):
            self.write(name, b"{}")
            changed = deepcopy(self.review);changed["authority_files"].append(self.entry(name));self.write_review(changed)
            with self.subTest(name=name), self.assertRaisesRegex(DepartmentEvidenceError, "compilation-owned"):
                collect_department_evidence_inputs(self.review_path, reserved_paths=("review.json", "source", "compilation.json"))

    def test_symlink_file_directory_and_root_are_rejected(self):
        body = self.root / self.body_name
        outside = self.root / "outside.html"
        outside.write_bytes(self.body)
        body.unlink();body.symlink_to(outside)
        with self.assertRaisesRegex(DepartmentEvidenceError, "symbolic"):
            self.verify()
        body.unlink();body.write_bytes(self.body)
        bodies = body.parent
        moved = bodies.with_name("real-bodies")
        bodies.rename(moved);bodies.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(DepartmentEvidenceError, "symbolic"):
            self.verify()
        alias = self.root / "package-link"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(DepartmentEvidenceError, "symbolic"):
            verify_department_evidence(alias)

    def test_duplicate_keys_and_unparseable_receipt_are_not_silently_skipped(self):
        self.review_path.write_bytes(b'{"authority_files":[],"authority_files":[]}')
        with self.assertRaisesRegex(DepartmentEvidenceError, "duplicate object key"):
            self.verify()
        for content in (b'{"body_file":"a","body_file":"b"}', b"not JSON", b"\xff"):
            self.write(self.receipt_name, content)
            changed = deepcopy(self.review);changed["authority_files"][1] = self.entry(self.receipt_name);self.write_review(changed)
            with self.subTest(content=content), self.assertRaises(DepartmentEvidenceError):
                self.verify()

    def test_original_excerpt_sha_is_not_changed_by_newline_comparison(self):
        changed = deepcopy(self.review)
        entry = changed["decisions"][0]["evidence"]["official"][0]
        entry["excerpt"] = entry["excerpt"].replace("\r\n", "\n")
        entry["excerpt_sha256"] = sha(entry["excerpt"].encode("utf-8"))
        self.write_review(changed)
        original = self.review_path.read_bytes()
        result = self.verify()
        self.assertEqual(result["counts"]["line_endings_normalized_literal_excerpts"], 1)
        self.assertEqual(result["counts"]["exact_literal_excerpts"], 0)
        self.assertEqual(self.review_path.read_bytes(), original)
        self.assertEqual((self.root / self.body_name).read_bytes(), self.body)
        entry["excerpt_sha256"] = sha(entry["excerpt"].replace("\n", "\r\n").encode("utf-8"))
        self.write_review(changed)
        with self.assertRaisesRegex(DepartmentEvidenceError, "excerpt UTF-8 hash differs"):
            self.verify()

    def test_reviewed_summary_is_explicit_and_not_claimed_as_a_literal_quote(self):
        changed = deepcopy(self.review)
        entry = changed["decisions"][0]["evidence"]["official"][0]
        entry.update(excerpt="Owned DOM summary of unit", excerpt_kind=_HELPER.SUMMARY_EXCERPT_KIND,
                     excerpt_sha256=sha(b"Owned DOM summary of unit"))
        self.write_review(changed)
        counts = self.verify()["counts"]
        self.assertEqual((counts["reviewed_summary_excerpts"], counts["exact_literal_excerpts"]), (1, 0))
        entry.pop("excerpt_kind");self.write_review(changed)
        with self.assertRaisesRegex(DepartmentEvidenceError, "does not occur"):
            self.verify()

    def test_empty_or_unknown_excerpt_kind_is_rejected(self):
        for excerpt, kind in (("", None), ("  ", None), (self.official["excerpt"], "unreviewed_summary")):
            changed = deepcopy(self.review)
            entry = changed["decisions"][0]["evidence"]["official"][0]
            entry.update(excerpt=excerpt, excerpt_sha256=sha(excerpt.encode("utf-8")), excerpt_kind=kind)
            self.write_review(changed)
            with self.subTest(excerpt=excerpt, kind=kind), self.assertRaises(DepartmentEvidenceError):
                self.verify()

    def test_reviewed_summary_cannot_omit_its_frozen_body(self):
        changed = deepcopy(self.review)
        entry = changed["decisions"][0]["evidence"]["official"][0]
        entry.update(excerpt_kind=_HELPER.SUMMARY_EXCERPT_KIND)
        entry.pop("body_file")
        self.write_review(changed)
        with self.assertRaisesRegex(DepartmentEvidenceError, "summary requires an inventoried"):
            self.verify()

    def test_unused_receipt_references_are_validated_as_part_of_the_full_archive(self):
        self.review["decisions"] = []
        self.receipt["body_file"] = "authority/not-listed.html"
        self.write(self.receipt_name, self.json_bytes(self.receipt))
        self.review["authority_files"][1] = self.entry(self.receipt_name)
        self.write_review()
        with self.assertRaisesRegex(DepartmentEvidenceError, "not listed"):
            self.verify()

    def test_extra_sealed_source_file_hashes_are_still_required(self):
        self.write("source/teachers.json", b"[]")
        inventory = [*self.review["authority_files"], self.entry("review.json"), self.entry("source/teachers.json")]
        self.verify(authority_files=inventory)
        self.write("source/teachers.json", b"[{}]")
        with self.assertRaisesRegex(DepartmentEvidenceError, "hash differs"):
            self.verify(authority_files=inventory)


if __name__ == "__main__":
    unittest.main()
