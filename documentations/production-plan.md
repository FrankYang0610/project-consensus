# 教师更新的生产合入计划

本文件供共同负责人审阅。当前只交付公开代码分支，下列生产步骤均待批准和执行。生产库保留现有 UUID、历史课程与用户数据。

## 1. 先确定发布范围

| 谁负责 | 合入前要核对的内容 | 放行依据 |
| --- | --- | --- |
| 代码审查人 | 阅读[安全更新报告](security-update.md)，确认旧客户端兼容、历史内容可见性、图片处理与新增权限。核对实际 diff 和 CI。 | 公开 PR 审批记录、通过的合并树版本 |
| 数据维护人 | 核实私有来源清单、审核决定、未采用记录、目标院系及旧课程创建身份。 | 版本、哈希、批准范围和未决名单的私有回执 |
| 部署维护人 | 核实活动 Web 与 Worker、数据制品、实际迁移记录、备份可恢复性及运行参数。 | 私有候选镜像摘要、隔离恢复对账、回滚和暂停安排 |
| 发布负责人 | 汇总前述结果，确认执行窗口及各阶段复核人。 | 合并 `prod` 前明确放行，教师写入另行批准 |

**当前不能省略的数据审批。** 188 份来源、6,553 行已通过文件和数量校验。原质量记录只覆盖较早的 185 份。`integrity_verified=true` 与 `recorded_release_gate_verified=false` 可以同时成立。逐文件确认新增和变更范围，补齐审批或明确排除后再发布。部分旧证明只有摘录，早期缺少收据哈希的记录只能说明本次冻结时的字节状态。继续隔离未获批准的身份。

## 2. 从公开仓到部署仓

1. **公开代码审查。** 本轮目标是 `dev/jimyang`，保留 `ac0408d` 的 gitlink 和原 `.gitmodules`。审查通过后再由负责人创建指向公开 `main` 的 PR。以当时两端的最新 SHA 重新核对文件差异、CI 和拟合并树，不把本地旧候选分支整段推上去。
2. **私有数据单独发布。** 在私有数据仓运行 `python3 -B teacher_refresh/verify_sources.py`，核对审核包与来源清单。独立审批并发布数据提交，验证有权限的干净检出能取得对应对象和完整 LFS 内容。需要更新公开仓指针时，另作只改 gitlink 的提交和审查，等待合入后再同步部署仓。私有教师发行包、计划、原始证据和转储不得进入公开仓。
3. **同步部署仓。** 在独立的 deployment 检出确认公开项目是上游，推送目标是私有代码仓。记录私有 `main`、`prod` 和公开合入 SHA。在私有 `main` 集成已审的公开变更，保留部署仓自己的启动、环境、构建、`.gitattributes` 和数据库目录规则。使用该仓的 LFS 普通文件布局替换上游子模块入口，按批准清单放入 JSON。不要从公开检出覆盖整个私有目录。
4. **核实实际镜像。** 检查 `git ls-files --stage -- project-consensus-backend/database`。部署路径应为实际文件，不能只剩模式 `160000` 的子模块记录。运行 `git lfs ls-files`、`git lfs fsck`，重新检出候选并从构建产物解析 JSON，核对文件哈希、记录数和审核包依赖。教师 JSON 不能替代包含逐条审核的冻结包。
5. **准备私有 PR。** 推送已获批准的私有 `main`，创建 `main → prod` PR。核对真实合并树、Web 和 Worker 镜像、锁文件、历史迁移和当前业务指纹。确认合并是否即触发 Railway 部署。完成以下预检及副本演练以前不合并。

**课程边界。** 历史私有默认课程文件曾有 7,981 条精简记录，公开初始 `ac0408d` 是 21,999 条原始变体，包含原有暑期。旧精简程序曾漏掉跨分块的记录，导致 55 个课程代码与学期组合缺失。先对比当前私有文件哈希及真实库状态。此次保留私有部署现用课程文件和数据库中的课程，禁止重跑精简、替换课程默认文件或执行 `sync_courses`。这项差异留待课程专项处理。7,981 这个文件条数与模拟中教师字段变更数恰好相同，统计对象不同。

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

## 4. 一致性备份与隔离验收

由有权限的维护人制作 PostgreSQL 一致性备份。记录时间、服务端及客户端版本、活动提交、备份 SHA-256。使用受控的 libpq 服务配置，源账号只读且能导出完整数据。恢复账号只能访问新建的隔离数据库。先在平台上核实两个连接实际指向不同实例或库，名称不同本身不足以证明隔离。

