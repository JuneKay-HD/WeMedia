# 本机发布器接入与运行手册

本文记录 `local_browser` 发布模式的实现边界。**真实平台浏览器适配器尚未完成试点**；仓库内提供的是协议、路由、租约、审计、本机配对、会话预检和一个确定性 fake runner。

## 1. 执行路由

发布确认时按 `(platform, content_kind, account, workspace)` 解析：

1. `server`：官方 API 适配器已激活、应用与账号授权通过、真实联调完成。当前没有任何平台满足，始终保持关闭。
2. `local_browser`：工作空间内有一个在线、已登记试点记录的本机发布器，且它显式登记了该平台、内容类型和账号。抖音视频在发布器离线（心跳超过 90 秒）时直接阻断并提示重试预检，不创建任务；领取时发布器仍会重新心跳并通过执行前检查。
3. `assisted`：仅保留历史/兼容的手工交接状态，不再生成或下载 ZIP 发布包。当前确认页只允许抖音视频走本机一键；其他平台/内容类型显示“暂不支持一键发布”。抖音视频没有 assisted 回退：发布器离线、会话预检失败或非 public 时直接阻断并允许重试预检，不创建任务。

静态平台文档、参考仓库的支持表或“页面能打开”都不能单方面启用自动路径。

## 2. 实际调用链

```text
PublishPanel
  → /publishing/tasks/{id}/publish-preview（account_routes）
  → 本机 agent /check（sau douyin check + 会话/浏览器诊断）
  → /publishing/tasks/{id}/publish-bundle（抖音 auto 只解析 local_browser）
  → PublishPlan / PublishJob(mode=local_browser)
  → /publishing/local-runners/claim（runner token + 租约）
  → 下载短期素材令牌 → 校验 SHA-256/大小
  → sau <platform> check / biliup renew
  → 报告 SUBMITTING
  → 上游 upload-video/upload-note 或 biliup upload
  → 解析外部作品 ID/URL 与错误
  → report SUBMITTED/NEEDS_MANUAL_ACTION/AUTH_REQUIRED/FAILED/RECONCILING
  → PlansPage 展示；未提交的本机 Job 可显式回退 assisted
  → 页面轮询计划状态
```

字段映射见第 7 节的命令表：title→`--title`，摘要正文→`--desc`/`--note`，tags→`--tags`/`--tag`，视频/图片素材→`--file`/`--images`，分区/封面来自本机账号映射。抖音一键发布只支持立即发布，确认页不再提供日期选择，新建抖音意图的 `scheduled_at` 必须为空；其他平台历史字段语义保留。非 public 的抖音目标直接阻断，不创建任务，也不回退 ZIP/辅助发布。AI 声明只有抖音视频在固定版本上游提供真实声明开关：`ai_disclosure=true` 时传 `--declaration`（默认 `内容由AI生成`），上游声明失败会中止发布；抖音图文、小红书和 B 站没有该开关，确认页会显示“暂不支持一键发布”，绝不通过清除声明来启用自动发布。确认页会在提交前显示最终方式和阻断/预检原因。

## 3. 注册本机发布器

在发布确认页选择已登记账号，点击“用已选账号登记本机发布器”。服务端只保存：

- 发布器名称与哈希后的令牌；
- 心跳时间；
- 已核验的 `(platform, content_kind, external_account_id)` 绑定。

服务端**不保存** Cookie、密码、验证码或浏览器存储。令牌只在登记响应中返回一次。

### 本机 agent 配对（一键体验）

