import asyncio
import json
import threading
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import requests
from fastapi import FastAPI
from PIL import Image
from starlette.datastructures import Headers, UploadFile

from web.routers import actress, custom_sources, search


async def request(router, method, path, **kwargs):
    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.request(method, path, **kwargs)


def test_replace_photo_with_bracketed_name(tmp_path, monkeypatch):
    monkeypatch.setattr(actress, "GFRIENDS_DIR", tmp_path)
    monkeypatch.setattr(actress, "bump_showcase_revision", Mock())
    old = tmp_path / "A[B].png"
    neighbor = tmp_path / "AB.png"
    dotted_neighbor = tmp_path / "A[B].Jr.jpg"
    dotted_neighbor.write_bytes(b"dotted")
    old.write_bytes(b"old")
    neighbor.write_bytes(b"neighbor")
    actress._write_actress_photo("A[B]", b"new", ".jpg")
    assert (tmp_path / "A[B].jpg").read_bytes() == b"new"
    assert not old.exists()
    assert neighbor.read_bytes() == b"neighbor"
    assert dotted_neighbor.read_bytes() == b"dotted"


@pytest.mark.parametrize(("status", "length", "chunks", "expected", "reads"), [
    (200, None, [b"GIF89a", b"12"], 200, 2),
    (200, "8", [b"GIF89a", b"12"], 200, 2),
    (200, "9", [], 413, 0),
    (200, None, [b"GIF89a", b"123", b"unread"], 413, 2),
    (200, "2", [b"GIF89a", b"123", b"unread"], 413, 2),
    (302, None, [], 404, 0),
    (200, None, [b"text"], 403, 1),
])
def test_proxy_enforces_stream_limit_and_closes(monkeypatch, status, length, chunks, expected, reads):
    assert search._PROXY_MAX_BYTES == 20 * 1024 * 1024
    monkeypatch.setattr(search, "_PROXY_MAX_BYTES", 8)
    monkeypatch.setattr(search, "_image_verdict", lambda url: SimpleNamespace(allowed=True))
    monkeypatch.setattr(search, "proxy_kwargs", lambda *args, **kwargs: {})
    consumed = []

    def stream(chunk_size, decode_content):
        assert decode_content is True
        assert 0 < chunk_size <= 64 * 1024
        for chunk in chunks:
            consumed.append(chunk)
            yield chunk

    upstream = requests.Response()
    upstream.status_code = status
    upstream.headers["Location"] = "https://elsewhere.invalid/"
    if length is not None:
        upstream.headers["Content-Length"] = length
    upstream.raw = Mock(spec=["stream", "close"])
    upstream.raw.stream.side_effect = stream
    upstream.close = Mock(wraps=upstream.close)
    session = search._ImageProxySession()
    session.trust_env = False
    send = Mock(return_value=upstream)
    monkeypatch.setattr(session.get_adapter("https://"), "send", send)
    monkeypatch.setattr(search, "_ImageProxySession", lambda: session)
    response = search.proxy_image("https://images.invalid/a.gif")
    assert response.status_code == expected
    send.assert_called_once()
    assert send.call_args.kwargs["stream"] is True
    assert len(consumed) == reads
    if reads == 0:
        upstream.raw.stream.assert_not_called()
    upstream.close.assert_called_once()
    if expected == 200:
        assert response.body == b"GIF89a12"
        assert response.media_type == "image/gif"


@pytest.mark.parametrize(("declared", "extra", "status", "reads"), [
    (None, False, 200, 2), (None, True, 413, 3), ("1", True, 413, 3), ("262145", False, 413, 0),
])
def test_source_upload_limits_asgi_chunks(monkeypatch, declared, extra, status, reads):
    limit = 256 * 1024
    consumed = []
    calls = []
    main_thread = threading.get_ident()

    async def chunks():
        for block in (b"\xef\xbb\xbf", b"x" * (limit - 3)):
            consumed.append(len(block))
            yield block
        if extra:
            consumed.append(1)
            yield b"x"
            pytest.fail("received another chunk after exceeding the limit")

    def upload(text):
        assert threading.get_ident() != main_thread
        calls.append(text)
        return {"id": "sample"}

    monkeypatch.setattr(custom_sources.service, "upload", upload)
    headers = {"content-type": "application/octet-stream"}
    if declared is not None:
        headers["content-length"] = declared
    response = asyncio.run(request(custom_sources.router, "POST", "/api/custom-sources", content=chunks(), headers=headers))
    assert response.status_code == status
    assert len(consumed) == reads
    assert calls == (["x" * (limit - 3)] if status == 200 else [])
    if status == 200:
        assert response.json()["id"] == "sample"


