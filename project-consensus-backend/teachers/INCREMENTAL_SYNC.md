# Teacher synchronization contracts

`teachers.0002` is historical initialization. An already migrated database does
not rerun it. Ship new schema migrations and invoke `sync_teachers` explicitly;
never put synchronization in each web worker's startup.

This reference covers source formats, review evidence and transaction semantics.
For the complete staged workflow and its test results, see the
[local migration guide](../../documentations/simulated-migration.md).

## Input contract

Keep every release immutable. The manifest and files live together; file paths
are relative to the manifest and cannot escape its directory. Each source JSON
contains a `teachers` array (legacy top-level arrays are also accepted).

```json
{
  "version": 1,
  "namespace": "polyu",
  "release": "2026-10-05",
  "files": [{"path": "teachers/example.json", "sha256": "FULL_SHA256", "records": 12}],
  "total_records": 12,
  "identity_decisions": {},
  "field_decisions": {}
}
```

`teacher_source.load_teacher_source` checks hashes/counts/types without a network
request. Modern `department` and legacy `dept_name` describe the source unit;
neither changes the existing Teacher's primary department. `avatar_url`/`photo`,
`office`/`location`, flat/nested websites and external identifiers are mapped.
ORCID, Scopus and ResearcherID IDs can be extracted from their official URLs.
Equivalent identifier URLs are compared by their person identifier.

Text lists become ordered newline-separated text. Education and academic
experience retain the old combined section format when both exist. Empty,
null and missing values do not clear existing fields. Unknown fields remain in
the original release; they are not inserted into unrelated model fields.

`field_presence` records each original supplied value separately:

| Value | Presence |
| --- | --- |
| Key absent | `missing` |
| JSON `null` | `null` |
| `""` or a whitespace-only string | `empty_string` |
| `[]` | `empty_list` |
| A nonempty string list whose trimmed entries are all empty | `blank_list` |
| Any valid nonempty value; also integer zero years | `value` |

Education, academic/professional experience and `years_experience` retain
their original presence even when education is transformed into combined
experience text. Aliased source keys, such as `photo`, remain visible too.
These labels describe source input, not a command to clear a stored value.
`tags` and `languages` are trimmed/deduplicated string lists; a list such as
`[" ", ""]` supplies no update and preserves existing tags/languages.
`years_experience: 0` is a real update, while null years preserve the old value.
Only an explicit, reviewed `field_decisions` entry can clear an existing field.

No website request is made during import. A syntactically valid upstream URL
returning 404 is not modified merely to remove an alert.

## Identity and field decisions

Unique matching email, external identifier or profile URL can establish identity
when there is no contradicting identifier/name. Duplicate identifiers, disagreement
and name-only matches are deferred. Source bindings are unique by namespace,
relation key, binding kind and context digest; Teacher UUID is not in that key.
The relation key prefers explicit source ID, then email, then external person
ID, before falling back to a URL. URLs shared by different staff names are treated
as roster pages rather than unique person identities; they do not replace personal
profiles. A remaining source-context collision defers every involved record.

`source_key`, `raw_digest` and deferred candidates are emitted in the private
plan. A verified alias or identifier change requires an explicit identity
decision tied to the exact source row:

```json
{"SOURCE_KEY": {"teacher_id": "EXISTING_UUID", "raw_digest": "ROW_SHA256", "reason": "Evidence supporting this identity"}}
```

This belongs to the manifest's `identity_decisions`. It cannot override an
already established binding to another UUID. Do not copy database-specific
decisions or reviewed plans from a test database into production.

Different nonempty values from multiple records are deferred per field. Other
unconflicted fields can still update. An explicit `field_decisions` entry uses:

```json
{"EXISTING_UUID": {"biography": {"value": "", "clear": true, "reason": "Verified reason for removal", "source_keys": ["SOURCE_KEY"]}}}
```

For a nonempty decision, select an actual source value. All referenced source
keys must resolve to the specified teacher. Changing the manifest creates a new
release hash and requires a new dry-run. No automatic name/email/department
changes, teacher creation/deletion/merge, or course/review changes are supported.

