# 当前架构（2026-11-07）

React 页面 → FastAPI 应用服务 → 业务事实与执行账本/同事务 Outbox → scheduler relay → Redis/Celery → 独立 Worker。开发模式 broker 为空时保留进程内执行，生产只走队列。

数据库保存内容修订、审核、工作流节点、发布审批与计划/Job/Attempt、外部作品事实及指标快照。队列只传事件 ID，Worker 从权威数据库加载状态。Outbox 至少一次投递、Inbox 接受/完成分离，WorkflowRun/PublishJob 用原子 claim 和租约 token 保护重复执行。工作流调用期间独立 Session 续租、写回前复核 token；提交歧义进入核验或人工处理。

scheduler 用数据库租约单活，持续恢复过期租约、补投递 pending run、推进到期排期与重试并核验歧义发布。操作指标提供数据库积压和进程心跳；队列深度需独立代理监控。

API、owner、worker、scheduler 启动只检查 Alembic head；迁移独立执行。当前 head=0016_plan_soft_delete。生产 PostgreSQL/Redis，单 Worker 本地开发可用 SQLite。文件存储仍需共享卷，多机器部署需先解决共享存储。

知识按 workspace/索引身份隔离。发布变体冻结正文与素材哈希，审批绑定账号/可见性/AI声明/排期，计划使用完整意图幂等键。server 适配器未激活，历史模拟只读禁执行。

指标按 workspace/platform/content_kind/metric/definition_version/window/unit/value_kind 分组，逐作品取最新；累计量只在同组求和，比例需有效分子分母，未知元数据不参与比较。样本门槛是产品规则，报告保存确定性证据与限制，人工采纳/修改才反馈 Planner。

部署和恢复见 [运维说明](operations.md)。
