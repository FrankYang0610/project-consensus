"""Offline, local-Docker helpers for an explicit empty-database baseline restore.

These tools preserve recorded migration history; they never fake migrations,
modify migration files, or perform a production incremental update.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
import hashlib
import importlib.util
import json
import os
import re
import subprocess

DATA_TABLES = frozenset({
    'public.teachers_teacher', 'public.courses_course',
    'public.courses_course_teachers', 'public.django_migrations',
    'public.django_content_type', 'public.auth_permission',
})
BOOTSTRAP_KIND = 'catalog-baseline-restore'
CATALOG_USER_DEFAULTS = {
    'public.teachers_teacher': {
        'rating_overall': None, 'rating_difficulty': None,
        'rating_friendliness': None, 'rating_clarity': None,
        'rating_grading': '', 'rating_reviews_count': 0,
    },
    'public.courses_course': {
        'rating_score': 0, 'rating_reviews_count': 0, 'deleted_reviews_count': 0,
        'rating_recommend_count': 0, 'rating_not_recommend_count': 0,
        'attr_difficulty': None, 'attr_workload': None, 'attr_grading': None,
        'attr_gain': None, 'ai_summary': '',
    },
}


class BootstrapError(ValueError):
    pass


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def read_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise BootstrapError('Duplicate JSON key')
            result[key] = value
        return result
    return json.loads(Path(path).read_bytes(), object_pairs_hook=pairs)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]{0,62}', value):
        raise BootstrapError('Database/container identifier must be explicit ASCII text')
    return value


def private_directory(path, *, new=False):
    path = Path(path).expanduser().absolute()
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise BootstrapError('Private output cannot use symbolic links')
    path.mkdir(mode=0o700, parents=True, exist_ok=not new)
    path.chmod(0o700)
    return path


def relative_file(root, name):
    if not isinstance(name, str):
        raise BootstrapError('Artifact file name must be a relative string')
    rel = PurePosixPath(name)
    if (rel.is_absolute() or '..' in rel.parts or rel.as_posix() != name
            or '\\' in name or any(ord(c) < 32 for c in name)):
        raise BootstrapError('Artifact path is unsafe')
    path = Path(root) / name
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise BootstrapError('Artifact files cannot use symbolic links')
        if parent == Path(root).parent:
            break
    if not path.is_file() or not path.resolve().is_relative_to(Path(root).resolve()):
        raise BootstrapError('Artifact file is missing or escapes its package')
    return path


def write_json(path, value):
    path = Path(path)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    path.chmod(0o600)


class DockerPostgres:
    """Use only a local Docker daemon; never read a Django production DSN."""
    def __init__(self, container, username='postgres', log_directory=None):
        self.container = identifier(container)
        self.username = identifier(username)
        self.log = Path(log_directory) / 'commands.jsonl' if log_directory else None
        override = os.environ.get('DOCKER_HOST', '')
        if override and not override.startswith(('unix://', 'npipe://')):
            raise BootstrapError('Bootstrap tools require a local Docker daemon')
        endpoint = subprocess.run(['docker', 'context', 'inspect', '--format',
                                   '{{.Endpoints.docker.Host}}'], check=True,
                                  capture_output=True, text=True).stdout.strip()
        if not endpoint.startswith(('unix://', 'npipe://')):
            raise BootstrapError('Docker context is not a local daemon')

    def run(self, executable, *args, **kwargs):
        argv = ['docker', 'exec', '-i', self.container, executable, *args]
        if self.log:
            with self.log.open('a') as stream:
                stream.write(json.dumps({'argv': argv}) + '\n')
        return subprocess.run(argv, check=True, **kwargs)

    def read(self, database, statement):
        database = identifier(database)
        sql = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SET timezone='UTC'; SET extra_float_digits=3; " + statement + '; ROLLBACK;'
        return self.run('psql', '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-U',
                        self.username, '-d', database, input=sql,
                        capture_output=True, text=True).stdout.strip()

    def snapshot(self, database):
        identifier(database)
        process = subprocess.Popen(['docker', 'exec', '-i', self.container,
                                    'psql', '-X', '-qAt', '-v', 'ON_ERROR_STOP=1',
                                    '-U', self.username, '-d', database],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        process.stdin.write('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SELECT pg_export_snapshot();\n')
        process.stdin.flush()
        snapshot = process.stdout.readline().strip()
        if not re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+', snapshot):
            process.terminate()
            raise BootstrapError('Could not establish a consistent source snapshot')
        return process, snapshot


def finish_snapshot(process):
    process.stdin.write('ROLLBACK;\n\\q\n')
    process.stdin.flush()
    process.communicate(timeout=30)
    if process.returncode:
        raise BootstrapError('Source snapshot connection failed')


def inventory(db, database, snapshot=None):
    snapshot_sql = ''
    if snapshot is not None:
        if not re.fullmatch(r'[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+', snapshot):
            raise BootstrapError('Invalid snapshot identifier')
        snapshot_sql = "SET TRANSACTION SNAPSHOT '" + snapshot + "';"
    sql = r"""BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SNAPSHOT_SQL