Appointment observations are append-only evidence. A missing listing alone does
not prove that someone has left. Profile/role/source observations are deduplicated
by content, so repeating the same release creates no duplicate evidence.

## Explicit lifecycle evidence

Lifecycle input is optional and does not change Teacher identity, primary
department, active flags, ratings, courses or relations. The adapter stores it
inside immutable `TeacherAppointmentEvidence.observation.lifecycle` JSON.
It does not make online requests or infer events from missing source records.
Two axes are independent:

| Input | Allowed kinds |
| --- | --- |
| `employment_event` | `departed`, `transferred`, `emeritus`, `not_found` |
| `current_relation` | `active`, `adjunct`, `honorary`, `emeritus`, `none`, `not_found`, `unknown` |

`current_PolyU_relation` is a compatibility alias for `current_relation`.
If both are supplied, their objects must be exactly equal; conflicting aliases
reject the release. A departure or transfer event does not imply a current
relation of `none`: a former full-time member may hold a separately evidenced
adjunct/honorary role. `not_found` means only absence in a declared complete
roster scope; it does not mean departure.

Each non-null claim is an object with integer `version: 1`, a kind from its
axis, optional `review_reason`, and optional evidence array. Unknown claim or
evidence keys are rejected. A complete protocol example follows; every
uppercase placeholder must be replaced with actual reviewed source evidence
before publishing a new immutable release. This is not a factual staff claim.

```json
{
  "name": "SOURCE_PERSON_NAME",
  "email": "SOURCE_PERSON_EMAIL",
  "department": "SOURCE_UNIT",
  "role_category": "SOURCE_ROLE",
  "employment_event": {
    "version": 1,
    "kind": "transferred",
    "review_reason": "REVIEWER_REASON_WITH_OFFICIAL_SOURCE_AND_EVENT_SCOPE",
    "evidence": [{
      "source_url": "OFFICIAL_ABSOLUTE_SOURCE_URL",
      "observed_at": "2026-10-05T10:00:00+08:00",
      "excerpt": "EXACT_OFFICIAL_STATEMENT",
      "excerpt_sha256": "SHA256_OF_EXACT_UTF8_EXCERPT",
      "scope": {"department": "SOURCE_UNIT", "role_category": "SOURCE_ROLE"},
      "basis": "official_statement"
    }]
  },
  "current_relation": {
    "version": 1,
    "kind": "adjunct",
    "review_reason": "SEPARATE_REVIEWER_REASON_FOR_CURRENT_RELATION",
    "evidence": [{
      "source_url": "OFFICIAL_ABSOLUTE_SOURCE_URL",
      "observed_at": "2026-10-05T10:00:00+08:00",
      "excerpt": "EXACT_OFFICIAL_CURRENT_RELATION_STATEMENT",
      "excerpt_sha256": "SHA256_OF_EXACT_UTF8_EXCERPT",
      "scope": {"department": "SOURCE_UNIT", "role_category": "SOURCE_ROLE"},
      "basis": "official_statement"
    }]
  }
}
```

Evidence URLs must be absolute HTTP(S) on exactly `polyu.edu.hk` or one of its
subdomains. This includes `www.polyu.edu.hk`, `estudent.polyu.edu.hk`,
`research.polyu.edu.hk` and `pol.polyu.edu.hk` when the actual evidence uses
those hosts; it does not assert that a particular subdomain serves a staff
directory. URLs with credentials or suffix-lookalike domains are rejected.
Evidence observation timestamps must include a timezone. The excerpt stays
literal: `excerpt_sha256` must equal
`hashlib.sha256(excerpt.encode("utf-8")).hexdigest()` without stripping or
rewriting the excerpt. Scope must exactly match this normalized source
department and original string role category.

For `not_found`, the evidence basis must be `complete_roster_absence`, with
boolean `inventory_complete: true` and the same scope:

```json
{
  "version": 1,
  "kind": "not_found",
  "review_reason": "REVIEWER_REASON_FOR_THE_FULL_ROSTER_AND_THIS_SOURCE_CONTEXT",
  "evidence": [{
    "source_url": "OFFICIAL_ABSOLUTE_ROSTER_URL",
    "observed_at": "2026-10-05T10:00:00+08:00",
    "excerpt": "EXACT_RECORDED_COMPLETE_ROSTER_ABSENCE_EVIDENCE",
    "excerpt_sha256": "SHA256_OF_EXACT_UTF8_EXCERPT",
    "scope": {"department": "SOURCE_UNIT", "role_category": "SOURCE_ROLE"},
    "basis": "complete_roster_absence",
    "inventory_complete": true
  }]
}
```

Other event/relation kinds require `official_statement`; roster absence cannot
prove departure, transfer, emeritus or `none`. A missing/empty review reason,
missing evidence, incomplete roster or blank source context gives a `pending`
claim with explicit `pending_reasons`. Invalid types/kinds, malformed URLs,
timestamps or hashes, mismatched scopes and contradictory aliases reject the
release. An explicit null claim is retained as pending `no_claim`; an absent
input does not create any lifecycle claim or observation.

`reviewed_evidence` means the supplied release includes structurally usable
scoped evidence and a reviewer reason. The software checks type, host, scope
and hash; it does **not** verify the university statement's truth, current
employment, inventory completeness or live page availability. Source review
must establish those facts before treating the event as confirmed.

The dry-run/apply JSON exposes `plan.payload.lifecycle_pending`, including
source key, raw digest, file/row, name/unit, axis, literal claim and reasons.
It includes unmatched sources too, with `teacher_id: null`. Counts separately
report `lifecycle_claims` (supplied axes, including explicit null),
`lifecycle_reviewed_evidence` and `lifecycle_pending_claims`. Pending claims
make coverage partial but do not prevent independent verified profile updates.
Repeated input creates no duplicate evidence; unresolved claims stay visible
on repeated dry-runs.

## Transaction and recovery contract

A dry-run only reads business rows. The private plan is created once. Apply
checks the database identity, code, source, UUIDs and previous values, locks
the directory and commits the approved fields and ledger together. Changes to
ratings are neither plan drift nor fields to write back.

Cache invalidation runs after commit. With `postprocess_status=failed` the
command reports a committed run ID and exits unsuccessfully. Check the
statistics cache before continuing. Replaying writes cannot repair that run.
A lock conflict before commit requires a fresh preview after the writer exits.

### Python module coupling

The command uses the same adapter/service interfaces below. Management commands
remain the preferred operational entry: they create private plan files without
overwriting an existing reviewed plan. Python callers must preserve that rule
and separate preview/review from apply.

```python
import json
import os
from pathlib import Path
from teachers.services.teacher_source import load_teacher_source
from teachers.services.teacher_sync import synchronize_teachers

manifest_path = Path("/absolute/path/to/release/manifest.json")
plan_path = Path("/absolute/path/to/new-target-teacher-plan.json")
source = load_teacher_source(manifest_path)  # Offline hashes, counts and typed rows.
preview = synchronize_teachers(source, database="default")
plan = preview["plan"]                        # Dry-run returns a dict, not a model.
with os.fdopen(os.open(plan_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as stream:
    json.dump(plan, stream, ensure_ascii=False, indent=2)

# Stop here and review concrete UUIDs, fields, conflicts and pending claims.
# In a later apply invocation on the same target, reload both fixed input and
# the reviewed file; do not mutate the plan or pass preview's outer envelope.
source = load_teacher_source(manifest_path)
reviewed = json.loads(plan_path.read_text(encoding="utf-8"))
result = synchronize_teachers(source, database="default", reviewed_plan=reviewed)
run_id = result["run_id"]                     # Apply also returns a dict.
postprocess_status = result["postprocess_status"]
```

The reviewed plan contains source/code/target stamps and before values. Reloading
changed input or applying to another database must fail rather than reuse an old
approval. `plan.payload` is JSON accessed as `plan["payload"]`; lifecycle pending
items and profile counts are available there. The apply result's `plan` is the
actual reconstructed sealed plan and can be compared with the reviewed file.

