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


def _parts(tmp_path, number="QAT-137"):
    paths = [tmp_path / f"QAT-137-CD{i}.mp4" for i in (1, 2)]
    for path in paths:
        path.write_bytes(b"fixture")
    nfo = tmp_path / "QAT-137.NFO"
    nfo.write_text(
        f"<movie><num>{number}</num><title>小さな港町の冒険</title>"
        "<actor><name>Tester</name></actor><genre>Report</genre><studio>Studio</studio></movie>",
        encoding="utf-8",
    )
    return paths, nfo


def test_shared_part_sidecars_match_in_fast_scan_index_and_missing_check(tmp_path):
    from core.gallery_scanner import fast_scan_directory

    paths, nfo = _parts(tmp_path)
    image = tmp_path / "QAT-137.JPG"
    image.write_bytes(b"art")
    own = paths[0].with_suffix(".nfo")
    own.write_text("<movie><title>Part one</title></movie>")
    os.utime(own, (1_700_000_000, 1_700_000_000))
    first = paths[0].with_suffix(".png")
    first.write_bytes(b"own")
    (tmp_path / "poster.jpg").write_bytes(b"fallback")
    index = ScanDirectoryIndex()
    videos = VideoScanner(scan_index=index)
    observed = {Path(f["path"]): f["nfo_mtime"] for f in fast_scan_directory(str(tmp_path), {".mp4"})}
    assert observed == {paths[0]: own.stat().st_mtime, paths[1]: nfo.stat().st_mtime}
    assert index.nfos(paths[0]) == [own]
    assert index.nfos(paths[1]) == [nfo]
    assert videos.scan_file(paths[0]).img == to_file_uri(str(first))
    for v in (videos, VideoScanner()):
        row = v.scan_file(paths[1])
        assert row.title == "小さな港町の冒険" and row.actor == "Tester"
        assert row.maker == "Studio" and "Report" in row.genre
        assert row.img == to_file_uri(str(image))
    video = Video(path=to_file_uri(str(paths[1])), number="QAT-137")
    for idx in (index, None):
        assert scanner._video_has_nfo(video, {}, scan_index=idx)
    os.utime(nfo, (1_705_000_000, 1_705_000_000))
    assert {Path(f["path"]): f["nfo_mtime"] for f in fast_scan_directory(
        str(tmp_path), {".mp4"}
    )} == {paths[0]: own.stat().st_mtime, paths[1]: nfo.stat().st_mtime}


def test_only_unambiguous_parts_can_use_shared_metadata(tmp_path):
    paths, nfo = _parts(tmp_path, number="QAT-999")
    image = tmp_path / "QAT-137.jpg"
    image.write_bytes(b"cover")
    assert not ScanDirectoryIndex().nfos(paths[0])
    assert not VideoScanner().scan_file(paths[0]).actor
    nfo.write_text("<movie><num>QAT-137</num><title>Shared</title></movie>")
    for other in ("QAT-137.mkv", "QAT-137-pt1.mp4"):
        standalone = tmp_path / other
        standalone.touch()
        assert not ScanDirectoryIndex().nfos(paths[0])
        assert not VideoScanner().scan_file(paths[0]).img
        standalone.unlink()
    paths[1].unlink()
    assert not ScanDirectoryIndex().nfos(paths[0])


def test_full_width_number_is_only_normalized_for_lookup(tmp_path):
    from core.scrapers.utils import extract_number, normalize_number_impl

    for i, name in enumerate(("ＱＡＴ－２０１", "QAT–201", "ＱＡＴ＿201", "QAT‑201", "QAT−201", "QAT—201")):
        path = tmp_path / f"{name} 作品{i}.mp4"
        path.touch()
        info = VideoScanner().scan_file(path)
        assert info.title == path.stem and path.exists()
        assert info.num == extract_number(path.name) == normalize_number_impl(name) == "QAT-201"
    assert extract_number("ＦＣ２－ＰＰＶ－１２３４５６.mkv") == "FC2-123456"
    assert not extract_number("映画ー2026 夏")


def _scan_folder(root, repo, monkeypatch):
    monkeypatch.setattr(scanner, "_submit_focal_candidates", lambda *args: None)
    events = scanner._scan_regular_source(
        directory=str(root), normalized_dir=str(root), repo=repo,
        scanner=VideoScanner(scan_index=ScanDirectoryIndex()),
        config={"gallery": {"directories": [str(root)]}}, min_size_mb=0,
        path_mappings={}, should_abort=None,
    )
    try:
        while True:
            next(events)
    except StopIteration as end:
        return end.value