```bash
set -eu
umask 077
: "${BACKUP_DIR:?}" "${PRODUCTION_READ_SERVICE:?}" "${ISOLATED_RESTORE_SERVICE:?}"
test "$PRODUCTION_READ_SERVICE" != "$ISOLATED_RESTORE_SERVICE"
mkdir -m 700 "$BACKUP_DIR"
PGSERVICE="$PRODUCTION_READ_SERVICE" pg_dump -Fc -f "$BACKUP_DIR/production.dump"
shasum -a 256 "$BACKUP_DIR/production.dump" >"$BACKUP_DIR/production.sha256"
pg_restore --list "$BACKUP_DIR/production.dump" >"$BACKUP_DIR/contents.txt"
```

检查备份清单后，在隔离环境中执行。禁止在真实库运行恢复命令。演练省略角色与授权，正式灾难恢复另保留角色和权限方案。

```bash
shasum -a 256 -c "$BACKUP_DIR/production.sha256"
test "$(PGSERVICE="$ISOLATED_RESTORE_SERVICE" psql -XAt -v ON_ERROR_STOP=1 \
  -c "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname !~ '^pg_' AND schemaname <> 'information_schema'")" = 0
pg_restore --dbname="service=$ISOLATED_RESTORE_SERVICE" --single-transaction \
  --exit-on-error --no-owner --no-privileges "$BACKUP_DIR/production.dump"
```

- 参见 [pg_dump](https://www.postgresql.org/docs/17/app-pgdump.html) 和 [pg_restore](https://www.postgresql.org/docs/17/app-pgrestore.html)。按实际 PostgreSQL 版本复核工具兼容性。核验恢复后的约束、序列、迁移记录、UUID、授课关系和用户内容。脱敏不能破坏引用关系。
- 隔离缓存、任务队列、用户会话、邮件和外部写入。先运行与生产一致的旧代码建立基线，再切到最终私有候选。为演练和生产各自设置独立且稳定的 `CATALOG_TARGET_REALM`。不得使用模拟目录快照覆盖真实副本。
- 只复用[模拟手册](simulated-migration.md)中的预检、向前升级、逐阶段审核与对账步骤。不要在真实副本执行其中的本地建库、目录恢复或开发重置。确认执行过的阶段及账本，尤其复核末阶段涉及的八个历史课程创建档案。迁移及方案应以实际库为准。
- 演练后检查完整教师、课程及用户数据差异，复核 API 和页面，重复预览应无实质写入。测试中途失败、并发评价和管理员修改。任何未经说明的差异都暂停合并。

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

**教师数据独立执行。** [Railway Pre-deploy](https://docs.railway.com/deployments/pre-deploy-command) 使用独立容器，文件变化不保留且卷未挂载。不要在这里等待人工审核或保存计划。使用有私有持久存储的专用发布任务，每阶段固定目标、端点、代码和审核包，重新生成目标计划，经复核后才应用。严禁复制本地 UUID 计划到生产、在应用启动时同步或一次自动执行全部阶段。

## 6. 验收、暂停与恢复

每阶段保存实际提交、镜像、来源及审核哈希、目标标识、计划指纹、`run_id`、修改字段、绑定和提交后状态。逐一核对教师列表、详情、搜索、院系、分页、课程中的教师和旧课程反查。按时间和账本区分合法用户写入，不能要求持续营业的整库哈希静止。不得用模拟数量作为强制生产目标。

- **提交之前失败**　核对事务已回滚、该计划无成功账本。解决根因后从这个阶段新建计划，不重放前序阶段。
- **状态未知**　先按目标、指纹和运行号核账。若数据库已提交而缓存处理未完成，修复后处理、核对缓存和业务值，不能把命令失败当成整笔回滚。
- **已提交的资料错误**　优先安排审核后的前向修复。需撤销时先做下列字段补偿预览。仅接管仍等于该次写入值且后续未接管的允许字段。院系仅由相应院系账本补偿。检查所有跳过项，不清除绑定、任职证据、授课关系或用户写入。

```bash
python -B manage.py compensate_catalog --database default --run "$RUN_ID" \
  --dry-run --plan-out "$RUN_ROOT/compensation-plan.json" --json
```

- **关联异常或错绑**　停止后续同步，保存快照和账本，单独修复。回退代码时优先保留兼容的新增表和字段。仅在灾难恢复时评估整库恢复，先处理备份后新增的用户数据。
- **完成条件**　目标复跑无实质变化、实际字段及关联差异全部解释、客户端和后台关键路径通过、异常与未确认记录有归档。生产验收由发布负责人签字后单独记录。