Report source records, matched source records, independent matched teachers,
teachers/fields updated, bindings and observations created, deferred records and
field conflicts separately. Teacher-created/deleted/merged counts are always zero.

Use the shared compensation tool for reviewed field restoration. It refuses to
overwrite later administrator/sync changes. Evidence and existing relationships
are retained. Whole-database restore is not the normal way to undo a directory
update on an active production database.

## 可发布的审核证据与目标 UUID 的分离

数据库仓库保存原始字段和可移植的核验决定，不保存另一测试库的可执行 UUID 计划。
`prepare_reviewed_teacher_source` 是只读准备入口，须在目标已完成批准的
结构迁移后运行。它将官方身份标识解析为该目标的既有 Teacher UUID，创建全新私有
来源副本；不写业务数据库、不抓取网页，也不把模糊姓名候选批准成身份。

```bash
python manage.py prepare_reviewed_teacher_source --database default \
  --source "$PORTABLE_TEACHER_MANIFEST" --review "$PORTABLE_TEACHER_REVIEW" \
  --output-dir "$TARGET_TEACHER_SOURCE" --json
python manage.py sync_teachers --database default \
  --source "$TARGET_TEACHER_SOURCE/manifest.json" --dry-run \
  --plan-out "$TEACHER_PLAN" --json
```

可移植审核格式为 version 1，包含原 manifest SHA-256 和 decisions。
每项决定指定 `identity_reuse`、`field_choice` 或 `field_hold`，完整来源选择器
`file,row,source_key,raw_digest,name,department`，`target_identifiers`、理由及官方
证据的 URL、带时区取得时间、原文摘要和哈希、审查者种类。字段决定另保存
`field,value,observed_candidates`；每个候选完整绑定来源行和候选值。
教师字段仍采用原白名单，不允许修改姓名、邮箱、主要院系、评分或课程关系。

不同标识属于不同现有教师、未经完整审核的重复标识或多原始记录上下文、
缺少唯一现有目标等情形均拒绝准备。下述显式完整上下文审核是有限例外。
多 UUID 的历史实体不能通过省略冲突标识、
同名合并或自动新增来消除。证据摘要校验只证明传入证据未变，并不代替对官网事实
的核查；`agent_investigated` 不等于用户已人工批准。

若证据声明 `body_file`，必须同时提供小写完整 `body_sha256`，正文位于审核包内的
规范相对路径，不允许路径逃逸、符号链接或覆盖来源文件。准备阶段逐字核验正文，
按原相对路径复制到目标来源包，并在 manifest 的 `evidence_body_files` 固定路径和
哈希清单；`sync_teachers` 每次加载输入再次检查清单、全部引用及正文。相同路径的
重复引用只读取和计算正文哈希一次；同路径不同哈希会拒绝。正文缺失、损坏或缺少
编译清单均阻断，不允许仅凭摘要通过。旧的仅摘要证据仍兼容，准备结果中的
`evidence_validation.excerpt_only_references` 单列统计，不能称为已校验官网正文。
此前缺正文或清单的编译包，应从完整便携原包在目标重新准备；不改写历史审核或账本。
正文哈希仅证明冻结字节未变，不证明摘要、网页归属或身份判断正确，也不扩大获准字段。

声明 `receipt_file` 时，收据也必须位于同一审核包内、不得使用符号链接，JSON 中的
`body_file/body_sha256` 必须与决定指向相同正文路径和 SHA。原字节按 `evidence_receipt_files`
固定清单随编译输出保留。已声明
`receipt_sha256` 的决定须逐字匹配；旧决定没有收据 SHA 时，仅在首次准备时固定
实际原收据字节并单列 `receipt_legacy_unhashed_references`，不代表旧审核已绑定该 SHA。
随后同步加载必须精确匹配清单，缺失、多余或损坏均拒绝；没有收据声明的旧摘要仍兼容。
缺收据的旧编译包须从原收据完整的便携包重新准备，不能按文件名猜哈希或重建取得记录，
也不改写历史账本。

