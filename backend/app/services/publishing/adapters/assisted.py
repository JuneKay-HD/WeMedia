"""Assisted adapter: hands off manual instructions, never claims publication.

Used for platforms where only share-SDK/H5/manual flows exist (e.g.
xiaohongshu image posts, douyin H5 share). The job moves to
NEEDS_MANUAL_ACTION and a human completes the post in the official app,
then reports the result via manual-report.
"""

from app.services.publishing.adapters.base import JobContext, PublishAdapter, SubmitResult


class AssistedAdapter(PublishAdapter):
    mode = "assisted"

    def submit(self, context: JobContext) -> SubmitResult:
        payload = context.variant.payload
        return SubmitResult(
            outcome="handoff_ready",
            receipt={
                "adapter": "assisted",
                "platform": context.account.platform,
                "instructions": "在官方客户端/创作平台手动发布，然后回报外部作品 ID。",
                "payload_preview": {k: payload.get(k) for k in ("title", "body", "summary")},
                "asset_ids": context.variant.asset_ids,
            },
        )
