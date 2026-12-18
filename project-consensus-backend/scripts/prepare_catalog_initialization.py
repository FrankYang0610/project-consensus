#!/usr/bin/env python3
"""Build an offline, hash-verified release for a new empty database.

This command never changes a checkout or database. Existing production systems
use forward migrations and sync commands directly and do not need this bundle.
"""
from pathlib import Path, PurePosixPath
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def validated_code_manifest(backend, manifest_path):
    """Validate an explicit offline code inventory; never discover extra files."""
    supplied = manifest_path.expanduser().absolute()
    for path in (supplied, *supplied.parents):
        if path.is_symlink():
            raise RuntimeError('Code manifest cannot use symbolic links')
    supplied = supplied.resolve()
    if supplied.is_relative_to(backend):
        raise RuntimeError('Code manifest must be outside the backend source directory')

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise RuntimeError('Duplicate code manifest JSON key')
            result[key] = value
        return result

    data = supplied.read_bytes()
    raw = json.loads(data, object_pairs_hook=pairs)
    if (not isinstance(raw, dict) or set(raw) != {'version', 'files'}
            or type(raw.get('version')) is not int or raw['version'] != 1
            or not isinstance(raw.get('files'), dict) or not raw['files']):
        raise RuntimeError('Code manifest requires exact version 1 and a nonempty files mapping')
    expected = raw['files']
    for name, actual in code_hashes(backend, expected).items():
        if actual != expected[name]:
            raise RuntimeError(f'Code manifest source hash differs: {name}')
    return expected, hashlib.sha256(data).hexdigest()


def tracked_code(backend):
    """The index selects code paths. Local notes and the data checkout stay outside."""
    files = subprocess.check_output(['git', '-C', backend, 'ls-files', '--cached', '-z', '--', '.'])
    names = (os.fsdecode(raw) for raw in files.split(b'\0') if raw)
    return code_hashes(backend, (
        name for name in names
        if name not in {'database', '.env.example', 'env.example'} and not name.startswith('database/')
    ))


