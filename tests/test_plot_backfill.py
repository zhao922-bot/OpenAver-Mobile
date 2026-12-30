from __future__ import annotations

import json
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from core import nfo_locator
from core.database import Video, VideoRepository, init_db
from core.multipart_group import logical_video_groups
from core.path_utils import to_file_uri
from core.plot_backfill import find_missing_plot_candidates
from core.plot_writeback import fill_empty_nfo_plot
from web.routers import scanner as scanner_router


JAPANESE_SUMMARY = (
    "これは最初の段落です。\n\n"
    "これは二番目の段落で、作品の内容を詳しく説明します。"
)
CHINESE_SUMMARY = "这是第一段。\n\n这是第二段，详细说明作品内容。"


def _drain_events(generator):
    events = []
    for raw in generator:
        if raw.startswith("data: "):
            events.append(json.loads(raw[6:].strip()))
    return events


def _configure_empty_output_root(monkeypatch):
    monkeypatch.setattr(
        nfo_locator,
        "resolve_owning_output_root",
        lambda _path, _config: None,
    )


def test_missing_plot_candidates_require_existing_nfo_and_empty_plot(
    tmp_path,
    monkeypatch,
):
    _configure_empty_output_root(monkeypatch)
    existing = tmp_path / "ABC-101.mp4"
    existing.write_bytes(b"video")
    (tmp_path / "ABC-101.nfo").write_text(
        "<movie><plot>已有简介</plot></movie>",
        encoding="utf-8",
    )
    empty = tmp_path / "ABC-102.mp4"
    empty.write_bytes(b"video")
    (tmp_path / "ABC-102.nfo").write_text(
        "<movie><plot> </plot></movie>",
        encoding="utf-8",
    )
    no_nfo = tmp_path / "ABC-103.mp4"
    no_nfo.write_bytes(b"video")

    rows = [
        Video(
            path=to_file_uri(str(existing)),
            number="ABC-101",
            title="Existing",
        ),
        Video(
            path=to_file_uri(str(empty)),
            number="ABC-102",
            title="Empty",
        ),
        Video(
            path=to_file_uri(str(no_nfo)),
            number="ABC-103",
            title="No NFO",
        ),
    ]

    candidates = find_missing_plot_candidates(
        logical_video_groups(rows, {}),
        {},
        {},
    )

    assert len(candidates) == 1
    assert candidates[0].number == "ABC-102"
    assert candidates[0].nfo_paths == (
        str(tmp_path / "ABC-102.nfo"),
    )


def test_fill_empty_nfo_plot_never_overwrites_existing_plot(tmp_path):
    nfo = tmp_path / "ABC-104.nfo"
    original = (
        "<?xml version='1.0' encoding='utf-8'?>"
        "<movie><title>Title</title><plot>已有简介</plot></movie>"
    )
    nfo.write_text(original, encoding="utf-8")

    changed = fill_empty_nfo_plot(
        nfo,
        new_plot="不应覆盖",
        new_original="来源简介",
    )

    assert changed is False
    root = ET.fromstring(nfo.read_bytes())
    assert root.findtext("plot") == "已有简介"
    assert root.find("originalplot") is None


