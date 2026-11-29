# 启动说明（2026-11-07）

本地开发可使用 SQLite；生产模式必须 PostgreSQL+Redis/Celery。Provider 空值表示 disabled，显式 mock 无效。生产运行不启用测试替身。

1. 安装 Python3.11+、Node.js，并安装 FFmpeg（短视频需要 `ffmpeg` 与 `ffprobe`）。准备 backend/.venv 和前端依赖。首次配置从安全示例自行设置环境；不要覆盖已有 .env。Windows 未加入 PATH 时，把 `APP_FFMPEG_BINARY` 设为 `ffmpeg.exe` 完整路径；`ffprobe` 会优先从同目录解析，也可用 `APP_FFPROBE_BINARY` 显式指定。
2. 已有数据库先备份。在 backend 运行 `python -m alembic upgrade head`；当前 head=0016_plan_soft_delete。API 不再自动建表或补字段。
3. `python -m app.cli.schema` 验证版本；`python -m app.cli.create_owner owner@example.com Owner` 交互输入密码。
4. 根目录 `powershell -ExecutionPolicy Bypass -File scripts/start-backend.ps1`；另一终端运行 start-frontend.ps1。
5. 登录 http://localhost:5173 并选择空间。健康 http://localhost:8000/api/v1/health，OpenAPI http://localhost:8000/docs。

无 broker 的开发模式允许 API 进程内执行；需无页面排期时另运行 `python -m app.cli.scheduler`。配置 APP_BROKER_URL 后 API 仅写 Outbox，在 backend 安装 `pip install ".[worker,postgres]"`，分别启动 `python -m app.cli.worker`、`python -m app.cli.scheduler`。APP_ENV=production 强制 PostgreSQL 和 broker；独立 Worker 无 broker 会退出。

容器 `docker compose up --build` 包含 PostgreSQL/Redis/migrate/API/Worker/scheduler/前端。使用独立命名卷，避免影响现有 data/。正式环境先备份、隔离演练迁移、再依次启动 API/Worker/scheduler；共享配置、凭据与媒体卷要求见 [operations](operations.md)。

前端按任务、知识、素材、账号、计划、分析导航操作。文章人工审核后可发布，图文需审核真实图片，短视频需真实成片。发布正文/素材/账号/可见性/声明/排期变化后重新审批；辅助模式人工发布后回填。server 适配器未激活，不能从文档 SUPPORTED 推断可执行。


