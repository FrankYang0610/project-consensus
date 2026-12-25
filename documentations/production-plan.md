# 教师更新的生产合入计划

本文件供共同负责人审阅。以下生产步骤均待批准和执行。生产库保留现有 UUID、历史课程与用户数据。

## 1. 先确定发布范围

| 谁负责 | 合入前要核对的内容 | 放行依据 |
| --- | --- | --- |
| 代码审查人 | 阅读[安全更新报告](security-update.md)，确认旧客户端兼容、历史内容可见性、图片处理与新增权限。核对实际 diff 和 CI。 | 公开 PR 审批记录、通过的合并树版本 |
| 数据维护人 | 核实私有来源清单、审核决定、未采用记录、目标院系及旧课程创建身份。 | 版本、哈希、批准范围和未决名单的私有回执 |
| 部署维护人 | 核实活动 Web 与 Worker、数据制品、实际迁移记录、备份可恢复性及运行参数。 | 私有候选镜像摘要、隔离恢复对账、回滚和暂停安排 |
| 发布负责人 | 汇总前述结果，确认执行窗口及目标计划复核人。 | 合并 `prod` 前明确放行，教师写入另行批准 |

**当前不能省略的数据审批。** 188 份来源、6,553 行已通过文件和数量校验。原质量记录只覆盖较早的 185 份。`integrity_verified=true` 与 `recorded_release_gate_verified=false` 可以同时成立。逐文件确认新增和变更范围，补齐审批或明确排除后再发布。部分旧证明只有摘录，早期缺少收据哈希的记录只能说明本次冻结时的字节状态。继续隔离未获批准的身份。

## 2. 从公开仓到部署仓

1. 私有数据仓先运行 `python3 -B teacher_refresh/verify_sources.py` 核对冻结来源。核实 `releases/polyu-teacher-updates-2026-12-25.json` 的版本和文件 SHA-256，再提交到私有数据仓 `main`。原始审核、十阶段运行和导出只在私有本地环境进行，见[模拟手册](simulated-migration.md)。
2. 确认私有提交在远端可取后，公开仓 `dev/jimyang` 将 `project-consensus-backend/database` 的 gitlink 指向该提交，连同代码、测试和文档审查后合入 `main`。保持 `.gitmodules` 原样。公开仓不包含数据文件、计划、审核材料或数据库备份。
3. 在独立 deployment 检出核实上下游和提交，私有 `main` 同步已审的公开代码。若合入 `prod` 会冲突或改动其数据目录，从当前 `prod` 建临时发布分支再合入 `main`。保留生产的整个 `project-consensus-backend/database/` 目录和打包规则。解决目录与 gitlink 的冲突后，只将获准的单文件作为普通 Git 文件放入 `project-consensus-backend/catalog_updates/polyu-teacher-updates-2026-12-25.json`。核对构建上下文包含此文件。
4. 审查指向 `prod` 的私有 PR 的实际合并结果。从独立私有回执取得获批文件的 `TEACHER_SHA256`。以下命令从部署仓根目录运行，`PROD_BASE` 指向本次合并前确切的生产提交，`CANDIDATE` 指向拟部署的合并提交。生产分支有更新时重做检查。

```bash
set -eu
DB_DIR=project-consensus-backend/database
UPDATE=project-consensus-backend/catalog_updates/polyu-teacher-updates-2026-12-25.json
test "$(git rev-parse "$PROD_BASE:$DB_DIR")" = "$(git rev-parse "$CANDIDATE:$DB_DIR")"
test "$(git cat-file -t "$CANDIDATE:$DB_DIR")" = tree
test "$(git cat-file -t "$CANDIDATE:$UPDATE")" = blob
FILE_SHA=$(git show "$CANDIDATE:$UPDATE" | python -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())')
test "$FILE_SHA" = "${TEACHER_SHA256:?}"
```

只检查文件路径或大小无法识别 LFS 指针。再核实实际镜像中的文件。原课程、所有学期和已上线的课程教师关系原样保留。本次禁止调用课程同步或重跑课程初始化。

## 3. 查明线上真实状态

