"""A valid-looking Ollama prefix cannot be written as a complete plot."""

import asyncio
import json
from threading import Event
import xml.etree.ElementTree as ET

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from core import translate_service
from core.cloud_translate import TranslateError
from core.database import Video, VideoRepository, init_db
from core.i18n import t
from core.path_utils import to_file_uri
from core.plot_backfill import PlotBackfillCandidate, PlotTranslationBatch
from core.title_language import plot_translation_result_issue
from web.routers import scanner, translate


SOURCE = "これは最初の場面です。\n\nチームはようやく駅に到着します。"
PREFIX = "This is the first scene."
COMPLETE = f"{PREFIX}\n\nThe team finally reaches the station."
CONFIG = {"general": {"locale": "en"}, "translate": {"enabled": True}, "gallery": {}}


@pytest.fixture
def ollama(monkeypatch):
    response = {"done": True, "done_reason": "length", "message": {"content": PREFIX}}

    def handle(request):
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        assert request.method == "POST"
        return httpx.Response(200, json=response)

    async_client = httpx.AsyncClient
    monkeypatch.setattr(translate_service.httpx, "AsyncClient", lambda **kwargs: async_client(
        transport=httpx.MockTransport(handle), **kwargs,
    ))
    service = translate_service.OllamaTranslateService(
        {"url": "http://127.0.0.1:11434", "model": "test"}, "en",
    )
    monkeypatch.setattr(translate, "get_translate_service", lambda: service)
    return service, response


def test_ollama_plot_rejects_length_even_if_partial_text_passes_language_check(ollama):
    service, _ = ollama
    assert plot_translation_result_issue(SOURCE, PREFIX, "en") is None

    with pytest.raises(TranslateError) as raised:
        asyncio.run(service.translate_plot_or_raise(SOURCE))

    assert raised.value.kind == "truncated"
    assert raised.value.error_type == "length"


@pytest.mark.parametrize("done_reason", [None, "stop"])
def test_ollama_plot_accepts_complete_legacy_and_normal_responses(ollama, done_reason):
    service, response = ollama
    if done_reason is None:
        del response["done_reason"]
    else:
        response["done_reason"] = done_reason
    response["message"]["content"] = COMPLETE

    assert asyncio.run(service.translate_plot_or_raise(SOURCE)) == COMPLETE


@pytest.mark.parametrize("force", [False, True])
def test_detail_translation_returns_localized_failure_for_truncation(ollama, monkeypatch, force):
    monkeypatch.setattr(translate, "load_config", lambda: CONFIG)
    app = FastAPI()
    app.include_router(translate.router)
    with TestClient(app) as client:
        response = client.post("/api/translate", json={"text": SOURCE, "force": force})

    assert response.status_code == 200
    assert response.json() == {
        "success": False,
        "error": t("runtime.translate.truncated", "en"),
        "message": t("runtime.translate.truncated", "en"),
        "reason": "truncated",
    }


def test_batch_keeps_original_nfo_and_retries_complete_ollama_translation(ollama, tmp_path, monkeypatch):
    _, response = ollama
    db = tmp_path / "library.db"
    init_db(db)
    uri = to_file_uri(str(tmp_path / "ABC-123.mp4"))
    VideoRepository(db).upsert(Video(path=uri, number="ABC-123"))
    nfo = tmp_path / "ABC-123.nfo"
    nfo.write_text(f"<movie><plot>{SOURCE}</plot><originalplot>{SOURCE}</originalplot></movie>", encoding="utf-8")
    original_nfo = nfo.read_bytes()
    targets = ((str(nfo), (uri,)),)
    batch = PlotTranslationBatch(db)
    candidate = PlotBackfillCandidate(uri, "ABC-123", "Fixture", (uri,), targets)
    batch.add(candidate, targets, SOURCE)
    monkeypatch.setattr(scanner, "get_db_path", lambda: db)
    monkeypatch.setattr(scanner, "load_config", lambda: CONFIG)
    monkeypatch.setattr(scanner, "get_javbus_lang", lambda: "ja")
    monkeypatch.setattr(scanner, "search_jav", lambda *_a, **_kw: pytest.fail("retried the scraper"))

    def translate_batch():
        events = scanner._plot_backfill_generator(Event(), translation_batch=batch.id)
        return [json.loads(event[6:]) for event in events]

    failed_events = translate_batch()
    failed_item = next(event for event in failed_events if event["type"] == "result-item")
    failed = failed_events[-1]["summary"]

    assert failed_item["success"] is False
    assert failed_item["error_code"] == "translation_truncated"
    assert failed_item["error"] == t("runtime.translate.truncated", "en")
    assert (failed["success"], failed["failed"]) == (0, 1)
    assert failed["failed_items"] == [{
        "path": uri,
        "number": "ABC-123",
        "error_code": "translation_truncated",
        "error": t("runtime.translate.truncated", "en"),
    }]
    assert nfo.read_bytes() == original_nfo
    assert PlotTranslationBatch(db, batch.id).pending()[1] == {uri: SOURCE}

    response["done_reason"] = "stop"
    response["message"]["content"] = COMPLETE
    completed = translate_batch()[-1]["summary"]
    root = ET.fromstring(nfo.read_bytes())

    assert (completed["success"], completed["failed"]) == (1, 0)
    assert root.findtext("plot") == COMPLETE
    assert root.findtext("originalplot") == SOURCE
