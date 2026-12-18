"""Validate byte-preserved, relocatable department review evidence.

This module has no Django/database dependency.  Paths in the original review and
its receipts are relative to the package root.  Copy authority files under those
same paths, and copy the original review bytes to ``review.json``.  Do not rewrite
that archived review to repair paths: its SHA256 is part of the approval chain.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
import re


SHA256 = re.compile(r"[0-9a-f]{64}\Z")
SUMMARY_EXCERPT_KIND = "previously_verified_owned_DOM_fields_summary"
PDF_SUMMARY_EXCERPT_KIND = "previously_verified_owned_PDF_fields_summary"


class DepartmentEvidenceError(ValueError):
    """A frozen evidence archive cannot be verified completely."""


def _sha(value, label):
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise DepartmentEvidenceError(f"{label} requires a lowercase SHA256")
    return value


def _relative(value):
    if not isinstance(value, str) or not value or value != value.strip() or "\\" in value or "\x00" in value:
        raise DepartmentEvidenceError("Evidence paths require normalized relative POSIX paths")
    path = PurePosixPath(value)
    if (path.is_absolute() or str(path) != value or any(p in {"", ".", ".."} for p in value.split("/"))
            or ":" in path.parts[0]):
        raise DepartmentEvidenceError("Evidence paths must be relative without traversal")
    return value


def _root(path):
    path = Path(path).expanduser().absolute()
    if path.is_symlink():
        raise DepartmentEvidenceError("Evidence package root cannot be a symbolic link")
    if not path.is_dir():
        raise DepartmentEvidenceError("Evidence package root is absent")
    return path.resolve()


def _file(root, relative):
    relative = _relative(relative)
    path = root
    for part in PurePosixPath(relative).parts:
        path = path / part
        if path.is_symlink():
            raise DepartmentEvidenceError("Evidence files and directories cannot be symbolic links")
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise DepartmentEvidenceError(f"Evidence file is absent or outside its package: {relative}")
    return path


def _read(path):
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DepartmentEvidenceError(f"Cannot read frozen evidence ({type(exc).__name__})") from exc


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DepartmentEvidenceError("Evidence JSON contains a duplicate object key")
        result[key] = value
    return result


def _json(content, label):
    try:
        return json.loads(content, object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, DepartmentEvidenceError):
            raise
        raise DepartmentEvidenceError(f"Cannot read {label} JSON ({type(exc).__name__})") from exc


def _inventory(entries):
    if not isinstance(entries, (list, tuple)) or not entries:
        raise DepartmentEvidenceError("Evidence requires a nonempty authority inventory")
    result, folded = {}, set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
            raise DepartmentEvidenceError("Evidence inventory requires exact path/sha256 entries")
        name = _relative(entry["path"])
        if name.casefold() in folded:
            raise DepartmentEvidenceError("Evidence inventory contains a duplicate path")
        if any(name.casefold().startswith(old + "/") or old.startswith(name.casefold() + "/") for old in folded):
            raise DepartmentEvidenceError("Evidence inventory has a file/directory path collision")
        folded.add(name.casefold())
        result[name] = _sha(entry["sha256"], "Evidence inventory hash")
    return result


def verify_department_evidence(package_root, *, review_relative="review.json",
                               expected_review_sha256=None, authority_files=None):
    """Verify the entire original review, inventory, receipts and body references.

    ``authority_files`` is a sealed relative compiled inventory (it may also
    contain source snapshots); it must include the original review itself and
    every authority declared by that review.  Without it, the original review's
    inventory is used, for validating an input before it has been compiled.

    Excerpt hashes always use the original JSON string encoded as UTF-8.  An
    explicitly reviewed DOM summary is not represented as a literal HTML quote.
    Literal excerpts must occur in the body, allowing only documented newline
    normalization for previously frozen LF excerpts from CRLF source documents.
    """
    root = _root(package_root)
    review_relative = _relative(review_relative)
    review_bytes = _read(_file(root, review_relative))
    review_sha = hashlib.sha256(review_bytes).hexdigest()
    if expected_review_sha256 is not None and review_sha != _sha(expected_review_sha256, "Original review hash"):
        raise DepartmentEvidenceError("Original department review hash differs")
    review = _json(review_bytes, "original review")
    if not isinstance(review, dict):
        raise DepartmentEvidenceError("Original department review requires an object")
    declared = _inventory(review.get("authority_files"))
    if review_relative in declared:
        raise DepartmentEvidenceError("Original review cannot list itself as an authority")
    inventory = (_inventory(authority_files) if authority_files is not None
                 else {**declared, review_relative: review_sha})
    if inventory.get(review_relative) != review_sha:
        raise DepartmentEvidenceError("Original review is absent or differs from the sealed inventory")
    if any(inventory.get(name) != value for name, value in declared.items()):
        raise DepartmentEvidenceError("Original review authority is absent or differs from the sealed inventory")
    bodies, documents = {}, {}
    for name, expected in inventory.items():
        content = _read(_file(root, name))
        if hashlib.sha256(content).hexdigest() != expected:
            raise DepartmentEvidenceError(f"Evidence authority hash differs: {name}")
        bodies[name] = content
        if name.lower().endswith(".json"):
            documents[name] = _json(content, name)
    counts = {"authority_files": len(inventory), "review_authority_files": len(declared),
              "body_references": 0, "receipt_references": 0, "excerpt_hashes": 0,
              "reviewed_summary_excerpts": 0, "exact_literal_excerpts": 0,
              "line_endings_normalized_literal_excerpts": 0}

    def reference(name, label):
        name = _relative(name)
        if name not in declared:
            raise DepartmentEvidenceError(f"{label} is not listed in the original review inventory: {name}")
        return name

    def walk(value):
        if isinstance(value, list):
            for child in value:
                walk(child)
        elif isinstance(value, dict):
            for key in value:
                if key.endswith(("_file", "_path")) and key not in {"body_file", "receipt_file"}:
                    raise DepartmentEvidenceError(f"Unsupported evidence file reference: {key}")
            body_name = None
            if "body_file" in value:
                body_name = reference(value["body_file"], "Body file")
                if _sha(value.get("body_sha256"), "Body reference hash") != inventory[body_name]:
                    raise DepartmentEvidenceError("Body reference hash differs from its inventory")
                counts["body_references"] += 1
            if "receipt_file" in value:
                receipt_name = reference(value["receipt_file"], "Receipt file")
                receipt = documents.get(receipt_name)
                if not isinstance(receipt, dict) or "body_file" not in receipt:
                    raise DepartmentEvidenceError("Receipt requires a JSON object with an inventoried body")
                if body_name is not None and (receipt["body_file"] != body_name or receipt.get("body_sha256") != value["body_sha256"]):
                    raise DepartmentEvidenceError("Receipt and official evidence refer to different bodies")
                counts["receipt_references"] += 1
            if "excerpt" in value or "excerpt_sha256" in value:
                excerpt = value.get("excerpt")
                if not isinstance(excerpt, str) or not excerpt.strip() or hashlib.sha256(excerpt.encode("utf-8")).hexdigest() != _sha(value.get("excerpt_sha256"), "Excerpt hash"):
                    raise DepartmentEvidenceError("Original excerpt UTF-8 hash differs")
                counts["excerpt_hashes"] += 1
                if value.get("excerpt_kind") == SUMMARY_EXCERPT_KIND:
                    if body_name is None:
                        raise DepartmentEvidenceError("Reviewed summary requires an inventoried frozen body")
                    counts["reviewed_summary_excerpts"] += 1
                else:
                    if value.get("excerpt_kind") not in (None, "literal_html") or body_name is None:
                        raise DepartmentEvidenceError("Literal excerpt requires a supported kind and inventoried body")
                    if excerpt.encode("utf-8") in bodies[body_name]:
                        counts["exact_literal_excerpts"] += 1
                    else:
                        try:
                            body_text = bodies[body_name].decode("utf-8")
                        except UnicodeError as exc:
                            raise DepartmentEvidenceError("Literal evidence body is not UTF-8") from exc
                        normalize = lambda text: text.replace("\r\n", "\n").replace("\r", "\n")
                        if normalize(excerpt) not in normalize(body_text):
                            raise DepartmentEvidenceError("Literal excerpt does not occur in its frozen body")
                        counts["line_endings_normalized_literal_excerpts"] += 1
            for child in value.values():
                walk(child)

    walk(review)
    # Receipts are frozen documents too: validate their own paths even if an
    # individual decision does not happen to reference every inventory entry.
    for name, document in documents.items():
        if name in declared:
            walk(document)
    return {"review_relative": review_relative, "review_sha256": review_sha,
            "authority_files": [{"path": name, "sha256": expected} for name, expected in sorted(inventory.items())],
            "counts": counts}


def collect_department_evidence_inputs(review_path, *, reserved_paths=("review.json", "source")):
    """Return original authority paths for copying without adding a prefix.

    The original review is copied separately to ``review.json``.  Reserved
    paths are compilation-owned files/directories; authorities cannot replace
    them.  All original references and bytes are checked before any copy occurs.
    """
    review_path = Path(review_path).expanduser().absolute()
    root = _root(review_path.parent)
    relative = _relative(review_path.name)
    verified = verify_department_evidence(root, review_relative=relative)
    review = _json(_read(_file(root, relative)), "original review")
    declared = _inventory(review["authority_files"])
    reserved = [_relative(name) for name in reserved_paths]
    for name in declared:
        if any(name.casefold() == other.casefold() or name.casefold().startswith(other.casefold() + "/")
               or other.casefold().startswith(name.casefold() + "/") for other in reserved):
            raise DepartmentEvidenceError(f"Evidence path collides with a compilation-owned path: {name}")
    if verified["review_sha256"] != hashlib.sha256(_read(_file(root, relative))).hexdigest():
        raise DepartmentEvidenceError("Original review changed during evidence collection")
    return {name: (_file(root, name), expected) for name, expected in declared.items()}


def safe_package_file(package_root, relative):
    """Resolve a canonical relative regular file, refusing symlink traversal."""
    return _file(_root(package_root), relative)


def evidence_body_reference(item):
    """Validate a declared body reference; old excerpt-only evidence is valid.

    This checks syntax, not the body or the interpretation of its contents.
    """
    if "body_file" not in item:
        # Some archived excerpt-only decisions retain an acquisition hash but
        # declare no body path. They remain excerpt-only, not verified bodies.
        return None
    return _relative(item["body_file"]), _sha(item.get("body_sha256"), "Body reference hash")



def official_document_url(value):
    """Exact declared university URL; no broad query/name normalization."""
    if not isinstance(value, str):
        raise DepartmentEvidenceError("Official document URL must be text")
    try:
        parts = urlsplit(value)
    except ValueError as error:
        raise DepartmentEvidenceError("Official document URL is invalid") from error
    host = (parts.hostname or "").casefold()
    if (parts.scheme not in {"http", "https"} or parts.username is not None or parts.password is not None
            or parts.fragment or not (host == "polyu.edu.hk" or host.endswith(".polyu.edu.hk"))):
        raise DepartmentEvidenceError("Official document URL requires an unambiguous university location")
    return value


def _verify_pdf_summaries(value, inputs):
    """Verify bytes/direct-link provenance, leaving page meaning to named review."""
    content = {}
    def body(name):
        if not isinstance(name, str) or name not in inputs:
            raise DepartmentEvidenceError("PDF ownership evidence requires every retained body")
        if name not in content:
            content[name] = _read(inputs[name][0])
        return content[name]

    class Links(HTMLParser):
        def __init__(self):
            super().__init__(); self.hrefs = []
        def handle_starttag(self, tag, attrs):
            if tag.casefold() == "a":
                self.hrefs.extend(v for k, v in attrs if k.casefold() == "href" and v is not None)

    def walk(item):
        if isinstance(item, list):
            for entry in item:
                if not isinstance(entry, dict) or entry.get("excerpt_kind") != PDF_SUMMARY_EXCERPT_KIND:
                    continue
                pages, index = entry.get("pdf_pages"), entry.get("personal_page_evidence_index")
                if (not isinstance(pages, list) or not pages or any(type(n) is not int or n < 1 for n in pages)
                        or pages != sorted(set(pages)) or type(index) is not int or not 0 <= index < len(item)):
                    raise DepartmentEvidenceError("PDF evidence needs exact ordered positive pages and a personal-page witness")
                page = item[index]
                if (not isinstance(page, dict) or page.get("excerpt_kind") != SUMMARY_EXCERPT_KIND
                        or page.get("owned_scope") != "single_person_entry" or not isinstance(page.get("owned_links"), list)):
                    raise DepartmentEvidenceError("PDF personal page must be an owned DOM entry with reviewed links")
                target = official_document_url(entry.get("source_url"))
                if target not in [official_document_url(url) for url in page["owned_links"]]:
                    raise DepartmentEvidenceError("PDF is not among the person's reviewed links")
                pdf = body(entry.get("body_file")); html = body(page.get("body_file"))
                if not pdf.startswith(b"%PDF-") or html.startswith(b"%PDF-"):
                    raise DepartmentEvidenceError("PDF and personal HTML evidence media differ from their declarations")
                try:
                    parser = Links(); parser.feed(html.decode("utf-8"))
                except UnicodeError as error:
                    raise DepartmentEvidenceError("PDF personal-page body must be retained UTF-8 HTML") from error
                matches = []
                for href in parser.hrefs:
                    try:
                        matches.append(official_document_url(urljoin(page["source_url"], href)))
                    except DepartmentEvidenceError:
                        continue  # Unrelated links are not identity witnesses.
                if target not in matches:
                    raise DepartmentEvidenceError("Personal-page original HTML does not link the reviewed PDF")
                native = entry.get("native_acquisition_receipt")
                if not isinstance(native, dict) or set(native) != {"body_file", "body_sha256"}:
                    raise DepartmentEvidenceError("PDF needs its retained native acquisition receipt")
                receipt = _json(body(native.get("body_file")), "PDF native receipt")
                if (not isinstance(receipt, dict) or receipt.get("status") != 200
                        or receipt.get("body_sha256") != entry["body_sha256"]
                        or official_document_url(receipt.get("final_url") or receipt.get("effective_url") or receipt.get("request_url")) != target):
                    raise DepartmentEvidenceError("PDF native receipt does not establish the same successful original body")
            for child in item:
                walk(child)
        elif isinstance(item, dict):
            if item.get("excerpt_kind") == SUMMARY_EXCERPT_KIND and "body_file" in item and body(item["body_file"]).startswith(b"%PDF-"):
                raise DepartmentEvidenceError("A PDF cannot be declared as an owned DOM summary")
            for child in item.values():
                walk(child)
    walk(value)


def collect_body_evidence_inputs(value, package_root, *, reserved_paths=(), inventory=None):
    """Verify/capture declared bodies once per unique path, without rewriting refs.

    An optional compiled inventory must exactly cover the body's declarations.
    Excerpt-only legacy evidence is counted separately, never as verified body
    evidence. Byte integrity does not certify an excerpt's factual meaning.
    """
    declared = {}
    counts = {"body_references": 0, "body_files": 0, "excerpt_only_references": 0}

    def walk(item):
        if isinstance(item, list):
            for child in item:
                walk(child)
        elif isinstance(item, dict):
            reference = evidence_body_reference(item)
            if reference is not None:
                name, expected = reference
                if name in declared and declared[name] != expected:
                    raise DepartmentEvidenceError(f"Conflicting body hashes for one path: {name}")
                declared[name] = expected
                counts["body_references"] += 1
            elif "excerpt" in item and "source_url" in item:
                counts["excerpt_only_references"] += 1
            for child in item.values():
                walk(child)

    walk(value)
    # Reuse inventory validation for case aliases and file/directory collisions.
    if declared:
        _inventory([{"path": name, "sha256": expected} for name, expected in declared.items()])
    if inventory is not None:
        if not isinstance(inventory, (list, tuple)):
            raise DepartmentEvidenceError("Body evidence inventory must be an array")
        sealed = _inventory(inventory) if inventory else {}
        if sealed != declared:
            raise DepartmentEvidenceError("Body evidence inventory differs from declared references")
    reserved = [_relative(name).casefold() for name in reserved_paths]
    for name in declared:
        folded = name.casefold()
        if any(folded == other or folded.startswith(other + "/") or other.startswith(folded + "/") for other in reserved):
            raise DepartmentEvidenceError(f"Evidence path collides with a compilation-owned path: {name}")
    inputs = {}
    if declared:
        root = _root(package_root)
        for name, expected in sorted(declared.items()):
            path = _file(root, name)
            if hashlib.sha256(_read(path)).hexdigest() != expected:
                raise DepartmentEvidenceError(f"Evidence body hash differs: {name}")
            inputs[name] = path, expected
    _verify_pdf_summaries(value, inputs)
    counts["body_files"] = len(inputs)
    return inputs, counts


def collect_receipt_evidence_inputs(value, package_root, *, body_inputs, reserved_paths=(), inventory=None):
    """Capture original declared receipts, checking their frozen body coupling.

    Legacy portable evidence may declare a receipt path without its own SHA.
    Compilation seals those actual bytes; subsequent loading requires the exact
    receipt inventory. Neither filenames nor reconstructed acquisition metadata
    are accepted as the historical receipt hash. Excerpt-only evidence without
    a receipt declaration remains compatible.
    """
    declared = {}
    counts = {"receipt_references": 0, "receipt_files": 0,
              "receipt_hash_declared_references": 0, "receipt_legacy_unhashed_references": 0}

    def walk(item):
        if isinstance(item, list):
            for child in item:
                walk(child)
        elif isinstance(item, dict):
            if "receipt_file" in item:
                name = _relative(item["receipt_file"])
                reference = evidence_body_reference(item)
                if reference is None:
                    raise DepartmentEvidenceError("Declared receipt requires its evidence body reference")
                body_name, body_sha = reference
                if body_name not in body_inputs or body_inputs[body_name][1] != body_sha:
                    raise DepartmentEvidenceError("Receipt evidence body was not verified")
                expected = (_sha(item["receipt_sha256"], "Receipt reference hash")
                            if "receipt_sha256" in item else None)
                old = declared.setdefault(name, {"hashes": set(), "bodies": set()})
                if expected is not None:
                    old["hashes"].add(expected)
                    if len(old["hashes"]) > 1:
                        raise DepartmentEvidenceError(f"Conflicting receipt hashes for one path: {name}")
                old["bodies"].add((body_name, body_sha))
                counts["receipt_references"] += 1
                counts["receipt_hash_declared_references" if expected is not None
                       else "receipt_legacy_unhashed_references"] += 1
            for child in item.values():
                walk(child)

    walk(value)
    # Cross-check receipt/body aliases and file-directory collisions as well.
    if declared:
        _inventory([{"path": name, "sha256": expected} for name, (_, expected) in body_inputs.items()]
                   + [{"path": name, "sha256": "0" * 64} for name in declared])
    sealed = None
    if inventory is not None:
        if not isinstance(inventory, (list, tuple)):
            raise DepartmentEvidenceError("Receipt evidence inventory must be an array")
        sealed = _inventory(inventory) if inventory else {}
        if set(sealed) != set(declared):
            raise DepartmentEvidenceError("Receipt evidence inventory differs from declared references")
    reserved = [_relative(name).casefold() for name in reserved_paths]
    for name in declared:
        folded = name.casefold()
        if any(folded == other or folded.startswith(other + "/") or other.startswith(folded + "/") for other in reserved):
            raise DepartmentEvidenceError(f"Receipt path collides with a compilation-owned path: {name}")
    inputs = {}
    if declared:
        root = _root(package_root)
        for name, expected in sorted(declared.items()):
            path = _file(root, name)
            content = _read(path)
            checksum = hashlib.sha256(content).hexdigest()
            if ((expected["hashes"] and checksum not in expected["hashes"])
                    or (sealed is not None and sealed[name] != checksum)):
                raise DepartmentEvidenceError(f"Evidence receipt hash differs: {name}")
            receipt = _json(content, "receipt")
            if not isinstance(receipt, dict):
                raise DepartmentEvidenceError("Receipt requires an object with a frozen body reference")
            body_name = _relative(receipt.get("body_file"))
            body_sha = _sha(receipt.get("body_sha256"), "Receipt body hash")
            if expected["bodies"] != {(body_name, body_sha)}:
                raise DepartmentEvidenceError("Receipt and evidence refer to different bodies")
            if body_name not in body_inputs or body_inputs[body_name][1] != body_sha:
                raise DepartmentEvidenceError("Receipt body is absent from verified body inputs")
            inputs[name] = path, checksum
    counts["receipt_files"] = len(inputs)
    return inputs, counts
