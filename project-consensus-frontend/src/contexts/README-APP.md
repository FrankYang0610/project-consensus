# AppContext

`AppProvider` 位于根布局。客户端组件通过 `useApp()` 读取当前会话、主题和登录弹窗状态。

## 会话

首次挂载时请求 `GET /api/accounts/me/`。加载中显示等待状态，401 表示访客，其他失败显示重试入口。仅在服务端确认后展示需要登录的内容。登录和注册成功后通知其他标签页刷新。登出请求成功后清空当前用户并重新加载。

```tsx
import { SessionPrompt } from '@/components/SessionPrompt';
import { useApp } from '@/contexts/AppContext';

export function CurrentNickname() {
  const { user } = useApp();
  if (!user) return <SessionPrompt />;
  return <span>{user.nickname}</span>;
}
```

需要修改资料时先调用后端，再把确认过的字段传给 `updateUser`。展示登录状态不能替代后端权限检查。

## 浏览器状态

- 身份由 Django 的 HttpOnly 会话 Cookie 确定。组件挂载时清除旧版浏览器中保存的用户信息、令牌和首页帖子缓存。
- 跨标签页消息只传达会话已改变。令牌和个人资料不进入消息或本地存储。
- [API 请求封装](../lib/api/api-utils.ts)负责 CSRF。表单无需单独获取或存储令牌。
- 主题交给 `next-themes` 管理。语言使用应用的 i18n 实例。