1. 桌面启动 `powershell -File ..\scripts\run-local-publisher.ps1 -Agent`（或 `python -m app.cli.local_publisher agent`），终端只监听 `127.0.0.1:8765` 并显示一次性配对码。前端可用 `VITE_LOCAL_AGENT_URL` 指向其他 loopback 端口。
2. 页面登记发布器后，若检测到 agent，只把令牌放在内存中提交给 agent，不写入 URL、日志或 localStorage。
3. 用户输入终端配对码确认；agent 校验令牌后，用**子进程环境变量**启动 `run-loop`，自动心跳/领取。
4. `/check` 在同一个 `SAU_CLI`/`SAU_PYTHON`/`PLAYWRIGHT_BROWSERS_PATH` 环境执行 `sau douyin check`，页面显示别名、会话文件、退出码和脱敏输出。
5. 撤销 runner 会立即使令牌失效；页面同时请求 agent 停止子进程。若撤销发生在浏览器上传过程中，结果可能未知，必须先在官方创作中心核对原作品，禁止自动重投。agent 只绑定 loopback，校验 Origin 允许列表、JSON 类型和请求体大小，配对码一次性使用，响应不回显令牌。

没有 agent 时页面要求先启动/配对，不会声称已自动发布；仍保留显式设置 `APP_LOCAL_RUNNER_TOKEN` 的手动兼容路径。

也可直接调用 API：

```http
POST /api/v1/publishing/local-runners
Authorization: Bearer <user-session>
Content-Type: application/json

{
  "name": "my-desktop-runner",
  "capabilities": [
    {
      "platform": "douyin",
      "content_kind": "short_video",
      "external_account_id": "<官方账号ID>",
      "verified_at": "2026-11-13T00:00:00+00:00",
      "evidence": "pilot record or test note"
    }
  ]
}
```

## 4. 本机 CLI

```powershell
cd backend
$env:APP_API_BASE_URL = "http://localhost:8000/api/v1"
$env:APP_LOCAL_RUNNER_TOKEN = "<registration token>"

# 本机配对 agent（只监听 127.0.0.1，显示一次性配对码）
.\.venv\Scripts\python.exe -m app.cli.local_publisher agent

# 心跳
.\.venv\Scripts\python.exe -m app.cli.local_publisher heartbeat

# 领取一个任务并以确定性 fake 平台完成（仅验证协议，不是真实投稿）
.\.venv\Scripts\python.exe -m app.cli.local_publisher run-once --fake

# 真实浏览器操作后，人工汇报状态
.\.venv\Scripts\python.exe -m app.cli.local_publisher report `
  --job-id <job> --lease-token <lease> --status SUBMITTED `
  --external-post-id <platform-post-id> --evidence '{"verified": true}'
```

`run-once` 不带 `--fake` 时执行真实的 `sau douyin check` 和 `upload-video`；失败会打印 `error` 与脱敏 `evidence`。`run-loop` 由 agent 自动启动。

## 5. 结果与状态

- `SUBMITTING` / `SUBMITTED` / `PROCESSING` / `PUBLISHED` 分别表示提交中、平台已受理、处理中、已核验公开/可查询。
- `PUBLISHED` 必须带外部作品 ID 和非空脱敏证据；`SUBMITTED`/`PROCESSING` 必须带作品 ID。
- 结果未知或超时报告 `RECONCILING`，页面只允许“核查原作品”，不提供立即重投。
- 上游明确提示“定时发布时间必须晚于当前时间”等排期参数错误时归类为 `FAILED`（`schedule_invalid`），不会因同一输出中的 `cookie` 调试日志误判为 `AUTH_REQUIRED`。抖音一键发布已移除排期，历史排期 Job 不会被改成立即发布或自动重投；认领/重试会阻断，需核对原作品后重新确认创建新计划。
- 登录过期、验证码、二次确认、页面变化报告 `AUTH_REQUIRED` / `NEEDS_MANUAL_ACTION`，由用户在官方页面处理。
- 确认尚未提交的本机任务可以“回退为辅助发布”；已有外部作品 ID 或处于 `RECONCILING` 时禁止回退。

## 6. ZIP 发布包已移除

`GET /api/v1/publishing/publish-plans/{id}/package`、`package.py`、前端下载按钮和 ZIP 相关测试均已删除。历史 `assisted` Job 仍保留计划、审批、状态和人工回填能力，但不再生成或下载发布包。当前确认页只创建抖音视频的 `local_browser` Job；其他平台/内容类型不创建自动任务。

## 7. 真实上游适配器（本仓库已接入）

### 固定版本与许可证

