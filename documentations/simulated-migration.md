# 教师模拟迁移手册与测试结果

公开检出可以直接验证应用和空库迁移。复现已有教师 UUID、旧授课关系以及十阶段审核，需要另行取得已批准的私有目录基线和冻结教师包。

**本轮范围**　2026-12-19 在公开代码 `73ec5e5` 上运行本地回归和输入校验。下文全量数据对账来自 2026-12-13 的固定样本模拟。本轮未使用生产数据，也未重新执行全量教师写入。正式升级条件见[生产合入计划](production-plan.md)。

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

仅限持有私有材料的维护者。继续使用第 1 节的后端终端。旧库与空库分开，避免为模拟而重置任何现有数据库。确认 `APPROVED_ASSET` 是只含目录和迁移历史的基线目录，`RELEASE_ARCHIVE` 是通过私有渠道收到的教师包。两者都使用绝对路径，事先从独立记录核对以下 SHA-256。

| 材料 | 复现实验使用的标识 |
| --- | --- |
| 目录基线的 `manifest.json` | `8a5a3faa64c90e0d63f5996e887f1fcde6df11e4aa55fb7faade7536dda51e9f` |
| `teacher-release-20261101.tar.gz` | `e4d1e74907b0029110e03dc4a9c77139e3fc39e781f68c659bf401ea62220e30` |
| 188 份来源的独立清单 | `abf82e2d19b6902074b9f37dabeac5ad3df3cccd2304ed79ffb0651ca47f8125` |
| `ac0408d` 历史课程 JSON，含原有暑期学期 | `2bf379bac9368565eda3ce16d43a9f9f06aad5e57f2449a9943dff3ad78b360e` |
| 提交 `73ec5e5` 中 `core`、`teachers`、`courses` 的 104 个非测试 Python 文件的业务指纹 | `09ec13eb04456c7b70365195588192d80d03dfc657e5db14650692a50fe593ae` |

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

该基线含 47 条迁移记录。要求 `teachers.0002_import_teachers_from_database` 和 `courses.0002_import_courses_from_database` 已应用。以下白名单仅适用于计划与此基线完全一致的情况。发现额外迁移、缺失历史、重复身份或数据库指向不符时停止。

```bash
python manage.py catalog_preflight --database default --json \
  --allow-pending core.0002_catalog_sync \
  --allow-pending core.0003_catalog_database_identity \
  --allow-pending teachers.0003_incremental_teacher_sources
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

## 3. 按阶段编译、审核、应用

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

历史五人补充入口不再额外运行。禁止启动 `sync_courses`。最后一步用包内 47 条历史课程记录辅助定位，保留原有授课关系，不能据此证明每条历史授课记录属实。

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
  "${run_args[@]}" --json >"$RUN_ROOT/after-api.json"
```

`catalog_verify` 检查全量列表分页和代表性详情、搜索、筛选。完整验收还要按 UUID 读回每个教师详情、授课反查和每门课程详情，比较姓名、邮箱、院系、资料空值、学期、共同教师及顺序。逐条对照 SQL、批准字段和 HTTP 正文。区分允许变化的更新时间、账本及权限项与不能改变的业务值。结束时只停止本次进程和独立 Compose 项目，保留回执和卷。

```bash
kill "$API_PID"
docker compose -p "$COMPOSE_PROJECT_NAME" down
```

锁冲突或事务失败时先查目标库账本。确认回滚后用新目录重新预览。若已提交而缓存处理失败，修复后处理并核对实际值。身份漂移、计划不符或关联差异必须停止并保留证据。恢复条件见[生产合入计划](production-plan.md)。

## 4. 实测结果与边界

### 本轮公开代码复检

- macOS 本机，Python 3.13.7、Django 5.2.20、PostgreSQL 17.12、Redis 8.2.13、Node 26.15.0、npm 11.21.3。复用已锁定的 Python 环境，逐项核对 66 个版本和 `pip check`。两轮均用一次性容器、回环随机端口和 CI 服务配置。未连接生产。
- 两轮分别通过部署检查、静态文件收集、Redis 与 Celery 连接检查、迁移文件检查、空库迁移 50 项及 `migrate --check`。每轮 Django 606 项通过，其中教师 464、课程 35、公共模块 46、其他 61。独立脚本 80 项通过。
- 前端使用本机缓存执行 `npm ci --offline --ignore-scripts --no-audit --no-fund`。类型、严格 Lint、27 项测试和构建通过。首次构建受本地端口限制，获准后从干净构建目录复跑通过。另从提交重新导出，启动构建产物，核对 8 个页面的 HTML 与安全响应头。
- 重新检查冻结包 5,072 个文件、4,713 条运行依赖路径、十阶段的 30 条命令及输入哈希。复核旧目录备份文件、TOC、历史迁移及业务指纹。按本文 Compose 示例另建空库。首次因 macOS 临时目录经过符号链接被拒，改用真实路径后，预检、解包和 `--validate-only` 均通过。回执确认 `database_written=false`。未向该库应用教师包。

### 此前完整模拟

2026-12-13，五个有效的隔离数据库各执行十阶段及两次复跑。与公开代码比对时，104 个业务模块逐文件一致。测试样例已脱敏。数字按单库报告，避免把同一批教师重复计算。

| 旧档案来源 | UUID 数 | 已确认身份 | 待确认 | 修改资料 |
| --- | ---: | ---: | ---: | ---: |
| 旧教师 JSON | 3,043 | 2,590 | 453 | 2,183 |
| 旧课程导入创建 | 772 | 8 | 764 | 0 |
| 合计 | **3,815** | **2,598** | **1,217** | **2,183** |

- 7,981 处字段变更包含 399 处院系更新。教师新增、删除、合并均为 0。原 UUID、姓名、邮箱、7,538 门课程、学期、10,645 条授课关联和模拟用户内容保持不变。两次复跑均无实质变化。
- 6,553 条来源出现记录里采用 2,998 条，待处理 3,555 条。后者包括缺少唯一依据或已审核绑定 3,474 条、主页不能作为自动身份依据 51 条、邮箱对应不同姓名 28 条、ORCID 对应不同姓名 2 条。另记标识冲突 212 组与来源提示 167 条，口径存在重叠。未匹配不能推断新增或离职。
- 五库合计核对 55 次编译、38,180 次依赖引用、60 份计划与应用结果。五库及其独立恢复副本合计 152,990 次 HTTP 检查，另有 1,310 次分页复核。每库 15,168 个详情及授课反查响应在恢复前后一致。此前锁冲突回滚后从该阶段重新预览并成功续跑。并发评价、投票、管理员改动和补偿漂移由 PostgreSQL 回归覆盖。
- **旧导入有已知限制。** 同一原始 JSON 的两次独立初始化得到 3,814 与 3,815 个档案，36 个课程代码的 38 组教师组合不同。旧 `courses.0002` 先截取未指定顺序的至多 50 个候选。与基线不符的库在同步前停止，不计入五个有效目标。历史迁移保留原样。
- 本轮没有实时重抓官网。部分旧证据只有摘录，部分早期收据的哈希在冻结时补核。个人样本、异常邮箱、历史 404、原始证据及计划留在私有归档。生产放行需重新确认数据审批范围和目标差异。
