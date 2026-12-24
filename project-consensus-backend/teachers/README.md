# Teachers 模块

目录查询、审核同步和评价聚合共用现有的 Teacher UUID。来源行、教师档案和授课组合分别计数。

## 接口和数据结构

[路由](urls.py) · [视图](views.py) · [字段映射](serializers.py) · [前端调用](../../project-consensus-frontend/src/lib/api/teacher.ts)

| 只读接口 | 行为 |
| --- | --- |
| `GET /api/teachers/` | `q` 按姓名或院系做子串筛选。分页结果含 `count`、`next`、`previous`、`results`。 |
| `GET /api/teachers/search-splink/?q=…` | 按[目录检索规则](SEARCH.md)匹配姓名、院系或单个标签。保留原 URL，候选排名不能授权身份绑定。 |
| `GET /api/teachers/{uuid}/` | 使用原始 UUID 查询教师详情。 |
| `GET /api/teachers/{uuid}/courses/` | 返回授课列表，含 `courseId`、`subjectCode`、`title`、`term`、`terms` 和排除本人的 `coTeachers`。按课程代码、主键排序。 |
| `GET /api/teachers/stats/` | 返回 `teachers` 总数，使用[短期缓存](services/teachers_stats.py)。 |

列表和检索默认每页 20 条，`page_size` 上限 100。`ordering` 支持 `name`、`department`、`rating_overall`、`rating_reviews_count` 和 `updated_at`，前缀 `-` 表示倒序。普通列表按姓名排序，专用检索默认按相关性排序。

- [Teacher](models.py) 的 `biography` 是简介。`tags` 与 `languages` 是数组。`avatarUrl` 缺图时可返回姓名首字母。`websiteUrl`、`profileUrl` 与 `scholarsHubUrl` 表示不同链接。
- `orcid`、`scopus` 和 `researchId` 分别返回含 `id` 与 `url` 的对象。两项都缺时返回 `null`。
- [评价聚合](../courses/services/course_aggregates.py)只计算带评分的评价，更新 `rating.overall` 和 `rating.reviewsCount`。无评分时均分为 `null`。目录同步不接管评分或计数。
- 课程和教师通过多对多关系连接。同课程代码的完整教师集合不同，Course 身份不同。`term` 保留单学期兼容值，`terms` 展示开课学期，缺列表时回退到单学期。评价所选学期另存。

## 更新与测试

`0002_import_teachers_from_database` 是历史初始化。`0003_incremental_teacher_sources` 扩展链接字段并引入来源绑定和任职证据。资料、院系与身份审核分别限定可写字段，课程创建的教师也在保护范围内。

- [数据格式、字段授权和并发约束](INCREMENTAL_SYNC.md)
- [模拟迁移手册及测试结果](../../documentations/simulated-migration.md)
- [自动化测试](tests/)覆盖搜索、来源、冲突、历史定位、并发和复跑。发行前检查见[生产合入计划](../../documentations/production-plan.md)。

下文记录历史档案定位所需的证据结构，供审核包维护者查阅。

## 有限历史种子定位（仅绑定，不更新教师资料）

缺少旧邮箱、个人主页和外部人员 ID 的记录不能退化为“姓名＋院系”自动匹配。
`prepare_reviewed_teacher_source` 接受 portable review `version: 3` 的显式
`target_legacy_seed`：它仅在人工核对过完整原任职描述、官方具名卡片与同一官方
资源后，选择仍完整保留旧种子资料的现存教师。资源连续性是这条审核的旁证；
头像没有成为全局强身份标识，也没有使用人脸识别。

便携审核文件的最小新增部分如下（哈希与行号必须填写实际值）：

