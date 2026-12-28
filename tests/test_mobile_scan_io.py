"""Regressions for the Android scan read path and multipart totals."""
from collections import Counter
import os
from pathlib import Path

from core.database import Video, VideoRepository, init_db
from core.gallery_scanner import ScanDirectoryIndex, VideoScanner
from core.nfo_utils import find_sidecar_nfos
from core.path_utils import to_file_uri
from web.routers import scanner


def test_scan_reuses_directory_without_changing_sidecar_or_poster_order(tmp_path, monkeypatch):
    root = tmp_path / "sample"
    root.mkdir()
    paths = []
    for i in range(24):
        path = root / f"QA-{2000+i}.mp4"
        path.write_bytes(b"1")
        path.with_suffix(".NFO" if i % 2 else ".nfo").write_text(
            f"<movie><title>Sample {i}</title><num>QA-{2000+i}</num></movie>",
            encoding="utf-8",
        )
        (root / f"{path.stem}-poster.jpg").write_bytes(b"x")
        paths.append(path)
    (root / f"{paths[1].stem}-fanart.png").write_bytes(b"x")
    paths[2].with_suffix(".jpeg").write_bytes(b"x")
    (root / "poster.jpg").write_bytes(b"x")
    plain = VideoScanner()
    expected = [(find_sidecar_nfos(p), plain.find_cover_image(str(p))) for p in paths]
    calls = Counter()
    real = os.scandir

    def counted(path):
        calls[Path(path)] += 1
        return real(path)

    monkeypatch.setattr(os, "scandir", counted)
    index = ScanDirectoryIndex()
    fast = VideoScanner(scan_index=index)
    for i, (p, (nfos, cover)) in enumerate(zip(paths, expected)):
        assert index.nfos(p) == nfos
        assert fast.find_cover_image(str(p)) == cover
        parsed = fast.scan_file(str(p))
        assert parsed.num == f"QA-{2000+i}"
        assert parsed.img == to_file_uri(cover)
        row = Video(path=to_file_uri(str(p)))
        assert scanner._video_has_nfo(row, {}, scan_index=index)
    assert calls[root] == 1


def test_casefold_priority_no_false_nfo_xml_and_no_stale_direct_write_lookup(tmp_path):
    path = tmp_path / "Clip.mp4"
    path.write_bytes(b"x")
    (tmp_path / "Clip.nfo.xml").write_bytes(b"x")
    idx = ScanDirectoryIndex()
    assert idx.nfos(path) == []
    first = tmp_path / "CLIP.NFO"
    first.touch()
    older = tmp_path.stat().st_mtime_ns
    os.utime(tmp_path, ns=(older + 2_000_000_000,) * 2)
    assert idx.nfos(path) == find_sidecar_nfos(path) == [first]
    for name in ("clip.nfo", "Clip.NfO", "Clip.nfo"):
        (tmp_path / name).touch()
    os.utime(tmp_path, ns=(older + 4_000_000_000,) * 2)
    assert idx.nfos(path) == find_sidecar_nfos(path)
    for nfo in tmp_path.iterdir():
        if nfo.suffix.lower() == ".nfo":
            nfo.unlink()
    assert not idx.nfos(path)
    assert not find_sidecar_nfos(path)
    assert not scanner._video_has_nfo(Video(path=to_file_uri(str(path)), nfo_mtime=3), {}, scan_index=idx)


def test_read_errors_do_not_poison_future_lookups(tmp_path, monkeypatch):
    p = tmp_path / "QA-2100.mp4"
    p.write_bytes(b"x")
    p.with_suffix(".nfo").touch()
    p.with_suffix(".png").touch()
    idx = ScanDirectoryIndex()
    with monkeypatch.context() as patch:
        def denied(*args):
            raise PermissionError()
        patch.setattr(os, "scandir", denied)
        assert idx.nfos(p) == []
        assert VideoScanner(scan_index=idx).find_cover_image(str(p)) == str(p.with_suffix(".png"))
    assert idx.nfos(p) == [p.with_suffix(".nfo")]