- 上游：`dreammis/social-auto-upload`，固定 commit `3847fff01f5434a8a32829833163cd6723cabc59`（2026-10-22）。`v1.0.0-skills.2` 标签当前指向另一 commit，安装时以此完整 commit 为准。
- 上游主体 MIT License；`biliup` 亦为 MIT License。两者都只安装在创作者桌面 runner 环境，不复制进服务端，不随本项目分发二进制。
- Bilibili 不使用 `sau bilibili` 包装器的自动下载/自动更新路径，而是直接调用固定版本的 `biliup` 可执行文件，避免投稿时下载未固定版本。

### 桌面环境

```powershell
# 从本项目根目录安装到独立、未纳入版本控制的环境
git -c http.sslBackend=openssl clone https://github.com/dreammis/social-auto-upload.git .local/social-auto-upload
cd .local/social-auto-upload
git checkout 3847fff01f5434a8a32829833163cd6723cabc59
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
Copy-Item conf.example.py conf.py
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Item ..).FullName 'browsers'
.\.venv\Scripts\patchright.exe install chromium

# 用户在本机可见终端完成登录（CLI 不自动登录）
.\.venv\Scripts\sau.exe douyin login --account creator
.\.venv\Scripts\sau.exe xiaohongshu login --account creator
.\.venv\Scripts\sau.exe bilibili login --account creator   # 或按上游说明准备 biliup account_file
.\.venv\Scripts\sau.exe douyin check --account creator
.\.venv\Scripts\sau.exe xiaohongshu check --account creator
```

若默认包索引长时间无响应，可在 `pip install` 命令后加 `--index-url https://pypi.tuna.tsinghua.edu.cn/simple --timeout 12 --retries 1`。旧版文档中的 npmmirror Playwright 地址对本次 Chromium 版本返回 404；浏览器安装使用默认 CDN。

### runner 配置

```powershell
# 在项目根目录运行
$localDir = (Resolve-Path .local).Path
$env:SAU_CLI = Join-Path $localDir 'social-auto-upload\sau_cli.py'
$env:SAU_PYTHON = Join-Path $localDir 'social-auto-upload\.venv\Scripts\python.exe'
$env:SAU_CLI_VERSION = "3847fff01f5434a8a32829833163cd6723cabc59"
$env:SAU_CLI_COMMIT = "3847fff01f5434a8a32829833163cd6723cabc59"
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $localDir 'browsers'
$env:SAU_CLI_TIMEOUT_SECONDS = "900"
$env:APP_LOCAL_RUNNER_ACCOUNTS_FILE = "C:\runner\accounts.json"
```

