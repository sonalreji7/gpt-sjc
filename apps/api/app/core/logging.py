"""Central logging setup.

Operational logs must be useful without leaking secrets or student PII:
never log API keys, tokens, full document text of private material, or
personal data. Log identifiers (document/job ids), sizes, and outcomes.
"""

import logging
import sys

from app.core.config import get_settings


def configure_logging() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        stream=sys.stdout,
        force=True,
    )
