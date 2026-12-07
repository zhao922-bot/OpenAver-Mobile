import asyncio
import traceback
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from core import anthropic_client as claude
from core.ai_services.connections import fetch_provider_models
from core.cloud_translate import TranslateError


@pytest.fixture
def client(monkeypatch):
    mock = AsyncMock()
    manager = MagicMock()
    manager.__aenter__.return_value = mock
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: manager)
    return mock


def encoding_error():
    return UnicodeEncodeError('ascii', 'fixture', 0, 1, 'fixture-key-marker')


def assert_safe_error(exc, caplog):
    assert exc.kind == 'auth_failed' and exc.error_type == 'invalid_api_key_format'
    assert 'fixture-key-marker' not in ''.join(traceback.format_exception(exc))
    assert 'fixture-key-marker' not in caplog.text


@pytest.mark.parametrize('operation', ['translation', 'vision', 'models'])
def test_claude_encoding_failure_has_safe_typed_error(client, operation, caplog):
    client.post.side_effect = client.get.side_effect = encoding_error()
    if operation == 'translation':
        call = claude.request_translation('fixture', 'model', 'sample', timeout=1)
    elif operation == 'vision':
        call = claude.request_vision('fixture', 'model', 'system', 'sample', 'data:image/jpeg;base64,YQ==', timeout=1)
    else:
        call = claude.list_models('fixture', timeout=1)
    with pytest.raises(claude.AnthropicError) as caught:
        asyncio.run(call)
    assert_safe_error(caught.value, caplog)


@pytest.mark.parametrize('provider', ['gemini', 'openai_official', 'ollama'])
def test_model_query_handles_header_encoding_locally(client, provider, caplog):
    client.get.side_effect = encoding_error()
    with pytest.raises(TranslateError) as caught:
        asyncio.run(fetch_provider_models(provider, 'http://localhost', 'fixture'))
    assert_safe_error(caught.value, caplog)


@pytest.mark.parametrize('provider,body', [('claude', {'data': None}), ('ollama', {'models': None}),
                                          ('gemini', None), ('openai', {'data': None})])
def test_null_model_lists(client, provider, body):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = body
    client.get.return_value = response
    assert asyncio.run(fetch_provider_models(provider, 'http://localhost', 'fixture')) == []


def test_null_message_blocks_preserve_text():
    assert claude.extract_text({'content': [None, {'type': 'text', 'text': None},
                                          {'type': 'text', 'text': 'Sample'}]}) == 'Sample'
