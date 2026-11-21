import io
import json

from src.utils.logging_utils import get_logger, setup_logging


def test_secret_values_are_redacted():
    stream = io.StringIO()
    setup_logging(secrets=["supersecret123"], stream=stream)
    get_logger("t").info("calling api with supersecret123")
    assert "supersecret123" not in stream.getvalue()
    assert "***" in stream.getvalue()


def test_url_credentials_are_redacted():
    stream = io.StringIO()
    setup_logging(stream=stream)
    get_logger("t").error("GET https://api.x.com/data?lat=1&appid=abc999&units=metric failed")
    out = stream.getvalue()
    assert "abc999" not in out
    assert "lat=1" in out and "units=metric" in out


def test_secrets_redacted_in_tracebacks():
    stream = io.StringIO()
    setup_logging(stream=stream)
    try:
        raise RuntimeError("failed: https://aqicn.org/feed/@1/?token=tok_leak_77")
    except RuntimeError:
        get_logger("t").exception("boom")
    assert "tok_leak_77" not in stream.getvalue()


def test_json_output_is_valid_and_redacted():
    stream = io.StringIO()
    setup_logging(json_logs=True, secrets=["hunter2hunter2"], stream=stream)
    get_logger("t").warning("key hunter2hunter2", extra={"agent": "alert"})
    record = json.loads(stream.getvalue().strip())
    assert record["level"] == "WARNING"
    assert record["agent"] == "alert"
    assert "hunter2hunter2" not in stream.getvalue()


def test_setup_is_idempotent():
    stream = io.StringIO()
    setup_logging(stream=stream)
    setup_logging(stream=stream)
    get_logger("t").info("once")
    assert stream.getvalue().count("once") == 1