在 Railway 分别查看 Web 和 Worker 的部署来源、活动提交、镜像、环境、根目录、Pre-deploy、Start、自动部署和等待 CI 的配置。用受控的 [Railway SSH](https://docs.railway.com/cli/ssh) 进入已确认的活动实例。[`railway run`](https://docs.railway.com/cli/run) 使用本地进程，不能凭该命令推断线上实际代码。

在实际后端目录记录只读结果。保留脱敏回执，勿打印连接串或整份环境变量。

```bash
python -B manage.py --version
python -B manage.py showmigrations teachers courses core --database default
python -B manage.py migrate --plan --database default
python -B manage.py shell -c 'from django.db import connection; print(connection.alias, connection.vendor, connection.get_database_version())'
```

复核 `django_migrations`、约束、索引、迁移文件哈希，记录教师、课程、完整 M2M、评价、回复、点赞和投票规模。活动旧代码只能显示它自身的迁移图。必须再用拟发布代码做一次预检。

| 发现 | 处理 |
| --- | --- |
| 两个历史 `0002` 均已应用，实际结构与记录一致 | 只审查向前计划。已有库更新不需要重新提供旧 seed。 |
| 有业务记录却缺少任一历史导入，或发现未知迁移、重复课程身份 | 暂停升级，保留现场，调查真实历史和约束。禁止删除迁移记录、自动 `--fake` 或回退重导。 |
| 连接到了意外的空库 | 先查服务、环境和数据库别名。不能在生产升级里借机初始化。 |

## 4. 备份与执行窗口

在 Railway 的目标 PostgreSQL 服务上确认近期可恢复的备份和覆盖时点，记录备份标识、恢复权限和恢复时新增用户数据的处理办法。应用版本回滚不会撤销教师写入。生产数据留在受控环境，无需下载到开发机。需要演练恢复时使用平台内的隔离目标，隔离缓存、邮件、任务和外部写入。

设置独立、稳定的 `CATALOG_TARGET_REALM` 标识这套生产库，演练环境使用不同值。审核过的计划同时绑定目标实例、连接、代码及具体差异。安排低流量窗口。同步会锁定教师、来源绑定和任职证据表，相关写入可能等待。三次本地模拟中两段账本内部写入时间合计约 13 至 22 秒，未计入全部校验与加锁时间。实际生产耗时需在目标环境测量。

## 5. 合并与 Railway 发布窗口

**先处理客户端兼容。** 在真实前后端域名核验旧会话、登录、登出、注册、验证码、两种重置链接、标签页切换与连续写入。优先发布兼容 CSRF 的网页和原生客户端，再切换 API。确认旧客户端支持窗口。若前后端共用自动部署触发器，先拆分发布顺序或完成兼容过渡。暂时保留原 Cookie 作用域。

**再确认服务。** 验证 HTTPS、代理对转发头的处理、精确域名和来源、共享缓存、Worker 注册、通知流、媒体域名和访问控制。确认 `DEBUG=false`、`SEED_DEMO_DATA=false`、密钥稳定，前端 API 地址与编辑器许可正确。用获准的测试账户核对邮件、上传、翻译与通知。检查实际镜像的 `python manage.py check --deploy` 和静态资源收集结果。

**结构只执行一次。** 合并前用最终候选代码对真实目标重新执行 `migrate --plan`，从审批单逐项核对 `catalog_preflight --allow-pending`。同时保存最新可恢复备份。仅在计划与演练一致后合并私有 PR。若 Web 已配置迁移，由这一个任务执行，Worker 不再重复执行。以下第一段仅用于没有自动迁移的环境。

```bash
python -B manage.py migrate --noinput --database default
```

无论哪种执行方式，升级后都要核验。

```bash
python -B manage.py migrate --check --database default
python -B manage.py catalog_preflight --database default --json
```

确认新 Web、Worker 都运行预期版本，旧导入未重跑。Django 依据[迁移历史和依赖图](https://docs.djangoproject.com/en/5.2/topics/migrations/)判断待执行操作。生产不临时生成迁移。

### 单独执行教师更新

使用已部署同一版本的后端实例，在后端目录执行。只需要获批的一个 JSON。不要把命令挂在 Web、Worker、常规构建或每次 Pre-deploy 中。先核对目标和版本，再在同一实例、同一会话内操作。计划仅保存在此实例的私有临时目录，实例更换、计划丢失或目标变化都应重新预览。

`TEACHER_SHA256` 是本次会话从私有发行回执取得的**文件**哈希，区别于 JSON 内的内容摘要。请勿从待验文件临时计算后当作批准值。

```bash
set -eu
umask 077
: "${CATALOG_TARGET_REALM:?}" "${TEACHER_SHA256:?}"
RUN_ROOT=$(mktemp -d)
SOURCE=catalog_updates/polyu-teacher-updates-2026-12-25.json
python -B manage.py sync_teacher_release --source "$SOURCE" \
  --database default --expected-sha256 "$TEACHER_SHA256" \
  --dry-run --plan-out "$RUN_ROOT/preview.json" --json
```

核对输出的指纹和数量，在私有环境复核计划中的 UUID、具体字段、院系、清空项和来源归属。预览无变更即可停止。冲突需回到本地核实原因，不得直接编辑计划。只有确认该库上的具体差异符合审批范围后才执行下一段。

```bash
python -B manage.py sync_teacher_release --source "$SOURCE" \
  --database default --expected-sha256 "$TEACHER_SHA256" \
  --apply --apply-plan "$RUN_ROOT/preview.json" --json
```

记录返回的所有 `run_id`，分别对应资料和证据、院系。两者在同一事务内提交，只创建有变化的账本。确认提交后缓存状态成功，再独立复跑预览。预期除 `matched_teachers` 外全部计数为零。

```bash
python -B manage.py sync_teacher_release --source "$SOURCE" \
  --database default --expected-sha256 "$TEACHER_SHA256" --dry-run --json
```

## 6. 验收、暂停与恢复

保存实际提交、镜像、批准的文件哈希、目标标识、计划指纹、各 `run_id`、修改字段、绑定和提交后状态。逐一核对教师列表、详情、搜索、院系、分页、课程中的教师和旧课程反查。按时间和账本区分合法用户写入，不能要求持续营业的整库哈希静止。不得用模拟数量作为强制生产目标。

- **提交之前失败**　核对事务已回滚、该计划无成功账本。解决根因后重新预览，再按新计划重试。
- **状态未知**　先按目标、指纹和运行号核账。若数据库已提交而缓存处理未完成，修复后处理、核对缓存和业务值，不能把命令失败当成整笔回滚。
- **已提交的资料错误**　优先安排审核后的前向修复。需撤销时先做下列字段补偿预览。仅接管仍等于该次写入值且后续未接管的允许字段。院系仅由相应院系账本补偿。检查所有跳过项，不清除绑定、任职证据、授课关系或用户写入。

```bash
python -B manage.py compensate_catalog --database default --run "$RUN_ID" \
  --dry-run --plan-out "$RUN_ROOT/compensation-plan.json" --json
```

- **关联异常或错绑**　停止后续同步，保存快照和账本，单独修复。回退代码时优先保留兼容的新增表和字段。仅在灾难恢复时评估整库恢复，先处理备份后新增的用户数据。
- **完成条件**　目标复跑无实质变化、实际字段及关联差异全部解释、客户端和后台关键路径通过、异常与未确认记录有归档。生产验收由发布负责人签字后单独记录。
