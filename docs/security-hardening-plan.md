# Web 会话与浏览器安全加固规划（未实施）

> 状态：规划。本轮不改动认证与渲染实现，避免在业务联调前引入回归。
> 触发条件：进入真实支付 / 真实账号体系前必须完成。

## 1. 会话 Token 从 localStorage 迁移到 Cookie

**现状**：登录 Token 存于 `localStorage`，同源脚本一旦发生 XSS 即可读取。

**目标**：

1. 服务端登录成功后通过 `Set-Cookie` 下发：`HttpOnly`（JS 不可读）、
   `Secure`（仅 HTTPS）、`SameSite=Lax`（抵御 CSRF，兼顾跳转）。
2. `Authorization` / `Bearer` 头保留为兼容过渡，待前端全部迁移后移除。
3. 增加 CSRF Token：写操作（`POST/PUT/DELETE`）校验 `X-CSRF-Token` 头，
   与 Cookie 中的 CSRF 值比对（双重提交 Cookie 模式）。

**迁移步骤**：

- 后端：`/api/login` 下发 Cookie；新增 CSRF 端点；写接口统一校验中间件。
- 前端：`apiPost` 携带 `credentials: 'same-origin'` 与 CSRF 头；
  删除 `localStorage` 读写 Token 的逻辑。
- 灰度：双轨运行一个版本，确认无误后关闭 Bearer 兼容。

## 2. 动态内容渲染安全

- 优先使用 DOM API + `textContent`，避免 `innerHTML`。
- 必须拼接 HTML 的位置，按上下文（文本 / 属性 / URL）统一转义。
- 用户上传或服务端返回的内容（昵称、举报联系方式、日记正文）不得直接
  `innerHTML` 注入。

## 3. Content Security Policy

分阶段启用，先 `Content-Security-Policy-Report-Only` 观察，再强制：

```text
default-src 'self';
script-src 'self';
style-src 'self' 'unsafe-inline';
img-src 'self' data: blob:;
connect-src 'self';
frame-ancestors 'none';
base-uri 'self';
```

注：现有内联脚本需要先外置，才能去掉 `script-src` 的宽松项。这是独立工作项。

## 4. 验收清单

- [ ] Token 不再出现在 `localStorage` / `sessionStorage`。
- [ ] 写接口无 CSRF Token 返回 403。
- [ ] CSP 强制模式下控制台无违规上报。
- [ ] XSS 冒烟测试：用户昵称注入 `<script>` 不执行。