实际 Teacher 资料变更的计划和账本保留原身份匹配证据，并为每个确实写入且有字段审核的
字段追加 `kind/method: reviewed_field_decision`、`field` 及完整编译 `decision`（包括清空
旧值守卫、审批理由、来源选择和官方证据）。身份复用理由不能代替字段清空或替换审批。
这些决定参与计划指纹；审批理由或证据发生漂移时，旧计划不能应用。未写入的 hold/noop
不作为字段变更证据追加；自动字段继续原证据格式，绑定和观察账本也不改。历史账本不重写，
其审批仍按原来源 SHA 链核查；本次格式改进须新 producer、新编译及新计划独立验证。

`rebase_teacher_review` 从原 `--review` 文件的父目录解析所有重基准决定声明的正文
和收据，包括 B 身份补充首次带入、A 原审核没有引用的文件。它校验后按原相对路径
复制到新私有审核目录，再调用普通准备入口生成 `compiled-source`，不改写引用、
历史审核或账本；发布前还会复验原根的字节，缺失、覆盖冲突、符号链接或途中漂移
均拒绝，不在其他目录搜索同名文件。若封存 A 根没有 B 的证据，应建立新的私有
自包含输入根：逐字保存原 A 审核及来源，把 B 已封存证据按原路径和原哈希汇入；
不要补写封存旧目录。新审核与 compiled source 都必须随各自正文／收据一起保存，
仅搬运 JSON 无法重新编译。结果中的证据库存及统计只说明冻结字节完整性。

输出带有 `compiled_for_database_identity`，包含持久数据库身份及环境 realm。
在另一数据库或恢复副本复用该输出时，教师同步会明确拒绝。须在新目标重新解析
可移植证据、生成来源，再生成新的 dry-run；禁止仅更换 plan 的数据库标记。
原来源文件保留原字节，输出目录及 manifest 分别采用 0700/0600，已有输出不得覆盖。

该入口解决计划可移植性，不宣称全量审核完成。本教师批次的交付依据是固定的
已审核目标集合、具体变更计划及完整保护数据对账；所有未采用、冲突和未匹配来源
必须单列并保持未写入，不能自动视为离职或已核验。课程更新另行执行，本批次不以
完成课程抓取或更新为前提，但必须证明课程字段、身份、学期与关联未被教师更新改写。
准备成功或 partial 同步成功不能代替已审核教师批次的升级、重复、故障及接口验收。

多个历史记录拥有同一强标识时，审核文件必须额外声明 `expected_existing_context`（原库逐字匹配的 `name`、`email`、`department`）及 `identifier_owner_contexts`（每项重复强标识的完整旧记录上下文列表）。编译器要求该上下文仅对应一个现有 UUID，并且属于每个已知强标识的持有者；上下文相同而 UUID 不同、名单不全、旧字段变化或另一强标识指向他人均会拒绝。编译后的输入在每次预览及事务内应用前重新核对这些条件。这只保护经过逐案调查的历史记录选择，不合并教师，不证明页面上的重复 ID 正确。

身份调查如需注册机构证据，可声明 `source_kind: "orcid_registry"`，并引用 ORCID 本人的 `/person` 注册记录或 `orcid.org` 本人页面；其他站点不会自动成为获准证据来源。官方页面复制他人的 ORCID 属于仍需处理的来源错误，不能因为旧库也存在该错误而把两人认定为同一人。

核实为错误的既有字段可以用显式 `field_choice`、`clear: true` 和空 `value` 清除；必须同时指定 `before_value` 并保存反证。原来源遗漏字段并不授权清除。编译与每次预览只接受仍等于审核旧值或已等于本次空值的状态；后来写入的其他有效值会阻断旧清除计划。身份定位继续使用正确且稳定的个人标识，不能使用本次要清除的错误 ID，否则重复调用会因 ID 持有者变化而失效。

`field_hold` 只适用于已明确核实的字段权限或时间规则，携带 `before_value`、完整来源候选和具体证据；保留原字段，不删除原输入或任职观察。若旧值在审核后变化会拒绝。历史简历不能证明当前仍在职，保留字段也不证明未核实的来源候选正确；这些来源仍需在全量台账中标明未决部分。