def test_disconnected_and_managed_output_nfo_rules(tmp_path):
    media = tmp_path / "QA-2000.mp4"
    video = Video(path=to_file_uri(str(media)), nfo_mtime=4)
    idx = ScanDirectoryIndex()
    assert scanner._video_has_nfo(video, {}, scan_index=idx)
    media.touch()
    assert not scanner._video_has_nfo(video, {}, scan_index=idx)
    output = tmp_path / "managed"
    output.mkdir()
    video.output_dir = to_file_uri(str(output))
    (output / "other.NFO").touch()
    assert scanner._video_has_nfo(video, {}, scan_index=idx)


def test_fallbacks_and_different_parents_match_standard_scanner(tmp_path):
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    p = left / "Sample.mp4"
    q = right / p.name
    for item in (p, q):
        item.write_bytes(b"x")
    q.with_suffix(".nfo").touch()
    (left / "other.jpg").touch()
    (right / "alternate.png").touch()
    idx = ScanDirectoryIndex()
    fast = VideoScanner(scan_index=idx)
    assert not idx.nfos(p)
    assert idx.nfos(q) == [q.with_suffix(".nfo")]
    assert fast.find_cover_image(p) == str(left / "other.jpg")
    assert fast.find_cover_image(q, nfo_thumb="alternate.png") == str(right / "alternate.png")


def test_stats_filters_size_and_extension_then_groups_without_loading_full_rows(tmp_path, monkeypatch):
    db = tmp_path / "qa.db"
    init_db(db)
    repo = VideoRepository(db)
    for stem, size in [("A-002-CD1.mp4", 2**21), ("A-002-CD2.mp4", 2**21),
                       ("A-003.mp4", 100), ("A-004.mkv", 2**21), ("A-005.mp4", 2**21)]:
        repo.upsert(Video(path=to_file_uri(str(tmp_path / stem)), size_bytes=size))
    monkeypatch.setattr(scanner, "get_db_path", lambda: db)
    monkeypatch.setattr(scanner, "load_config", lambda: {"gallery": {"min_size_mb": 1}})
    monkeypatch.setattr(scanner, "get_video_extensions", lambda c: {".mp4"})

    def no_full_scan(*args, **kwargs):
        raise AssertionError("Stats must not materialize all metadata")
    monkeypatch.setattr(VideoRepository, "get_all", no_full_scan)
    assert scanner.get_stats()["data"]["total"] == 2
    repo.upsert(Video(path=to_file_uri(str(tmp_path / "A-006.mp4")), size_bytes=2**21))
    assert scanner.get_stats()["data"]["total"] == 3


def test_new_named_cover_overrides_a_still_present_generic_one(tmp_path):
    from core.database.video import MtimeIndexEntry

    media = tmp_path / "QA-1111.mp4"
    media.touch()
    folder = tmp_path / "poster.jpg"
    folder.write_bytes(b"old")
    original = MtimeIndexEntry(10, 3, 0, to_file_uri(str(folder)), True)
    row = {"path": str(media), "mtime": 10, "nfo_mtime": 3, "sample_image_count": 0}
    uri = to_file_uri(str(media))
    db = {uri: original}
    assert scanner._collect_scan_refresh_sets([row], db, {}, ScanDirectoryIndex())[0] == []
    primary = media.with_suffix(".JPG")
    primary.write_bytes(b"new")
    idx = ScanDirectoryIndex()
    changed, current, preserved = scanner._collect_scan_refresh_sets([row], db, {}, idx)
    assert changed == [row] and current == preserved == {uri}
    assert Path(VideoScanner(scan_index=idx).find_cover_image(media)).samefile(primary)


def test_scan_drops_only_a_confirmed_missing_local_cover(tmp_path):
    media = tmp_path / "QA-2222.mp4"
    media.touch()
    uri = to_file_uri(str(media))
    original = Video(path=uri, title="Already edited", cover_path=to_file_uri(str(media.with_suffix(".jpg"))))
    row = {"path": str(media), "mtime": 1.0, "nfo_mtime": 0}

    def scanned():
        stream = scanner._scan_changed_files([row], VideoScanner(scan_index=ScanDirectoryIndex()),
                                              {uri: original}, {uri}, None, "en")
        try:
            while True:
                next(stream)
        except StopIteration as end:
            return end.value[0][0]

    assert not scanned().cover_path
    assert scanned().title == "Already edited"
    original.cover_path = to_file_uri(str(tmp_path / "offline" / "poster.jpg"))
    assert scanned().cover_path == original.cover_path
