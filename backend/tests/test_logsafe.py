import logging

import pytest

from panel import logsafe


@pytest.fixture(autouse=True)
def _install():
    logsafe.install(logging.getLogger("panel"))


def test_log_redacts_key(caplog):
    with caplog.at_level(logging.INFO):
        logging.getLogger("panel").info("calling with sk-abcdefghijklmnop1234")
    assert "sk-abcdefghijklmnop1234" not in caplog.text and "***" in caplog.text


def test_child_logger_and_args_and_bearer(caplog):
    with caplog.at_level(logging.INFO):
        logging.getLogger("panel.child").info("hdr %s", "Bearer abc.def-123")
    assert "abc.def-123" not in caplog.text and "***" in caplog.text


def test_registered_literal_key_redacted(caplog):
    logsafe.register_key("my-custom-secret-key")
    with caplog.at_level(logging.INFO):
        logging.getLogger("panel").info("key=my-custom-secret-key end")
    assert "my-custom-secret-key" not in caplog.text


def test_exception_text_redacted(caplog):
    with caplog.at_level(logging.INFO):
        try:
            raise ValueError("boom sk-abcdefghijklmnop9999")
        except ValueError:
            logging.getLogger("panel").exception("failed")
    assert "sk-abcdefghijklmnop9999" not in caplog.text


def test_malformed_format_never_raises_at_caller(caplog):
    with caplog.at_level(logging.INFO):
        logging.getLogger("panel").info("bad %d sk-abcdefghijklmnop1234", "not-a-number")
        logging.getLogger("panel").info("too few %s %s", "one")
    assert "bad" in caplog.text and "too few" in caplog.text
    assert "sk-abcdefghijklmnop1234" not in caplog.text
