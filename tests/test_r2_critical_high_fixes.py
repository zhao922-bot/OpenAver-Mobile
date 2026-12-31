from __future__ import annotations

import asyncio
from contextlib import nullcontext
import copy
import errno
import io
import ipaddress
import threading
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from PIL import Image
import pytest
from starlette.datastructures import Headers, UploadFile
from starlette.requests import Request

from core import (
    android_storage,
    atomic_write,
    config as config_module,
    generate_state,
    organizer,
    readonly_assets,
    rename_combined_plan,
    rename_names,
    rename_shared,
    user_tags_write,
    wishlist_cover_cache,
)
from core.ai_services import post_ingest
from core.ai_services.connections import validate_ai_base_url
from core.database import Video, connection
from core.database.video import VideoRepository
from core.gallery_generator import HTMLGenerator
from core.gallery_scanner import VideoInfo
from core.image_host_policy import SafeImageFetchError, fetch_safe_image
from core.metatube.validation import _classify_ip
from core.path_utils import to_file_uri
from core.secret_fields import (
    SECRET_FIELDS,
    render_config_secrets,
    resolve_config_secret_for_url,
    secret_effective_url,
)
import openaver_boot
from web.routers import (
    ai_tags,
    config as config_router,
    database_backup,
    gallery_media,
    notifications as notifications_router,
    scanner,
    scanner_extras,
)
from core.database import version_tracker


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(12, 34, 56)).save(buf, format="PNG")
    return buf.getvalue()


def test_r2_c1_delete_empty_directory_avoids_recursive_delete(tmp_path, monkeypatch):
    non_empty = tmp_path / "keep_me"
    non_empty.mkdir()
    child = non_empty / "movie.mp4"
    child.write_bytes(b"video")

    with pytest.raises(OSError):
        rename_shared._delete_directory(str(non_empty))
    assert child.exists()

    calls: list[tuple[str, str]] = []

    class FakeBridge:
        def deleteEmptyDirectory(self, path: str) -> str:
            calls.append(("deleteEmptyDirectory", path))
            return ""

        def delete(self, path: str) -> str:
            calls.append(("delete", path))
            return ""

    monkeypatch.setattr(android_storage, "_bridge", lambda: FakeBridge())
    monkeypatch.setattr(android_storage, "has_access", lambda _p: True)

    saf_dir = "/storage/AAAA-BBBB/Movies/Sample"
    android_storage.delete_empty_directory(saf_dir)
    assert calls == [("deleteEmptyDirectory", saf_dir)]

    monkeypatch.setattr(
        rename_shared.os,
        "rmdir",
        lambda _p: (_ for _ in ()).throw(PermissionError("need saf")),
    )
    calls.clear()
    rename_shared._delete_directory(saf_dir)
    assert calls == [("deleteEmptyDirectory", saf_dir)]


