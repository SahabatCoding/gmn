"""Helper retry berbasis tenacity (default usulan: 3 percobaan, jeda 5 menit)."""

import logging

from tenacity import before_sleep_log, retry, stop_after_attempt, wait_fixed


def with_retry(max_attempts: int = 3, wait_seconds: int = 300):
    """Decorator retry. Exception terakhir di-raise ulang setelah percobaan habis."""
    return retry(
        stop=stop_after_attempt(max_attempts),
        wait=wait_fixed(wait_seconds),
        before_sleep=before_sleep_log(logging.getLogger(__name__), logging.WARNING),
        reraise=True,
    )