本项目内安装可从项目根目录运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run-local-publisher.ps1`（默认 `run-once`，加 `-Loop` 持续领取，加 `-Fake` 测试）。脚本会自动设置上游 CLI、Python、commit 与浏览器路径；真实运行仍需先设置 `APP_LOCAL_RUNNER_TOKEN` 和 `APP_LOCAL_RUNNER_ACCOUNTS_FILE`。

`accounts.json` 只存在本机：

```json
{
  "douyin": {
    "<平台外部账号ID>": {
      "account": "creator",
      "ai_declaration": "内容由AI生成"
    }
  },
  "xiaohongshu": {
    "<平台外部账号ID>": {"account": "creator"}
  },
  "bilibili": {
    "<平台外部账号ID>": {
      "account": "creator",
      "account_file": "C:\\path\\to\\social-auto-upload\\cookies\\bilibili_creator.json",
      "biliup": "C:\\path\\to\\pinned\\biliup.exe",
      "tid": 249,
      "thumbnail": "C:\\runner\\cover.png"
    }
  }
}
```

`tid` 是 Bilibili 投稿分区；`thumbnail` 可选。`ai_declaration` 仅抖音视频使用，必须是上游声明弹窗中的准确选项文本；省略时为 `内容由AI生成`。账号映射按 `utf-8-sig` 读取，兼容 PowerShell 写出的 UTF-8 BOM。Cookie、账号文件和 biliup 路径都不上传服务端。

### 命令映射与结果

| 平台/内容 | 上游命令 | 必要参数 |
| --- | --- | --- |
| Bilibili 视频 | `biliup -u <account_file> upload <file> ...` | `--title --desc --tid [--tag] [--cover] [--dtime]` |
| 抖音视频 | `sau douyin upload-video` | `--account --file --title --desc --tags [--declaration]`（立即发布，不传 `--schedule`） |
| 抖音图文 | `sau douyin upload-note` | 暂不支持一键发布 |
| 小红书视频 | `sau xiaohongshu upload-video` | `--account --file --title --desc --tags [--schedule]` |
| 小红书图文 | `sau xiaohongshu upload-note` | `--account --images ... --title --note --tags [--schedule]` |
| 文章/其他形态 | 无固定适配器 | 暂不支持一键发布 |

结果解析：

- 上传前先执行平台 `check`/biliup `renew`；失败或会话过期 → `AUTH_REQUIRED`，不提交。
- 抖音视频的 AI 声明通过 `--declaration` 交给上游；上游无法应用声明时该次上传失败，不会退回未声明发布。其他平台/内容形态不具备该开关，路由阶段即回退 assisted。
- 上游命令退出 0 且 stdout/stderr 能解析出 BV 号或作品 URL → `SUBMITTED` + 外部 ID/URL。
- 退出 0 但没有外部作品 ID/URL → `NEEDS_MANUAL_ACTION`，提示到创作中心核对并回填；不宣称已公开。
- 登录/验证码/会话错误 → `AUTH_REQUIRED`；参数/文件/标题/标签错误 → `FAILED`；超时或未知 → `RECONCILING`。
- 任何路径都不会自动写 `PUBLISHED`；`PUBLISHED` 只能由人工/平台证据回填。
- 上传前将任务标为 `SUBMITTING`；超时后禁止自动重投。素材下载后校验 SHA-256、大小和类型，失败不提交。
- 子进程使用临时工作目录、`stdin=DEVNULL`、固定超时；不读取或创建 `verify_code.txt`，不绕过验证码/扫码。
- 标准输出只保留脱敏尾部与哈希作为证据；日志不包含 Cookie/密码/签名 URL。

### 当前真实验证状态

适配器的字段映射、命令构造、结果解析、认证失败、超时、素材哈希和状态转换已用 stub 上游命令测试；**没有用真实账号完成三平台投稿试点**。因此：

- 发布器能力仍必须由用户在本机完成真实试点后登记；
- 能力表不能把三平台标为“已验证本机一键”；
- 真实账号、页面版本、平台回执、失败样本和回滚开关仍需逐平台记录。

## 8. 试点门槛

真实平台接入仍需逐平台完成登录检查、素材上传、草稿预览、实际提交和原作品查询，并记录测试账号、内容、日期、页面版本、证据与失败样本。未完成前：

- 页面只能显示“未验证/暂不支持”，不能显示“本机可一键”；
- 不得用 cookie 注入、验证码读取或绕过平台确认来制造成功；
- 不得把 `fake` 模式结果当作真实投稿验证。

## 9. 取消后删除发布计划

发布计划页在计划下所有 Job 均为 `CANCELLED` 或已核验的 `PUBLISHED` 时显示“从列表删除”。删除是软删除：计划从列表和普通详情接口隐藏，Job 与投稿尝试审计记录保留；删除本身不会重投，也不能重置幂等键。若已取消的抖音计划需要重新投稿，请**先核对创作中心原作品，再在该计划点击“再次发布”并确认**；系统创建一个新计划和新 Job，同一旧计划的重复请求只返回同一个新计划。软删除会把旧计划的幂等键改写为 `deleted:<plan_id>:...`；确认页再次确认时可以创建新意图，不会永久报“计划已删除”。新计划完成后可分别从列表隐藏旧计划和新计划。结果未知（`RECONCILING`）时不提供再次发布入口。部署前备份数据库并在 `backend` 目录运行 `.\.venv\Scripts\python.exe -m alembic upgrade head`；当前迁移 head 为 `0016_plan_soft_delete`。
