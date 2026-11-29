# Content and Media API

Interactive OpenAPI documentation is available at `http://localhost:8000/docs`.

All business endpoints require a bearer token from `POST /api/v1/auth/login`.
Media playback endpoints accept a dedicated resource-scoped `?media_token=` grant (5 minute expiry), never a session `access_token`. Issue grants via the authenticated media-token/download-token endpoints because `<audio>`/`<video>` elements cannot set headers.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/v1/health` | Verify the API and database |
| POST | `/api/v1/auth/login` | Log in, returns bearer token |
| POST | `/api/v1/auth/logout` | Revoke the current token |
| GET | `/api/v1/auth/me` | Current user and memberships |
| POST | `/api/v1/auth/members` | Add a workspace member (owner only) |
| POST | `/api/v1/tasks` | Create a text-generation task |
| GET | `/api/v1/tasks/{task_id}` | Read workflow state and text output |
| POST | `/api/v1/tasks/{task_id}/review` | Review text or the generated media |
| PUT | `/api/v1/tasks/{task_id}/content` | Save an editable rejected draft |
| POST | `/api/v1/tasks/{task_id}/revision/complete` | Finish editing and start media generation |
| POST | `/api/v1/tasks/{task_id}/media/retry` | Retry a rejected or failed media run |
| GET | `/api/v1/tasks/{task_id}/audio` | Download or play generated narration |
| GET | `/api/v1/tasks/{task_id}/video` | Download or play generated video |
| GET | `/api/v1/tasks/{task_id}/subtitles` | Download generated SRT subtitles |
| POST | `/api/v1/publishing/platform-accounts` | Register a platform account (credentials stored encrypted) |
| GET | `/api/v1/publishing/platform-accounts` | List platform accounts (never returns secrets) |
| POST | `/api/v1/publishing/tasks/{task_id}/variants` | Create a frozen-able platform variant revision |
| GET | `/api/v1/publishing/tasks/{task_id}/variants` | List variant revisions of a task |
| POST | `/api/v1/publishing/variants/{variant_id}/approvals` | Approve a variant for a specific account |
| GET | `/api/v1/publishing/variants/{variant_id}/approvals` | List approvals of a variant |
| GET | `/api/v1/publishing/platforms/capabilities` | Verified platform capability matrix |
| POST | `/api/v1/publishing/publish-plans` | Create a publish plan (Idempotency-Key header, `?dry_run=`) |
| GET | `/api/v1/publishing/publish-plans/{plan_id}` | Read plan with refreshed job summary |
| POST | `/api/v1/publishing/publish-jobs/{job_id}/cancel` | Cancel a not-yet-submitted job |
| POST | `/api/v1/publishing/publish-jobs/{job_id}/reschedule` | Reschedule a not-yet-submitted job |
| POST | `/api/v1/publishing/publish-jobs/{job_id}/retry` | Requeue a failed/manual job |
| POST | `/api/v1/publishing/publish-jobs/{job_id}/manual-report` | Record a human-completed external post |
| POST | `/api/v1/analytics/imports/preview` | Preview a UTF-8 metric CSV upload |
| POST | `/api/v1/analytics/imports/{batch_id}/confirm` | Confirm a previewed import |
| POST | `/api/v1/analytics/imports/{batch_id}/revert` | Soft-revert a confirmed import |
| GET | `/api/v1/analytics/overview` | Aggregate only latest comparable snapshots |
| GET | `/api/v1/analytics/audiences` | Read aggregate audience availability |
| POST | `/api/v1/insights/reports` | Generate an evidence-backed insight report |
| GET | `/api/v1/insights/reports` | List insight reports |
| POST | `/api/v1/insights/reports/{report_id}/suggestions/{suggestion_id}/feedback` | Adopt, modify or reject a suggestion |
| GET | `/api/v1/insights/adopted` | List only suggestions eligible for Planner |
| GET/PUT | `/api/v1/insights/preferences[/{key}]` | Read or save creator preferences |
| POST | `/api/v1/platform-webhooks/{platform}` | Receive an HMAC-signed publish event |
| POST | `/api/v1/knowledge/documents` | Chunk and embed one knowledge document |
| POST | `/api/v1/knowledge/search` | Test semantic retrieval |
| GET | `/api/v1/knowledge/stats` | Read document, chunk, and model counts |

`POST /api/v1/tasks` accepts `content_kind` (`short_video` default, `article`,
`image_post`); non-video kinds skip TTS/video and finish at `READY_TO_PUBLISH`
after text approval.

Approving a variant freezes that revision; creating a newer revision supersedes
its approvals, and the approval hash binds payload, referenced asset hashes,
account, visibility, AI disclosure and schedule.

The task endpoint returns `202 Accepted`. Text approval, or completing an edited
draft, queues the independent media graph. FastAPI currently executes both graphs
through in-process background tasks; the worker entry points are kept separate so a
durable queue can replace the dispatcher without changing either graph.

Metric CSV columns are `account_external_id, external_post_id, metric, window,
observed_at, value`; optional columns are `unit, value_kind,
availability_reason, platform`. Empty values remain unavailable rather than zero.

Webhooks use the generic envelope `event_id, job_id, status, occurred_at` plus
`external_post_id` for `PUBLISHED`. Sign the exact raw request body using HMAC-SHA256
and `APP_WEBHOOK_SECRET`, and send `X-Signature: sha256=<hex>`. This generic contract
is not a claim that any platform natively uses it; platform-specific signature
adapters must be verified during activation. Receipts deduplicate event IDs and
terminal jobs ignore late status changes.

To recover expired leases and pending events manually, run from `backend/`:
`.venv/Scripts/python.exe -m app.cli.recover_publishing WORKSPACE_ID`.


## P7–P9 contract update (2026-11-07)

- `workspace_id` selects the active membership for tasks, knowledge, assets, publishing and analytics. Writes require owner/editor in that workspace. Missing selection for multiple memberships returns workspace_required.
- `GET /tasks?limit=20&offset=0` and `GET /publishing/publish-plans?limit=20&offset=0`: `{items,total}`; limit 1–100.
- `POST /tasks/{task_id}/media-token` with `{kind:"audio"|"video"|"subtitles"}`: `{token,expires_in:300}`. Valid only on the exact media route; revoked sessions immediately invalidate grants.
- `POST /tasks/assets/{asset_id}/download-token`: same scoped grant for `GET /tasks/assets/{asset_id}/download?media_token=...`. Business endpoints reject query session tokens.
- `GET /publishing/platforms/capabilities`: adds executable/disabled_reason; server adapters remain unactivated.
- `GET /analytics/overview`: groups include platform/content_kind/metric/definition_version/window/unit/value_kind, value (nullable), missing_count/sample_size/comparable. Legacy totals contains a metric only if there is exactly one homogeneous group. Both overview and report generation accept these grouping filters.
- CSV optional columns: platform, content_kind, published_at, definition_version, unit, value_kind, numerator, denominator. Known PublishedPost/variant metadata is reused. Unknown metadata stays NULL; rate aggregation requires valid weights and ratio/percent units. Import/revert remain audited; identical files cannot be imported twice. Conflicting identical observation keys require a new timestamp or definition version.
- Reports use provider=deterministic and record filters, snapshot IDs, group sizes, coverage (NULL when denominator unknown), calculation version and limitations. Ten same-group posts and three per comparison group are product thresholds, not statistical significance.
- `GET /operations?workspace_id=...`: owner-only Outbox/Job/expired lease counters, oldest pending time and process heartbeats. broker_queue_depth is NULL pending external monitoring.
- Startup checks Alembic head; upgrades are a separate `alembic upgrade head` command. See operations.md for deployment and test limitations.