```json
{
  "version": 3,
  "source_manifest_sha256": "<现代固定来源 manifest 的 SHA-256>",
  "historical_seed_files": [{
    "path": "historical/COMP.json",
    "sha256": "<历史文件完整字节 SHA-256>",
    "records": 5,
    "commit": "<已审核来源的完整 40 位提交>"
  }],
  "decisions": [{
    "action": "identity_reuse",
    "target_legacy_seed": {
      "file": "historical/COMP.json",
      "row": 0,
      "raw_digest": "<原始行规范 JSON 的 SHA-256>",
      "normalizer": "teachers_0002_catalog21_v1",
      "corroborating_identifiers": {},
      "proof": {
        "kind": "reviewed_official_resource_continuity_v1",
        "legacy_resource_url": "<原行完整 photo/avatar_url>",
        "source_resource_url": "<新来源实际 avatar_url>",
        "identity_reason": "<已核验的完整任职机构、职称和官方具名资源对应依据>"
      }
    },
    "expected_existing_context": {"name": "<旧姓名>", "email": "", "department": "<旧院系>"},
    "source_selectors": ["<沿用完整 file/row/source_key/raw_digest/name/department 选择器对象>"],
    "reason": "<本条明确审核理由>",
    "evidence": ["<沿用官方证据对象，至少一项含包内 body_file 与 body_sha256>"]
  }]
}
```

示意中的 `decisions` 还必须包含该目标全部 **22 个 `PROFILE_FIELDS` 的 `field_hold`**；
每项使用同一个 locator、精确来源选择器、实际类型的 `before_value`、
`observed_candidates` 和证据。禁止缺项、改为 `field_choice`、清空字段或混入普通
目标覆盖。不得将 UUID、绝对路径、当前评分或本地数据库名称放入便携定位条件。
`historical_seed_files` 是独立附件，不加入现代 `files` / `total_records`，不再次导入
旧 JSON。提交号仅是已审核来源溯源记录，不能仅靠任意字符串证明历史真实性。

纯映射 `teachers_0002_catalog21_v1` 重现原教师 `0002` 的 21 个目录字段转换；
六个 `rating_*` 默认值、UUID 和时间戳不参与定位。旧 URL 截断只为精确选择旧记录，
不用于写入新链接。当前数据库必须恰有一个完整投影相同的教师；旧强标识须全部为空，
且姓名、院系及资源非空。职称允许原始空字符串，但仍作为 21 项精确投影和 22 项
保留字段中的实际值；预览后被修改同样拒绝旧计划，不填充或推断职称。空职称只放宽
这项资格要求，不批准任何人员；仍须逐人核查完整来源和反向所有者。已知同人另有
UUID（例如 Alfred SIT）的候选继续人工隔离，不借不同院系或图片绕过冲突。
全 22 项当前资料分别保留，不冒称全部来自旧种子。

编译产生目标数据库专用 manifest v2，强制声明
`review_legacy_seed_catalog21_v1`。旧编译器拒绝 portable v3，旧执行器拒绝这一新
feature；不能删除 feature 以兼容旧执行器。历史附件文件、行和哈希、完整目标投影、
全部来源／旁证标识的现有所有者（包括空集合）及全 22 项保留值都会复核。共享资源、
已属于他人的绑定／标识、来源中的不同姓名所有者和重复目标不会被普通审核的冲突
清理规则豁免。编译结果只适用当前目标库；应用时仍需重新生成并审核计划。

应用复用教师同步的 PostgreSQL `READ COMMITTED`、目录表 `SHARE ROW EXCLUSIVE`
锁及事务内新计划复验，避免新教师或新标识所有者穿过核验与写入之间的窗口。
评分变化不使目录计划失效；并发评分写入等待事务结束后保留，评论和课程关系不被
本入口修改。锁只保护这次事务；之后管理员的新改动是新的事实，下次计划必须重新检查。

本模式支持重复调用，但只新增／复用来源绑定、观察和账本。只要批次含历史 seed 定位，
整个批次的 Teacher 更新数必须为零；普通目标资料更新也须另批处理。无历史定位的
普通同步批次保留原来的资料更新语义。旁证外部 ID 只接受规范裸值：ORCID 的分段格式、
无前导零的 Scopus 数字 ID，以及大写字母段-四位数字-四位数字的 ResearcherID；
URL、前缀别名和其他未支持形态必须先核实，不能作为“没有所有者”的另一个 key。
它没有解决所有弱标识记录；课程任教关系桥接不在本模式内。已有绑定不代表普通资料
更新入口已经支持“仅绑定、无强标识”目标：普通 `_resolve_target` 仍要求强标识。
后续资料更新需要另行明确审核和实现，不能伪造邮箱或个人主页绕过这一限制。

