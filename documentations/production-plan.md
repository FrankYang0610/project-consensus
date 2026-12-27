# 教师与课程更新的生产合入计划

从已完成课程 R2 的旧库向前升级，依次验收 R3 补充包、2027 春季教师包、2027 春季课程包。已经验收的步骤查回执即可。课程包沿用相同的子模块与部署目录。勿重跑初始化或回退既有迁移。

## 1. 固定来源

公开仓的 `project-consensus-backend/database` 是子模块。审核通过的公开提交决定数据仓提交。部署仓的同一路径为普通目录，两个分支均保留生产初始化文件，只从被锁定的数据提交提取 `releases/*.json`。原始名单、`teacher_refresh/`、私有证据和数据库快照留在数据维护环境。

在数据仓执行 `python3 -B teacher_refresh/verify_sources.py` 核对历史初始化输入。每次刷新另行冻结新名单和证据，按[本地模拟手册](simulated-migration.md)核对发行包，保留独立 SHA-256 回执。新增发行文件使用新名称，禁止覆盖或删除已发布版本。发行文件用普通 Git，原始课程数据的 LFS 规则保持不变。

## 2. 从公开仓到部署仓

在私有部署仓根目录执行。确认 `origin` 是私有仓，`upstream` 只读取公开仓。`DATA` 指向已取得对应提交的本地数据仓。使用 Python 3.13 和支持 `git merge-tree --write-tree` 的 Git。先保证本地 `main` 干净。

```bash
set -eu
: "${DATA:?}"
TOOL=project-consensus-backend/scripts/prepare_deployment.py
DB=project-consensus-backend/database
git fetch --no-recurse-submodules origin refs/heads/main:refs/remotes/origin/main refs/heads/prod:refs/remotes/origin/prod
git fetch --no-recurse-submodules upstream refs/heads/main:refs/remotes/upstream/main
git switch main
git merge --ff-only origin/main
git log -1 --oneline upstream/main
python3 "$TOOL" --data "$DATA"
git diff --cached --stat
git diff --cached --exit-code origin/prod -- "$DB" ":(exclude)$DB/releases"
```

[同步工具](../project-consensus-backend/scripts/prepare_deployment.py)只准备工作区和暂存区，保留上游历史，不自动提交或推送。先核对公开提交、数据指针、发行哈希和暂存差异。部署工具、对应测试、本文和教师增量说明由下游维护。上游同时修改这些文件或下游业务代码发生分歧时，先核对差异。提示 `Already synchronized` 时结束。首次转换会把原生产目录加入 `main`，上面的最后一项检查必须没有输出。纯指针更新即使没有文件差异，也需要提交已准备的合并以记录上游版本。

```bash
git commit -m "release: sync upstream and pinned catalog releases"
python3 "$TOOL" --data "$DATA" --verify HEAD
git push --recurse-submodules=no origin HEAD:refs/heads/main
```

仅推送私有 `main`。确认 CI、Vercel 生产提交和旧 API 兼容性后，直接开 `main → prod` PR。核对 GitHub 的实际合并树。将 PR 编号赋给 `PR`，合并前若分支移动则重新取回并复核。保留合并历史，不反向合并或强推。

```bash
git fetch --no-recurse-submodules origin "refs/pull/${PR:?}/merge"
test "$(git rev-parse 'FETCH_HEAD^{tree}')" = "$(git rev-parse 'HEAD^{tree}')"
```

## 3. 查明线上真实状态

