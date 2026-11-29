"""Publishing adapters package.

Only real execution modes are registered: ``assisted`` hand-off and
``server`` (fail-closed until a platform adapter is activated with verified
documentation and approved credentials). The historical ``mock`` adapter was
removed; legacy mock jobs remain readable but can never be executed.
"""

from app.services.publishing.adapters.assisted import AssistedAdapter
from app.services.publishing.adapters.base import JobContext, PublishAdapter, SubmitResult
from app.services.publishing.adapters.server import UnactivatedServerAdapter

__all__ = [
    "AssistedAdapter",
    "JobContext",
    "PublishAdapter",
    "SubmitResult",
    "UnactivatedServerAdapter",
]