SET timezone='UTC'; SET extra_float_digits=3;
SELECT format('SELECT json_build_object(''kind'',''table'',''name'',%L,''rows'',count(*),''md5_multiset'',md5(coalesce(string_agg(md5(t::text),'''' ORDER BY md5(t::text)),''''))) FROM %I.%I t',schemaname||'.'||tablename,schemaname,tablename) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema') AND schemaname NOT LIKE 'pg_toast%' ORDER BY schemaname,tablename
\gexec
SELECT format('SELECT json_build_object(''kind'',''sequence'',''name'',%L,''last_value'',last_value,''is_called'',is_called) FROM %I.%I',schemaname||'.'||sequencename,schemaname,sequencename) FROM pg_sequences WHERE schemaname NOT IN ('pg_catalog','information_schema') AND schemaname NOT LIKE 'pg_toast%' ORDER BY schemaname,sequencename
\gexec
SELECT json_build_object('kind','column','name',table_schema||'.'||table_name||'.'||column_name,'active_ordinal',row_number() OVER (PARTITION BY table_schema,table_name ORDER BY ordinal_position),'type',data_type,'udt_schema',udt_schema,'udt_name',udt_name,'nullable',is_nullable,'default',column_default,'length',character_maximum_length,'numeric_precision',numeric_precision,'numeric_scale',numeric_scale,'identity',is_identity,'generated',is_generated) FROM information_schema.columns WHERE table_schema NOT IN ('pg_catalog','information_schema') AND table_schema NOT LIKE 'pg_toast%' ORDER BY table_schema,table_name,ordinal_position;
SELECT json_build_object('kind','constraint','name',n.nspname||'.'||c.relname||'.'||p.conname,'definition',pg_get_constraintdef(p.oid)) FROM pg_constraint p JOIN pg_class c ON c.oid=p.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%' ORDER BY n.nspname,c.relname,p.conname;
SELECT json_build_object('kind','index','name',schemaname||'.'||indexname,'definition',indexdef) FROM pg_indexes WHERE schemaname NOT IN ('pg_catalog','information_schema') AND schemaname NOT LIKE 'pg_toast%' ORDER BY schemaname,indexname;
SELECT json_build_object('kind','view','name',schemaname||'.'||viewname,'definition',definition) FROM pg_views WHERE schemaname NOT IN ('pg_catalog','information_schema') AND schemaname NOT LIKE 'pg_toast%' ORDER BY schemaname,viewname;
ROLLBACK;
""".replace('SNAPSHOT_SQL', snapshot_sql)
    result = db.run('psql', '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-U',
                    db.username, '-d', identifier(database), input=sql,
                    capture_output=True, text=True).stdout
    return [json.loads(line) for line in result.splitlines() if line.strip()]


def assert_catalog_only(values):
    tables = {item['name']: item['rows'] for item in values if item['kind'] == 'table'}
    if not DATA_TABLES <= tables.keys():
        raise BootstrapError('Required baseline catalog/reference tables are missing')
    if any(count for table, count in tables.items() if table not in DATA_TABLES):
        raise BootstrapError('Source contains user or other noncatalog business content')
    if any(table.startswith('public.core_catalog') for table in tables):
        raise BootstrapError('Bootstrap requires the old baseline before target identity/sync tables')
    if not tables['public.teachers_teacher'] or not tables['public.courses_course']:
        raise BootstrapError('Catalog baseline is empty')
    return tables


def assert_catalog_user_fields_empty(db, database):
    """Reject user-derived content inside otherwise permitted directory rows."""
    pairs = []
    for table, fields in CATALOG_USER_DEFAULTS.items():
        conditions = []
        for field, default in fields.items():
            literal = 'NULL' if default is None else "''" if default == '' else '0'
            conditions.append('"' + field + '" IS DISTINCT FROM ' + literal)
        pairs.append("'" + table + "', (SELECT count(*) FROM " + table
                     + ' WHERE ' + ' OR '.join(conditions) + ')')
    result = json.loads(db.read(database, 'SELECT json_build_object(' + ','.join(pairs) + ')'))
    if result != {table: 0 for table in CATALOG_USER_DEFAULTS}:
        raise BootstrapError('Catalog rows contain user-derived ratings, counters or summaries')
    return {'expected_empty_values': CATALOG_USER_DEFAULTS, 'nondefault_rows': result}


def migration_files(backend, records):
    backend = Path(backend).resolve()
    result = []
    for row in records:
        app, name = row['app'], row['name']
        if not re.fullmatch(r'[a-zA-Z0-9_]+', app) or not re.fullmatch(r'[a-zA-Z0-9_]+', name):
            raise BootstrapError('Invalid applied migration name')
        local = backend / app / 'migrations' / (name + '.py')
        if local.is_file():
            path, module = local, app
        else:
            module = 'django.contrib.' + app if app in {'auth', 'admin', 'contenttypes', 'sessions'} else app
            spec = importlib.util.find_spec(module)
            if spec is None or not spec.submodule_search_locations:
                raise BootstrapError('Cannot locate applied migration module: ' + app)
            path = Path(next(iter(spec.submodule_search_locations))) / 'migrations' / (name + '.py')
        if path.is_symlink() or not path.is_file():
            raise BootstrapError('Applied migration file is missing or symbolic: ' + app + '.' + name)
        result.append({'app': app, 'name': name, 'module': module, 'sha256': digest(path)})
    return sorted(result, key=lambda row: (row['app'], row['name']))


def check_data_toc(text, allowed_sequences):
    allowed = set(allowed_sequences)
    seen_tables, seen_sequences = set(), set()
    for line in text.splitlines():
        if not line or line.startswith(';'):
            continue
        match = re.fullmatch(r'\d+;\s+\d+\s+\d+\s+(TABLE DATA|SEQUENCE SET)\s+(\S+)\s+(\S+)\s+\S+', line)
        if not match:
            raise BootstrapError('Data archive contains an unexpected object type')
        kind, schema, name = match.groups()
        if kind == 'TABLE DATA' and schema + '.' + name not in DATA_TABLES:
            raise BootstrapError('Data archive contains a noncatalog table')
        if kind == 'SEQUENCE SET' and schema + '.' + name not in allowed:
            raise BootstrapError('Data archive contains an unapproved sequence')
        (seen_tables if kind == 'TABLE DATA' else seen_sequences).add(schema + '.' + name)
    if seen_tables != DATA_TABLES or seen_sequences != allowed:
        raise BootstrapError('Data archive table/sequence inventory is incomplete')


def empty_target_guard(target):
    identifier(target)
    return """DO $bootstrap$ BEGIN
IF current_database() <> 'TARGET' THEN RAISE EXCEPTION 'Wrong bootstrap target'; END IF;
IF NOT pg_try_advisory_xact_lock(729331860215) THEN RAISE EXCEPTION 'Another bootstrap is active'; END IF;
IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%' AND c.relkind IN ('r','p','S','v','m','f','c')) THEN RAISE EXCEPTION 'Bootstrap target is not empty'; END IF;
IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','information_schema','public') AND nspname NOT LIKE 'pg_toast%' AND nspname NOT LIKE 'pg_temp_%') THEN RAISE EXCEPTION 'Bootstrap target has an extra schema'; END IF;
IF EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%') THEN RAISE EXCEPTION 'Bootstrap target has an extra routine'; END IF;
END $bootstrap$;
""".replace('TARGET', target)
