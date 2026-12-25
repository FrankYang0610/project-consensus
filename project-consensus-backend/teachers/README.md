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

已有数据库保留历史 `0002` 导入记录，核实迁移计划后向前升级。`0003_incremental_teacher_sources` 扩展链接字段并增加来源绑定与任职证据。日常更新只使用 [`sync_teacher_release`](management/commands/sync_teacher_release.py) 和一个私有发行文件。

- [增量同步约定](INCREMENTAL_SYNC.md)说明文件格式、身份匹配、写入边界和恢复方法。
- [本地模拟与测试结果](../../documentations/simulated-migration.md)说明如何重建文件、比较原流程并验证接口。
- [生产合入计划](../../documentations/production-plan.md)列出目标库预检、预览、应用和回滚步骤。
- [自动化测试](tests/)覆盖目录检索、来源审核、历史档案、并发、字段保护和重复执行。
