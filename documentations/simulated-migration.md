# 教师模拟迁移手册与测试结果

公开检出可以直接验证应用和空库迁移。复现已有教师 UUID、旧授课关系以及十阶段审核，需要另行取得已批准的私有目录基线和冻结教师包。

已有单文件的维护者只需恢复模拟旧库、向前迁移、在该库生成计划和核对结果。完整十阶段仅用于本地审核、重建发行文件和等价性测试。正式升级条件见[生产合入计划](production-plan.md)。

如已完成教师同步，需要演练后续课程批次，请使用[课程增量同步手册](../project-consensus-backend/courses/README.md#incremental-course-synchronization)。

## 后续教师批次

1. 固定本批输入和文件摘要。恢复两份已完成前序批次的本地快照，保留来源绑定、任职证据和课程创建账本。2027 春季教师包使用课程 R3 完成后的快照。下文的十阶段和旧样本统计仅供复现首批更新。
2. 在第一份库保存 `catalog_verify` 基线，依次核对并应用获批资料和院系计划。用 `build_teacher_release` 指定这份基线和本批运行号，输出新文件。首批的原始审核材料不参与目标库的更新。
3. 第二份库只用新文件，按[部署手册](production-plan.md#单独执行教师更新)重新预览、核对并应用。比对资料、课程、用户数据、绑定和每条任职证据的内容。两条路径的运行号、操作时间及来源文件摘要会不同。再次预览应无实质写入。
4. 独立重建的测试库可能使用不同 UUID。按原始身份核对结果并验证受保护关系仍指向各库原有 UUID。更换数据库必须重新生成计划。

## 1. 公开检出的检查方法

使用没有本地 `.env`、没有拉取子模块的临时检出。以下是 Bash 示例。先确认 Docker 指向本机，端口空闲，使用全新的 Compose 项目。项目的 [CI](../.github/workflows/ci.yml) 给出了镜像、版本和各项检查。示例的数据库口令只对应项目提供的本地 Compose 服务。

在 `project-consensus-backend` 目录，激活 Python 3.13 虚拟环境后安装依赖。

```bash
python -m pip install --require-hashes --only-binary :all: -r requirements.txt
python -m pip check
```

同一终端中配置临时服务。`appdb` 用于空库检查，Django 测试库和后续可选的固定基线库都与它分开。

```bash
set -eu
umask 077
test ! -e .env
RUN_ROOT=$(python -c 'from pathlib import Path; from tempfile import mkdtemp; print(Path(mkdtemp(prefix="catalog-review-")).resolve())')
export COMPOSE_PROJECT_NAME="catalogreview$(python -c 'import secrets; print(secrets.token_hex(5))')"
export LOCAL_POSTGRES_CONTAINER="${COMPOSE_PROJECT_NAME}_db"
export LOCAL_REDIS_CONTAINER="${COMPOSE_PROJECT_NAME}_redis"
export LOCAL_POSTGRES_PORT=15498 LOCAL_REDIS_PORT=16498
export CATALOG_TARGET_REALM="$COMPOSE_PROJECT_NAME:empty"
export CATALOG_TEST_DATABASE="test_$COMPOSE_PROJECT_NAME"
export DEBUG=true SEED_DEMO_DATA=false EMAIL_ENABLED=false
export ALLOWED_HOSTS=localhost,127.0.0.1
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(64))')"
export DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:$LOCAL_POSTGRES_PORT/appdb"
export CACHE_URL="redis://:redis_secure_password@127.0.0.1:$LOCAL_REDIS_PORT/2"
export CELERY_BROKER_URL="redis://:redis_secure_password@127.0.0.1:$LOCAL_REDIS_PORT/0"
export R2_ACCOUNT_ID=ci R2_BUCKET_NAME=ci R2_ACCESS_KEY_ID=ci
export R2_SECRET_ACCESS_KEY=ci R2_PUBLIC_DOMAIN=images.example.net
docker compose up -d --wait db redis
docker compose ps
```

确认容器和端口均为上述独立实例后执行。模拟部署检查只对该命令开启对应安全选项，不能据此在真实域名直接启用 HSTS 预加载。

```bash
DEBUG=false SECURE_HSTS_SECONDS=31536000 SECURE_HSTS_INCLUDE_SUBDOMAINS=true \
  SECURE_HSTS_PRELOAD=true python manage.py check --deploy --fail-level WARNING
python manage.py collectstatic --noinput
python manage.py makemigrations --check --dry-run
python manage.py migrate --plan --database default
python manage.py migrate --noinput --database default
python manage.py migrate --check --database default
python manage.py test --settings=config.catalog_test_settings --noinput --verbosity 2
python -m unittest discover -s scripts/tests -v
```

`config.catalog_test_settings` 在一次性单元测试库中隔离两个历史导入。上面的普通 `migrate` 独立走完整迁移链，缺少私有 JSON 时不产生完整目录。**空库通过不能证明旧数据已正确导入。**

在另一个终端进入 `project-consensus-frontend`，使用 Node.js 26。

```bash
export NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_API_BASE_URL=https://api.example.com
npm ci --ignore-scripts --no-audit --no-fund
npm run typecheck
npm run lint
npm test
npm run build
```

## 2. 固定旧库模拟的准备工作

仅限持有私有材料的维护者。继续使用第 1 节的后端终端，旧库与空库分开。`APPROVED_ASSET` 是只含目录和迁移历史的基线目录。若只测试单文件，跳过下方 `RELEASE_ARCHIVE` 解包。完成本节的恢复、向前迁移与基线保存后，直接进入[单文件验证](#单文件验证)。仅重建参考结果时才需要完整的冻结审核包。使用绝对路径并核实材料 SHA-256。

| 材料 | 复现实验使用的标识 |
| --- | --- |
| 目录基线的 `manifest.json` | `8a5a3faa64c90e0d63f5996e887f1fcde6df11e4aa55fb7faade7536dda51e9f` |
| `teacher-release-20261101.tar.gz` | `e4d1e74907b0029110e03dc4a9c77139e3fc39e781f68c659bf401ea62220e30` |
| 188 份来源的独立清单 | `abf82e2d19b6902074b9f37dabeac5ad3df3cccd2304ed79ffb0651ca47f8125` |
| `ac0408d` 历史课程 JSON，含原有暑期学期 | `2bf379bac9368565eda3ce16d43a9f9f06aad5e57f2449a9943dff3ad78b360e` |
| 本次清理后的业务代码指纹 | `fd58fb5a912648d5bcfcde32bd90c76b3f54ef36446247e446d89c1f1079503e` |

表中指纹仅用于复核当时的测试版本。图片处理和课程评价代码也参与指纹计算。更换代码后，请在目标库重新生成并审核同步计划，保留历史运行记录。

若想单独比较旧 JSON 初始化，参见[后端说明](../project-consensus-backend/README.md#choose-the-catalog-initialization-path)。不要对已应用的库重复执行 `0002`。教师包内的历史代码仅用于溯源，实际命令始终在新应用的 `manage.py` 目录执行。

```bash
: "${APPROVED_ASSET:?}" "${RELEASE_ARCHIVE:?}"
RELEASE_WORK="$RUN_ROOT/frozen"
mkdir -m 700 "$RELEASE_WORK"
python -B - "$RELEASE_ARCHIVE" <<'PY'
from hashlib import file_digest
import sys
with open(sys.argv[1], "rb") as stream:
    actual = file_digest(stream, "sha256").hexdigest()
if actual != "e4d1e74907b0029110e03dc4a9c77139e3fc39e781f68c659bf401ea62220e30":
    raise SystemExit("Unexpected release archive")
PY
python -B -m tarfile --filter data -e "$RELEASE_ARCHIVE" "$RELEASE_WORK"
VERIFY="$RELEASE_WORK/teacher-release/verify_release.py"
python -B "$VERIFY"
python -B manage.py shell -c 'from core.catalog_sync import code_version; print(code_version())'
```

### 恢复到空的本地目标

保持 `RUN_ROOT` 私有并使用实际路径。macOS 的 `/var` 或 `/tmp` 可能是符号链接，恢复脚本会拒绝含符号链接的回执路径。创建新的本地数据库，给该库独立的固定 `CATALOG_TARGET_REALM`。只在 `--validate-only` 确认目标为空、版本和归档目录均匹配后继续。

```bash
TARGET_DB="legacy_$COMPOSE_PROJECT_NAME"
export CATALOG_TARGET_REALM="$COMPOSE_PROJECT_NAME:legacy"
docker exec "$LOCAL_POSTGRES_CONTAINER" createdb -U postgres "$TARGET_DB"
export DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:$LOCAL_POSTGRES_PORT/$TARGET_DB"
restore_args=(--docker-container "$LOCAL_POSTGRES_CONTAINER" --username postgres
  --target-database "$TARGET_DB" --realm "$CATALOG_TARGET_REALM" --asset "$APPROVED_ASSET"
  --expected-manifest-sha256 8a5a3faa64c90e0d63f5996e887f1fcde6df11e4aa55fb7faade7536dda51e9f)
python scripts/restore_catalog_bootstrap.py "${restore_args[@]}" \
  --receipt-directory "$RUN_ROOT/validation" --validate-only
```

```bash
python scripts/restore_catalog_bootstrap.py "${restore_args[@]}" \
  --receipt-directory "$RUN_ROOT/restoration" --apply
python manage.py showmigrations teachers courses core --database default
python manage.py migrate --plan --database default
```

该基线含 47 条迁移记录。要求 `teachers.0002_import_teachers_from_database` 和 `courses.0002_import_courses_from_database` 已应用。以下白名单适用于该基线升级到当前代码。`courses.0003_allow_level_zero` 登记等级选项，`courses.0004_course_offering_aliases` 新增旧课程指向有效课程的可空引用。发现额外迁移、缺失历史、重复身份或数据库指向不符时停止。

课程演练应恢复已核准的旧库快照，或恢复已核对完的 R2 快照。原始变体文件与旧部署的合并文件具有不同的分组。旧课程导入还会对同名候选取前 50 条并按评分选择教师，未固定候选顺序。空库跑完 `0002` 只能验证初始化链，不能保证得到同一批历史教师身份。若 R2 预览报告缺人或冲突，保留诊断，切换到已验证基线，不手工补人或放宽身份条件。

```bash
python manage.py catalog_preflight --database default --json \
  --allow-pending core.0002_catalog_sync \
  --allow-pending core.0003_catalog_database_identity \
  --allow-pending teachers.0003_incremental_teacher_sources \
  --allow-pending courses.0003_allow_level_zero \
  --allow-pending courses.0004_course_offering_aliases
python manage.py migrate --noinput --database default
python manage.py migrate --check --database default
python manage.py catalog_preflight --database default --json
```

### 保存写入前的 SQL 与 HTTP 基线

选择空闲端口。启动只服务本机的后端，确认日志、健康检查及数据库目标。服务和管理命令共用同一份环境。输出、UUID 和计划不进 Git。

```bash
API_BASE=http://127.0.0.1:18098/api/
python manage.py runserver 127.0.0.1:18098 --noreload >"$RUN_ROOT/server.log" 2>&1 &
API_PID=$!
```

```bash
curl -fsS "${API_BASE}health/"
python manage.py catalog_verify --stage teachers --database default \
  --api-base "$API_BASE" --snapshot-out "$RUN_ROOT/before.json" --json \
  >"$RUN_ROOT/before-api.json"
```

## 3. 本地参考流程与单文件对照

### 本地生成发行文件的十阶段流程

从只有旧导入的基线开始，严格按表中顺序执行。每次只编译下一步。生产数据量和 UUID 不能按此表预填。表中是此前每个有效模拟库的实测变化，破折号表示该阶段没有写入这类对象。

| 阶段 | 写入领域 | 字段变更 | 新绑定 | 新观察 |
| --- | --- | ---: | ---: | ---: |
| `profile_A` | 资料及身份 | 7,574 | 2,863 | 2,867 |
| `departments382` | 主院系 | 382 | — | — |
| `departments11` | 主院系 | 11 | — | — |
| `identity21` | 身份 | 0 | 21 | 21 |
| `departments4` | 主院系 | 4 | — | — |
| `identity2` | 身份 | 0 | 2 | 2 |
| `departments2` | 主院系 | 2 | — | — |
| `profiles6` | 资料 | 6 | 0 | 0 |
| `office2` | 办公室 | 2 | 0 | 0 |
| `final_identity` | 身份 | 0 | 86 | 86 |
| 合计 | | **7,981** | **2,972** | **2,976** |

禁止启动 `sync_courses`。最后一步用包内 47 条历史课程记录辅助定位，保留原有授课关系，不能据此证明每条历史授课记录属实。

**生成指令。** 每阶段替换 `STAGE`。目录必须尚不存在。`verify_release.py` 只打印命令，不直接写入数据库。

```bash
STAGE=profile_A
OUT="$RUN_ROOT/$STAGE"
python -B "$VERIFY" --commands "$STAGE" --run-dir "$OUT" --database default
```

1. 审阅并在实际应用目录逐条执行打印的 `catalog_preflight`、`prepare_reviewed_teacher_source` 或 `prepare_reviewed_teacher_departments`、相应 `--dry-run --plan-out`。忽略打印出的旧代码 `cd`。不要把输出交给 `eval`。
2. 核对目标、业务指纹、原始来源及审核哈希、选中 UUID、强标识归属、字段前后值、未采纳项及完整授课组合。审批具体计划，不能只比较条数。
3. 每次只选择相应的一个应用命令。保存标准输出、错误日志与成功的 `run_id`。核对账本及提交后状态再进入下一阶段。

资料和身份阶段使用下列命令。

```bash
python -B manage.py sync_teachers --database default \
  --source "$OUT/compiled/manifest.json" --apply --apply-plan "$OUT/plan.json" \
  --json >"$OUT/applied.json"
```

院系阶段改用下列命令。

```bash
python -B manage.py sync_teacher_departments --database default \
  --source "$OUT/compiled/reviewed-departments.json" --apply --apply-plan "$OUT/plan.json" \
  --json >"$OUT/applied.json"
```

**复跑和对账。** 末阶段先复用同一编译输入再生成新计划，然后在全新输出目录重编译末阶段再预览。两次都应为零字段更新、零新增绑定、零新增观察。在模拟库审核后分别应用。将区间内所有成功运行的 UUID 按顺序各写一行到 `$RUN_ROOT/run-ids.txt`，包括院系和复跑。核对后执行。

```bash
run_args=()
while IFS= read -r id; do run_args+=(--run "$id"); done <"$RUN_ROOT/run-ids.txt"
python manage.py catalog_verify --stage teachers --database default \
  --api-base "$API_BASE" --baseline "$RUN_ROOT/before.json" \
  "${run_args[@]}" --snapshot-out "$RUN_ROOT/after.json" --json >"$RUN_ROOT/after-api.json"
```

`catalog_verify` 检查全量列表分页和代表性详情、搜索、筛选。完整验收还要按 UUID 读回每个教师详情、授课反查和每门课程详情，比较姓名、邮箱、院系、资料空值、学期、共同教师及顺序。逐条对照 SQL、批准字段和 HTTP 正文。区分允许变化的更新时间、账本及权限项与不能改变的业务值。保持参考库在线，直至导出和对账完成。

锁冲突或事务失败时先查目标库账本。确认回滚后用新目录重新预览。若已提交而缓存处理失败，修复后处理并核对实际值。身份漂移、计划不符或关联差异必须停止并保留证据。恢复条件见[生产合入计划](production-plan.md)。

### 本地导出和从同一旧库重测

在完成十阶段的本地参考库上执行。用第 2 节的更新前快照，以及审核通过的十个实际运行号。下例按运行顺序选用前十项，排除两次零变更的复跑。导出器校验运行状态、目标、指纹、资料账本、绑定和任职记录，只写一个新文件。

```bash
: "${TEACHER_RELEASE_OUT:?}"
python -B manage.py build_teacher_release --database default \
  --baseline "$RUN_ROOT/before.json" "${run_args[@]:0:20}" \
  --release polyu-f00e71b-office2-v1 --output "$TEACHER_RELEASE_OUT"
```

保存输出的文件 SHA-256。文件位于私有数据仓的 `releases/polyu-teacher-updates-2026-12-25.json`。导出新版本应指定新文件名和版本名。内容包含受审字段前后值、允许清空项、来源绑定与任职记录。身份通过原始姓名、邮箱、院系、标识归属和弱标识档案的完整资料摘要核对。文件不带目标 UUID，无需用原始材料重新计算审批结论。

### 单文件验证

持有已批准 JSON 时直接使用第 2 节的旧库和写入前快照。若要对比十阶段结果，请在另一终端用同一备份恢复第二个空目标。为它设置独立的数据库、缓存编号、端口、`CATALOG_TARGET_REALM` 和 `RUN_ROOT`，重新完成向前迁移与基线采集。两个进程不能共用预览计划。

`SOURCE` 指向私有 JSON 的绝对路径，`TEACHER_SHA256` 取自发行回执。确认连接仍指向本地测试库。

```bash
: "${SOURCE:?}" "${TEACHER_SHA256:?}" "${RUN_ROOT:?}"
sync_args=(--database default --source "$SOURCE" --expected-sha256 "$TEACHER_SHA256" --json)
python -B manage.py sync_teacher_release "${sync_args[@]}" \
  --dry-run --plan-out "$RUN_ROOT/preview.json"
```

审核计划中的 UUID、清空项、字段变化和来源归属，核对意外差异后再执行。

```bash
python -B manage.py sync_teacher_release "${sync_args[@]}" \
  --apply --apply-plan "$RUN_ROOT/preview.json" >"$RUN_ROOT/applied.json"
python -B manage.py sync_teacher_release "${sync_args[@]}" --dry-run
```

复跑除匹配数外应全部为零。核对 `applied.json` 中的运行号与提交后状态。本批有两个实际运行，将运行号填入以下变量。

```bash
: "${PROFILE_RUN:?}" "${DEPARTMENT_RUN:?}"
python manage.py catalog_verify --stage teachers --database default \
  --api-base "$API_BASE" --baseline "$RUN_ROOT/before.json" \
  --run "$PROFILE_RUN" --run "$DEPARTMENT_RUN" \
  --snapshot-out "$RUN_ROOT/after.json" --json >"$RUN_ROOT/after-api.json"
```

与参考库逐项比较教师业务字段、按自然键定位的来源和任职内容、字段前后值、全部课程和用户数据。运行号、证据主键、时间、来源文件摘要和账本分组单独核对。导出和对账全部完成后，分别停止本次启动的后端。只在本次创建的独立 Compose 项目中关闭容器。

```bash
kill "$API_PID"
docker compose -p "$COMPOSE_PROJECT_NAME" down
```

## 4. 本地结果与边界

2026-12-25 在公开代码 `8b72887` 加本次改动上验证。使用 Python 3.13.7、Django 5.2.20、PostgreSQL 17.12、Redis 8.2.13。后端从无本地配置和子模块的独立目录运行。单文件更新无需历史 JSON 或审核包。

| 模拟旧档案来源 | UUID 数 | 已确认身份 | 待确认 | 改动资料或院系 |
| --- | ---: | ---: | ---: | ---: |
| 旧教师 JSON | 3,043 | 2,590 | 453 | 2,183 |
| 旧课程导入创建 | 772 | 8 | 764 | 0 |
| 合计 | **3,815** | **2,598** | **1,217** | **2,183** |

- **升级与导出**　清理后从同一份含模拟用户内容的旧库分别运行两条路径。迁移记录从 47 条增至 50 条，两个历史导入没有重跑。冻结审核包 5,072 个文件及 4,713 条依赖路径通过校验。十阶段和两次零变化复跑通过，重新导出的 JSON 与私有发行文件逐字节一致。
- **预期变化**　1,784 个档案只改资料、58 个只改院系、341 个两者均改、415 个只补证据。7,981 个变更字段中有 399 个院系，同一档案的两个 ORCID 字段经明确审核置空。2,972 条绑定和 2,976 条任职记录按来源逐条一致。资料跨阶段合并后，变更账本从 8,474 条减少至 8,472 条。单文件复跑不再记账。
- **数据保护**　教师新增、删除、合并均为零。未确认的 1,217 个档案未动。姓名、邮箱、UUID、评分、7,538 门课程、学期、10,645 条授课关系及模拟用户数据保留。SQL 与接口对账未发现无法解释的业务差异。
- **接口**　两条路径均检查教师 39 页、课程 76 页、搜索、筛选和代表性详情。按 UUID 核对 3,815 个教师详情、3,815 次授课反查和 7,538 个课程详情。扣除教师更新时间，两种终态的 15,168 份响应摘要逐一相同。
- **故障与并发**　在已写入 8,073 条变更、院系尚未写入时注入失败，全部回滚，重试后与十阶段结果一致。并发评价、投票、评分和计数保留。错误目标、管理员锁冲突、计划漂移、补偿后重放和缺少导入历史均被拒绝。缓存失败正确报告已提交。
- **代码回归**　部署检查、静态文件收集、Redis、Celery、空库迁移及迁移文件检查通过。552 个 Django 测试通过，其中教师 403、课程 40、公共模块 47。另有 22 个脚本测试和 28 个前端测试通过。前端类型、严格 Lint 与构建通过。桌面及手机宽度各核验四类档案、课程展示、反查和姓名搜索，屏蔽外部图片请求。

### 历史初始化的限制

同日清理前另用旧代码 `4cbf36d` 和 `ac0408d` 的 165 个文件从空库初始化。3,194 行输入有 151 行重复，涉及 135 个邮箱，导入 3,043 个教师档案。21,999 条课程变体创建的 772 个档案及其 2,517 条授课关系全部保留。固定旧库、另一份独立旧库与该重建库导出相同文件，目标库 UUID 可以不同。

更早的两次原始初始化曾分别生成 3,814 和 3,815 个教师档案。旧 `courses.0002` 在没有指定顺序的情况下截取至多 50 个候选，曾导致 36 个课程代码的 38 组教师组合不同。保留历史迁移，复现实验优先恢复固定旧库。新流程不纠正旧课程匹配。

以上是冻结输入的本地模拟。本轮没有重抓官网。未匹配记录不能推断为新增或离职。原始证据和运行计划留在私有环境。生产审批和实际目标库验证另行进行。