def test_r2_c2_streaming_copy_and_placeholder_cleanup(tmp_path, monkeypatch):
    src = tmp_path / "source.mp4"
    src.write_bytes(b"payload-bytes")
    dst = "/storage/AAAA-BBBB/Dest/movie.mp4"

    copy_calls: list[tuple[str, str, bool]] = []
    unlink_calls: list[str] = []

    class FakeBridge:
        def copyFromFile(self, source: str, target: str, create_parents: bool) -> str:
            copy_calls.append((source, target, create_parents))
            return ""

        def delete(self, path: str) -> str:
            unlink_calls.append(path)
            return ""

    monkeypatch.setattr(android_storage, "_bridge", lambda: FakeBridge())
    monkeypatch.setattr(
        android_storage, "has_access", lambda p: "AAAA-BBBB" in str(p)
    )

    real_replace = atomic_write.os.replace
    monkeypatch.setattr(
        atomic_write.os,
        "replace",
        lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("saf dest")),
    )
    atomic_write.atomic_move(src, Path(dst))
    assert copy_calls == [(str(src), str(Path(dst)), True)]
    assert not src.exists()

    # Restore has_access=True for src_exdev SAF fallback unlink via FakeBridge.delete
    monkeypatch.setattr(android_storage, "has_access", lambda _p: True)

    src_exdev = tmp_path / "src_exdev.mp4"
    src_exdev.write_bytes(b"movie-data")
    dst_exdev = tmp_path / "dst_exdev.mp4"

    def fake_exdev_replace(_s, _d):
        raise OSError(errno.EXDEV, "cross-device")

    real_unlink = atomic_write.os.unlink

    def fake_unlink(p):
        if Path(p) == src_exdev:
            raise PermissionError("ro source")
        return real_unlink(p)

    monkeypatch.setattr(atomic_write.os, "replace", fake_exdev_replace)
    monkeypatch.setattr(atomic_write.os, "unlink", fake_unlink)
    atomic_write.atomic_move(src_exdev, dst_exdev)
    assert dst_exdev.read_bytes() == b"movie-data"
    assert str(src_exdev) in unlink_calls

    monkeypatch.setattr(atomic_write.os, "replace", real_replace)
    monkeypatch.setattr(atomic_write.os, "unlink", real_unlink)

    # organizer.organize_file removes 0-byte local placeholder on atomic_move error
    in_video = tmp_path / "ABC-123.mp4"
    in_video.write_bytes(b"data")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    monkeypatch.setattr(organizer.android_storage, "has_access", lambda _p: False)
    monkeypatch.setattr(
        organizer,
        "atomic_move",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            android_storage.AndroidStorageWriteError("disk full")
        ),
    )

    res = organizer.organize_file(
        str(in_video),
        {"number": "ABC-123", "title": "Test", "actresses": []},
        {
            "organizer": {
                "output_dir": str(out_dir),
                "folder_structure": "{number}",
                "filename_format": "{number}",
                "max_title_length": 50,
                "max_filename_length": 150,
                "save_nfo": False,
                "download_cover": False,
            },
            "scraper": {},
        },
    )
    assert res["success"] is False
    assert not list(out_dir.rglob("*.mp4"))


def test_r2_c3_config_url_change_drops_masked_secrets(monkeypatch):
    expected_keys = {
        "translate.openai.api_key",
        "translate.gemini.api_key",
        "translate.claude.api_key",
        "translate.openai_official.api_key",
        "translate.ollama.api_key",
        "metatube.token",
        "ai_services.image_similar.api_key",
        "ai_services.faces.api_key",
        "ai_services.tags.api_key",
    }
    assert expected_keys <= set(SECRET_FIELDS)

    sample_cfg = config_module.AppConfig().model_dump()
    for dotted in expected_keys:
        assert isinstance(secret_effective_url(sample_cfg, dotted), str)

    stored_cfg = {
        "translate": {
            "openai": {
                "base_url": "https://api.example.com/v1",
                "api_key": "top-secret-key",
            }
        }
    }
    sentinel = render_config_secrets(stored_cfg)["translate"]["openai"]["api_key"]
    assert resolve_config_secret_for_url(
        "", "top-secret-key", "https://api.example.com/v1", "https://api.example.com/v1"
    ) == ""
    assert resolve_config_secret_for_url(
        sentinel, "top-secret-key", "https://api.example.com/v2", "https://api.example.com/v1"
    ) == "top-secret-key"
    assert resolve_config_secret_for_url(
        sentinel, "top-secret-key", "https://evil.example.com/v1", "https://api.example.com/v1"
    ) == ""

    persisted: dict = {}
    base = config_module.AppConfig().model_dump()
    base["translate"]["openai"]["base_url"] = "https://api.example.com/v1"
    base["translate"]["openai"]["api_key"] = "top-secret-key"
    masked = render_config_secrets(base)
    monkeypatch.setattr(config_router, "load_config", lambda: copy.deepcopy(base))
    monkeypatch.setattr(config_router, "current_settings", lambda: {})
    monkeypatch.setattr(config_router, "_after_faces_saved", lambda *_a: None)
    monkeypatch.setattr(config_router, "_reset_translate_service", lambda: None)

    def fake_mutate(mutator):
        cfg = copy.deepcopy(base)
        mutator(cfg)
        persisted.update(cfg)

    monkeypatch.setattr(config_router, "mutate_config", fake_mutate)

    req_data = copy.deepcopy(masked)
    req_data["translate"]["openai"]["base_url"] = "https://attacker.example.com/v1"
    out = config_router.update_config(config_module.AppConfig(**req_data))
    assert out["success"] is True
    assert persisted["translate"]["openai"]["api_key"] == ""


