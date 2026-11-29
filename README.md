# AI Content Agent

面向自媒体创作者的内容工作台。输入选题后，可以用工作空间中的知识资料辅助写文章、图文稿或短视频脚本，在任务详情中修改和审核稿件。短视频任务还可以逐镜头生成素材、合成带旁白和字幕的成片，再交给人工审核。

## 已实现的功能

| 环节 | 可以做什么 |
| --- | --- |
| 策划与写作 | 创建文章、图文或短视频任务，通过 LangGraph 串联选题策划、知识检索与写作。任务详情展示各阶段的执行状态、生成结果和审核记录。 |
| 知识库 | 导入资料、切分文本并生成向量，按相似度检索相关片段。可以查看任务使用的知识快照及其历史版本。 |
| 素材与审核 | 上传并审核任务素材，查看素材版本。短视频设有文稿、分镜、视频片段、配音和成片五类审核，可在任务详情中预览对应产物。 |
| 视频制作 | 根据分镜生成首帧，再由首帧生成视频片段。通过语音合成生成旁白，用 FFmpeg 拼接镜头并合成音轨和字幕，支持预览成片及下载 SRT 字幕。 |
| 发布管理 | 登记平台账号，预览待发布内容并审批，查看发布计划、任务状态及回执。抖音本机投稿的使用条件见下文。 |
| 指标与反馈 | 预览、确认或撤销 CSV 指标导入，按平台、内容类型和统计口径查看数据。分析报告中的建议经人工采纳后可供后续策划使用。 |

### 抖音投稿的适用范围

当前发布确认页只开放**抖音短视频、公开可见、立即发布**。使用者需自行安装本机发布器依赖、登录抖音账号、配对发布器并通过会话预检。提交后可在计划页查看结果；遇到回执不明确的情况，需到创作中心核对作品。

仓库包含本机发布器与上游工具的对接代码，真实账号投稿仍待验证。其他平台的一键投稿及服务端官方 API 发布均未开放。[本机发布器接入手册](docs/local-publisher.md)

## 本地启动

以下命令适用于 Windows PowerShell。准备 Python 3.11 或以上版本和 Node.js 22.12 或以上版本（推荐使用项目容器采用的 Node.js 24）。视频处理还需要可执行的 `ffmpeg` 和 `ffprobe`。

**1. 配置环境。** 在仓库根目录运行：

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

编辑根目录的 `.env`，根据要使用的功能配置服务。示例中的模型名称可替换为相应账号有权调用的模型。

| 功能 | 配置项 |
| --- | --- |
| 文本策划与写作 | `APP_LLM_PROVIDER`、`APP_LLM_BASE_URL`、`APP_LLM_MODEL`、`APP_LLM_API_KEY` |
| 向量入库与检索 | `APP_EMBEDDING_PROVIDER`、`APP_EMBEDDING_BASE_URL`、`APP_EMBEDDING_MODEL`、`APP_EMBEDDING_API_KEY` |
| 短视频生成 | 示例使用 DashScope。配置 `DASHSCOPE_API_KEY` 及对应的 `APP_IMAGE_*`、`APP_VIDEO_*`、`APP_TTS_*`。FFmpeg 工具未加入 PATH 时可指定两个可执行文件的路径。 |

**2. 初始化数据库并启动 API。** 本地开发默认使用 SQLite。首次运行需要创建工作空间管理员，密码在终端中交互输入。升级已有数据库前先备份。

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.cli.create_owner owner@example.com Owner
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

**3. 启动前端。** 在仓库根目录打开第二个终端：

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

打开 [内容工作台](http://localhost:5173)，使用刚创建的账号登录，选择工作空间后创建第一条任务。检查后端连接可访问 [健康检查](http://localhost:8000/api/v1/health)，查看接口参数和响应示例可打开 [交互式 API 文档](http://localhost:8000/docs)。

## 部署与目录

本地开发可在单进程内执行任务。Docker Compose 配置包含 PostgreSQL、Redis、数据库迁移、API、Celery Worker、调度器和前端。容器使用独立数据卷，首次启动后需要在容器数据库中创建管理员。共享密钥、迁移与恢复步骤见[运维说明](docs/operations.md)。

| 路径 | 内容 |
| --- | --- |
| [backend/](backend/) | FastAPI 服务、LangGraph 工作流、发布与分析服务、Alembic 迁移 |
| [frontend/](frontend/) | React 工作台和 Vite 构建配置 |
| [scripts/](scripts/) | PowerShell 启动、知识导入、本机发布器脚本及上游补丁 |
| [data/knowledge/](data/knowledge/) | 本地知识资料目录，仓库仅保留目录占位 |
| [docs/](docs/) | [架构](docs/architecture.md)、[接口](docs/api.md)、[启动说明](docs/getting-started.md)及运行手册 |