def code_hashes(backend, names):
    forbidden = {'database', '.git', '.venv', 'venv', 'node_modules', '__pycache__',
                 '.cache', '.pytest_cache', '.ruff_cache', '.next', '.aws', '.ssh',
                 '.credentials', 'credentials', 'secrets'}
    blocked_suffixes = {'.pyc', '.pyo', '.pem', '.key', '.p12', '.pfx', '.sqlite', '.sqlite3', '.db', '.dump'}
    validated = {}
    for name in sorted(names):
        if not isinstance(name, str) or not name:
            raise RuntimeError('Code paths require nonempty relative strings')
        rel = PurePosixPath(name)
        if (rel.is_absolute() or '..' in rel.parts or '.' in rel.parts or rel.as_posix() != name
                or '\\' in name or any(ord(char) < 32 for char in name)
                or forbidden & set(rel.parts) or rel.suffix.lower() in blocked_suffixes
                or any(part == '.env' or part.startswith('.env.') for part in rel.parts)
                or rel.name in {'env', 'env.example', '.DS_Store', '.pgpass', 'credentials.json', 'service-account.json'}):
            raise RuntimeError(f'Forbidden code manifest path: {name}')
        source = backend / name
        if source.resolve() != source:
            raise RuntimeError(f'Code manifest source cannot use symbolic links: {name}')
        if not source.is_file():
            raise RuntimeError(f'Code manifest source is missing or escapes the backend: {name}')
        validated[name] = sha(source)
    if 'manage.py' not in validated or 'config/settings.py' not in validated:
        raise RuntimeError('Code manifest does not contain required Django entrypoints')
    return validated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path, help='New private release directory; existing paths are refused')
    parser.add_argument('--seed-repository', type=Path, help='Existing local data Git/LFS repository; defaults to backend/database')
    parser.add_argument('--code-manifest', type=Path, help='Explicit v1 path-to-SHA256 inventory for a frozen non-Git backend; stored outside backend')
    args = parser.parse_args()
    backend = Path(__file__).resolve().parents[1]
    seed_repo = (args.seed_repository or backend / 'database').resolve()
    output = args.output.expanduser().resolve()
    manifest = json.loads((backend / 'scripts/catalog_initial_seed_manifest.json').read_text())
    if output.exists():
        parser.error('Output already exists; choose a new release directory')
    if args.code_manifest:
        code_files, code_manifest_sha = validated_code_manifest(backend, args.code_manifest)
    else:
        code_files, code_manifest_sha = tracked_code(backend), None

    output.parent.mkdir(parents=True, exist_ok=True)
    # Finish all validation in a temporary sibling before exposing a release.
    with tempfile.TemporaryDirectory(prefix='.catalog-init-', dir=output.parent) as temporary:
        work = Path(temporary)
        archive_path = work / 'historical-seed.tar'
        subprocess.run(
            ['git', '-C', seed_repo, 'archive', manifest['seed_commit'], '--output', archive_path],
            env={**os.environ, 'GIT_LFS_SKIP_SMUDGE': '1', 'GIT_NO_LAZY_FETCH': '1'}, check=True,
        )
        seed = work / 'seed'
        seed.mkdir()
        with tarfile.open(archive_path) as archive:
            for member in archive.getmembers():
                path = PurePosixPath(member.name)
                if path.is_absolute() or '..' in path.parts or member.issym() or member.islnk():
                    raise RuntimeError('Unsafe historical archive entry')
            archive.extractall(seed, filter='data')
        json_files = {str(path.relative_to(seed)):path for path in seed.rglob('*.json')}
        if set(json_files) != set(manifest['file_sha256']):
            raise RuntimeError('Historical seed file inventory does not match the fixed manifest')
        for name, path in json_files.items():
            with path.open('rb') as stream:
                header = stream.read(512)
            if header.startswith(b'version https://git-lfs.github.com/spec/v1\n'):
                oid = manifest['file_sha256'][name]
                if f'oid sha256:{oid}'.encode() not in header.splitlines():
                    raise RuntimeError(f'Historical LFS pointer differs: {name}')
                object_path = subprocess.check_output([
                    'git', '-C', seed_repo, 'rev-parse', '--git-path',
                    f'lfs/objects/{oid[:2]}/{oid[2:4]}/{oid}',
                ], text=True).strip()
                obj = Path(object_path)
                if not obj.is_absolute():
                    obj = seed_repo / obj
                if not obj.is_file():
                    raise RuntimeError('Required historical LFS object is not available locally; fetch it before packaging')
                shutil.copyfile(obj,path)
            if sha(path) != manifest['file_sha256'][name]:
                raise RuntimeError(f'Historical input hash mismatch: {name}')
        teachers = sum(len(json.loads(path.read_text()).get('teachers',[])) for path in (seed/'teachers').glob('*.json'))
        courses = json.loads((seed/'courses/courses.json').read_text())
        if teachers != manifest['teacher_source_rows'] or len(courses) != manifest['course_raw_records']:
            raise RuntimeError('Historical seed record counts do not match')
        release = work / 'release'
        release.mkdir(mode=0o700)
        for name, expected in code_files.items():
            target = release / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backend / name, target)
            if sha(target) != expected:
                raise RuntimeError(f'Code changed while building initialization package: {name}')

        for name, path in json_files.items():
            target = release / 'database' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            path.rename(target)

        # Credentials and runtime dependencies are configured outside this
        # reproducible source package; no local configuration is copied.
        report = {'version':1,'mode':'empty-database initialization','seed':manifest,
                  'code_file_sha256':code_files,'contains_local_credentials':False,
                  'code_inventory_mode':'explicit_manifest' if args.code_manifest else 'git_checkout',
                  'code_manifest_sha256':code_manifest_sha}
        (release/'catalog-initialization-manifest.json').write_text(json.dumps(report,indent=2)+'\n')
        os.rename(release,output)
    print(json.dumps({'release':str(output),'seed_commit':manifest['seed_commit'],
                      'seed_files':len(json_files),'teacher_source_rows':teachers,'course_raw_records':len(courses)}))


if __name__ == '__main__':
    main()