def test_r2_c4_gallery_html_xss_hardening(tmp_path):
    gen = HTMLGenerator()
    assert gen.escape_js_string("User tag") == "User tag"
    escaped = gen.escape_js_string("x'</script><!--\u2028\u2029")
    assert "</" not in escaped
    assert "<!--" not in escaped
    assert "\u2028" not in escaped
    assert "\u2029" not in escaped

    assert HTMLGenerator._safe_js_number("NaN") == 0
    assert HTMLGenerator._safe_js_number(float("inf")) == 0
    assert HTMLGenerator._safe_js_number("1;alert(1)") == 0
    assert HTMLGenerator._safe_js_number(42) == 42

    video = VideoInfo(
        path="/lib/</script>'\"onclick=alert(1)/SONE-001.mp4",
        title="Bad </script> Title ' onclick='alert(1)",
        actor="Actress' onclick='alert(1)",
        num="SONE-001",
        maker="Maker'<b>",
        director="Director'<b>",
        date="2025-01-01",
        genre="Tag'\"</script>",
        user_tags=["User tag"],
    )
    out_html = tmp_path / "gallery.html"
    gen.generate([video], str(out_html), mode="image")
    html = out_html.read_text(encoding="utf-8")
    assert "javascript:search" not in html
    assert "copyPath('" not in html
    assert "</script>'\"onclick" not in html
    assert "copyVideoPath(" in html
    assert "data-search=" in html
    assert 'utags:"User tag"' in html


