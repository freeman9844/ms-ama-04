import logging

import pytest

from runtime.logsetup import NOISY_LOGGERS, configure_logging


@pytest.fixture
def restore_levels():
    names = ["", "runtime.worker", *NOISY_LOGGERS]
    saved = {n: logging.getLogger(n).level for n in names}
    yield
    for n, level in saved.items():
        logging.getLogger(n).setLevel(level)


def test_sdk_loggers_warning_app_loggers_info(restore_levels):
    logging.getLogger("azure").setLevel(logging.NOTSET)
    configure_logging()
    assert logging.getLogger("azure").getEffectiveLevel() == logging.WARNING
    assert logging.getLogger("azure.core.pipeline.policies.http_logging_policy").getEffectiveLevel() == logging.WARNING
    assert logging.getLogger("azure.servicebus._pyamqp.aio").getEffectiveLevel() == logging.WARNING
    assert logging.getLogger("urllib3.connectionpool").getEffectiveLevel() == logging.WARNING
    assert logging.getLogger("runtime.worker").getEffectiveLevel() == logging.INFO