验证入口：`teachers.tests.test_teacher_legacy_seed` 与
`teachers.tests.test_teacher_identity_lock`。后者必须在真实 PostgreSQL 独立连接下运行；
SQLite 或仅通过纯映射测试不能证明并发保护。

### Reviewed historical role continuity

`target_legacy_seed` also accepts `reviewed_official_role_continuity_v1`.
This is an explicit, reviewed identity proof using the existing 21-field old
catalogue locator and all 22 typed profile holds. It never writes a Teacher
field, infers departure, merges people, or changes Course/M2M data. Use the
existing prepare/dry-run/reviewed-apply commands; there is no new command.

The proof preserves the complete original `title` and `grade` separately in
`legacy_role_fields`. Each `role_witness` names literal institution and position
fragments, the original fields containing them, and the current owned evidence
fields containing them. A bare rank such as Lecturer is insufficient without a
specific institution/appointment witness. These checks verify a reviewed claim's
integrity, not the truth of a claimed employer or DOM ownership: an independent
content review must still reject neighbouring-person text, generic institutional
labels, stale facts and mistranslations.

`source_contexts` lists every adopted six-key selector, its exact department,
role category and source URL, and its own evidence indices. Each evidence uses
the existing native body/receipt hashes and an explicitly derived single-person
summary with `owned_fields={name,title,grade,desc}` (`name` is a string; other
fields are arrays). English-only names use the unchanged full-token comparison.
An optional complete Chinese name may have no honorific. Explicit English
aliases are allowed only when that same adopted owned entry contains the full
Chinese name; published unit qualifiers are retained as part of the declared
label, never stripped globally. The selected source name must match its own
context's evidence, not borrow an alias from another context.

One locator can adopt several contexts. A secondary bilingual context with a
different current role needs its own complete bilingual person entry and an
explicit affiliation to a directly evidenced anchor context's department. This
does not assert that the two roles are equal. `explained_source_selectors` must
cover the entire published candidate set; guard-only contexts remain unadopted.
Current/attached-old same-name candidates and all identifier/binding owners are
vetoes, not positive matching rules. Full old-population review remains an
external evidence obligation; runtime only has the attached historical files.

Compilation emits `review_legacy_seed_role_v1` in addition to the catalogue
feature. Missing/unknown capabilities fail closed. The old resource and
`reviewed_official_bilingual_role_continuity_v1` contracts, normalizer and state
remain unchanged. Supported historical plan producers and operations are enumerated in
[teacher_sync_contracts.py](services/teacher_sync_contracts.py). An entry for a
teacher plan does not authorize another operation. Preserve applied ledgers.

### Reviewed historical course-file person continuity

Portable review v4 adds `target_legacy_course`; compiled manifest v2 must declare
`review_legacy_course_person_v1`. This finite, independently reviewed mode reuses
`prepare_reviewed_teacher_source` and `sync_teachers`, and never reads the current
Course/M2M graph to select an identity. It does not reproduce or certify the old
fuzzy matcher's UUID assignment. No initializer rerun, new command or schema is
required. Existing v1–v3 reviews and seed21 semantics remain supported.

`historical_course_files` contains a complete-record subset with original row
numbers/digests and an exact parent/subset derivation receipt. The release reviewer
must check the subset against the full frozen parent and retain the reviewed report;
a subset cannot prove its own parent membership. Production needs these fixed
attachments, not the original 202 MB initializer. The frozen old migration's pure
name-set/term helpers are hash-pinned; no importer or database matcher is called.
Future removal/squashing of that module requires an independently verified adapter.

