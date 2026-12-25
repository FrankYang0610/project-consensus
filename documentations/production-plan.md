# 教师更新的生产合入计划

本文件供共同负责人审阅。以下生产步骤均待批准和执行。生产库保留现有 UUID、历史课程与用户数据。

## 1. 先确定发布范围

| 谁负责 | 合入前要核对的内容 | 放行依据 |
| --- | --- | --- |
| 代码审查人 | 阅读[安全更新报告](security-update.md)，确认旧客户端兼容、历史内容可见性、图片处理与新增权限。核对实际 diff 和 CI。 | 公开 PR 审批记录、通过的合并树版本 |
| 数据维护人 | 核实私有来源清单、审核决定、未采用记录、目标院系及旧课程创建身份。 | 版本、哈希、批准范围和未决名单的私有回执 |
| 部署维护人 | 核实活动 Web 与 Worker、数据制品、实际迁移记录、备份可恢复性及运行参数。 | 私有候选镜像摘要、隔离恢复对账、回滚和暂停安排 |
| 发布负责人 | 汇总前述结果，确认执行窗口及目标计划复核人。 | 分别批准部署仓 `main` 和 `prod` 的发布，教师写入另行批准 |

**当前不能省略的数据审批。** 188 份来源、6,553 行已通过文件和数量校验。原质量记录只覆盖较早的 185 份。`integrity_verified=true` 与 `recorded_release_gate_verified=false` 可以同时成立。逐文件确认新增和变更范围，补齐审批或明确排除后再发布。部分旧证明只有摘录，早期缺少收据哈希的记录只能说明本次冻结时的字节状态。继续隔离未获批准的身份。

## 2. 从公开仓到部署仓

| 仓库和分支 | 发布职责 | `project-consensus-backend/` 下的数据 |
| --- | --- | --- |
| 公开仓 `main` | 审查并固定代码版本 | `database` 是私有数据仓的 Git 指针 |
| 部署仓 `main` | Vercel 前端生产发布 | 只同步代码，移除指针，不带 `database/` 和 `catalog_updates/` |
| 部署仓 `prod` | Railway 后端生产发布 | 保留整棵原有 `database/`，另在 `catalog_updates/` 增加获准的普通 JSON |

两个生产入口分别审批。建议对两个分支都配置[保护规则](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)，要求 PR 审查和 CI，禁止强推。前端能先验证旧 API，后端可在备份和迁移窗口就绪后发布。