@pytest.mark.usefixtures("boot_environment")
def test_r2_h7_boot_records_error_and_avoids_duplicate_health(monkeypatch, tmp_path):
    app = FastAPI()

    @app.get("/api/mobile/health")
    def _preexisting():
        return {"status": "ok"}

    class FakeServer:
        def __init__(self, _cfg):
            self.started = False
            self.should_exit = False

        def run(self, sockets=None):
            raise RuntimeError("uvicorn startup failed")

    fake_web = SimpleNamespace(__path__=[])
    fake_web_app = SimpleNamespace(app=app)
    monkeypatch.setitem(__import__("sys").modules, "web", fake_web)
    monkeypatch.setitem(__import__("sys").modules, "web.app", fake_web_app)
    monkeypatch.setattr(openaver_boot.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(openaver_boot, "_server", None)
    monkeypatch.setattr(openaver_boot, "_thread", None)
    monkeypatch.setattr(openaver_boot, "_server_socket", None)
    monkeypatch.setattr(openaver_boot, "_server_error", None)

    port = openaver_boot.start_server("127.0.0.1", 0, str(tmp_path / "data"))
    assert isinstance(port, int) and port > 0
    health_routes = [
        r for r in app.routes if getattr(r, "path", None) == "/api/mobile/health"
    ]
    assert len(health_routes) == 1

    thread = openaver_boot._thread
    assert thread is not None
    thread.join(timeout=5)
    assert openaver_boot._server_error is not None
    assert "uvicorn startup failed" in openaver_boot._server_error
    assert openaver_boot._server_socket is None or openaver_boot._server_socket.fileno() == -1


def test_r2_h9_ai_tags_ollama_url_and_validation(monkeypatch):
    assert (
        ai_tags._tags_conn_url("ollama", {"url": "http://127.0.0.1:11434"})
        == "http://127.0.0.1:11434"
    )
    monkeypatch.setattr(
        ai_tags,
        "load_config",
        lambda: {
            "ai_services": {
                "tags": {
                    "connection_version": 1,
                    "provider": "ollama",
                    "url": "http://127.0.0.1:11434",
                }
            }
        },
    )
    monkeypatch.setattr(ai_tags, "_tags_sample_uri", lambda: "data:image/jpeg;base64,YQ==")
    conn_cfg = ai_tags._tags_connection_config(
        ai_tags.TagsTestRequest(
            provider="ollama",
            base_url=None,
            api_key="",
            model="llava",
        )
    )
    assert conn_cfg["ai_services"]["tags"]["base_url"] == "http://127.0.0.1:11434"

    bad_req = ai_tags.TagsTestRequest(
        provider="ollama",
        base_url="http://169.254.169.254/latest",
        api_key="",
        model="llava",
    )
    res_models = asyncio.run(ai_tags.tags_models(bad_req))
    assert res_models["success"] is False

    res_test = asyncio.run(ai_tags.post_tags_test(bad_req))
    assert res_test["ok"] is False
    assert res_test["outcome"] in ("url_invalid", "connection_failed")


def test_r2_h10_fetch_safe_image_blocks_ssrf_redirects_and_oversize(monkeypatch):
    visited: list[tuple[str, object]] = []
    fixture_hosts = {"redir.example", "big.example", "ok.example"}
    monkeypatch.setattr(
        "core.public_target.resolve_host",
        lambda host: ["93.184.216.34"] if host in fixture_hosts else [],
    )

    class FakeResp:
        def __init__(self, status_code: int, headers: dict, chunks: list[bytes]):
            self.status_code = status_code
            self.headers = headers
            self._chunks = chunks
            self.closed = False

        def iter_content(self, chunk_size: int = 8192):
            yield from self._chunks

        def close(self):
            self.closed = True

    class FakeReq:
        @staticmethod
        def get(url: str, **kwargs):
            visited.append((url, kwargs.get("allow_redirects")))
            if "redir.example" in url:
                return FakeResp(302, {"Location": "http://127.0.0.1/secret.jpg"}, [])
            if "big.example" in url:
                return FakeResp(200, {"Content-Type": "image/png"}, [b"x" * 200])
            return FakeResp(200, {"Content-Type": "image/png"}, [_make_png_bytes()])

    with pytest.raises(SafeImageFetchError, match="blocked_image_url"):
        fetch_safe_image("https://redir.example/a.png", req_mod=FakeReq())
    assert visited == [("https://redir.example/a.png", False)]

    with pytest.raises(SafeImageFetchError, match="image_too_large"):
        fetch_safe_image("https://big.example/a.png", max_bytes=50, req_mod=FakeReq())

    data, ctype, final_url = fetch_safe_image("https://ok.example/a.png", req_mod=FakeReq())
    assert len(data) > 0 and "image" in ctype and final_url == "https://ok.example/a.png"

    import core.image_host_policy as image_host_policy
    import core.proxy_policy as proxy_policy

    monkeypatch.setattr(proxy_policy, "current_settings", lambda: SimpleNamespace(url=""))
    monkeypatch.setattr(
        image_host_policy,
        "fetch_safe_image",
        lambda *_a, **_kw: (_ for _ in ()).throw(SafeImageFetchError("ssrf")),
    )
    assert wishlist_cover_cache._fetch_image_bytes("http://127.0.0.1/a.jpg") is None

    monkeypatch.setattr(
        scanner_extras,
        "fetch_safe_image",
        lambda *_a, **_kw: (_ for _ in ()).throw(SafeImageFetchError("ssrf")),
    )
    ssrf_url = "http://169.254.169.254/latest"
    embedded = scanner_extras._embed_cover(ssrf_url)
    assert not embedded.startswith("data:")
    assert embedded == ssrf_url


@pytest.mark.parametrize("dns_result", [[], ["127.0.0.1"], ["10.0.0.5"]])
def test_r2_h10_fetch_safe_image_proxied_skips_local_dns_while_blocking_ssrf(monkeypatch, dns_result):
    monkeypatch.setattr("core.public_target.resolve_host", lambda _host: list(dns_result))
    proxy_cfg = {"proxies": {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}}

    class FakeResp:
        def __init__(self, status_code: int, headers: dict, chunks: list[bytes]):
            self.status_code = status_code
            self.headers = headers
            self._chunks = chunks

        def iter_content(self, chunk_size: int = 8192):
            yield from self._chunks

        def close(self):
            pass

    class FakeReq:
        @staticmethod
        def get(url: str, **kwargs):
            if "redir.example" in url:
                return FakeResp(302, {"Location": "http://127.0.0.1/secret.jpg"}, [])
            return FakeResp(200, {"Content-Type": "image/png"}, [_make_png_bytes()])

    # Direct access still blocks unresolvable or privately resolved hosts.
    with pytest.raises(SafeImageFetchError, match="blocked_image_url"):
        fetch_safe_image("https://cdn.example/a.png", req_mod=FakeReq())

    # Proxied downloads allow public domain names when local DNS fails or is poisoned.
    data, ctype, final_url = fetch_safe_image(
        "https://cdn.example/a.png",
        req_mod=FakeReq(),
        request_kwargs=proxy_cfg,
    )
    assert len(data) > 0 and "image" in ctype and final_url == "https://cdn.example/a.png"

    # Private IPs, localhost/local names, bare hosts, non-default ports, and local redirects stay blocked.
    for blocked in (
        "http://127.0.0.1/a.png",
        "http://169.254.169.254/a.png",
        "http://10.0.0.1/a.png",
        "http://localhost/a.png",
        "http://printer.local/a.png",
        "http://host.internal/a.png",
        "http://device.lan/a.png",
        "http://router.home.arpa/a.png",
        "http://nas/a.png",
        "https://cdn.example:8443/a.png",
        "https://redir.example/a.png",
    ):
        with pytest.raises(SafeImageFetchError, match="blocked_image_url"):
            fetch_safe_image(blocked, req_mod=FakeReq(), request_kwargs=proxy_cfg)


def test_r2_h11_thumb_and_embed_enforce_directory_whitelist(tmp_path, monkeypatch):
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(_make_png_bytes())
    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    vid_file = allowed_dir / "ABC-001.mp4"
    vid_file.write_bytes(b"v")

    db_path = tmp_path / "thumb_wl.db"
    connection._clear_db_init_cache()
    connection.init_db(db_path)
    VideoRepository(db_path).upsert(
        Video(
            path=to_file_uri(str(vid_file)),
            number="ABC-001",
            cover_path=to_file_uri(str(outside)),
        )
    )

    monkeypatch.setattr(gallery_media, "get_db_path", lambda: db_path)
    monkeypatch.setattr(
        gallery_media.thumbnail_cache,
        "thumb_file_for",
        lambda _p: tmp_path / "nonexistent_cache" / "x.webp",
    )
    monkeypatch.setattr(
        gallery_media,
        "_read_config",
        lambda: {
            "gallery": {"directories": [str(allowed_dir)], "path_mappings": {}},
            "organizer": {"output_dir": str(allowed_dir)},
            "thumbnail_cache_enabled": False,
        },
    )
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/gallery/thumb",
        "headers": [],
        "query_string": b"",
    }
    resp = gallery_media.get_thumb(Request(scope), path=to_file_uri(str(vid_file)))
    assert resp.status_code == 403

    monkeypatch.setattr(
        scanner_extras,
        "load_config",
        lambda: {
            "gallery": {"directories": [str(allowed_dir)], "path_mappings": {}},
            "organizer": {"output_dir": str(allowed_dir)},
        },
    )
    outside_uri = to_file_uri(str(outside))
    embedded = scanner_extras._embed_cover(outside_uri)
    assert not embedded.startswith("data:")
    assert embedded == outside_uri


