"""Setup shared by all pytest-collected test suites."""

import random

from logsync.metrics import metrics


def pytest_runtest_setup() -> None:
    """Give every test an independent, reproducible pseudorandom sequence and full metrics detail."""
    random.seed(0)
    metrics.configure(user_metrics=True, full_operations=True)