[Vercel 的子模块支持](https://vercel.com/docs/builds/build-features#git-submodules)要求公开 HTTP 访问，Railway 构建也不依赖私有子模块或 LFS 下载。两个部署分支沿用 `prod` 的空 `.gitmodules`。首次转换只在前端候选里移除 Git 指针，避免把指针与生产同名目录合并。

**发布前**核对 Vercel 生产分支、[前端根目录和目录外文件访问](https://vercel.com/docs/monorepos/monorepo-faq)，限制后端候选的[预览部署](https://vercel.com/docs/project-configuration/git-configuration)。分支共用仓库权限和历史。核实 Railway Web 和 Worker 的[部署分支、等待 CI 设置](https://docs.railway.com/deployments/github-autodeploys)及[根目录和监听路径](https://docs.railway.com/deployments/monorepo)，覆盖后端代码与发行文件。仅改监听路径无法控制同一次提交里两个服务的放行顺序。

### 固定来源和远端

1. 在私有数据仓运行 `python3 -B teacher_refresh/verify_sources.py`。按[模拟手册](simulated-migration.md)在本地审核、导出、验收，记录 `releases/polyu-teacher-updates-2026-12-25.json` 的文件 SHA-256。确认数据提交可从私有远端取得。大文件可在来源仓使用 LFS。发行 JSON 按普通文件提交。
2. 公开仓 `dev/jimyang` 只提交代码、测试、文档及数据指针，经 PR 合入公开 `main`。私有数据、证据与计划不进入公开仓。确认合并版本包含 `sync_teacher_release`。
3. 在独立部署仓核实 `origin` 的读写地址均为私有部署仓，`upstream` 为公开仓。下文 `PUBLIC` 指向审核后的公开代码根目录，`DEPLOY` 指向部署仓根目录。两者均用绝对路径。使用完整 Git 历史和 Python 3.13。

```bash
set -eu
umask 077
TOOL="${PUBLIC:?}/project-consensus-backend/scripts/prepare_deployment.py"
RUN=$(mktemp -d)
refresh_refs() {
  git -C "${DEPLOY:?}" fetch --no-recurse-submodules origin \
    refs/heads/main:refs/remotes/origin/main refs/heads/prod:refs/remotes/origin/prod
  git -C "$DEPLOY" fetch --no-recurse-submodules upstream refs/heads/main:refs/remotes/upstream/main
}
refresh_refs
git -C "$DEPLOY" log -1 --oneline upstream/main
```

[准备工具](../project-consensus-backend/scripts/prepare_deployment.py)只读取已获取的远端引用，在新工作目录里创建 `review/<目标>-<目录名>` 分支并暂存候选。工具不提交、不推送、不发布。以下命令分阶段运行，每次用新目录名。检查输出中的基准、来源、数据提交和目录哈希，遇到其他冲突或独有代码先核实，禁止整树覆盖。

### 第一次审批与 Vercel

```bash
WEB="$RUN/web-$(basename "$RUN")"
python3 "$TOOL" main --repo "$DEPLOY" --worktree "$WEB"
git -C "$WEB" diff --cached --stat
```

核对所有改动后再提交。重新获取引用，验证失败时先查分支变化。

```bash
git -C "$WEB" commit -m "release: sync reviewed code for Vercel"
refresh_refs
python3 "$TOOL" main --repo "$DEPLOY" --verify "$(git -C "$WEB" rev-parse HEAD)"
```

仅向私有 `origin` 推送工具列出的 `review/main-*` 分支，提交指向私有 `main` 的 PR。两次私有 PR 均选择 [Create a merge commit](https://docs.github.com/en/pull-requests/reference/pull-request-merges)，避免 squash 或 rebase 改写合并历史。工具通过共同祖先定位前端已采用的公开版本，即使此时公开 `main` 已经前进。若仅更新数据指针，前端最终文件可能完全相同，仍要保留合并历史。按下文核对 PR 合并树后再批准。确认 Vercel 实际生产提交、域名和旧 API 兼容性，再开始第二步。

### 第二次审批与 Railway

`TEACHER_RELEASE` 指向本地私有数据仓 `releases/` 下的获准文件，`TEACHER_SHA256` 来自独立私有回执。仅发布代码时从下列函数中移除 `--teacher-release` 和 `--expected-sha256` 两个参数及其值，并跳过教师写入。

```bash
refresh_refs
API="$RUN/api-$(basename "$RUN")"
prepare_api() {
  python3 "$TOOL" prod --repo "$DEPLOY" "$@" \
    --teacher-release "${TEACHER_RELEASE:?}" --expected-sha256 "${TEACHER_SHA256:?}"
}
prepare_api --worktree "$API"
git -C "$API" diff --cached --stat
git -C "$API" diff --cached --exit-code -- project-consensus-backend/database
```

核对候选代码和新增文件。工具校验数据提交内的文件、批准的文件哈希及实际 Git 内容，拒绝覆盖既有发行文件或写入 LFS 指针。同步命令负责完整内容校验及目标库预览。

```bash
git -C "$API" commit -m "release: prepare approved Railway deployment"
refresh_refs
prepare_api --verify "$(git -C "$API" rev-parse HEAD)"
```

仅推送 `review/prod-*` 到私有 `origin`，提交指向 `prod` 的 PR。合并前完成第 3 至 5 节的检查和审批。核实实际镜像中的 JSON 哈希与回执一致。禁止反向合并 `prod` 到 `main`，禁止将私有部署分支推回公开仓。课程、学期及授课关系原样保留，不运行课程同步或重跑初始化。

### 两次 PR 都要核验的合并结果

在对应候选检出中执行 `git push origin HEAD` 前，确认当前分支名是工具输出的 `review/...` 且推送目标为私有部署仓。PR 审查时以私有 PR 编号和已核验的候选目录调用下列函数。目标或来源变化、缺少合并引用、目录哈希不同或 CI 未通过时暂停，重新准备并审核。

```bash
verify_pr() {
  refresh_refs
  git -C "$DEPLOY" fetch --no-recurse-submodules --no-tags origin "refs/pull/${1:?}/merge"
  test "$(git -C "$DEPLOY" rev-parse 'FETCH_HEAD^{tree}')" = "$(git -C "${2:?}" rev-parse 'HEAD^{tree}')"
  if test "$2" = "$WEB"; then
    python3 "$TOOL" main --repo "$DEPLOY" --verify FETCH_HEAD
  else
    prepare_api --verify FETCH_HEAD
  fi
}
# 前端审批前运行 verify_pr "$WEB_PR" "$WEB"
# 后端审批前运行 verify_pr "$API_PR" "$API"
```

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

**先处理客户端兼容。** 在真实前后端域名核验旧会话、登录、登出、注册、验证码、两种重置链接、标签页切换与连续写入。优先发布兼容 CSRF 的网页和原生客户端，再切换 API。确认旧客户端支持窗口。记录 Vercel 的生产部署和上一可用版本，保留独立回退能力。暂时保留原 Cookie 作用域。

**再确认服务。** 验证 HTTPS、代理对转发头的处理、精确域名和来源、共享缓存、Worker 注册、通知流、媒体域名和访问控制。确认 `DEBUG=false`、`SEED_DEMO_DATA=false`、密钥稳定，前端 API 地址与编辑器许可正确。用获准的测试账户核对邮件、上传、翻译与通知。检查实际镜像的 `python manage.py check --deploy` 和静态资源收集结果。

**结构只执行一次。** 合并前用最终候选代码对真实目标重新执行 `migrate --plan`，从审批单逐项核对 `catalog_preflight --allow-pending`。同时保存最新可恢复备份。仅在计划与演练一致后合并指向 `prod` 的私有 PR。若 Web 已配置迁移，由这一个任务执行，Worker 不再重复执行。以下第一段仅用于没有自动迁移的环境。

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