@pytest.mark.parametrize("source", ["auto", "javbus"])
def test_plot_search_saves_source_before_separate_translation(
    tmp_path,
    monkeypatch,
    source,
):
    _configure_empty_output_root(monkeypatch)
    video_path = tmp_path / "ABC-105.mp4"
    video_path.write_bytes(b"video")
    nfo_path = tmp_path / "ABC-105.nfo"
    nfo_path.write_text(
        "<movie><title>ABC-105</title><plot /></movie>",
        encoding="utf-8",
    )
    db_path = tmp_path / "openaver.db"
    init_db(db_path)
    video_uri = to_file_uri(str(video_path))
    VideoRepository(db_path).upsert(
        Video(
            path=video_uri,
            number="ABC-105",
            title="日本語タイトル",
            nfo_mtime=0,
        )
    )

    calls = []
    class FakeService:
        async def translate_plot_or_raise(self, plot, context):
            calls.append(plot)
            assert plot == JAPANESE_SUMMARY
            assert context["number"] == "ABC-105"
            return CHINESE_SUMMARY

    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(
        scanner_router,
        "load_config",
        lambda: {
            "general": {"locale": "zh-CN"},
            "sources": [{"id": "javbus", "enabled": True}],
            "translate": {"enabled": True},
            "gallery": {"path_mappings": {}},
        },
    )
    monkeypatch.setattr(scanner_router, "get_javbus_lang", lambda: "zh-tw")
    def search(number, **kwargs):
        assert number == "ABC-105"
        assert kwargs["source"] == source
        return {"_summary": JAPANESE_SUMMARY}

    monkeypatch.setattr(scanner_router, "search_jav", search)
    monkeypatch.setattr(
        "web.routers.translate.get_translate_service",
        lambda: FakeService(),
    )

    events = _drain_events(
        scanner_router._plot_backfill_generator(threading.Event(), source=source)  # noqa: SLF001
    )

    root = ET.fromstring(nfo_path.read_bytes())
    assert root.findtext("plot") == JAPANESE_SUMMARY
    assert root.findtext("originalplot") == JAPANESE_SUMMARY
    assert events[-1]["summary"]["success"] == 1
    assert events[-1]["summary"]["failed"] == 0
    result = next(
        event for event in events if event.get("type") == "result-item"
    )
    assert result["updated_nfo_count"] == 1
    assert result["preview"].startswith("これは最初の段落")
    assert VideoRepository(db_path).get_by_path(
        video_uri
    ).nfo_mtime == pytest.approx(nfo_path.stat().st_mtime)
    assert calls == []
    batch_id = events[-1]["summary"]["translation_batch"]
    translated = _drain_events(scanner_router._plot_backfill_generator(
        threading.Event(), translation_batch=batch_id))
    assert translated[-1]["summary"]["success"] == 1
    root = ET.fromstring(nfo_path.read_bytes())
    assert root.findtext("plot") == CHINESE_SUMMARY
    assert root.findtext("originalplot") == JAPANESE_SUMMARY
    assert any(
        event.get("type") == "log"
        and "これは最初の段落" in event.get("message", "")
        for event in events
    )


def test_multipart_plot_backfill_is_one_item_and_fills_every_empty_nfo(
    tmp_path,
    monkeypatch,
):
    _configure_empty_output_root(monkeypatch)
    db_path = tmp_path / "openaver.db"
    init_db(db_path)
    repo = VideoRepository(db_path)
    video_uris = []
    nfo_paths = []
    for part in (1, 2):
        video_path = tmp_path / f"ABC-106-cd{part}.mp4"
        video_path.write_bytes(b"video")
        nfo_path = tmp_path / f"ABC-106-cd{part}.nfo"
        nfo_path.write_text("<movie><plot /></movie>", encoding="utf-8")
        video_uri = to_file_uri(str(video_path))
        video_uris.append(video_uri)
        nfo_paths.append(nfo_path)
        repo.upsert(
            Video(
                path=video_uri,
                number="ABC-106",
                title="日本語タイトル",
            )
        )

    calls = []

    class FakeService:
        async def translate_plot_or_raise(self, plot, _context):
            return CHINESE_SUMMARY

    def fake_search(number, **_kwargs):
        calls.append(number)
        return {"_summary": JAPANESE_SUMMARY}

    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(
        scanner_router,
        "load_config",
        lambda: {
            "general": {"locale": "zh-CN"},
            "translate": {"enabled": True},
            "gallery": {"path_mappings": {}},
        },
    )
    monkeypatch.setattr(scanner_router, "get_javbus_lang", lambda: "zh-tw")
    monkeypatch.setattr(scanner_router, "search_jav", fake_search)
    monkeypatch.setattr(
        "web.routers.translate.get_translate_service",
        lambda: FakeService(),
    )

    events = _drain_events(
        scanner_router._plot_backfill_generator(threading.Event())  # noqa: SLF001
    )
    result_items = [
        event for event in events if event.get("type") == "result-item"
    ]

    assert calls == ["ABC-106"]
    assert len(result_items) == 1
    assert result_items[0]["updated_nfo_count"] == 2
    for nfo_path in nfo_paths:
        root = ET.fromstring(nfo_path.read_bytes())
        assert root.findtext("plot") == JAPANESE_SUMMARY
        assert root.findtext("originalplot") == JAPANESE_SUMMARY
    batch_id = events[-1]['summary']['translation_batch']
    translated = _drain_events(scanner_router._plot_backfill_generator(threading.Event(), translation_batch=batch_id))
    assert translated[-1]['summary']['success'] == 1
    assert next(e for e in translated if e['type']=='result-item')['updated_nfo_count'] == 2
    for nfo_path in nfo_paths:
        assert ET.fromstring(nfo_path.read_bytes()).findtext('plot') == CHINESE_SUMMARY


