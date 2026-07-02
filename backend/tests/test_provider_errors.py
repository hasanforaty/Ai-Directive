"""provider_error_text turns raw provider/LiteLLM failures into actionable text."""

from app.model_runtime import provider_error_text


def test_missing_key_becomes_settings_hint():
    exc = Exception(
        "litellm.InternalServerError: OpenAIException - Missing credentials. "
        "Please pass an `api_key`, or set the `OPENAI_API_KEY` environment variable."
    )
    text = provider_error_text("gpt-4o", exc)
    assert "Settings" in text and "API key" in text
    assert "Missing credentials" in text  # raw detail preserved


def test_ollama_connection_failure_points_at_daemon():
    text = provider_error_text("ollama/qwen2.5-coder-7b:latest", Exception("Connection refused"))
    assert "Ollama" in text and "running" in text


def test_model_not_found_points_at_models_page():
    text = provider_error_text("ollama/nope:latest", Exception('model "nope:latest" not found'))
    assert "Models page" in text


def test_rate_limit_mentions_retry():
    text = provider_error_text("ollamacloud/gpt-oss:20b", Exception("429 rate limit exceeded"))
    assert "Ollama Cloud" in text and "retry" in text.lower()


def test_unknown_errors_pass_through_verbatim():
    text = provider_error_text("gpt-4o", Exception("something completely novel went wrong"))
    assert text == "something completely novel went wrong"


def test_long_raw_detail_is_truncated():
    raw = "Missing credentials " + "x" * 500
    text = provider_error_text("gpt-4o", Exception(raw))
    assert "…" in text and len(text) < 500