def test_source_upload_preserves_json_string_and_utf8_errors(monkeypatch):
    upload = Mock(return_value={"id": "sample"})
    monkeypatch.setattr(custom_sources.service, "upload", upload)
    response = asyncio.run(request(custom_sources.router, "POST", "/api/custom-sources", json="name: 演員"))
    assert response.status_code == 200
    upload.assert_called_once_with("name: 演員")
    response = asyncio.run(request(custom_sources.router, "POST", "/api/custom-sources", content=b"\xff",
                                   headers={"Content-Type": "application/octet-stream"}))
    assert response.status_code == 400
    upload.assert_called_once()


def test_source_upload_limits_decoded_json_text(monkeypatch):
    monkeypatch.setattr(custom_sources, "MAX_BODY_BYTES", 24)
    upload = Mock()
    monkeypatch.setattr(custom_sources.service, "upload", upload)
    body = json.dumps("字" * 9, ensure_ascii=False).encode("utf-16")
    assert len(body) == 24
    response = asyncio.run(request(custom_sources.router, "POST", "/api/custom-sources", content=body,
                                   headers={"Content-Type": "application/json"}))
    assert response.status_code == 413
    upload.assert_not_called()


@pytest.mark.parametrize("declared", [None, 1, 9])
def test_actress_upload_rejects_oversize_before_validation(monkeypatch, declared):
    assert actress._UPLOAD_MAX_BYTES == 10 * 1024 * 1024
    monkeypatch.setattr(actress, "_UPLOAD_MAX_BYTES", 8)
    monkeypatch.setattr(actress, "get_config_locale", lambda: "en")
    file = SimpleNamespace(size=declared, read=AsyncMock(return_value=b"x" * 9))
    validate = Mock()
    monkeypatch.setattr(actress, "_validate_uploaded_photo", validate)
    response = asyncio.run(actress.upload_actress_photo("A", file))
    assert response.status_code == 413
    if declared == 9:
        file.read.assert_not_awaited()
    else:
        file.read.assert_awaited_once_with(9)
    validate.assert_not_called()


def test_actress_upload_accepts_exact_limit_and_installs_real_format(monkeypatch, tmp_path):
    image = BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")
    data = image.getvalue()
    monkeypatch.setattr(actress, "_UPLOAD_MAX_BYTES", len(data))
    main_thread = threading.get_ident()

    def locale():
        assert threading.get_ident() != main_thread
        return "en"

    monkeypatch.setattr(actress, "get_config_locale", locale)
    repo = Mock()
    monkeypatch.setattr(actress, "_load_actress", lambda name: (repo, SimpleNamespace(name=name)))
    monkeypatch.setattr(actress, "_favorited_primary_for_alias", lambda *_: None)
    monkeypatch.setattr(actress, "GFRIENDS_DIR", tmp_path)
    monkeypatch.setattr(actress, "get_local_photo_path", lambda name: tmp_path / f"{name}.png")
    monkeypatch.setattr(actress, "bump_showcase_revision", Mock())
    file = UploadFile(BytesIO(data), filename="cover.jpg", headers=Headers({"content-type": "image/jpeg"}))
    response = asyncio.run(actress.upload_actress_photo("A", file))
    assert response.status_code == 200
    assert json.loads(response.body)["photo_source"] == "upload"
    assert (tmp_path / "A.png").read_bytes() == data
    repo.update_fields.assert_called_once_with("A", {"photo_source": "upload"})