def test_plot_backfill_frontend_contract():
    root = Path(__file__).resolve().parents[1]
    template = (
        root
        / "app/src/main/python/web/templates/scanner.html"
    ).read_text(encoding="utf-8")
    state = (
        root
        / "app/src/main/python/web/static/js/pages/scanner/state-batch.js"
    ).read_text(encoding="utf-8")
    scanner = (
        root
        / "app/src/main/python/web/routers/scanner.py"
    ).read_text(encoding="utf-8")

    assert '@router.post("/backfill-plots")' in scanner
    assert "openElementPicker()" in template
    assert "openMaintenanceSourcePicker('plots')" not in template
    assert "openMaintenanceSourcePicker('samples')" not in template
    assert "plotBackfillDrilldownPayload" in template
    assert "url: '/api/gallery/backfill-elements'" in state
    assert "taskKind: 'element-backfill'" in state


@pytest.fixture
def saved_plot_batch(tmp_path, monkeypatch):
    _configure_empty_output_root(monkeypatch)
    db = tmp_path / 'batch.db'
    init_db(db)
    path = tmp_path / 'ABC-201.mp4'
    path.write_bytes(b'video')
    nfo = path.with_suffix('.nfo')
    nfo.write_text('<movie><plot /></movie>', encoding='utf-8')
    repo = VideoRepository(db)
    repo.upsert(Video(path=to_file_uri(str(path)), number='ABC-201'))
    old = tmp_path / 'ABC-202.nfo'
    old.write_text('<movie><plot>'+JAPANESE_SUMMARY+'</plot></movie>', encoding='utf-8')
    repo.upsert(Video(path=to_file_uri(str(tmp_path/'ABC-202.mp4')), number='ABC-202'))
    config={'general':{'locale':'zh-CN'},'translate':{'enabled':False},'gallery':{'path_mappings':{}}}
    monkeypatch.setattr(scanner_router,'load_config',lambda:config)
    monkeypatch.setattr(scanner_router,'get_db_path',lambda:db)
    monkeypatch.setattr(scanner_router,'get_javbus_lang',lambda:'ja')
    monkeypatch.setattr(scanner_router,'search_jav',lambda *_args,**_kw:{'_summary':JAPANESE_SUMMARY})
    monkeypatch.setattr('web.routers.translate.get_translate_service',lambda:pytest.fail('search initialized AI'))
    events=_drain_events(scanner_router._plot_backfill_generator(threading.Event()))
    assert events[-1]['summary']['success']==1
    assert ET.fromstring(nfo.read_bytes()).findtext('plot')==JAPANESE_SUMMARY
    config['translate']['enabled']=True
    monkeypatch.setattr(scanner_router,'search_jav',lambda *_args,**_kw:pytest.fail('translation re-scraped'))
    return events[-1]['summary']['translation_batch'], nfo, old, config