def test_r2_h12_ssrf_validation_ipv4_mapped_and_ai_urls():
    assert _classify_ip(ipaddress.ip_address("::ffff:127.0.0.1"), allow_lan=False)
    assert _classify_ip(ipaddress.ip_address("::ffff:169.254.169.254"), allow_lan=False)
    assert _classify_ip(ipaddress.ip_address("0.0.0.0"), allow_lan=False)
    assert _classify_ip(ipaddress.ip_address("1.1.1.1"), allow_lan=False) is None

    assert validate_ai_base_url("http://127.0.0.1:11434") is None
    assert validate_ai_base_url("http://192.168.1.50:8080/v1") is None
    for bad in (
        "file:///etc/passwd",
        "http://169.254.169.254/v1",
        "http://metadata.google.internal/v1",
        "http://user:pass@example.com/v1",
        "https://example.com/v1?x=1",
        "https://example.com/v1#frag",
        "http://0.0.0.0:11434",
    ):
        assert validate_ai_base_url(bad) is not None


def test_r2_h13_database_import_checks_writers_and_lifecycle(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    connection._clear_db_init_cache()
    connection.init_db(source_db)
    VideoRepository(source_db).upsert(Video(path="file:///lib/src.mp4"))
    connection._clear_db_init_cache()
    connection.init_db(live_db)
    VideoRepository(live_db).upsert(Video(path="file:///lib/live.mp4"))
    database_backup.write_database_backup_zip(source_db, backup_zip)

    monkeypatch.setattr(database_backup, "get_db_path", lambda: live_db)
    monkeypatch.setattr(connection, "get_db_path", lambda: live_db)
    monkeypatch.setattr(database_backup, "is_generate_in_progress", lambda: False)

    upload = UploadFile(
        io.BytesIO(backup_zip.read_bytes()),
        filename="backup.zip",
        headers=Headers({"content-type": "application/zip"}),
    )

    events: list[str] = []
    monkeypatch.setattr(
        notifications_router,
        "stop_notification_persistence",
        lambda **_kw: events.append("stop"),
    )
    monkeypatch.setattr(
        notifications_router,
        "start_notification_persistence",
        lambda: events.append("start"),
    )
    monkeypatch.setattr(
        version_tracker,
        "bump_showcase_revision",
        lambda: events.append("bump") or 1,
    )

    monkeypatch.setattr(database_backup, "_has_active_db_writer", lambda: True)
    with pytest.raises(HTTPException) as busy_exc:
        database_backup.import_database(upload)
    assert busy_exc.value.status_code == 409

    monkeypatch.setattr(database_backup, "_has_active_db_writer", lambda: False)
    upload2 = UploadFile(
        io.BytesIO(backup_zip.read_bytes()),
        filename="backup.zip",
        headers=Headers({"content-type": "application/zip"}),
    )
    res = database_backup.import_database(upload2)
    assert res["ok"] is True
    assert events == ["stop", "bump", "start"]
    assert VideoRepository(live_db).get_by_path("file:///lib/src.mp4") is not None


def test_r2_h14_generate_state_mutual_exclusion_and_disconnect_lock():
    tok1 = threading.Event()
    tok2 = threading.Event()
    assert generate_state.try_mark_generate_active(tok1) is True
    assert generate_state.try_mark_generate_active(tok2) is False
    generate_state.mark_generate_done(tok1)
    assert generate_state.is_generate_in_progress() is False

    async def scenario():
        gen_tok = threading.Event()
        assert generate_state.try_mark_generate_active(gen_tok) is True
        release = threading.Event()
        disconnected = False

        def factory(_ev):
            yield "data: first\n\n"
            release.wait(timeout=3)
            yield "data: second\n\n"

        class FakeReq:
            async def is_disconnected(self):
                return disconnected

        stream, watcher, cleanup, _worker = scanner._stream_cancelable_generator(
            FakeReq(), factory, gen_tok
        )
        try:
            first = await stream.__anext__()
            assert first == "data: first\n\n"
            disconnected = True
            await stream.aclose()
            await cleanup()
            # Worker is still blocked -> cancel_event is set AND lock stays active until worker exits
            assert gen_tok.is_set() is True
            assert generate_state.is_generate_in_progress() is True
            release.set()
            await asyncio.sleep(0.15)
            assert generate_state.is_generate_in_progress() is False
        finally:
            if not watcher.done():
                watcher.cancel()
            generate_state.mark_generate_done(gen_tok)

    asyncio.run(scenario())


def test_r2_h15_post_ingest_translate_compares_against_orig_by_path(monkeypatch, tmp_path):
    orig_row = SimpleNamespace(
        path=(tmp_path / "ABC-123.mp4").as_uri(),
        title="Original Title",
        original_title="Original Title",
        nfo_mtime=1.0,
        plot="Original Plot",
        actresses=[],
        number="ABC-123",
    )
    fresh_row = SimpleNamespace(
        path=(tmp_path / "ABC-123.mp4").as_uri(),
        title="Original Title",
        original_title="Original Title",
        nfo_mtime=1.0,
        plot="Original Plot",
        actresses=[],
        number="ABC-123",
    )
    writebacks: list[str] = []

    class FakeRepo:
        def get_by_path(self, _p):
            return fresh_row

    class FakeTranslateService:
        async def translate_or_raise(self, title, _ctx):
            return f"ZH:{title}"

    monkeypatch.setattr(post_ingest, "VideoRepository", lambda *_a, **_kw: FakeRepo())
    monkeypatch.setattr(post_ingest, "_group_members", lambda *_a, **_kw: (fresh_row,))
    monkeypatch.setattr(post_ingest, "hold_nfo_write", lambda: nullcontext())
    monkeypatch.setattr(
        post_ingest,
        "create_translate_service",
        lambda *_a, **_kw: FakeTranslateService(),
    )
    monkeypatch.setattr(post_ingest, "translation_result_issue", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        post_ingest,
        "apply_title_writeback",
        lambda _repo, _fresh, title, *_a, **_kw: writebacks.append(title) or {"success": True},
    )

    ctx = post_ingest.IngestContext(
        video_uri=(tmp_path / "ABC-123.mp4").as_uri(),
        route="organize",
        notify=False,
        cfg={"translate": {"enabled": True}},
        row=orig_row,
        members=(orig_row,),
    )
    assert post_ingest._job_translate(ctx) is None
    assert writebacks == ["ZH:Original Title"]

    # When DB was mutated concurrently (fresh != orig), _job_translate detects stale_row
    fresh_row.title = "Edited Elsewhere"
    assert post_ingest._job_translate(ctx) == "stale_row"


def test_r2_h16_readonly_assets_unquotes_percent_encoded_path():
    mapped_spaces = readonly_assets._apply_path_mapping(
        "Z:\\Movies\\My Video #1.mp4",
        {"Z:\\Movies": "/storage/emulated/0/Movies"},
    )
    assert mapped_spaces == "/storage/emulated/0/Movies/My Video #1.mp4"

    mapped_literal_pct = readonly_assets._apply_path_mapping(
        "Z:\\Movies\\100%20Pure.mp4",
        {"Z:\\Movies": "/storage/emulated/0/Movies"},
    )
    assert mapped_literal_pct == "/storage/emulated/0/Movies/100%20Pure.mp4"


def test_r2_h17_video_repository_chunks_over_999_sqlite_vars(tmp_path):
    db_path = tmp_path / "chunk_test.db"
    connection._clear_db_init_cache()
    connection.init_db(db_path)
    repo = VideoRepository(db_path)

    count = 1050
    videos = [
        Video(
            path=f"file:///lib/VID-{i:04d}.mp4",
            number=f"VID-{i:04d}",
            title=f"Title {i}",
            actresses=["Alice", f"Actor-{i % 5}"],
        )
        for i in range(count)
    ]
    inserted, updated = repo.upsert_batch(videos)
    assert inserted + updated == count

    numbers = [f"VID-{i:04d}" for i in range(count)]
    by_num = repo.get_by_numbers(numbers)
    assert len(by_num) == count

    actress_names = [f"Actor-{i}" for i in range(1050)]
    by_actresses = repo.get_videos_by_actress_names(actress_names)
    assert len(by_actresses) == count

    deleted = repo.delete_by_paths([v.path for v in videos])
    assert deleted == count


def test_r2_h18_rename_multipart_conflicts_rebase_and_nfo_root(tmp_path):
    fitted = rename_names._fit_filename_stem(
        ("LongPrefix_" * 20) + "-CD2",
        len(".mp4"),
        max_name_bytes=64,
    )
    assert fitted is not None
    assert fitted.lower().endswith("-cd2")
    assert len(fitted.encode("utf-8")) + len(".mp4") <= 64

    item_a = {
        "video_path": "file:///lib/A.mp4",
        "new_name": "B.mp4",
        "folder_action": "none",
        "old_folder_path": "/lib",
        "new_folder_path": "/lib",
        "videos": [
            {"old_video_path": "/lib/A.mp4", "new_video_path": "/lib/B.mp4", "new_name": "B.mp4"}
        ],
        "move_files": [],
        "nfo_ops": [],
        "conflicts": [],
        "status": "ready",
        "reason": "",
    }
    item_b = {
        "video_path": "file:///lib/B.mp4",
        "new_name": "B.mp4",
        "folder_action": "none",
        "old_folder_path": "/lib",
        "new_folder_path": "/lib",
        "videos": [
            {"old_video_path": "/lib/B.mp4", "new_video_path": "/lib/B.mp4", "new_name": "B.mp4"}
        ],
        "move_files": [],
        "nfo_ops": [],
        "conflicts": [],
        "status": "skip",
        "reason": "unchanged",
    }
    rename_combined_plan._mark_combined_conflicts([item_a, item_b])
    assert any("target_is_another_source" in c for c in item_a["conflicts"])

    src_dir = tmp_path / "lib"
    src_dir.mkdir()
    vid_file = src_dir / "RawName.mp4"
    vid_file.write_bytes(b"v")
    cov_file = src_dir / "RawName-poster.jpg"
    cov_file.write_bytes(b"c")
    vid = Video(
        path=to_file_uri(str(vid_file)),
        number="ABC-123",
        title="New Title",
        cover_path=to_file_uri(str(cov_file)),
    )
    plan = rename_combined_plan.build_combined_rename_plan(
        [vid],
        source_id="tmdb",
        stem_overrides={vid.path: "ABC-123 New Title"},
        source_roots=[str(src_dir)],
        config={
            "organizer": {
                "folder_structure": "{number}",
                "filename_format": "{number}",
                "max_title_length": 60,
                "max_filename_length": 150,
            }
        },
    )
    moved_item = plan["items"][0]
    vid_entry = moved_item["videos"][0]
    assert vid_entry.get("cover_path_new")
    assert "ABC-123 New Title/ABC-123 New Title-poster.jpg" in vid_entry["cover_path_new"]

    outside_dir = tmp_path / "outside_ro"
    outside_dir.mkdir()
    outside_nfo = outside_dir / "ABC-123.nfo"
    original_nfo = "<movie />"
    outside_nfo.write_text(original_nfo, encoding="utf-8")
    allowed_root = tmp_path / "allowed_ro"
    allowed_root.mkdir()
    source = tmp_path / "ro_source"
    source.mkdir()
    media = source / "ABC-123.mp4"
    media.touch()
    db_path = tmp_path / "tags.db"
    connection.init_db(db_path)
    repo = VideoRepository(db_path)
    ro_video = Video(
        path=to_file_uri(str(media)),
        number="ABC-123",
        output_dir=to_file_uri(str(outside_dir)),
        user_tags=["original"],
    )
    repo.upsert(ro_video)
    config = {
        "gallery": {"directories": [
            {"path": str(source), "readonly": True, "output_path": str(allowed_root)},
        ]},
        "scraper": {"external_manager": "jellyfin"},
    }
    result = user_tags_write.apply_user_tags(
        repo, ro_video.path, str(media), config, add=["tag1"], remove=[],
    )
    assert not result.ok and result.invalid_path
    assert repo.get_by_path(ro_video.path).user_tags == ["original"]
    assert outside_nfo.read_text(encoding="utf-8") == original_nfo