The locator requires a unique exact 25-field old catalogue projection, reviewed own
profile/CV evidence for at least two exact subject/term teaching claims, and all 22
typed profile holds. Defaults are not independent identity evidence. Old LEC or
supportive-name membership must not be called a CV's Tutor role or proof of every
class group. Published and corroborating identifiers, including unowned CV emails,
are rechecked against all current owners. No Teacher field may change anywhere in
a batch containing a historical locator. Ratings and user content are not identity
fields; binding-only adoption does not authorize later profile changes.

Both finite historical modes reject a personal profile already bound to another
Teacher in any context within the same source namespace and profile binding kind.
Shared roster references keep context-specific semantics. Own additional contexts
remain valid on repeat; every compile/plan rechecks foreign owners, including the
fresh plan under the existing PostgreSQL identity-table locks during apply.

Applied fbc41f88… runs have explicit historical reader contracts; their hashes and
ledgers remain unchanged. Unknown producers/keys remain rejected. Old unexecuted
plans must be regenerated with the installed producer. Department-only rebase still
requires its exact current producer; this addition does not broaden that workflow
or register the previously unsupported 98c history. Complete that rebase under its
original release before upgrading and preserve its final portable review.

### Finite reviewed bilingual role continuity

`target_legacy_seed.proof.kind=reviewed_official_bilingual_role_continuity_v1`
adds a separately reviewed alternative to the unchanged resource proof. It requires
an exact old 21-field projection, empty old strong identifiers, all 22 current typed
holds and zero Teacher writes across the batch. Compilation adds the required
`review_legacy_seed_bilingual_role_v1` feature; old readers must reject it.

The proof declares complete English/Chinese name components and a finite Chinese
honorific, reconstructing the old name exactly. It binds the original nonempty raw
`grade` to the English owned entry, one adopted six-key source selector, and explicit
EN/TC evidence indices. Each evidence entry must retain native body and receipt
hashes and declare `previously_verified_owned_DOM_fields_summary`, a single-person
scope, the same owned locator, and exact `name`/`title`/`grade` fields. The compiler
checks these declared facts and their byte provenance; it does not parse live DOM,
translate Chinese or establish that an author accurately identified the person.
Independent content review must reject borrowed neighbouring-card text, false owned
summaries or mistranslation. Hashing an entire page alone cannot authorize adoption.

English-token containment and explicit Chinese-name occurrence are only veto
searches, never a target-selection or global alias rule. All current Teacher names
are checked; another candidate rejects the proof even if 21 fields remain unique.
All modern source matches must equal `explained_source_selectors` exactly. Their
selectors, natural contexts, observation digests, identifiers and permitted binding
owner are frozen and rechecked, including guard-only faculty contexts. Explaining a
context does not adopt it. Existing own bindings remain valid after apply; foreign
owners always reject. Only supplied historical attachments are scanned at runtime;
full old-population research is a separately preserved content-review obligation.

Old `title` takes precedence over `grade` in the unchanged initializer projection.
A missing modern grade is retained as a source defect, not invented as a Teacher
field or silently used to clear/update one. No new command, migration, Course/M2M
operation or lock mechanism is introduced. The existing PostgreSQL identity locks,
reviewed-plan recheck, rollback and cache reporting apply. R5's actually applied
teacher runs have an exact historical reader contract; no R5 department or supplement
contract is inferred. Tests: `teachers.tests.test_teacher_bilingual_seed`.

### Course-created teacher identity without re-certifying historical teaching

The existing `target_legacy_course` also accepts
`proof.kind=reviewed_official_identity_continuity_v1`. Its additional compiled
capability is `review_legacy_course_identity_continuity_v1`; older readers must
reject that capability. The original own-profile/CV mode and its compiled state
remain unchanged. Use the existing prepare/preview/apply commands, not another
initializer, command, migration or per-person exception.

One frozen raw course record can establish the old record's provenance. Its exact
name, offering unit, extraction and unique 25-field target projection remain
mandatory. An offering unit is **not evidence of personal employment**. The new
proof explicitly records `historical_teaching="retained_unverified"`: a successful
identity binding neither validates nor changes historical course/term attribution.
Every selected teacher retains all 22 typed profile fields; UUID, name, email,
department, ratings and Course/M2M records are not updated.