def test_translation_failure_keeps_saved_source_and_retry_uses_only_this_batch(saved_plot_batch, monkeypatch):
    batch,nfo,old,config=saved_plot_batch
    class Failing:
        async def translate_plot_or_raise(self,*_):
            raise RuntimeError('test failure')
    monkeypatch.setattr('web.routers.translate.get_translate_service',lambda:Failing())
    failed=_drain_events(scanner_router._plot_backfill_generator(threading.Event(),translation_batch=batch))
    assert failed[-1]['summary']['failed']==1
    assert ET.fromstring(nfo.read_bytes()).findtext('plot')==JAPANESE_SUMMARY
    config['general']['locale']='en'
    seen=[]
    class Working:
        async def translate_plot_or_raise(self,plot,context):
            seen.append(context['number'])
            return 'This is the complete synopsis in English.'
    monkeypatch.setattr('web.routers.translate.get_translate_service',lambda:Working())
    retried=_drain_events(scanner_router._plot_backfill_generator(threading.Event(),translation_batch=batch))
    assert retried[-1]['summary']['success']==1
    assert seen==['ABC-201']
    assert ET.fromstring(nfo.read_bytes()).findtext('originalplot')==JAPANESE_SUMMARY
    assert ET.fromstring(old.read_bytes()).findtext('plot')==JAPANESE_SUMMARY
    again=_drain_events(scanner_router._plot_backfill_generator(threading.Event(),translation_batch=batch))
    assert again[-1]['summary']['success']==0
    assert seen==['ABC-201']


def test_edit_during_translation_is_not_overwritten(saved_plot_batch,monkeypatch):
    batch,nfo,_old,_config=saved_plot_batch
    class Editing:
        async def translate_plot_or_raise(self,*_):
            nfo.write_text('<movie><plot>Manually edited</plot></movie>',encoding='utf-8')
            return CHINESE_SUMMARY
    monkeypatch.setattr('web.routers.translate.get_translate_service',lambda:Editing())
    events=_drain_events(scanner_router._plot_backfill_generator(threading.Event(),translation_batch=batch))
    assert events[-1]['summary']['skipped']==1
    assert ET.fromstring(nfo.read_bytes()).findtext('plot')=='Manually edited'


def test_empty_library_has_no_historical_translation_options(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner_router, 'get_db_path', lambda: tmp_path / 'missing.db')
    result = scanner_router.check_missing()
    assert result['success'] and 'pending_plot_translations' not in result['data']


def test_maintenance_check_does_not_return_or_change_old_batches(saved_plot_batch):
    from core.plot_backfill import PlotTranslationBatch
    token, nfo, _old, _config = saved_plot_batch
    batch = PlotTranslationBatch(scanner_router.get_db_path(), token)
    before = batch.path.read_bytes(), nfo.read_bytes()
    result = scanner_router.check_missing()
    assert result['success'] and 'pending_plot_translations' not in result['data']
    assert (batch.path.read_bytes(), nfo.read_bytes()) == before


def test_search_preserves_quoted_source_and_keeps_it_eligible(saved_plot_batch,monkeypatch):
    from core.plot_backfill import PlotTranslationBatch
    _batch,nfo,_old,_config=saved_plot_batch
    nfo.write_text('<movie><plot /></movie>',encoding='utf-8')
    source='"'+JAPANESE_SUMMARY+'"'
    monkeypatch.setattr(scanner_router,'search_jav',lambda *_args,**_kw:{'_summary':source})
    events=_drain_events(scanner_router._plot_backfill_generator(threading.Event()))
    token=events[-1]['summary']['translation_batch']
    root=ET.fromstring(nfo.read_bytes())
    assert root.findtext('plot')==source
    assert root.findtext('originalplot')==source
    assert len(PlotTranslationBatch(scanner_router.get_db_path(),token).pending()[0])==1


