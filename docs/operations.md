# 部署与恢复（2026-11-07）

## 运行模式

- 开发：SQLite、单进程；broker 为空时 API BackgroundTasks 与独立 scheduler 可执行本地工作。生产 Provider 未配置为 disabled，运行时不支持 mock。
- 队列：配置 APP_BROKER_URL 后 API 只保存任务、WorkflowRun 和 Outbox，不执行生成或发布。scheduler 投递事件 ID；Celery Worker 从数据库读权威参数。缺少 Celery 明确失败。
- 生产：APP_ENV=production，必须 PostgreSQL 与 broker。独立 Worker 无 broker 时明确退出。安装 `pip install ".[worker,postgres]"`。
- server 发布适配器未激活，文档 SUPPORTED 不代表可执行。辅助模式需人工在官方端完成并回填，MANUAL_REPORTED 不等于 PUBLISHED。历史 mock/SIMULATED 禁执行。

## 启动顺序

1. 停止新请求与新调度；备份数据库、媒体卷及必要的加密密钥配置，记录在途 run/job/attempt/remote ID。不要在日志中输出密钥。
2. 在隔离副本验证升级、历史模拟标记和 unknown 知识隔离；确认备份可恢复。
3. 单独执行 `python -m alembic upgrade head`。当前 head 为 0016_plan_soft_delete，不修改历史 0001–0011。
4. `python -m app.cli.schema` 检查 head；API、owner CLI、worker、scheduler 均拒绝未迁移的库。启动不再 create_all 或 ALTER。
5. 启动 API → Worker → scheduler，观察健康、Outbox 积压、Worker 心跳、核验积压与租约超时。

Compose 包含 PostgreSQL、Redis AOF、一次性 migrate、API、Worker、scheduler、前端。migrate 等数据库和 Redis healthy，业务进程等待迁移成功。命名卷 postgres-data、redis-data、artifacts 不映射现有 data/。内置数据库密码仅供隔离本地部署；正式部署用受管数据库和密钥管理替换 DSN/凭据，不暴露数据库或 Redis 端口。

启动：`docker compose up --build`。Owner：`docker compose run --rm backend python -m app.cli.create_owner owner@example.com Owner`。生产凭据必须通过安全环境注入 API/Worker/scheduler 共用配置。不会自动连接或迁移宿主现有运行库。

## 停机与回滚

先停止新请求与 scheduler，再等待 Worker 排空；记录无法排空的运行、租约、远程调用 ID 与发布歧义。最后停止 Worker/API。保留 broker 和数据库事实。

回滚优先恢复应用兼容版本和备份；任何 downgrade 只在隔离副本演练。0012 缩小唯一键可能与新分组数据冲突，宁可失败，不删除冲突数据。历史迁移也不保证无损。

多个进程需共享同一 PostgreSQL/Redis 和一致的媒体目录。当前本地文件存储要求共享卷；跨机器必须先提供共享文件系统或对象存储适配。SQLite 仅用于单 Worker 开发。

## 恢复语义

- Outbox 以 token/过期时间认领，活跃租约不被扫描抢回；旧认领无法 acknowledge 新租约。代理故障保留 pending，下次扫描重试。
- 消息只带 event_id。Inbox 接受和完成分开记录，重复投递仍由 WorkflowRun/PublishJob 原子认领保证幂等。
- 工作流调用期间每30秒独立 Session 续租；写回前再次验证原 token。过期 run 由 scheduler 恢复；有效节点结果复用，避免无谓重做。
- scheduler 通过 runtime_leases 单活，扫描未来排期、待重试 Job、RECONCILING、pending run。发布提交歧义先核验；无查询能力进入人工处理，不盲目重发。
- analytics 自动采集尚无激活适配器，相关事件不报告假成功；通过 CSV 导入/撤销获取证据。

## 观测与脱敏

`GET /api/v1/operations?workspace_id=...` 仅该空间 owner 可见：Outbox 状态计数、最老 pending 时间、Job 状态与核验积压、过期 WorkflowRun、存活进程心跳。broker_queue_depth 为 null，需 Redis/Celery 专用监控，不能拿数据库计数冒充代理队列深度。

事件提供 workspace/aggregate/event ID，执行账本关联 task/run/node/job/attempt。HTTP 日志避免打印载荷与密钥；过滤 media_token/access_token/Bearer/含密码 DSN。媒体和素材下载授权限定路径与用途、5分钟到期，注销立即失效；不接受通用 access_token 查询参数。