## 同一来源上下文的完整原始变体审核

同一人可能在同一个名单上下文出现两条原始记录，例如 Scheme Leader 与
Programme Leader。这不允许脚本按文件顺序挑一条或把第二条静默丢弃。
`identity_reuse` 可显式设置 `allow_context_variants: true`；此时
`source_selectors` 必须完整且不重复地列出该 `source_key` 的所有物理行，
每行仍含 `file,row,source_key,raw_digest,name,department`。每个变体的姓名
tokens 必须一致，非空邮箱和 ORCID/Scopus/ResearcherID 不得互相矛盾，
目标仍由现有强标识及完整旧所有者上下文解析。这个标记本身不会批准身份。

编译后的新格式用排序去重的 `raw_digests` 及完整
`context_selectors`（file/row/raw_digest）代替单个 `raw_digest`，不能混用。
同步预览和事务内应用会再次检查真实来源成员集合；新增、遗漏或篡改变体都会
拒绝旧输入。旧单 digest 审核格式继续有效。字段冲突继续通过独立
`field_choice` / `field_hold` 决定；只补绑定时须为全部22个资料字段明确 hold。
同一上下文仍只创建一个 binding；不同原始任职观察按内容 digest 分别保存。

```json
{
  "action": "identity_reuse",
  "allow_context_variants": true,
  "target_identifiers": {"email": "verified-person@example.org"},
  "source_selectors": [
    {"file": "teachers/leaders.json", "row": 0, "source_key": "<exact context hash>", "raw_digest": "<first raw hash>", "name": "<exact source name>", "department": "<exact source department>"},
    {"file": "teachers/leaders.json", "row": 1, "source_key": "<same context hash>", "raw_digest": "<second raw hash>", "name": "<exact source name>", "department": "<exact source department>"}
  ],
  "reason": "<reviewed same-person identity and why both raw variants are retained>",
  "evidence": ["<complete official evidence objects; not placeholder strings>"]
}
```

示例中的占位值不能直接运行。两个不同姓名共用邮箱的
上下文不满足该规则；不能只审核其中一行而忽略另一行。既有绑定指向其他 UUID
时也不能借此改绑。原五人 `sync_teacher_identity_supplement` 及其历史重基契约
仅处理单 raw 上下文，明确拒绝新格式；多变体使用普通审核编译与
`sync_teachers` 入口。旧运行账本、来源哈希和计划不得重新签名。

## 旧课程导入创建的无标识教师

`target_legacy_course` 由 [teacher_legacy_course.py](services/teacher_legacy_course.py)
解析。编译器核对原始课程片段及派生记录的哈希，复用历史教师组合解析器，
在目标库唯一定位已有档案。课程里的院系不能证明个人任职。

- 保留原有的履历证据格式。只核实身份时可以使用
  `reviewed_official_identity_continuity_v1`，需有可归属的官方身份依据、
  明确的别名证据（如有）、逐条来源选择器与反向所有权核验。
- `historical_teaching` 必须为 `retained_unverified`。确认身份只授权相应绑定及证据。
  姓名、院系相同不够。其他 UUID 也可能拥有该身份或已有绑定冲突时，停止采用。
- 保存并重新核对目标资料、来源归属和关联状态。不得套用别的库的 UUID、
  重跑历史导入或重新分配授课关系。详见[回归样例](tests/test_teacher_course_identity.py)。

## PostgreSQL identity ownership during application