def test_refetch_video_plot_replaces_wrong_plot_and_clears_stale_original(
    tmp_path,
    monkeypatch,
):
    from web.routers import showcase_plot

    _configure_empty_output_root(monkeypatch)
    db = tmp_path / "library.db"
    init_db(db)
    video_path = tmp_path / "ABC-301.mp4"
    video_path.write_bytes(b"video")
    nfo = tmp_path / "ABC-301.nfo"
    nfo.write_text(
        "<movie><title>T</title><plot>错误简介</plot><originalplot>間違った紹介文</originalplot></movie>",
        encoding="utf-8",
    )
    repo = VideoRepository(db)
    file_uri = to_file_uri(str(video_path))
    repo.upsert(Video(path=file_uri, number="ABC-301", title="T"))
    config = {"general": {"locale": "zh-CN"}, "gallery": {"directories": [to_file_uri(str(tmp_path))], "path_mappings": {}}}
    monkeypatch.setattr(showcase_plot, "load_config", lambda: config)
    monkeypatch.setattr(showcase_plot, "get_db_path", lambda: db)
    monkeypatch.setattr(showcase_plot, "get_javbus_lang", lambda: "ja")
    seen_sources = []

    def fake_search(number, source="auto", **_kw):
        seen_sources.append((number, source))
        return {"_summary": "<p>全新的正确简介</p>", "source": "jav321"}

    monkeypatch.setattr(showcase_plot, "search_jav", fake_search)

    res = showcase_plot.refetch_video_plot(
        showcase_plot.PlotRefetchRequest(file_path=file_uri, source="jav321")
    )

    assert res["success"] is True
    assert res["plot"] == "全新的正确简介"
    assert res["original_plot"] == ""
    assert res["has_original"] is False
    assert res["source"] == "jav321"
    assert seen_sources == [("ABC-301", "jav321")]
    root = ET.fromstring(nfo.read_bytes())
    assert root.findtext("plot") == "全新的正确简介"
    assert root.find("originalplot") is None


def test_refetch_video_plot_fills_empty_plot_and_preserves_existing_on_miss(
    tmp_path,
    monkeypatch,
):
    from web.routers import showcase_plot

    _configure_empty_output_root(monkeypatch)
    db = tmp_path / "library.db"
    init_db(db)
    video_path = tmp_path / "ABC-302.mp4"
    video_path.write_bytes(b"video")
    nfo = tmp_path / "ABC-302.nfo"
    nfo.write_text("<movie><title>T</title><plot /></movie>", encoding="utf-8")
    repo = VideoRepository(db)
    file_uri = to_file_uri(str(video_path))
    repo.upsert(Video(path=file_uri, number="ABC-302", title="T"))
    config = {"general": {"locale": "zh-CN"}, "gallery": {"directories": [to_file_uri(str(tmp_path))], "path_mappings": {}}}
    monkeypatch.setattr(showcase_plot, "load_config", lambda: config)
    monkeypatch.setattr(showcase_plot, "get_db_path", lambda: db)
    monkeypatch.setattr(showcase_plot, "get_javbus_lang", lambda: "ja")

    # 1. Empty NFO plot can be fetched on demand
    monkeypatch.setattr(showcase_plot, "search_jav", lambda *_a, **_kw: {"_summary": "补抓简介", "source": "dmm"})
    res = showcase_plot.refetch_video_plot(showcase_plot.PlotRefetchRequest(file_path=file_uri))
    assert res["success"] is True
    assert ET.fromstring(nfo.read_bytes()).findtext("plot") == "补抓简介"

    # 2. Failed/empty lookup keeps existing synopsis intact
    monkeypatch.setattr(showcase_plot, "search_jav", lambda *_a, **_kw: {"_summary": ""})
    miss = showcase_plot.refetch_video_plot(showcase_plot.PlotRefetchRequest(file_path=file_uri))
    assert miss["success"] is False
    assert miss["error"] == "no_summary"
    assert ET.fromstring(nfo.read_bytes()).findtext("plot") == "补抓简介"
