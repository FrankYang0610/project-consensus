# 教师增量同步

已有库在完成向前结构迁移后，只运行 `sync_teacher_release`。它只读一份私有发行 JSON 和目标库，预览时不写业务数据。原始名单、审核决定、证据正文和历史课程样本只在本地生成发行文件时使用。

- [部署预检、预览和应用](../../documentations/production-plan.md#单独执行教师更新)
- [从同一份旧库复现两条路径](../../documentations/simulated-migration.md)
- [接口与字段](README.md) · [回归测试](tests/test_teacher_release.py)

## 一份文件对应一次获批更新

从后端根目录读取发行回执指定的 `database/releases/polyu-teacher-updates-*.json` 单个文件。公开检出通过固定子模块取得，私有部署仓使用同一路径的普通文件。内容格式由 `schema` 指定，`release` 在同一 `namespace` 内标识批次。后续增量使用新的批次名和文件名，保留历史文件。不要按文件名排序批量执行。

[格式和校验](services/teacher_release.py)区分三类哈希。发行回执中的文件 SHA-256 覆盖完整字节，预览和应用都必须通过 `--expected-sha256` 传入。文件内的 `content_sha256` 覆盖其余规范化内容。`source_inventories` 记录本地输入清单的摘要。后两者不能替代独立获批的文件哈希。

| 字段 | 约束 |
| --- | --- |
| `teachers[].identity`、`key` | 原始姓名、邮箱、院系和身份摘要。使用目标库实际 UUID，不传递排练库的主键。 |
| `before`、`after`、`clears` | 仅包括获批变化的字段。两端字段集必须相同，置空必须逐项声明。禁止清空院系。 |
| `origin`、`catalog_guard` | `directory` 需要强标识。`legacy_seed` 和 `legacy_course` 只允许补身份及证据，核对完整资料摘要。 |
| `origin=course_directory` | 课程同步从官方目录创建的空资料档案。校验原创建账本、两次目录记录及独立的个人页证据，只能首次补入主页、职称和头像。纯课表标识不适用。 |
| `owners` | 记录受影响标识的全部原始归属，包括未绑定档案和原先无归属的标识。 |
| `bindings` | 同一命名空间内按来源关系与上下文唯一绑定。`requires_existing` 要求沿用已核对的绑定。`required_observations` 列出必须已有的任职证据摘要。缺失时中止，不重建历史。 |

## 目标库怎样执行

1. 核实迁移记录、结构、数据库别名和独立的 `CATALOG_TARGET_REALM`。旧库不重跑教师或课程 `0002`。已有业务数据却缺导入历史时，先调查历史。
2. [身份解析](services/teacher_release_sync.py)按完全相同的姓名、邮箱和原院系或获批院系查找唯一档案。用更新前的取值重建身份摘要并反查标识归属。弱标识历史档案还要排除竞争姓名。出现歧义、归属漂移或未经批准的字段值就停止，不自动创建或合并教师。
3. 已有值只能是获批旧值或终值。生成待更新资料、院系、绑定和任职记录，写入私有预览计划。核对实际 UUID 和逐字段差异。更换代码、目标、文件或计划后重新预览。
4. 应用在[目录事务](../core/catalog_sync.py)中锁定教师、来源绑定及证据，重算并比对计划。只写获准字段。资料和证据、院系分开记账，在同一事务提交。没有变化的部分不生成运行记录。提交后再处理缓存。
5. 复跑预览时，除匹配数外应全部为零。已应用的批次发生漂移、被补偿或缓存处理未完成时，先查账本。不要反复应用。按[恢复步骤](../../documentations/production-plan.md#6-验收暂停与恢复)处理。

`teacher_updated` 按实际档案去重。`fields_updated` 包含 `departments_updated`。只补来源证据的档案计入 `matched_teachers`。不修改姓名、邮箱、主键、课程、学期、授课关系、评分、计数或用户内容。来源缺席不能说明离职。

## 本地维护与重新导出

[身份规则](services/teacher_identity.py)和[锁定与写入](services/teacher_sync.py)供两条路径共用。[本地匹配](services/teacher_matching.py)处理原始名单和审核决定。[正式导入](services/teacher_release_sync.py)直接核验发行包和当前数据库中的身份与归属。

| 任务 | 本地入口 |
| --- | --- |
| 冻结新名单，核对路径、数量和逐文件哈希 | [prepare_teacher_source](management/commands/prepare_teacher_source.py) |
| 把审核决定解析为当前模拟库的资料及身份计划 | [prepare_reviewed_teacher_source](management/commands/prepare_reviewed_teacher_source.py) → [sync_teachers](management/commands/sync_teachers.py) |
| 根据审核过的任职证据单独更新展示院系 | [prepare_reviewed_teacher_departments](management/commands/prepare_reviewed_teacher_departments.py) → [sync_teacher_departments](management/commands/sync_teacher_departments.py) |
| 将写入前的 `catalog_verify` 快照与实际运行号合成发行文件 | [build_teacher_release](management/commands/build_teacher_release.py) → [导出校验](services/teacher_release_export.py) |

[来源转换](services/teacher_source.py)接受旧数组和带 `teachers` 的对象。清单列出相对路径、SHA-256、每文件记录数和总行数。来源的 `department` 或 `dept_name` 仅表示该条记录所在单位，不能直接覆盖主院系。

- `PROFILE_FIELDS` 列出 22 个可更新的资料字段。文本列表按顺序用换行连接，`tags` 和 `languages` 保持字符串数组，`years_experience` 是可空整数，零是有效值。缺失、空串、空列表和 `null` 默认保留旧值。
- 姓名仅用于提出候选。审核绑定需核实强标识及其所有者，隔离冲突。相同上下文内的不同来源变体分别核对。正式任职、兼任、附属任职及领导职务分别保存依据。
- 历史教师名单和课程导入创建的无标识档案，分别由 `target_legacy_seed` 和 `target_legacy_course` 核对原始记录与官方身份依据。课程只用于定位历史记录。绑定不代表重新核实了授课历史。
- [重新导出](../../documentations/simulated-migration.md#本地导出和从同一旧库重测)时，从本批写入前的快照开始，只选择同一模拟库本批的全部获批运行。导出器核对字段变化链、最终目录、既有绑定和任职证据摘要，只携带本批引用的来源。恢复第二份同状态的旧库，单独运行发行文件，对账资料、来源归属、任职证据和接口。