Teacher profile synchronization and the finite identity supplement require
`READ COMMITTED` when applying a reviewed plan. Before target row locks or the
fresh ownership check, they hold the Teacher, TeacherSourceBinding and
TeacherAppointmentEvidence tables in a fixed order using `SHARE ROW EXCLUSIVE ... NOWAIT`. Existing appointment
observations used to decide repeat/no-op work also remain stable; unrelated
administrator DELETE/UPDATE cannot cross the fresh-read window. This prevents another
connection from adding or changing identifier owners or source bindings between
the final check and commit. A conflicting active writer causes an explicit,
retryable command error; finish that writer and generate a fresh reviewed plan.
Other database errors are not hidden, and an existing repeatable-read snapshot
is rejected rather than silently downgraded.
Target Teacher and existing source-binding row locks also use `NOWAIT` and
`NO KEY UPDATE`. This rejects administrators already holding `FOR UPDATE` rows
before they can form a table/row lock-upgrade cycle. Only PostgreSQL SQLSTATE
`55P03` is translated into the retry message, after the atomic scope rolls back.

Ordinary reads and foreign-key `KEY SHARE` remain compatible. Teacher admin
updates and rating aggregate updates can wait during this directory
transaction; comments, votes and final aggregate values must be covered by real
PostgreSQL concurrency tests. Network collection and parsing remain outside the
write transaction. Dry-runs do not acquire this protection. Lock-hold duration
and request latency for the full fixed-source run need separate measurement;
small concurrency fixtures do not establish production timeout safety or no
effect on active users.

The protection ends at commit or rollback. Later admin changes are possible and
must be reflected in the next target plan; it is not permanent global identifier
uniqueness. Department-only synchronization retains its existing target row and
adoption-evidence locks because it does not scan all Teacher identifier owners.
Course synchronization, historical migrations, schema and matching rules are
unchanged.

## 已有完整审核后的院系更新

普通 `sync_teachers` 的实际运行不属于 `teacher_identity_supplement`。
已经采用完整资料/身份审核后，后续只更新院系时，使用同一个
`rebase_teacher_review` 的 `--departments-only` 模式；原 A→B→C 模式不变。
新模式保留原审核决定及既有历史，只根据真实院系账本改写目标上下文中的院系。
它不会替换 `field_hold`、`field_choice` 或 `identity_reuse`，也不批准新来源。

先固定最终代码。在实际目标数据库上，使用当前完整审核重新编译资料来源，
预览并实际执行一次零变更 `sync_teachers`；保存真实运行 UUID 和编译 manifest。
这个运行必须来自同一代码版本和完整数据库身份，资料、绑定及任职证据写入均为零。
如果仍有预期变化，先通过正常资料流程验收它们，再生成这个零变更检查点。

随后按原有 `prepare_reviewed_teacher_departments` → 院系预览 → 审核具体差异
→ `sync_teacher_departments --apply` 执行部门更新，保存实际发生变化的运行，
并确认提交后缓存处理完成。此时可以运行：

```bash
python manage.py rebase_teacher_review --database default --departments-only \
  --source "$ORIGINAL_SOURCE_MANIFEST" --review "$CURRENT_PORTABLE_REVIEW" \
  --baseline-run "$ZERO_WRITE_PROFILE_RUN" --baseline-manifest "$PROFILE_MANIFEST" \
  --department-run "$APPLIED_DEPARTMENT_RUN" --department-source "$DEPARTMENT_MANIFEST" \
  --output-dir "$NEW_REBASED_INPUT" --json
```

命令只读取业务数据库，并生成新的私有输入目录。它校验原来源、原审核、
真实零变更运行、院系输入和账本、时间顺序、目标身份、代码版本及完整采用状态。
任何补偿或后续院系账本接管都会拒绝，即便目前的院系字符串又与旧 after 相同。
重复院系同步产生的零变更运行不能替代首次发生变化的运行。

只允许修改 `expected_existing_context.department` 和共享标识完整所有者上下文
中的对应院系，其他决定必须完全一致；输出保留先前 `rebase_chain`，追加
`department_rebase_chain`。重新编译的普通教师计划必须零实质变化，且相对于
所选检查点，完整计划内容只能有实际院系变化对应的身份状态差异。若管理员
改动的资料会被旧审核写回，命令拒绝，不代替管理员决定保留或恢复旧值。

