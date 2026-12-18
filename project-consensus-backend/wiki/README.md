# Wiki Application

## 概述 / Overview

Wiki 应用提供了一个基于 Markdown 的知识库/文档系统，支持分类管理和全文搜索。

The Wiki application provides a Markdown-based knowledge base/documentation system with category management and full-text search.

## 功能特性 / Features

- ✅ **Markdown 编辑**：支持 GitHub Flavored Markdown
- ✅ **分类管理**：通过分类组织 Wiki 页面
- ✅ **权限控制**：管理员可编辑，所有用户可查看
- ✅ **草稿系统**：支持草稿和已发布状态
- ✅ **标签系统**：通过标签组织内容
- ✅ **搜索功能**：全文搜索标题和内容
- ✅ **浏览统计**：记录页面浏览次数

## 数据模型 / Data Models

### WikiCategory

- 分类名称、slug、描述
- 显示顺序

### WikiPage

- 标题、slug、Markdown 内容
- 分类、标签、状态（草稿/已发布）
- 作者、创建/更新时间
- 浏览次数

## API 端点 / API Endpoints

### 公开端点（所有用户）

- `GET /api/wiki/pages/` - 获取已发布的 Wiki 页面列表
- `GET /api/wiki/pages/:slug/` - 获取单个 Wiki 页面详情
- `GET /api/wiki/categories/` - 获取分类列表

### 管理端点（仅管理员）

- `POST /api/wiki/pages/` - 创建新 Wiki 页面
- `PUT /api/wiki/pages/:slug/` - 更新 Wiki 页面
- `DELETE /api/wiki/pages/:slug/` - 删除 Wiki 页面
- `POST /api/wiki/categories/` - 创建分类
- `PUT /api/wiki/categories/:slug/` - 更新分类
- `DELETE /api/wiki/categories/:slug/` - 删除分类

同一 slug 可以有多种语言。读详情时，`?language=en` 指定英文版，未指定时优先使用站点默认语言。更新、删除、发布和撤回时，使用目标原语言的 URL，如 `PATCH /api/wiki/pages/guide/?language=en`。未指定语言且命中多个对象时，服务返回 HTTP 400。

## 权限控制

- 已发布页面和分类公开可读。草稿仅对有 `wiki.view_wikipage` 或 `wiki.change_wikipage` 权限的员工可见。
- 写入还需 Django 对应模型的 `add`、`change` 或 `delete` 权限。发布和撤回需要 `wiki.change_wikipage`。参见 [WikiPermissions](permissions.py)。
- 使用会话登录的写请求遵循 [CSRF 流程](../../documentations/CSRF.md)。

## 使用说明

在 Django Admin 的 `/admin/wiki/wikipage/add/` 或通过 REST API 创建页面。正文使用 Markdown，支持标题、列表、代码块、引用、表格、链接和图片。前端按 Markdown 渲染，不执行 MDX 表达式或组件。

项目已包含迁移。发布时先核对 `python manage.py migrate --plan`，按项目部署指南统一执行待应用迁移。