合并前在 Railway 核对 Web 和 Worker 的活动提交、分支、根目录、监听路径、自动部署、Pre-deploy 和 Start。用实际实例的 [Railway SSH](https://docs.railway.com/cli/ssh) 检查当前库，再从候选版本检查新增迁移。不要从开发机下载生产数据或在生产执行本地重置脚本。

```bash
python -B manage.py --version
python -B manage.py showmigrations teachers courses core --database default
python -B manage.py migrate --plan --database default
```

两个历史 `0002` 应已应用。若有未记录的旧导入、意外空库、重复课程身份或未知变更，暂停排查。不要回退、重导、使用 `--fake` 或临时生成迁移。使用候选代码对同一目标预检。下方列出从教师更新前的旧库开始可能需要的五项。只批准实际未执行且已经核对的项目。已完成 R2 的库只应剩下 `courses.0004_course_offering_aliases` 或没有待执行迁移。

```bash
python -B manage.py catalog_preflight --json \
  --allow-pending core.0002_catalog_sync \
  --allow-pending core.0003_catalog_database_identity \
  --allow-pending teachers.0003_incremental_teacher_sources \
  --allow-pending courses.0003_allow_level_zero \
  --allow-pending courses.0004_course_offering_aliases
```

## 4. 备份与执行窗口

在 Railway 内确认 PostgreSQL 备份的恢复能力和覆盖时间，记录备份标识、权限及回退时新增用户内容的保留方式。生产配置独立且稳定的 `CATALOG_TARGET_REALM`，演练环境不得复用。在低流量窗口执行，教师目录写入会持锁。生产数量以目标库预览为准。

## 5. 合并与 Railway 发布

核对[安全更新](security-update.md)、登录和 CSRF、邮件、上传、缓存、Worker、HTTPS 及 `check --deploy`，确认 `DEBUG=false`、`SEED_DEMO_DATA=false`，再批准合入 `prod`。由单个发布任务执行 `python -B manage.py migrate --noinput --database default`，已配置 Pre-deploy 时勿重复执行。确认 Web 与 Worker 版本、`migrate --check` 和 `catalog_preflight --json` 均正确。

### 从已完成的 R2 向前更新课程

核对 R2 的历史修正和六个学期回执，确认所有运行均已提交、缓存处理成功、历史修正没有跳过。结构迁移只增加可空的课程引用和约束。等 Web 与 Worker 都支持旧链接后，按[课程补充包步骤](../project-consensus-backend/courses/README.md#r3-supplement)单独执行历史修正和三个学期更新。无需重新执行教师更新、R2 或初始化。

核对旧链接跳转、有效课程数与保存的课程 UUID 总数。若任一端出现评价、投票、摘要、培养计划或受保护链接，停止该批，重新审核。补充包写入后应保持能识别旧链接的读取版本，回退到更早代码会再次显示重复课程。

### 单独执行教师更新

2027 春季教师包按已完成的旧教师更新、课程 R2 和 R3 验收。先检查这三批的运行及缓存回执。在当前教师包验收后，用这次的目录生成后续课程包。旧课程包内的身份键包含当时的院系，转系后重放可能被拒绝。保留旧账本，不要修改旧包、手工改回院系或放宽匹配条件。

进入同一后端实例的 `project-consensus-backend/`。从独立回执取得单个文件名 `TEACHER_RELEASE` 和文件摘要 `TEACHER_SHA256`，在本次维护终端设置。先预览，获准后单独应用。禁止挂到构建、Web 或 Worker 启动。教师更新期间不要执行课程同步。

```bash
set -eu
umask 077
: "${CATALOG_TARGET_REALM:?}" "${TEACHER_SHA256:?}"
RUN_ROOT=$(mktemp -d)
SOURCE="database/releases/${TEACHER_RELEASE:?}"
teacher_sync() {
  python -B manage.py sync_teacher_release --database default \
    --source "$SOURCE" --expected-sha256 "$TEACHER_SHA256" --json "$@"
}
teacher_sync --dry-run --plan-out "$RUN_ROOT/preview.json"
```

核对来源、目标身份、院系、字段变化和清空项。存在冲突时暂停，禁止改写预览文件或套用本地计划。预览无变化时无需应用。

```bash
teacher_sync --apply --apply-plan "$RUN_ROOT/preview.json"
teacher_sync --dry-run
```

### 单独执行春季课程更新

先核对教师资料、院系和运行回执，确认教师阶段的课程、授课关系和评价均未改变。再按[春季课程步骤](../project-consensus-backend/courses/README.md#spring-2027)使用 `database/releases/polyu-course-updates-2027-spring.json`。本包只同步 `20262`，原始记录数为 6,839。无需执行历史修正。

在目标库重新预览，分别检查复用教师、新增目录档案、仅有课表标识的档案和暂缓组合。按完整教师集合核对课程及旧 UUID。仅使用该计划批准的三项数量执行。原有评价和评分继续属于原课程。部分组合暂缓时只更新已批准组合，整个课号暂缓时不追加本学期。

## 6. 验收、暂停与恢复

保存版本、哈希、计划指纹、运行号与缓存后处理状态。每一阶段验收后立即复跑本阶段预览，确认更新、创建和新增证据均为零。对账教师、院系、搜索、分页、课程嵌套教师和用户内容。课程阶段检查续开课只追加一次学期，单学期兼容字段、原授课关系和原评价学期保持不变。新组合须有独立 UUID，核对全站课程、教师和投票聚合。

若执行中断，先查事务和账本。未提交时重新预览。已提交但缓存刷新失败时修复缓存。资料错误优先前向修正，必要时按运行号预览字段补偿，仅恢复仍由该运行拥有的值。

```bash
python -B manage.py compensate_catalog --database default --run "${RUN_ID:?}" \
  --dry-run --plan-out "$RUN_ROOT/compensation-plan.json" --json
```

绑定或授课关系异常需单独调查。回滚应用不会撤销数据库写入，整库恢复仅用于灾难恢复。
