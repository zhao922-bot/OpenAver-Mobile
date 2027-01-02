"""縮圖快取核心邏輯（feature/71 T1，純函式模組）。

以「影片路徑 URI」為 key、扁平 hash 分桶（thumb/<h[:2]>/<h>.webp）、原子寫的
本地 WebP 縮圖快取。對齊 spec-71 D1/D2/D5/D6/D7/D12、plan-71 CD-1/CD-2/CD-3。

設計約束：
- 純函式，無 class。
- 不 import web、不 import config（保持 core 不反向依賴，CD-1）。
- 路徑轉換不疊：URI→fs 一步用 uri_to_fs_path。
- generate 失敗（損圖/讀取/save 失敗）→ logger.warning 後回 False，不拋例外（D6）。
"""
import hashlib
import os
import shutil
import threading
import time
import weakref
from pathlib import Path
from typing import Optional

from PIL import Image, features

from core.atomic_write import atomic_write
from core.data_root import get_data_root
from core.database import get_db_path
from core.logger import get_logger

logger = get_logger(__name__)

_DEFAULT_GET_DB_PATH = get_db_path


class _RefLock:
    """Weakref-capable wrapper around ``threading.Lock`` for ``WeakValueDictionary``."""

    __slots__ = ("_lock", "__weakref__")

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def __enter__(self):
        return self._lock.__enter__()

    def __exit__(self, exc_type, exc_val, exc_tb):
        return self._lock.__exit__(exc_type, exc_val, exc_tb)

    def acquire(self, *args, **kwargs):
        return self._lock.acquire(*args, **kwargs)

    def release(self):
        return self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()


# per-thumb-path 鎖註冊表（Codex round-2 P1 修法 A）。
# 讓 generate（讀 cover + 原子寫 thumb）與 invalidate（unlink）對「同一 thumb path」
# 互斥序列化，關閉「enrich 原地覆寫同一 cover.jpg → generate serve 舊內容、stale thumb
# 殘留」的競態。鎖 key = str(thumb_file_for(uri))，generate 的 dst 與 invalidate 的 tf
# 對同一 video_path_uri 必是同一 Path → str 相同 → 同一把鎖。
# 使用 WeakValueDictionary：進行中的操作持有強引用維持互斥，操作結束自動回收，避免無界增長。
_thumb_locks: weakref.WeakValueDictionary[str, _RefLock] = weakref.WeakValueDictionary()
_thumb_locks_guard = threading.Lock()


def _lock_for_thumb(dst) -> _RefLock:
    """取得 thumb path 對應的鎖（缺則建）。key 用 str(dst) 確保跨 generate/invalidate 一致。"""
    key = str(dst)
    with _thumb_locks_guard:
        lk = _thumb_locks.get(key)
        if lk is None:
            lk = _RefLock()
            _thumb_locks[key] = lk
        return lk

# 縮圖參數（CD-3 / D2，集中為模組常數供日後調參）
THUMB_WIDTH = 400      # 目標寬度（px）
THUMB_QUALITY = 80     # WebP quality
# Method 2 keeps cold-start generation responsive on phones while retaining
# substantially better compression than method 0. Method 4 was needlessly
# expensive when a freshly scanned page asked for dozens of covers at once.
THUMB_METHOD = 2

# Cold thumbnail generation is CPU-heavy. Without a global gate, a grid page
# can occupy every Starlette thread with simultaneous Pillow resizes and WebP
# encodes, which is especially visible on Android. Two workers preserve
# parallelism without starving the request loop.
_MAX_CONCURRENT_GENERATES = 2
_generate_slots = threading.BoundedSemaphore(_MAX_CONCURRENT_GENERATES)


def _thumb_dir() -> Path:
    """縮圖快取根目錄（= output/thumb/，CD-2/D1）。不負責建檔。"""
    if get_db_path is _DEFAULT_GET_DB_PATH:
        return get_data_root() / "thumb"
    return get_db_path().parent / "thumb"