PostgreSQL 校验在新的只读、可重复读事务中完成，不接受已有外层事务。
这个快照描述校验时的状态；之后仍应使用新输入在同一目标重新预览，核对零变化，
再通过普通同步入口执行。并发管理员提交不会被读取为半新半旧状态，但可能使
已生成输入失效，正常同步入口必须重新检查漂移。未记入任何审计的管理员修改
若又恢复相同值，现有 schema 无法追溯其经过；不能宣称已证明没有发生过这种操作。

新增代码会改变目录同步 producer。应先固定最终发行，再执行本节检查点和院系运行；
不改写历史账本或重新签署旧计划来适配新版本。资料、院系和课程初始化/更新的职责
不变；本模式没有 schema migration，也不运行旧 `0002`。

### 已有来源绑定可作为显式稳定目标（portable review version 2）

修改教师唯一的旧个人主页时，旧主页标识会随更新消失。经核实已指向同一教师的
来源绑定可作为稳定定位依据：portable review 使用 version 2，并在该教师的每项
`identity_reuse`、`field_choice`、`field_hold` 决定中显式声明
`target_binding_refs`。version 1 出现该字段会拒绝；不声明时不会自动采用绑定。

每个引用准确包含 `namespace`、`relation_key`、`binding_kind`、
`context_digest` 四个自然键；kind 必须为 `profile`，digest 是完整小写 SHA256。
引用只可属于该决定列出的精确来源上下文，全部必须已存在、唯一并指向同一
Teacher。仍须提供完整旧姓名、邮箱、院系守卫；任何仍存在的声明强标识必须由
该教师唯一持有。跨教师、共享强标识、错误来源、缺少引用或核心资料漂移均拒绝。
此功能不能用姓名候选接管无标识教师，也不会自动批准新的来源绑定。

编译时把实际绑定行 ID、owner、证据、创建及更新时间封入数据库专属
`target_binding_state`。portable 不得携带此本地状态。相同 compiled 输入的
每次预览，以及应用事务内重新读取、锁定后构建计划时，都比较这份快照：
改绑、删除重建或修改证据会拒绝。重新 `prepare` 可生成新的 compiled 快照，
但必须生成、审阅新的计划；不能继续使用旧计划。原行锁和三表写入保护仍适用。

非清空的 `field_choice` 可显式提供 `before_value`：编译、预览及应用仅接受
字段仍等于旧值或已等于批准的新值。比较保留 JSON 类型，`false` 不等于 `0`，
列表及 `null` 也不会转换。管理员后来写入第三值时拒绝。历史未声明 before 的
选择继续原有语义；`field_hold` 仍须精确等于保留值，显式 clear 保持原契约。

含 refs 或新非清空 before 守卫的 compiled manifest 使用 version 2，并列出
实际需要的 `required_features`：`review_target_bindings_v1` 和／或
`review_before_value_v1`。新版仅接受数据库绑定、特性声明与实际决定完全相符
的 version 2；旧 loader 会明确拒绝其版本。普通 raw、历史 hold／clear 和无新
守卫的 compiled 输入继续 version 1。未知特性、缺少状态或伪装成 version 1
均拒绝；不要把旧 migration 或历史运行账本重写成新版本。

更新主页时替换该字段原 hold 决定，其他资料保持原决定；所有使用即将消失的
旧 locator 的决定都须显式引用稳定绑定。同一 compiled 输入复跑和从同一
portable 原审核重新编译应为零资料更新，Teacher UUID、姓名、邮箱、院系、
课程关系和其余资料不变。

历史有限 B5 同步及 A→B5→C rebase 只支持原 portable version 1；携带 refs
或冻结状态时会在写入或发布前明确拒绝，不会丢弃守卫后生成旧格式。历史 v1
原本已有的非清空 before 决定完整保留，并由新版编译器转成受控 compiled v2
及类型准确的 old-or-after 守卫；不要为通过旧入口而删除这些原决定。
后续院系更新使用现有 departments-only 流程：同一发行代码下先获得普通同步
零写入运行，再应用真实院系变化，最后从原 portable 审核重编译。该路径在
同一个只读一致性快照中验证原账本、实际院系账本和新 compiled 状态，不修改
历史运行；除已批准的院系守卫外，最终普通同步 payload 应与零写入基线一致。
