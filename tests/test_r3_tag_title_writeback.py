import json
import threading
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import title_writeback, user_tags_write
from core.ai_services import tagging
from core.database import Video, VideoRepository, init_db
from core.nfo_updater import update_nfo_user_tags
from core.path_utils import to_file_uri
from web.routers import collection, scanner, showcase, showcase_plot, translate


def uri(path):
    return to_file_uri(str(path))


@pytest.fixture
def library(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    media = source / "ABC-123.mp4"
    media.write_bytes(b"synthetic video")
    db = tmp_path / "library.sqlite"
    init_db(db)
    config = {"gallery": {"directories": [str(source)]}, "general": {"locale": "zh-CN"}}
    repo = VideoRepository(db)
    for router in (collection, showcase, showcase_plot, scanner):
        monkeypatch.setattr(router, "get_db_path", lambda: db)
        monkeypatch.setattr(router, "load_config", lambda: config)
    return SimpleNamespace(source=source, media=media, repo=repo, config=config)


def set_readonly(library, output_root):
    library.config["gallery"]["directories"] = [{
        "path": str(library.source), "readonly": True, "output_path": str(output_root),
    }]
    library.config["scraper"] = {"external_manager": "jellyfin"}


def add_tags(media, *tags):
    return collection.post_user_tags(collection.UserTagsRequest(file_path=uri(media), add=list(tags)))


def write_title(media, title="中文新标题"):
    return showcase.write_video_title(showcase.TitleWritebackRequest(file_path=uri(media), title=title))


def nfo_tags(path):
    return [tag.text for tag in ET.parse(path).getroot().findall("user_tag")]


@pytest.mark.parametrize("second_is_ai", [False, True], ids=["two-manual", "manual-and-ai"])
def test_tag_lock_covers_read_stub_persist_and_nfo(library, monkeypatch, second_is_ai):
    nfo = library.media.with_suffix(".nfo")
    nfo.write_text("<movie><plot>Keep this</plot></movie>", encoding="utf-8")
    stages = {stage: (threading.Event(), threading.Event()) for stage in ("read", "stub", "persist", "nfo")}
    first_thread = threading.local()
    second_started = threading.Event()

    def pause(stage):
        entered, resume = stages[stage]
        if getattr(first_thread, "active", False) and not entered.is_set():
            entered.set()
            assert resume.wait(5), f"test did not release {stage}"

    class PausingRepo(VideoRepository):
        def get_by_path(self, path):
            row = super().get_by_path(path)
            pause("read")
            return row

        def upsert(self, video):
            pause("stub")
            return super().upsert(video)

        def update_user_tags(self, path, tags, **options):
            pause("persist")
            return super().update_user_tags(path, tags, **options)

    def write_nfo(path, tags):
        pause("nfo")
        return update_nfo_user_tags(path, tags)

    monkeypatch.setattr(collection, "VideoRepository", PausingRepo)
    monkeypatch.setattr(collection, "update_nfo_user_tags", write_nfo)

    def first_edit():
        first_thread.active = True
        return add_tags(library.media, "alpha")

    def second_edit():
        second_started.set()
        if not second_is_ai:
            return add_tags(library.media, "beta")["nfo_updated"]
        prepared = SimpleNamespace(
            repo=library.repo, cfg=library.config,
            members=(Video(path=uri(library.media)),), local_fs_paths=(str(library.media),),
        )
        result = tagging._write(prepared, uri(library.media), ["beta"], False)
        return result.nfo_updated

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(first_edit)
        try:
            assert stages["read"][0].wait(5)
            second = pool.submit(second_edit)
            assert second_started.wait(5)
            for stage, (entered, resume) in stages.items():
                assert entered.wait(5), stage
                unlocked = user_tags_write._LOCK.acquire(blocking=False)
                if unlocked:
                    user_tags_write._LOCK.release()
                assert not unlocked, stage
                resume.set()
            assert first.result(timeout=5)["nfo_updated"] is True
            assert second.result(timeout=5) is True
        finally:
            for _, resume in stages.values():
                resume.set()

    row = library.repo.get_by_path(uri(library.media))
    assert bool(library.repo.get_ai_tagged_at(row.path)) is second_is_ai
    assert row.user_tags == nfo_tags(nfo) == ["alpha", "beta"]
    assert ET.parse(nfo).findtext("plot") == "Keep this"


def test_shared_output_picks_matching_basename_or_catalog_number(library, tmp_path):
    output = tmp_path / "flat-output"
    output.mkdir()
    set_readonly(library, output)
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", output_dir=uri(output)))
    original = library.media.with_suffix(".nfo")
    original.write_text("<movie><user_tag>source</user_tag></movie>", encoding="utf-8")
    neighbor = output / "XYZ-456.nfo"
    neighbor.write_text("<movie><num>XYZ-456</num><user_tag>other</user_tag></movie>", encoding="utf-8")
    assert add_tags(library.media, "db")["readonly_no_output"] is True
    assert nfo_tags(neighbor) == ["other"]

    exact = output / "ABC-123.NFO"
    exact.write_text("<movie><plot>Own film</plot></movie>", encoding="utf-8")
    assert add_tags(library.media, "exact")["nfo_updated"] is True
    assert nfo_tags(exact) == ["db", "exact"]

    # The path looks like this film's sidecar, but the file identifies a neighbor.
    exact.write_text("<movie><num>XYZ-456</num><user_tag>other</user_tag></movie>", encoding="utf-8")
    custom = output / "Custom name.nfo"
    custom.write_text("<movie><num>abc123</num><plot>Custom metadata</plot></movie>", encoding="utf-8")
    assert add_tags(library.media, "custom")["nfo_updated"] is True
    assert nfo_tags(custom) == ["db", "exact", "custom"]

    second_match = output / "movie.nfo"
    second_match.write_text("<movie><uniqueid type='num'>ABC-123</uniqueid></movie>", encoding="utf-8")
    result = add_tags(library.media, "ambiguous")
    assert result["readonly_no_output"] is True and result["nfo_updated"] is False
    assert result["user_tags"] == ["db", "exact", "custom", "ambiguous"]
    assert nfo_tags(neighbor) == ["other"]
    assert nfo_tags(exact) == ["other"]
    assert nfo_tags(original) == ["source"]
    assert nfo_tags(custom) == ["db", "exact", "custom"]
    assert nfo_tags(second_match) == []


def test_writable_casefold_fallback_never_updates_another_media_file(library):
    library.config['scraper'] = {'video_extensions': ['.mp4']}
    media = library.source / "Film.mp4"
    media.touch()
    (library.source / "film.mkv").touch()
    nfo = library.source / "film.nfo"
    nfo.write_text("<movie><user_tag>neighbor</user_tag></movie>", encoding="utf-8")
    library.repo.upsert(Video(path=uri(media), title="First film"))

    result = add_tags(media, "first")

    assert result["success"] and result["nfo_write_blocked"]
    assert library.repo.get_by_path(uri(media)).user_tags == ["first"]
    assert write_title(media)["error"] == "nfo_ambiguous"
    assert nfo_tags(nfo) == ["neighbor"]


def test_shared_catalog_number_cannot_target_another_edition(library, tmp_path):
    output = tmp_path / "flat-output"
    output.mkdir()
    set_readonly(library, output)
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", output_dir=uri(output)))
    second_edition = library.source / "ABC-123 alternate.mp4"
    second_edition.touch()
    # Older rows may still store the same directory as a native path.
    library.repo.upsert(Video(path=uri(second_edition), number="ABC-123", output_dir=output.as_posix()))
    nfo = output / "ABC-123 alternate.nfo"
    nfo.write_text("<movie><num>ABC-123</num><user_tag>alternate</user_tag></movie>", encoding="utf-8")

    result = add_tags(library.media, "original")

    assert result["success"] and result["readonly_no_output"]
    assert library.repo.get_by_path(uri(library.media)).user_tags == ["original"]
    assert write_title(library.media)["error"] == "nfo_ambiguous"
    plot = showcase_plot.write_video_plot(showcase_plot.PlotWritebackRequest(
        file_path=uri(library.media), plot="Different edition", allow_empty_existing=True,
    ))
    assert plot["error"] == "nfo_ambiguous"
    assert ET.parse(nfo).findtext("plot") is None
    assert nfo_tags(nfo) == ["alternate"]


def test_readonly_casefold_sidecar_belongs_to_exact_peer(library, tmp_path):
    output = tmp_path / "flat-output"
    output.mkdir()
    set_readonly(library, output)
    media = library.source / "Film.mp4"
    peer = library.source / "film.mkv"
    for path in (media, peer):
        path.touch()
        library.repo.upsert(Video(path=uri(path), title=path.stem, output_dir=uri(output)))
    nfo = output / "film.nfo"
    nfo.write_text("<movie><user_tag>peer</user_tag></movie>", encoding="utf-8")

    assert add_tags(media, "first")["readonly_no_output"] is True
    assert write_title(media)["error"] == "nfo_ambiguous"
    assert nfo_tags(nfo) == ["peer"]
    assert add_tags(peer, "second")["nfo_updated"] is True
    # The peer's own edit must keep its unscanned on-disk tag, without
    # importing the earlier edit from the other video.
    assert nfo_tags(nfo) == ["peer", "second"]
    assert library.repo.get_by_path(uri(peer)).user_tags == ["peer", "second"]
    assert library.repo.get_by_path(uri(media)).user_tags == ["first"]


def test_readonly_custom_nfo_number_remains_valid_with_unrelated_peer(library, tmp_path):
    output = tmp_path / "flat-output"
    output.mkdir()
    set_readonly(library, output)
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", output_dir=uri(output)))
    peer = library.source / "XYZ-456.mp4"
    library.repo.upsert(Video(path=uri(peer), number="XYZ-456", output_dir=uri(output)))
    nfo = output / "Custom filename.nfo"
    nfo.write_text("<movie><num>ABC-123</num><plot>Own plot</plot></movie>", encoding="utf-8")
    assert add_tags(library.media, "own")["nfo_updated"] is True
    assert nfo_tags(nfo) == ["own"]


def test_creating_title_uses_tags_committed_since_translation_started(library):
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", title="Original title"))
    translated_row = library.repo.get_by_path(uri(library.media))
    assert add_tags(library.media, "new tag")["success"] is True
    assert not library.media.with_suffix(".nfo").exists()
    req = showcase.TitleWritebackRequest(file_path=translated_row.path, title="中文新标题")

    result = showcase._apply_title_writeback(library.repo, translated_row, req, library.config, {})

    assert result["nfo_created"] is True
    assert nfo_tags(library.media.with_suffix(".nfo")) == ["new tag"]


@pytest.mark.parametrize("shared", [False, True], ids=["owned-directory", "shared-subdirectory"])
def test_movie_nfo_fallback_in_directories(library, tmp_path, shared):
    output = tmp_path / "output"
    folder = output / "legacy"
    folder.mkdir(parents=True)
    set_readonly(library, output)
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", output_dir=uri(folder)))
    if shared:
        library.repo.upsert(Video(path=uri(library.source / "XYZ-456.mp4"), output_dir=uri(folder)))
    nfo = folder / "movie.nfo"
    nfo.write_text("<movie><plot>Existing plot</plot></movie>", encoding="utf-8")
    result = add_tags(library.media, "favorite")
    assert result["nfo_updated"] is not shared
    assert result["readonly_no_output"] is shared
    assert nfo_tags(nfo) == ([] if shared else ["favorite"])


@pytest.mark.parametrize("redirect", ["directory", "sidecar"])
def test_tag_and_title_validate_resolved_output_paths(library, tmp_path, monkeypatch, redirect):
    output = tmp_path / "output"
    folder = output / "movie"
    folder.mkdir(parents=True)
    set_readonly(library, output)
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", output_dir=uri(folder)))
    existing = folder / "ABC-123.nfo"
    existing.write_text("<movie><plot>Local metadata</plot></movie>", encoding="utf-8")
    archive = tmp_path / "archive"
    archive.mkdir()
    archived_nfo = archive / "ABC-123.nfo"
    protected = b"<movie><plot>Archive metadata</plot></movie>"
    archived_nfo.write_bytes(protected)
    alias, destination = (folder, archive) if redirect == "directory" else (existing, archived_nfo)
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **kw: destination if self == alias else resolve(self, *a, **kw))

    assert add_tags(library.media, "blocked").status_code == 403
    ai_result = user_tags_write.apply_user_tags(
        library.repo, uri(library.media), str(library.media), library.config,
        add=["blocked"], remove=[], ai_tagged=True,
    )
    assert not ai_result.ok and ai_result.invalid_path
    assert write_title(library.media)["error"] == "invalid_path"
    row = library.repo.get_by_path(uri(library.media))
    assert row.user_tags == [] and not row.original_title
    assert archived_nfo.read_bytes() == protected
    assert ET.parse(existing).findtext("plot") == "Local metadata"