def test_incomplete_cache_changes_on_nfo_add_rename_and_mixed_artwork(tmp_path, monkeypatch):
    init_db(tmp_path / "cache.db")
    repo = VideoRepository(tmp_path / "cache.db")
    a = tmp_path / "QAT-801.mp4"
    a.write_bytes(b"one")
    uri = to_file_uri(str(a))
    samples = tmp_path / "extrafanart"
    samples.mkdir()
    (samples / "01.jpg").write_bytes(b"frame")
    scan = lambda: _scan_folder(tmp_path, repo, monkeypatch)
    assert scan()["inserted"] == 1
    assert scan()["updated"] == 0
    a.with_suffix(".nfo").write_text("<movie><title>Short</title></movie>")
    (tmp_path / "poster.jpg").write_bytes(b"poster")
    assert scan()["updated"] == 1
    assert repo.get_by_path(uri).title == "Short"
    assert repo.get_by_path(uri).cover_path.endswith("poster.jpg")
    assert scan()["updated"] == 0
    nfo = a.with_suffix(".nfo")
    stamp = nfo.stat().st_mtime_ns
    nfo.write_text("<movie><title>Expanded</title></movie>")
    os.utime(nfo, ns=(stamp, stamp))
    (samples / "01.jpg").rename(samples / "02.jpg")
    assert scan()["updated"] == 1
    current = repo.get_by_path(uri)
    assert current.title == "Expanded" and current.sample_images[0].endswith("02.jpg")
    b = tmp_path / "XYZ-999.mp4"
    b.write_bytes(b"two")
    b.with_suffix(".jpg").write_bytes(b"own")
    assert scan()["inserted"] == 1
    current = repo.get_by_path(uri)
    assert not current.cover_path and not current.sample_images
    assert repo.get_by_path(to_file_uri(str(b))).cover_path.endswith("XYZ-999.jpg")
    assert scan()["updated"] == 0
    b.with_suffix(".jpg").unlink()
    nfo.write_text("<movie><thumb>poster.jpg</thumb></movie>")
    scan()
    assert repo.get_by_path(uri).cover_path.endswith("poster.jpg")
    assert not repo.get_by_path(to_file_uri(str(b))).cover_path


def test_swap_at_same_path_isolates_and_restores_manual_data(tmp_path, monkeypatch):
    init_db(tmp_path / "state.db")
    repo = VideoRepository(tmp_path / "state.db")
    p = tmp_path / "movie.mp4"
    uri = to_file_uri(str(p))
    scan = lambda: _scan_folder(tmp_path, repo, monkeypatch)
    def put(num, stamp, payload):
        p.write_bytes(payload)
        os.utime(p, (stamp, stamp))
        nfo = p.with_suffix(".nfo")
        nfo.write_text(f"<movie><num>{num}</num><title>Title {num}</title></movie>")
        os.utime(nfo, (stamp, stamp))
        scan()
        return repo.get_by_path(uri)
    a = put("ABC-123", 1600000010, b"111")
    repo.set_user_rating(uri, 2)
    assert put("ABC-123", 1600000011, b"222").user_rating == 2
    p.with_suffix(".nfo").write_text("<movie><num>XYZ-999</num></movie>")
    assert scan()["scan_errors"] == 1
    assert repo.get_by_path(uri).number == "ABC-123"
    b = put("XYZ-999", 1600000020, b"333")
    assert b.number == "XYZ-999" and b.id != a.id and not b.user_rating
    repo.set_user_rating(uri, 1)
    assert put("ABC-123", 1600000030, b"111").user_rating == 2
    assert put("XYZ-999", 1600000040, b"333").user_rating == 1


def test_shared_art_still_available_to_parts(tmp_path):
    paths, _ = _parts(tmp_path)
    (tmp_path / "poster.jpg").write_bytes(b"poster")
    (tmp_path / "extrafanart").mkdir()
    (tmp_path / "extrafanart" / "01.jpg").write_bytes(b"sample")
    for item in paths:
        row = VideoScanner(scan_index=ScanDirectoryIndex()).scan_file(item)
        assert row.img.endswith("poster.jpg") and len(row.sample_images) == 1
