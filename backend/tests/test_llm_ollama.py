"""Tests for the Ollama-native LLM provider path."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from src.config import Settings
from src.llm import LLMClient, LLMError


def _ollama_settings() -> Settings:
    return Settings(
        llm_provider="ollama",
        llm_base_url="https://ollama.com",
        llm_api_key="test-token",
        llm_model="gpt-oss:120b",
        llm_temperature=0.5,
        llm_timeout_seconds=30,
        llm_max_retries=2,
        checkpointer_backend="sqlite",
        sqlite_path=".data/test-checkpoints.sqlite3",
        output_dir=".data/test-outputs",
        reranker_backend="none",
        embedding_base_url="http://localhost:11434/v1",
        embedding_api_key="ollama",
        embedding_model="nomic-embed-text",
        postgres_uri="postgresql://test:test@localhost:5432/test",
        milvus_uri="http://localhost:19530",
    )


def test_ollama_provider_calls_native_api():
    settings = _ollama_settings()
    client = LLMClient(settings)

    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = {
        "message": {"role": "assistant", "content": "The sky is blue."}
    }

    with patch("httpx.post", return_value=mock_response) as mock_post:
        result = client.invoke("You are helpful.", "Why is the sky blue?")

    assert result == "The sky is blue."
    mock_post.assert_called_once()
    args, kwargs = mock_post.call_args
    assert args[0] == "https://ollama.com/api/chat"
    assert kwargs["headers"]["Authorization"] == "Bearer test-token"
    assert kwargs["json"]["model"] == "gpt-oss:120b"
    assert kwargs["json"]["stream"] is False
    assert kwargs["json"]["options"]["temperature"] == 0.5


def test_ollama_provider_retries_and_raises():
    settings = _ollama_settings()
    client = LLMClient(settings)

    with patch("httpx.post", side_effect=ConnectionError("offline")):
        with pytest.raises(LLMError, match="Ollama LLM call failed"):
            client.invoke("system", "user")


def test_openai_provider_ignores_ollama_path():
    """Default openai provider still uses ChatOpenAI."""
    settings = Settings(
        llm_provider="openai",
        llm_base_url="http://localhost:11434/v1",
        llm_api_key="ollama",
        llm_model="qwen2.5:7b",
        checkpointer_backend="sqlite",
        sqlite_path=".data/test-checkpoints.sqlite3",
        output_dir=".data/test-outputs",
        reranker_backend="none",
        embedding_base_url="http://localhost:11434/v1",
        embedding_api_key="ollama",
        embedding_model="nomic-embed-text",
        postgres_uri="postgresql://test:test@localhost:5432/test",
        milvus_uri="http://localhost:19530",
    )
    client = LLMClient(settings)
    assert client._provider == "openai"


# ---------------------------------------------------------------------------
# LLMClient.stream
# ---------------------------------------------------------------------------


def _openai_settings() -> Settings:
    return Settings(
        llm_provider="openai",
        llm_base_url="http://localhost:11434/v1",
        llm_api_key="ollama",
        llm_model="qwen2.5:7b",
        checkpointer_backend="sqlite",
        sqlite_path=".data/test-checkpoints.sqlite3",
        output_dir=".data/test-outputs",
        reranker_backend="none",
        embedding_base_url="http://localhost:11434/v1",
        embedding_api_key="ollama",
        embedding_model="nomic-embed-text",
        postgres_uri="postgresql://test:test@localhost:5432/test",
        milvus_uri="http://localhost:19530",
    )


def _chunk(content, usage=None):
    chunk = MagicMock()
    chunk.content = content
    chunk.usage_metadata = usage
    return chunk


def _stream_cm(lines):
    """Context-manager double for ``httpx.stream`` returning NDJSON lines."""
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.iter_lines.return_value = iter(lines)
    cm = MagicMock()
    cm.__enter__.return_value = resp
    cm.__exit__.return_value = False
    return cm


def test_openai_stream_yields_tokens_and_usage():
    client = LLMClient(_openai_settings())
    client._chat = MagicMock()
    client._chat.stream.return_value = iter(
        [
            _chunk("The "),
            _chunk([{"type": "text", "text": "sky."}]),  # content-block list
            _chunk("", {"input_tokens": 21, "output_tokens": 9}),
        ]
    )

    tokens = list(client.stream("system", "user"))

    assert tokens == ["The ", "sky."]
    assert client.total_input_tokens == 21
    assert client.total_output_tokens == 9
    args, _ = client._chat.stream.call_args
    assert args[0] == [("system", "system"), ("user", "user")]


def test_openai_stream_without_usage_leaves_counters():
    client = LLMClient(_openai_settings())
    client._chat = MagicMock()
    client._chat.stream.return_value = iter([_chunk("hi"), _chunk("!")])

    assert list(client.stream("s", "u")) == ["hi", "!"]
    assert client.total_input_tokens == 0
    assert client.total_output_tokens == 0


def test_openai_stream_error_raises_llmerror():
    client = LLMClient(_openai_settings())
    client._chat = MagicMock()
    client._chat.stream.side_effect = ConnectionError("offline")

    with pytest.raises(LLMError, match="LLM stream failed"):
        list(client.stream("s", "u"))


def test_ollama_stream_parses_ndjson_and_usage():
    settings = _ollama_settings()
    client = LLMClient(settings)
    lines = [
        '{"message": {"role": "assistant", "content": "The "}, "done": false}',
        '{"message": {"role": "assistant", "content": "sky."}, "done": false}',
        "",
        '{"message": {"role": "assistant", "content": ""}, "done": true,'
        ' "prompt_eval_count": 11, "eval_count": 7}',
    ]

    with patch("httpx.stream", return_value=_stream_cm(lines)) as mock_stream:
        tokens = list(client.stream("system", "user"))

    assert tokens == ["The ", "sky."]
    assert client.total_input_tokens == 11
    assert client.total_output_tokens == 7
    args, kwargs = mock_stream.call_args
    assert args[0] == "POST"
    assert args[1] == "https://ollama.com/api/chat"
    assert kwargs["headers"]["Authorization"] == "Bearer test-token"
    assert kwargs["json"]["stream"] is True


def test_ollama_stream_retries_before_first_token():
    settings = _ollama_settings()
    client = LLMClient(settings)
    good = _stream_cm(
        ['{"message": {"content": "ok"}, "done": true, "prompt_eval_count": 3,'
        ' "eval_count": 2}']
    )

    with patch("time.sleep"), patch(
        "httpx.stream", side_effect=[ConnectionError("offline"), good]
    ) as mock_stream:
        tokens = list(client.stream("system", "user"))

    assert tokens == ["ok"]
    assert mock_stream.call_count == 2
    assert client.total_input_tokens == 3
    assert client.total_output_tokens == 2


def test_ollama_stream_no_retry_once_tokens_flow():
    """A connection drop mid-stream raises immediately — no retry."""
    settings = _ollama_settings()
    client = LLMClient(settings)

    def broken_lines():
        yield '{"message": {"content": "Hel"}, "done": false}'
        raise ConnectionError("dropped")

    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.iter_lines.return_value = broken_lines()
    cm = MagicMock()
    cm.__enter__.return_value = resp
    cm.__exit__.return_value = False

    with patch("httpx.stream", return_value=cm) as mock_stream:
        stream = client.stream("system", "user")
        assert next(stream) == "Hel"
        with pytest.raises(LLMError, match="Ollama LLM stream failed"):
            next(stream)

    assert mock_stream.call_count == 1