def test_web_and_batch_titles_reject_stale_output_root(library, tmp_path, monkeypatch):
    output = tmp_path / "current-output"
    output.mkdir()
    set_readonly(library, output)
    library.config["translate"] = {"enabled": True}
    old_folder = tmp_path / "old-output" / "movie"
    old_folder.mkdir(parents=True)
    row = Video(path=uri(library.media), number="ABC-123", title="これは元のタイトルです", output_dir=uri(old_folder))
    library.repo.upsert(row)
    old_nfo = old_folder / "ABC-123.nfo"
    protected = b"<movie><plot>Old rich metadata</plot><user_tag>old</user_tag></movie>"
    old_nfo.write_bytes(protected)

    class LocalTranslator:
        async def translate_or_raise(self, _title, _context):
            return "中文新标题"

    monkeypatch.setattr(translate, "get_translate_service", LocalTranslator)
    assert write_title(library.media)["error"] == "invalid_path"
    direct = title_writeback.apply_title_writeback(library.repo, row, "中文新标题", None, library.config, {})
    assert direct["error"] == "invalid_path"
    events = [json.loads(event.removeprefix("data: ")) for event in scanner._title_backfill_generator(threading.Event())]
    assert events[-1]["summary"]["failed_items"][0]["error_code"] == "invalid_path"
    assert library.repo.get_by_path(row.path).title == row.title
    assert old_nfo.read_bytes() == protected
    assert list(output.iterdir()) == []