The proof has these exact fields:

- `kind`, `historical_teaching`, `identity_reason`, `derivation_review` (the existing
  full-parent/subset review reference), and optional-content `chinese_name` (use
  `""` when absent).
- `identity_anchor`: `evidence_index`, concrete `institution`, concrete `position`,
  and `role_fields` chosen from `title`, `grade`, `desc`. The owned entry must name
  the old full person and literally contain that institution and position in the
  declared fields. No equality with the course offering unit is required.
- `english_aliases`: a finite list of `{name, evidence_index, field, quote, reason}`.
  Each literal quotation must be present in that person's retained owned field and
  name both the old person and the alias. The reviewer must verify an actual naming
  explanation; two names merely mentioned together do not establish an alias.
  Token presence is a consistency check, not an automatic semantic approval.
- `source_contexts`: one `{selector, observation, owned_evidence_indices}` per
  adopted context. `selector` contains file/row/source_key/raw_digest/name/department;
  `observation` preserves department/role_category/source_url. Each source needs
  its own exact official owned entry, including its own displayed name. Two EN/TC
  entries are allowed only for the same owned slot. Roles and affiliations remain
  their original source facts, including different concurrent appointments.
  A declared Chinese name must appear in at least one used owned name; every
  Chinese occurrence must agree, while English-only official entries remain valid.
- `explained_source_selectors`: the complete modern source candidates for the old
  full name, locally reviewed aliases and Chinese name, including unadopted rows.

Evidence uses the existing reviewed single-person `owned_fields` summary and
body/receipt hashes. A reviewer must inspect the actual owned paragraph/card and
retain exact quotations; free-text `identity_reason`, page hashes or same-name
roster rows alone cannot authorize a proof. All current Teacher candidates and all
published identifiers/contexts are checked. Personal-page and email identifiers in
the used owned evidence are checked even when omitted from manually supplied
corroborating identifiers. Another target or owner rejects the proof; the system
does not pick a canonical UUID or merge historical duplicates.

For example, an official first-person article explicitly explaining a full name
and its everyday form can bridge a middle-name omission. An official personally
attributed teaching biography can support identity while leaving exact course codes
and semesters unverified. These are evidence patterns, not automatic approvals for
named people. Review/compile/apply still recheck the frozen target and all owners,
under existing identity locks, with rollback and repeat semantics unchanged.

R7's exact applied teacher and department contracts are registered for immutable
history readers; supplement support is not inferred. Tests:
`teachers.tests.test_teacher_course_identity` (pure, database and PostgreSQL locks).

Only the official-identity mode also accepts a reviewed personal PDF summary. It
uses `excerpt_kind: previously_verified_owned_PDF_fields_summary`,
`owned_scope: single_person_document`, the same typed `owned_fields`, an explicit
`owner_locator`, ordered positive integer `pdf_pages` (1-based), and a
`personal_page_evidence_index` selecting a retained owned DOM entry. That personal
entry lists the exact PDF URL in `owned_links`; the original HTML must actually
contain its link. URL query order is not normalized. The PDF must retain its
`%PDF-` bytes, body hash, successful native acquisition receipt and matching
packaged receipt. PDF and HTML cannot be substituted for each other.

Pages and summaries are manually verified evidence, not invented DOM excerpts or
automatically proven quotations. Both the document and personal-page names must
be the reviewed full name or an explicitly evidenced local alias. Each adopted
source context still needs its own DOM entry; a CV does not stand in for a roster.
The compiled capability is `review_official_identity_pdf_v1`. The historical
strict-CV path still requires its exact course/term claims, and seed role/bilingual
paths remain DOM-only. PDF identity never certifies historical teaching edges.

## 其他功能提议

- [ ] 增强搜索：支持 `languages` 字段搜索（待定）
- [ ] 添加 django-filter 支持高级筛选
- [ ] 教师对比功能
- [ ] 教师关注功能
- [ ] 批量导入教师功能 (Django Admin)
- [ ] 教师照片上传
- [ ] 教师排行榜
- [ ] 相似教师推荐
