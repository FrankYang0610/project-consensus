# 安全更新审查报告

本轮修复覆盖会话、隐私、内容与媒体处理、部署配置和教师目录写入。本文列出可复核的代码位置、行为变化和剩余风险。

**审查基准**　2026-12-19，本地公开代码提交 `73ec5e5`，相对 `613e1f4`。分级表示修复前的影响及审查优先级。未取用生产数据，也没有据此认定发生过线上事件。以下 B 代表 [Django 后端](../project-consensus-backend/)，F 代表 [Next.js 前端](../project-consensus-frontend/)。

## 建议先审的四项行为变化

1. 旧客户端写入时缺少有效 CSRF 令牌可能收到 403。上线顺序需兼容现有浏览器、原生端和旧会话。
2. 关闭某类公开展示后，其他人的列表、详情、搜索、引用和通知也要隐藏已有内容。保留评分统计和原记录。作者查看关联内容仍受父内容权限约束。
3. 选择图片后可能立即上传。正文隐藏后，已有公开媒体链接仍可访问。新文件的元数据处理不追溯历史对象。
4. 已有业务库只向前迁移。教师更新由独立命令执行。此处记录的是安全审查时的版本。后续[教师发行流程](production-plan.md#2-从公开仓到部署仓)只在公开仓更新代码和子模块指针，数据、审核材料和数据库快照留在私有环境。

## 高优先级

### H1　匿名写请求和会话切换

匿名入口和已登录写操作需要不同的 CSRF 检查。跨域 Cookie、登录轮换和多标签切换曾使令牌状态与当前用户不一致。

- B [accounts/views.py 第 90–193、237、293、326 行](../project-consensus-backend/accounts/views.py#L90)及 `translation/views.py:13` 为匿名入口显式启用保护，令牌响应禁缓存。会话认证继续保护登录后的写操作。
- F [api-utils.ts 第 40–100 行](../project-consensus-frontend/src/lib/api/api-utils.ts#L40)统一令牌和上传路径。会话变化或 403 后丢弃令牌，不自动重放写请求。`src/contexts/AppContext.tsx:25–79` 以服务端账户为准，清理旧身份缓存。切换账户触发的跨标签刷新可能清除未保存草稿。
- [APIService.swift 第 101–115、188–191 行](../project-consensus-appleplatforms/project-consensus-appleplatforms/APIService.swift#L101)在写入时读取当前 API 的 Cookie 和来源。需用旧客户端和真实域名复查连续登录、退出和写入。

机制参考 [Django CSRF](https://docs.djangoproject.com/en/5.2/howto/csrf/) 和 [DRF 会话认证](https://www.django-rest-framework.org/api-guide/authentication/#sessionauthentication)。

### H2　验证码、注册、密码重置

重复请求可能竞争同一账户或重置会话，链接和任务日志也可能暴露敏感参数。

- B [auth_service.py 第 36–115 行](../project-consensus-backend/accounts/services/auth_service.py#L36)使用带密钥的摘要、短期缓存、尝试次数限制及事务锁，复核邮箱和旧用户名的实际归属。
- B `accounts/services/password_reset_service.py:36–82`、`password_change_service.py:15–26` 在锁内验证用户、重置会话和令牌。公共申请响应不直接透露邮箱是否存在。无法据此保证请求耗时一致或邮件必达。
- F `src/app/reset-password/page.tsx:29–50` 与 `src/lib/reset-link.ts:2` 读取后清理地址。新链接凭据放入 URL 片段，旧链接的查询参数仍可能被首跳日志记录。B `accounts/tasks.py:34–45` 隐去日志中的任务参数。队列仍需投递原数据，需限制访问和留存。参见 [Celery 参数展示](https://docs.celeryq.dev/en/stable/userguide/tasks.html#hiding-sensitive-information-in-arguments)。

### H3　匿名作者、历史内容和通知

正文可能在其他入口重新出现，旧昵称可能暴露账号，已登出的事件流也可能继续接收通知。

- B [privacy_service.py 第 47–63 行](../project-consensus-backend/accounts/services/privacy_service.py#L47)、`accounts/services/public_activity.py:11–27` 与 `accounts/presentation.py:4–12` 统一可见性与署名。公开活动计数排除匿名内容，邮箱形式的旧用户名不作公开昵称。
- B `forum/views.py:78,147,263,290`、`courses/views.py:250,307,395`、`search/services.py:45,129,180,231,444`、`notifications/presentation.py:36–75` 对父级内容、引用和历史通知按当前权限重新取数。
- B `notifications/signals.py:16–32` 在事务提交后发布。`notifications/views.py:106–147` 与 `notifications/runtime.py:27–95` 重新核验活跃会话，通过 Redis 脚本协调序号、回放与发布。流只送计数，正文另按权限读取。此前 12 路并发、360 次投递测试中，逆序由 132 次降至 0。

### H4　后台权限、停用和 Wiki

仅有查看权限的管理员不能借批量操作修改账户。草稿、编辑和删除需要各自的授权。

- B `accounts/middleware.py:21–33` 核验已有会话并隔离认证响应缓存。`accounts/admin.py:119–130,201–228` 和 `forum/admin.py:122,134,212,234` 按对象与操作核验权限。
- B [wiki/permissions.py 第 5–18 行](../project-consensus-backend/wiki/permissions.py#L5)、`wiki/views.py:24,93` 按模型权限控制草稿与写入。上线前用实际编辑组验证，确认没有依赖单独的 staff 标记。

### H5　富文本、Markdown 和外链

用户输入和翻译结果贯穿服务端渲染、客户端预览及编辑器回显。任一入口遗漏都可能让页面显示未授权的内容。

- B `core/rich_text.py:18–34`、`translation/views.py:26–39` 与 F [rich-text.ts 第 26–59 行](../project-consensus-frontend/src/lib/rich-text.ts#L26)按内容类型清洗。F `src/components/RichText.tsx:8` 集中渲染 HTML，`src/lib/links.ts:2–24` 限制链接和站内路径。
- F `src/lib/markdown.ts:21–35` 解析和清洗 Markdown，仅扩展静态组件。`src/components/RichTextEditor/RichTextEditor.tsx:83,101,148` 处理取消、上传失败及并发返回，保留原图。
- F [next.config.ts 第 9–45 行](../project-consensus-frontend/next.config.ts#L9)设置 CSP、禁止嵌入和 MIME 猜测。生产禁用脚本求值和内联事件属性，静态页面仍允许内联脚本和样式。改为逐请求 nonce 前需评估动态渲染、缓存和编辑器兼容性。参见 [Next.js CSP](https://nextjs.org/docs/app/guides/content-security-policy)。

### H6　图片上传、元数据与删除

上传可能携带位置和设备信息。清理旧图时必须核实所有者及共享引用。

- B `core/views_upload.py:21–43`、`core/serializers.py:11–43`、`core/validators.py:19–47` 检查登录、限流、格式、像素、大小和实际解码结果。`core/utils.py:22–88,107–110` 在提交后检查对象位置、所有者及其他引用。数据库和对象存储不能共用一次原子提交，仍需跟踪孤立文件与清理失败。
- B [image_metadata.py 第 9–126 行](../project-consensus-backend/core/image_metadata.py#L9)处理 JPEG、PNG、WebP、GIF 常见的定位、拍摄信息及注释，按需保留方向、色彩信息和压缩帧。无法消除图像可见内容或所有私有扩展。此前用 196 组图片、394 帧和 27 次本地上传检查回读，未连接真实对象存储。
- F `src/components/AvatarUpload.tsx:64–76`、`src/components/RichTextEditor/RichTextEditor.tsx:161` 提示即时上传及公开链接。复核媒体域名隔离、对象权限与旧路径中的历史标识。参见 [Django 上传安全](https://docs.djangoproject.com/en/5.2/topics/security/#user-uploaded-content)。

### H7　迁移历史与教师数据完整性

旧导入记录缺失时，直接迁移有重复写入的风险。预览以后其他人也可能修改同一身份的资料。

- B `core/apps.py:9–13`、[core/catalog_sync.py 第 51–107、193–306 行](../project-consensus-backend/core/catalog_sync.py#L51)、`teachers/seed_guard.py:14–40` 同时保护迁移入口和同步计划。对有业务数据但缺少旧导入记录的模拟库，修复后迁移记录分别保持在 6 和 2 条。详见 [Django 迁移前信号](https://docs.djangoproject.com/en/5.2/ref/signals/#pre-migrate)。
- 同步按数据库身份和来源哈希核对计划，在事务内锁定、重读、限定字段写入并记录账本。B `courses/services/course_review_update.py:45–63` 和 `courses/services/course_aggregates.py:16–68` 保护并发评价与计数。缓存失败必须区分数据库是否已提交。参见 [Django 事务回调](https://docs.djangoproject.com/en/5.2/topics/db/transactions/#performing-actions-after-commit)。
- B `courses/migrations/0002_import_courses_from_database.py:184–196,233–242` 仍存在旧候选顺序差异。既有系统保留真实身份，重建差异和停机条件见[模拟迁移手册](simulated-migration.md)。

## 配置、依赖与性能

| 领域 | 更改位置和检查结果 | 仍需核验 |
| --- | --- | --- |
| 代理和缓存 | B `config/settings.py:54–66,191–227,343–357`、`core/checks.py:7–26`、`docker-compose.yml:3–7,23–27`。本地数据库和缓存只发布在回环接口。 | 代理必须覆盖受信头并隔离源站。核对代理层数、TLS、Cookie 范围、缓存共享和通知 Redis。参见 [Django 代理设置](https://docs.djangoproject.com/en/5.2/ref/settings/#secure-proxy-ssl-header)。 |
| 翻译 | B `translation/views.py:13–39`、`translation/services.py:43–100`、`config/settings.py:217,429–433`。限制语言和长度，默认上限 20,000 字符，配置超时 20 秒，错误不回显上游内容。 | 仅模拟外部提供方。标题和正文可能各触发一次调用，另设服务端预算与数据处理规则。 |
| 分页与请求 | B `core/ordering.py:4–13`、`courses/services/course_get_other_teacher_courses.py:23–44`、`teachers/views.py:109–120`，F `src/hooks/use-resource.ts:17`、`src/hooks/use-infinite-list.ts:72,95`。同值排序以主键收尾，忽略过期响应及重复翻页。 | 此前 1,195 个课程详情差异仅为推荐顺序。修复后逐条核对恢复前后内容和顺序。 |
| 构建 | B `requirements.in:1–17`、`requirements.txt:1–1440`，F `package.json:5–20`、`package-lock.json:1`，`.github/workflows/ci.yml:9–135`。限制 CI 权限，固定基础镜像和 Actions，校验后端安装哈希。 | ESLint 9.39.5 已[停止常规支持](https://eslint.org/version-support/)。当前 import、jsx-a11y 和 react 插件未全部声明兼容 10，暂不覆盖 peer 约束。 |

## 证据和适用范围

- **本轮**　Django 606 项、独立脚本 80 项、网页 27 项全部通过。前端另用本地构建服务检查 8 条路径的 HTML、CSP、Referrer-Policy、禁止嵌入和权限策略。复现命令见[测试手册](simulated-migration.md)。
- **依赖快照**　2026-12-19 用 `pip-audit --disable-pip --no-deps -r requirements.txt` 检查全部 66 个已锁定包，未跳过。`npm audit` 报告 779 个依赖项。两者均返回 0 条已知问题。旧快照分别有 187 条公告引用、81 项 npm 报告。各工具的计数单位不同，结果仅反映查询当日已收录的公告。
- **此前本地验证**　2026-12-13 的相同应用代码通过三个浏览器各 33 个检查点及 Apple 三平台无签名构建。固定样本的批量检索中位耗时从 3,328 毫秒降至 1,445 毫秒，目录预检从 1,107 毫秒降至 80 毫秒。真实生产负载、客户端签名、设备和外部服务仍待验证。
- 上线前按[生产合入计划](production-plan.md)复核现场。不要把私有来源、个人证据、用户内容、凭据或原始运行日志加入公开评审。