def test_title_reuses_its_custom_nfo_and_preserves_rich_fields(library, tmp_path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    set_readonly(library, output)
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", output_dir=uri(output)))
    nfo = output / "movie.nfo"
    nfo.write_text(
        "<movie><title>Old</title><num>ABC-123</num><plot>Rich plot</plot>"
        "<user_tag>Personal</user_tag><website>local source</website></movie>",
        encoding="utf-8",
    )
    monkeypatch.setattr(showcase, "generate_nfo", lambda **_: pytest.fail("existing NFO must be edited in place"))
    result = write_title(library.media)
    assert result["nfo_updated"] is True and "nfo_created" not in result
    root = ET.parse(nfo).getroot()
    assert root.findtext("title") == "[ABC-123]中文新标题"
    assert root.findtext("plot") == "Rich plot"
    assert root.findtext("website") == "local source"
    assert nfo_tags(nfo) == ["Personal"]
    assert list(output.iterdir()) == [nfo]


def test_title_preserves_sidecar_that_appears_before_creation(library, monkeypatch):
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123"))
    create_nfo = showcase._create_title_nfo

    def create_after_discovery(path, *args):
        path.write_text("<movie><plot>Concurrent metadata</plot></movie>", encoding="utf-8")
        return create_nfo(path, *args)

    monkeypatch.setattr(showcase, "_create_title_nfo", create_after_discovery)
    result = write_title(library.media)
    assert result["nfo_updated"] is True and "nfo_created" not in result
    root = ET.parse(library.media.with_suffix(".nfo")).getroot()
    assert root.findtext("title") == "[ABC-123]中文新标题"
    assert root.findtext("plot") == "Concurrent metadata"


def test_nested_writable_override_uses_its_own_sidecar(library, tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    set_readonly(library, output)
    writable = library.source / "writable"
    writable.mkdir()
    library.config["gallery"]["directories"].append(str(writable))
    media = writable / library.media.name
    media.touch()
    library.repo.upsert(Video(path=uri(media), number="ABC-123", output_dir=uri(output)))
    private_nfo = media.with_suffix(".nfo")
    output_nfo = output / private_nfo.name
    for sidecar in (private_nfo, output_nfo):
        sidecar.write_text("<movie><plot>Existing plot</plot></movie>", encoding="utf-8")

    assert add_tags(media, "favorite")["nfo_updated"] is True
    assert write_title(media)["nfo_updated"] is True
    assert nfo_tags(private_nfo) == ["favorite"]
    assert ET.parse(private_nfo).findtext("title") == "[ABC-123]中文新标题"
    assert output_nfo.read_text(encoding="utf-8") == "<movie><plot>Existing plot</plot></movie>"


def test_title_distinguishes_unproduced_row_from_missing_sidecar(library, tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    set_readonly(library, output)
    row = Video(path=uri(library.media), number="ABC-123", tags=["Existing tag"])
    library.repo.upsert(row)
    assert write_title(library.media)["error"] == "no_nfo"

    row.output_dir = str(output)
    library.repo.upsert(row)
    result = write_title(library.media)
    assert result["nfo_created"] is True and result["nfo_updated"] is True
    assert ET.parse(output / "ABC-123.nfo").findtext("tag") == "Existing tag"
    assert not library.media.with_suffix(".nfo").exists()

def test_conflicting_exact_nfo_is_not_an_edit_target(library):
    p = library.media.with_suffix(".nfo")
    original = b"<movie><num>XYZ-999</num><user_tag>Keep</user_tag></movie>"
    p.write_bytes(original)
    key = uri(library.media)
    library.repo.upsert(Video(path=key, number="ABC-123", title="First"))
    result = add_tags(library.media, "db-only")
    assert result["success"] and not result["nfo_updated"]
    assert result["nfo_write_blocked"] and result["nfo_error"] == "nfo_number_conflict"
    assert result["user_tags"] == ["db-only"]
    responses = [
        write_title(library.media),
        showcase_plot.get_video_plot(key),
        showcase_plot.write_video_plot(showcase_plot.PlotWritebackRequest(
            file_path=key, plot="New plot", allow_empty_existing=True,
        )),
    ]
    for response in responses:
        assert response["error"] == "nfo_number_conflict"
        assert response["video_number"] == "ABC-123" and response["nfo_number"] == "XYZ-999"
        assert "ABC-123" in response["message"] and "XYZ-999" in response["message"]
        assert str(library.media.parent) not in response["message"]
    assert p.read_bytes() == original


def test_personal_tag_edits_merge_unscanned_additions(library):
    key = uri(library.media)
    library.repo.upsert(Video(path=key, number="ABC-123", user_tags=["Db"]))
    sidecar = library.media.with_suffix(".nfo")
    sidecar.write_text("<movie><num>ABC-123</num><user_tag>Outside</user_tag>"
                       "<genre>Keep</genre></movie>", encoding="utf-8")
    result = add_tags(library.media, "New")
    assert result["nfo_updated"]
    assert nfo_tags(sidecar) == result["user_tags"] == ["Db", "Outside", "New"]
    assert ET.parse(sidecar).findtext("genre") == "Keep"


def test_number_conflict_in_managed_output_is_explained(library, tmp_path):
    output = tmp_path / "managed"
    output.mkdir()
    set_readonly(library, output)
    library.repo.upsert(Video(path=uri(library.media), number="ABC-123", output_dir=uri(output)))
    sidecar = output / "ABC-123.nfo"
    sidecar.write_text("<movie><num>XYZ-999</num></movie>", encoding="utf-8")
    assert write_title(library.media)["error"] == "nfo_number_conflict"
    assert not add_tags(library.media, "Local")["nfo_updated"]
    assert nfo_tags(sidecar) == []

@pytest.mark.parametrize("existing", [False, True])
def test_single_title_write_rolls_back_on_db_failure(library, monkeypatch, existing):
    key = uri(library.media)
    library.repo.upsert(Video(path=key, number="ABC-123", title="Original"))
    p = library.media.with_suffix(".nfo")
    old = b"<movie><num>ABC-123</num><title>Original</title></movie>"
    if existing:
        p.write_bytes(old)
    def fail(*args, **kwargs):
        raise OSError("database unavailable")
    monkeypatch.setattr(VideoRepository, "update_titles", fail)
    result = write_title(library.media)
    assert result["error"] == "db_write_failed"
    assert (p.read_bytes() if p.exists() else None) == (old if existing else None)
    assert library.repo.get_by_path(key).title == "Original"


def test_single_title_shared_parts_update_one_transaction(library):
    keys = []
    for token in ("CD1", "CD2"):
        media = library.source / ("TST-101-" + token + ".mp4")
        media.touch()
        keys.append(uri(media))
        library.repo.upsert(Video(path=keys[-1], number="TST-101", title="First"))
    p = library.source / "TST-101.nfo"
    p.write_text("<movie><num>TST-101</num><title>First</title></movie>", encoding="utf-8")
    assert write_title(media, "New title")["success"]
    assert [library.repo.get_by_path(k).title for k in keys] == ["New title"] * 2
    p.write_text("<movie><num>TST-101</num><title>Outside edit</title></movie>", encoding="utf-8")
    assert write_title(media, "Conflicting edit")["error"] == "source_changed"
    assert ET.parse(p).findtext("title") == "Outside edit"