@pytest.mark.parametrize("shutdown", ["disconnect", "send_error", "cancel"])
def test_candidate_stream_settles_children(monkeypatch, shutdown):
    async def run():
        started = set()
        stopped = set()
        ready = asyncio.Event()
        wait_forever = asyncio.Event()

        async def to_thread(fn, *args):
            if fn is actress._load_actress:
                return None, SimpleNamespace(name="A", photo_source="upload")
            if fn is actress.graphis_candidates:
                source = "graphis"
            else:
                assert fn is actress._fetch_single_source
                source = args[1]
            started.add(source)
            if len(started) == 4:
                ready.set()
            try:
                if shutdown == "send_error" and source == "wiki":
                    await ready.wait()
                    return "https://images.invalid/a.jpg"
                await wait_forever.wait()
            finally:
                stopped.add(source)

        monkeypatch.setattr(actress.asyncio, "to_thread", to_thread)
        req = SimpleNamespace(is_disconnected=AsyncMock(side_effect=lambda: shutdown == "disconnect" and ready.is_set()))
        stream = await actress.list_photo_candidates("A", 0, "", request=req)

        async def send(message):
            if message.get("body"):
                assert shutdown == "send_error" and b"event: candidate" in message["body"]
                raise OSError("local test client closed")

        task = asyncio.create_task(stream.stream_response(send))
        await asyncio.wait_for(ready.wait(), 2)
        if shutdown == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        elif shutdown == "send_error":
            with pytest.raises(OSError):
                await task
        else:
            await asyncio.wait_for(task, 2)
        assert stopped == started == {"wiki", "xcity", "gfriends", "graphis"}

    asyncio.run(run())


@pytest.mark.parametrize("broken_progress", [True, False])
def test_search_stream_returns_final_result_without_blocking(monkeypatch, broken_progress):
    async def run():
        loop = asyncio.get_running_loop()
        release_worker = threading.Event()
        source_queue = search.Queue

        class ObservedQueue(source_queue):
            def get_nowait(self):
                event = super().get_nowait()
                # The worker can finish only after this event loop gets another turn.
                loop.call_soon(release_worker.set)
                return event

        def run_search(_query, *, status_callback, result_callback, **kwargs):
            status_callback("sample", object() if broken_progress else "ok")
            assert release_worker.wait(2), "event loop blocked waiting for the search worker"
            result_callback(-1, ["one"])
            result_callback(0, {"id": "one"})
            return [{"id": "one"}]

        monkeypatch.setattr(search, "Queue", ObservedQueue)
        monkeypatch.setattr(search, "smart_search", run_search)
        monkeypatch.setattr(search, "_detect_mode", lambda *_: "exact")
        monkeypatch.setattr(search, "mark_manual_activity", Mock())
        monkeypatch.setattr(search, "load_config", lambda: {})
        req = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
        response = await search.search_stream(req, q="sample", maker_key=None, offset=0, limit=20)
        frames = [json.loads(line.removeprefix("data: ")) async for line in response.body_iterator]
        assert frames[-1]["type"] == "result" and frames[-1]["data"] == [{"id": "one"}]
        if not broken_progress:
            assert [frame["type"] for frame in frames] == ["mode", "status", "seed", "result-item", "result-complete", "result"]

    asyncio.run(run())


@pytest.mark.parametrize("body", [b"{", b"null", b"[]", b"{}", b'{"paths":"movie"}', b'{"paths":["movie",1]}'])
def test_filter_files_invalid_inputs_return_400(monkeypatch, body):
    scan = Mock()
    monkeypatch.setattr(search, "_filter_files_sync", scan)
    response = asyncio.run(request(search.router, "POST", "/api/search/filter-files", content=body))
    assert response.status_code == 400
    scan.assert_not_called()


@pytest.mark.parametrize("paths", [[], ["sample.mp4"]])
def test_filter_files_offloads_valid_paths(monkeypatch, paths):
    main_thread = threading.get_ident()

    def scan(received):
        assert threading.get_ident() != main_thread
        return {"success": True, "files": received}

    monkeypatch.setattr(search, "_filter_files_sync", scan)
    response = asyncio.run(request(search.router, "POST", "/api/search/filter-files", json={"paths": paths}))
    assert response.status_code == 200 and response.json()["files"] == paths


def test_source_listing_runs_off_event_loop(monkeypatch):
    main_thread = threading.get_ident()

    def switchable():
        assert main_thread != threading.get_ident()
        return ["dmm"]

    monkeypatch.setattr(search, "get_config_locale", lambda: "en")
    monkeypatch.setattr(search, "get_switchable_source_ids_ordered", switchable)
    response = asyncio.run(request(search.router, "GET", "/api/search/sources"))
    assert response.status_code == 200
    assert response.json()["order"] == ["dmm"]
