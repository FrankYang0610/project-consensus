"""Freeze teacher files into a self-contained, immutable input release."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from django.core.management.base import BaseCommand, CommandError
from teachers.services.teacher_source import TeacherSyncError, load_teacher_source


class Command(BaseCommand):
    help = "Copy teacher JSON into a new source release and generate a strict manifest without database writes."

    def add_arguments(self, parser):
        parser.add_argument("--input-dir", required=True, type=Path)
        parser.add_argument("--output-dir", required=True, type=Path)
        parser.add_argument("--release", required=True)
        parser.add_argument("--namespace", default="polyu")
        parser.add_argument("--validation-policy", type=Path,
                            help="Explicit reviewed exact upstream invalid-URL holds; never repairs raw values.")

    def handle(self, *args, **options):
        source = options["input_dir"].expanduser().resolve()
        destination = options["output_dir"].expanduser().resolve()
        if not source.is_dir() or not list(source.glob("*.json")):
            raise CommandError("Input directory must contain teacher JSON files.")
        if destination.exists():
            raise CommandError("Release destination already exists; use a fresh version name.")
        documents = []
        for path in sorted(source.glob("*.json")):
            content = path.read_bytes()
            try:
                document = json.loads(content)
            except ValueError as exc:
                raise CommandError(f"Invalid teacher JSON: {path.name}") from exc
            rows = document.get("teachers") if isinstance(document, dict) else document
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise CommandError(f"Invalid teacher array: {path.name}")
            documents.append((path.name, content, len(rows)))
        manifest = {"version": 1, "namespace": options["namespace"], "release": options["release"], "files": [], "total_records": 0}
        policy_path = options.get("validation_policy")
        if policy_path:
            try:
                policy_bytes = policy_path.expanduser().resolve().read_bytes()
                policy = json.loads(policy_bytes)
            except (OSError, ValueError) as exc:
                raise CommandError("Unable to read upstream validation policy.") from exc
            if not isinstance(policy, dict) or set(policy) != {"version", "upstream_value_holds"} or type(policy.get("version")) is not int or policy["version"] != 1:
                raise CommandError("Validation policy requires version 1 and upstream_value_holds.")
            manifest["upstream_value_holds"] = policy["upstream_value_holds"]
            manifest["validation_policy_sha256"] = hashlib.sha256(policy_bytes).hexdigest()
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".teacher-source-", dir=destination.parent))
        try:
            teachers = temporary / "teachers"
            teachers.mkdir(mode=0o700)
            for name, content, count in documents:
                target = teachers / name
                descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(content)
                manifest["files"].append({"path": f"teachers/{name}", "sha256": hashlib.sha256(content).hexdigest(), "records": count})
                manifest["total_records"] += count
            path = temporary / "manifest.json"
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "w") as stream:
                json.dump(manifest, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            # A failed parse publishes no apparently complete release directory.
            try:
                load_teacher_source(path)
            except TeacherSyncError as exc:
                raise CommandError(str(exc)) from exc
            if destination.exists():
                raise CommandError("Release destination appeared during preparation; preserve it.")
            os.rename(temporary, destination)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
        path = destination / "manifest.json"
        self.stdout.write(json.dumps({"manifest": str(path), "files": len(documents), "records": manifest["total_records"]}))