def thumb_file_for(video_path_uri: str) -> Path:
    """以 video path URI 為 key 推導縮圖檔路徑（純路徑推導，無 I/O）。

    h = sha1(video_path_uri).hexdigest()；回 thumb/<h[:2]>/<h>.webp（D5/D12/CD-2）。
    呼叫端負責傳規範 file URI（web 層用 v.path，DB 已是 file URI）。
    """
    h = hashlib.sha1(video_path_uri.encode("utf-8")).hexdigest()
    return _thumb_dir() / h[:2] / f"{h}.webp"


def _encode_android_webp(cover_fs_path: str, metrics: Optional[dict] = None) -> bytes:
    """Use the platform codec when Chaquopy Pillow was built without libwebp."""
    from java import jclass

    encoder = jclass("dev.openaver.mobile.ThumbnailEncoder")
    if metrics is None:
        payload = bytes(encoder.encode(str(cover_fs_path), THUMB_WIDTH, THUMB_QUALITY))
    else:
        result = encoder.encodeTimed(str(cover_fs_path), THUMB_WIDTH, THUMB_QUALITY)
        payload = bytes(result.payload)
        metrics.update(decode_us=int(result.decodeMicros), encode_us=int(result.encodeMicros))
    if payload[:4] != b"RIFF" or payload[8:12] != b"WEBP" or len(payload) <= 12:
        raise ValueError("Invalid WebP thumbnail")
    return payload


def _cover_signature(cover):
    path = Path(cover)
    meta = path.stat()
    digest = hashlib.sha256(os.fsencode(os.path.normcase(os.path.abspath(path))))
    digest.update(f":{meta.st_size}:{meta.st_mtime_ns}:{meta.st_ctime_ns}:{meta.st_ino}".encode())
    # Some removable filesystems preserve both size and coarse timestamps.
    # Sample only on platforms with weak change times. Never in the hit path.
    if os.name == "nt" or meta.st_ctime_ns % 1_000_000_000 == 0:
        with path.open("rb") as stream:
            digest.update(stream.read(2048))
            if meta.st_size > 2048:
                stream.seek(-1024, os.SEEK_END)
                digest.update(stream.read(1024))
    return digest.digest()


def _remember_source(dst, signature):
    if signature is not None:
        try:
            with atomic_write(dst.with_suffix(".src")) as target:
                target.write(signature)
        except OSError:
            # No sidecar is preferable to withholding a successfully encoded image.
            logger.debug("Could not save thumbnail identity")


def _discard_thumb(thumb):
    thumb.unlink(missing_ok=True)
    thumb.with_suffix(".src").unlink(missing_ok=True)


