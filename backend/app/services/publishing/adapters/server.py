"""Server-mode adapter placeholder (Phase C).

No real HTTP endpoints are implemented here on purpose: per project rules we
must not invent API URLs, SDK parameters or success results. A real adapter
requires (1) a user-confirmed test account with the platform-approved scopes,
(2) official documentation re-verified at implementation time, and (3) HTTP
Mock contract tests before any live call.

Until then, server-mode submissions fail closed with ``auth_required`` and
the job service moves the job to AUTH_REQUIRED; nothing is published.
"""

from app.services.publishing.adapters.base import JobContext, PublishAdapter, SubmitResult


class UnactivatedServerAdapter(PublishAdapter):
    mode = "server"

    def submit(self, context: JobContext) -> SubmitResult:
        return SubmitResult(
            outcome="auth_required",
            error=(
                f"Server adapter for {context.account.platform} is not activated. "
                "Provide an approved account and verify official platform documentation first."
            ),
            retryable=False,
            receipt={"adapter": "server", "activated": False},
        )