def generate(cover_fs_path: str, dst: Path, *, metrics: Optional[dict] = None) -> bool:
    """從封面 fs path 產出寬 THUMB_WIDTH 的 WebP 縮圖，原子寫到 dst。

    成功回 True；損圖/讀取失敗/save 失敗 → logger.warning 後回 False（不拋，D6）。
    原子寫委派 core.atomic_write.atomic_write()（TASK-113d-T1 起的單一所有權）。
    本函式保留的部分：per-thumb 鎖、`dst.parent` 的 mkdir、以及「任何失敗一律
    logger.warning 後回 False」的失敗語意——primitive 只負責原子換檔本體，
    失敗時把原例外往上拋，由下面的 except 轉成 False。
    """
    # 整個「讀 cover → 處理 → 原子寫」包進 per-thumb 鎖內，與 invalidate 的 unlink
    # 序列化（Codex round-2 P1 修法 A）。失敗回 False 的語義不變，只是被鎖包住。
    with _lock_for_thumb(dst):
        # Two requests for the same card can both observe a miss before the
        # first one finishes. Re-check under the per-thumb lock so only one
        # performs the expensive resize/encode.
        if dst.exists():
            return True
        try:
            queued = time.perf_counter_ns() if metrics is not None else 0
            with _generate_slots:
                if metrics is not None:
                    acquired = time.perf_counter_ns()
                    metrics["slot_us"] = (acquired - queued) // 1000
                try:
                    signature = _cover_signature(cover_fs_path)
                except OSError:
                    signature = None
                if os.environ.get("OPENAVER_MOBILE") == "1" and not features.check("webp"):
                    payload = _encode_android_webp(cover_fs_path, metrics)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with atomic_write(dst) as f:
                        f.write(payload)
                    _remember_source(dst, signature)
                    return True
                with Image.open(cover_fs_path) as img:
                    img = img.convert("RGB")  # 去 alpha/CMYK，WebP 友善
                    # 等比縮到寬 THUMB_WIDTH；原圖更窄則不放大
                    if img.width > THUMB_WIDTH:
                        new_h = max(1, round(img.height * THUMB_WIDTH / img.width))
                        img = img.resize((THUMB_WIDTH, new_h), Image.LANCZOS)

                    if metrics is not None:
                        encode_start = time.perf_counter_ns()
                        metrics["decode_us"] = (encode_start - acquired) // 1000
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with atomic_write(dst) as f:
                        img.save(f, "WEBP", quality=THUMB_QUALITY, method=THUMB_METHOD)
                        if metrics is not None:
                            metrics["encode_us"] = (time.perf_counter_ns() - encode_start) // 1000
            _remember_source(dst, signature)
            return True
        except Exception as e:
            logger.warning("thumbnail generate failed: cover=%s err=%s", cover_fs_path, e)
            return False


def get_or_create(video_path_uri: str, cover_fs_path: str) -> Optional[Path]:
    """lazy on-miss：thumb 已存在→直接回（hit，零生成）；否則 generate。

    成功回 Path、失敗回 None（web serve miss 路徑用，spec 2.A.8）。
    """
    tf = thumb_file_for(video_path_uri)
    if tf.exists():
        return tf
    if generate(cover_fs_path, tf):
        return tf
    return None


def refresh_cached_covers(videos, path_mappings: dict) -> None:
    """Check external edits at scan time. Cache hits never need to open the SD card."""
    from core.path_utils import uri_to_local_fs_path

    if not _thumb_dir().is_dir():
        return
    for video in videos:
        if not video.cover_path:
            continue
        try:
            thumb = thumb_file_for(video.path)
            if not thumb.is_file():
                continue
            with _lock_for_thumb(thumb):
                cached = thumb.stat().st_mtime_ns
                cover = Path(uri_to_local_fs_path(video.cover_path, path_mappings))
                current = _cover_signature(cover)
                try:
                    previous = thumb.with_suffix(".src").read_bytes()
                except FileNotFoundError:
                    # Adopt older caches once. Never evict an offline cover.
                    if cover.stat().st_mtime_ns > cached:
                        _discard_thumb(thumb)
                    else:
                        _remember_source(thumb, current)
                else:
                    if previous != current:
                        _discard_thumb(thumb)
        except (OSError, ValueError):
            # A removable source can be temporarily offline. Keep the cache.
            continue


def invalidate(video_path_uri: str) -> None:
    """砍掉某影片的縮圖（缺檔 no-op，不拋）。下次進畫面時重生（CD-9/CD-11）。

    unlink 包在 per-thumb 鎖內，與 generate 的「讀 cover + 寫 thumb」序列化
    （Codex round-2 P1 修法 A）。tf 與 generate 的 dst 對同 uri 是同一 Path → 同一把鎖。
    """
    tf = thumb_file_for(video_path_uri)
    with _lock_for_thumb(tf):
        _discard_thumb(tf)


def clear_all() -> None:
    """清空整個縮圖快取目錄（缺目錄 no-op，CD-11）。"""
    shutil.rmtree(_thumb_dir(), ignore_errors=True)
