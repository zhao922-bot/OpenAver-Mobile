"""On-demand HLS, with bounded memory and no playlist or key files on disk."""
from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import chain

import requests

from core import mobile_http_diagnostics
from core.mobile_transfer import DownloadError, RetryWindow

PLAYLIST_MIMES = {'application/vnd.apple.mpegurl', 'application/x-mpegurl',
                  'audio/mpegurl', 'audio/x-mpegurl', 'application/mpegurl'}


class ProtectedMedia(DownloadError):
    """Expose only a fixed, local label to the queue and the app."""
    def __init__(self, method):
        super().__init__('protected')
        self.cipher = method if method in ('AES-128', 'SAMPLE-AES', 'SAMPLE-AES-CTR') else ''


def output_extension(fragmented):
    return '.mp4' if fragmented else '.ts'


def _attrs(line):
    return {k: v.strip('"') for k, v in
            re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line.split(':', 1)[1])}


def _interval(raw, url, previous):
    if not raw:
        return (url, 0, None)
    match = re.fullmatch(r'(\d+)(?:@(\d+))?', raw)
    if not match or int(match[1]) <= 0:
        raise DownloadError('format')
    if match[2] is not None:
        start = int(match[2])
    elif previous and previous[0] == url and previous[2] is not None:
        start = previous[2]
    else:
        raise DownloadError('format')
    return url, start, start + int(match[1])


class MediaSegments(list):
    """Media order and per-request metadata. Never serialize this object to the queue."""
    def __init__(self):
        super().__init__()
        self.keys = []
        self.duration_us = 0
        self.bandwidth = 0

    @property
    def duration_ms(self):
        return (self.duration_us + 500) // 1000

    def summary(self, fragmented):
        summary = dict(kind='HLS', segments=len(self)-int(fragmented),
                       duration_ms=self.duration_ms, ext=output_extension(fragmented))
        if any(self.keys):
            summary['cipher'] = 'AES-128'
        if self and all(stop is not None for _, _, stop in self):
            # Encrypted ranges include padding that is absent from the saved file.
            field = 'estimate' if 'cipher' in summary else 'bytes'
            summary[field] = sum(stop - start for _, start, stop in self)
        elif self.bandwidth and self.duration_us:
            summary['estimate'] = self.bandwidth * self.duration_us // 8_000_000
        return summary

    def fingerprint(self):
        # Preserve pre-upgrade resume for clear playlists. Include references,
        # not secret key bytes, when distinguishing encrypted representations.
        description = [self, self.keys] if any(self.keys) else self
        return hashlib.sha256(json.dumps(description).encode('utf-8')).hexdigest()


def _duration_us(raw):
    whole, _, fraction = raw.split(',', 1)[0].strip().partition('.')
    if (not re.fullmatch('[0-9]{1,8}', whole)
            or not re.fullmatch('[0-9]{0,16}', fraction)):
        raise DownloadError('format')
    return int(whole)*1_000_000+int((fraction+'000000')[:6])


def parse_playlist(data, base, resolve):
    try:
        lines = [s.strip() for s in data.decode('utf-8-sig').splitlines() if s.strip()]
    except UnicodeDecodeError:
        raise DownloadError('format') from None
    if not lines or lines[0] != '#EXTM3U':
        raise DownloadError('format')
    variants, segments = [], MediaSegments()
    external_audio = set()
    variant = interval = init = init_key = None
    ended = False
    duration = None
    sequence = 0
    has_sequence = False
    method = 'NONE'
    attr = {}
    session_hint = False

    def protection(*, initialization=False):
        if method == 'NONE':
            return None
        keyformat = attr.get('KEYFORMAT', 'identity')
        if (method != 'AES-128' or keyformat != 'identity'
                or '1' not in attr.get('KEYFORMATVERSIONS','1').split('/')):
            mobile_http_diagnostics.protected_media(method, keyformat, init=initialization)
            raise ProtectedMedia(method)
        # Only the key file explicitly declared for this representation is valid.
        # A probe resolves the URI locally. It must not open the key or the media.
        if not attr.get('URI'):
            raise DownloadError('format')
        key_url = resolve(base, attr['URI'])
        iv = attr.get('IV')
        if iv is not None:
            if not re.fullmatch(r'0[xX][a-fA-F0-9]{1,32}', iv):
                raise DownloadError('format')
            iv = iv[2:].lower().zfill(32)
        elif initialization:
            raise DownloadError('format')
        else:
            number = sequence+len(segments)
            if number >= 1 << 64:
                raise DownloadError('format')
            iv = f'{number:032x}'
        return key_url, iv

    for line in lines[1:]:
        if line.startswith('#EXT-X-SESSION-KEY:'):
            # A master-level preload hint does not define a variant's media keys.
            session_hint = True
        elif line.startswith('#EXT-X-KEY:'):
            attr = _attrs(line)
            method = attr.get('METHOD', '').strip()
            if not method or (method == 'NONE' and set(attr) != {'METHOD'}):
                raise DownloadError('format')
        elif line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
            value = line.partition(':')[2].strip()
            if (segments or has_sequence or not re.fullmatch('[0-9]{1,20}',value)
                    or int(value) >= 1 << 64):
                raise DownloadError('format')
            sequence, has_sequence = int(value), True
        elif line.startswith('#EXT-X-MEDIA:'):
            media = _attrs(line)
            if media.get('TYPE') == 'AUDIO' and media.get('URI'):
                external_audio.add(media.get('GROUP-ID'))
        elif line.startswith('#EXT-X-STREAM-INF:'):
            variant = _attrs(line)
        elif line.startswith('#EXT-X-MAP:'):
            current = protection(initialization=True)
            mapping = _attrs(line)
            if not mapping.get('URI'):
                raise DownloadError('format')
            source = resolve(base, mapping['URI'])
            part = _interval(mapping.get('BYTERANGE'), source, None)
            if (init and (init != part or init_key != current)) or (not init and segments):
                raise DownloadError('playlist')
            init, init_key = part, current
        elif line.startswith('#EXT-X-BYTERANGE:'):
            interval = line.partition(':')[2]
        elif line == '#EXT-X-ENDLIST':
            ended = True
        elif line.startswith('#EXTINF:'):
            if duration is not None:
                raise DownloadError('format')
            duration = _duration_us(line.partition(':')[2])
        elif line in ('#EXT-X-I-FRAMES-ONLY', '#EXT-X-GAP'):
            raise DownloadError('playlist')
        elif not line.startswith('#'):
            url = resolve(base, line)
            if variant is not None:
                bandwidth = variant.get('BANDWIDTH', '0')
                avg = variant.get('AVERAGE-BANDWIDTH', '0')
                if not all(re.fullmatch('[0-9]{1,11}',v) for v in (bandwidth,avg)):
                    raise DownloadError('format')
                variants.append((int(bandwidth), url, variant.get('AUDIO'), int(avg)))
                variant = None
                continue
            if duration is None or len(segments) >= 50000:
                raise DownloadError('format')
            segments.keys.append(protection())
            segments.append(_interval(interval, url, segments[-1] if segments else None))
            segments.duration_us += duration
            duration = interval = None
    if variants:
        if segments or variant is not None:
            raise DownloadError('format')
        muxed = [(rate, url, avg) for rate, url, group, avg in variants if group not in external_audio]
        if not muxed:
            raise DownloadError('playlist')
        rate, url, avg = max(muxed)
        segments.bandwidth = avg or rate
        return url, segments, False
    if session_hint:
        raise DownloadError('format')
    if not ended:
        raise DownloadError('live')
    if not segments or interval or duration is not None or variant is not None:
        raise DownloadError('format')
    if init:
        segments.insert(0, init)
        segments.keys.insert(0, init_key)
    return None, segments, init is not None


def _read_manifest(chunks):
    data = bytearray()
    for chunk in chunks:
        data.extend(chunk)
        if len(data) > 4 * 1024 * 1024:
            raise DownloadError('playlist')
    return bytes(data)


class ManifestResponse(Exception):
    def __init__(self, url, chunks):
        self.url, self.data = url, _read_manifest(chunks)
        super().__init__('playlist')


def load_playlist(url, resolve, get, first=None, *, retry=None):
    bandwidth = 0
    with requests.Session() as session:
        session.trust_env = False
        for depth in range(4):
            if first is not None:
                data, base = first.data, first.url
                first = None
            else:
                stage = 'entry' if depth == 0 else 'variant'
                # Retry the exact playlist, including a short body on resume.
                # A probe gets one attempt. No segment or earlier variant is replayed.
                for attempt in range(4):
                    try:
                        with get(session, url, 0, None, stage=stage, seq=depth+1) as reply:
                            data, base = _read_manifest(reply.iter_content(65536)), reply.url
                        break
                    except (TransientSegment, requests.Timeout, requests.ConnectionError,
                            requests.exceptions.ChunkedEncodingError) as exc:
                        if retry is None:
                            raise
                        reason = ('http' if isinstance(exc, TransientSegment)
                                  else mobile_http_diagnostics.failure_reason(exc))
                        if not retry(attempt, stage, depth + 1, reason):
                            raise DownloadError('http' if reason == 'http' else 'network') from None
            url, segments, fragmented = parse_playlist(data, base, resolve)
            if segments:
                segments.bandwidth = bandwidth
                return segments.fingerprint(), segments, fragmented
            bandwidth = segments.bandwidth or bandwidth
    raise DownloadError('playlist')


def _validate(data, fragmented, index):
    if fragmented:
        accepted = (b'ftyp', b'moov') if index == 0 else (b'styp', b'sidx', b'moof', b'emsg', b'prft')
        if data[4:8] not in accepted:
            raise DownloadError('format')
    elif len(data) < 377 or data[:377:188] != b'GGG':
        raise DownloadError('format')


class TransientSegment(DownloadError):
    """A single segment may be retried, without retrying access denials."""


def _decoder(material, iv):
    try:
        from java import jclass
        return jclass('dev.openaver.mobile.HlsSegmentDecoder')(material, iv)
    except Exception:
        raise DownloadError('key_invalid') from None


class _TaskKeys:
    """Per-transfer, bounded cache for the key files signalled by this playlist."""
    def __init__(self):
        self.lock = threading.Lock()
        self.values = {}
        self.failed = None

    def reader(self, ref, session, get, writer):
        if ref is None:
            return None
        url, iv = ref
        with self.lock:
            writer.check()
            if self.failed:
                raise DownloadError(self.failed)
            if url not in self.values:
                try:
                    with get(session, url, 0, None, stage='key', seq=0) as reply:
                        # Only the fixed-size identity format is supported.
                        size = reply.headers.get('Content-Length')
                        if size is not None and size.strip() != '16':
                            raise DownloadError('key_invalid')
                        value = bytearray()
                        for part in reply.iter_content(17):
                            writer.check()
                            value.extend(part)
                            if len(value) > 16:
                                break
                        if len(value) != 16:
                            raise DownloadError('key_invalid')
                        if len(self.values) >= 8:
                            self.values.pop(next(iter(self.values)))
                        self.values[url] = value
                except DownloadError as exc:
                    self.failed = ('key_forbidden' if str(exc) in ('unauthorized','forbidden')
                                   else str(exc))
                    raise DownloadError(self.failed) from None
                except requests.RequestException as exc:
                    reason = mobile_http_diagnostics.failure_reason(exc)
                    mobile_http_diagnostics.transfer_event('failure', 'key', reason)
                    with writer.queue.lock:
                        writer.item['network_reason'] = reason
                    self.failed = 'network'
                    raise DownloadError(self.failed) from None
            material = bytes(self.values[url])
        return _decoder(material, bytes.fromhex(iv))

    def clear(self):
        for value in self.values.values():
            value[:] = bytes(len(value))
        self.values.clear()


def _read_part(response, reader, writer, threads, offset, stop, chunk_size):
    owner = writer.queue
    transferred = 0
    for chunk in response.iter_content(min(chunk_size, owner._chunk_size(threads))):
        writer.check()
        transferred += len(chunk)
        remainder = len(chunk)
        while remainder:
            n = owner.bandwidth.take(remainder, writer.check)
            writer.observe(n)
            remainder -= n
        if reader is not None:
            try:
                chunk = bytes(reader.update(chunk) or b'')
            except Exception:
                raise DownloadError('key_invalid') from None
        if chunk:
            yield chunk
    length = response.headers.get('Content-Length', '')
    if ((length.isdigit() and transferred != int(length)) or
            (stop is not None and transferred != stop - offset) or not transferred):
        raise TransientSegment('incomplete')
    if reader is not None:
        try:
            tail = bytes(reader.finish() or b'')
        except Exception:
            raise DownloadError('key_invalid') from None
        if tail:
            yield tail


def _part_attempt(index, session, keys, segments, fragmented, threads, get, writer, put, chunk_size):
    url, offset, stop = segments[index]
    seq = index + 1 - int(fragmented)
    stage = 'init' if seq == 0 else 'segment'
    reader = keys.reader(segments.keys[index], session, get, writer)
    with get(session, url, offset, stop, stage=stage, seq=seq) as response:
        chunks = _read_part(response, reader, writer, threads, offset, stop, chunk_size)
        header = next(chunks, b'')
        if len(header) < 512:
            header = bytearray(header)
            for chunk in chunks:
                header.extend(chunk)
                if len(header) >= 512:
                    break
        _validate(header, fragmented, index)
        total = 0
        for data in chain((header,), chunks):
            writer.check()
            total += len(data)
            put(data)
        if not fragmented and total % 188:
            raise TransientSegment('incomplete')


def _prefetch_depth(threads, files):
    # In 64 KiB units, bound queued payload to 12 MiB across the configured
    # transfers and at most 1 MiB per pending segment.
    return max(2, min(16, 192 // max(1, threads * files)))


def _prefetch_plan(threads, files):
    units = _prefetch_depth(threads, files)
    chunk = 4 if units >= 12 else 2 if units >= 6 else 1
    pending = min(2 * threads, 192 // (files * units)) if threads > 1 else 1
    return pending, units // chunk, chunk * 65536


def download_segments(writer, segments, fragmented, threads, get, on_segment=None):
    """Prefetch into bounded FIFOs, then consume only in playlist order.

    This also works with a single SAF file descriptor. Pausing drops just the
    current unfinished segment, never a completed file or a neighbouring item.
    """
    item, output, owner = writer.item, writer.output, writer.queue
    initial = item['segments_done']
    saved_size = item['hls_size']
    saved_count = initial
    if (not 0 <= initial <= len(segments) or saved_size < 0 or
            bool(initial) != bool(saved_size)):
        raise DownloadError('changed')
    active = deque()
    rewind = object()
    keys = _TaskKeys()
    sessions = []
    local = threading.local()
    last_save = time.monotonic()
    window = RetryWindow(owner, item, threads, 'segment')
    pending, depth, chunk_size = _prefetch_plan(threads, owner.settings['max_files'])
    scheduling = threading.Lock()
    failed = threading.Event()

    def produce(index, pipe):
        def put(value):
            while True:
                writer.check()
                try:
                    pipe.put(value, timeout=.1)
                    return
                except queue.Full:
                    pass

        writer.check()
        with owner.lock:
            item['connections'] += 1
        try:
            if not hasattr(local, 'session'):
                local.session = requests.Session()
                local.session.trust_env = False
                sessions.append(local.session)
            seq = index + 1 - int(fragmented)
            for attempt in range(6):
                try:
                    _part_attempt(index, local.session, keys, segments, fragmented,
                                  threads, get, writer, put, chunk_size)
                    window.stable()
                    break
                except (TransientSegment, requests.Timeout, requests.ConnectionError,
                        requests.exceptions.ChunkedEncodingError) as exc:
                    if isinstance(exc, TransientSegment):
                        reason = 'http' if str(exc) == 'http' else 'truncated'
                    else:
                        reason = mobile_http_diagnostics.failure_reason(exc)
                    # The writer alone owns the output cursor. Rewind this
                    # segment, never a preceding, already committed segment.
                    put(rewind)
                    if not window.backoff(attempt, reason, writer.check, sequence=seq,
                                          stage='segment' if seq else 'init',
                                          budget=2 if reason == 'http' else 5):
                        raise
        except Exception as exc:
            failed.set()
            put(exc)
        finally:
            with owner.lock:
                item['connections'] -= 1

    def wake_reader(pipe):
        # The future is already done. A full pipe already wakes the reader,
        # so never park an otherwise free network worker on the end marker.
        try:
            pipe.put_nowait(None)
        except queue.Full:
            pass

    def checkpoint():
        output.flush()
        os.fsync(output.fileno())
        with owner.lock:
            item.update(segments_done=saved_count, hls_size=saved_size)
            owner._save()

    pool = ThreadPoolExecutor(max_workers=threads, thread_name_prefix='oa-stream')
    next_index = initial
    in_flight = 0

    def fill():
        # Called under scheduling. Keep the first pipe in the budget until
        # the writer actually consumed its final chunk. Completed later
        # segments free a worker, not a slot in the ordered memory window.
        nonlocal next_index, in_flight
        while (in_flight < window.limit and len(active) < pending
               and next_index < len(segments) and not failed.is_set()
               and not writer.cancel.is_set()):
            pipe = queue.Queue(maxsize=depth)
            future = pool.submit(fetch, next_index, pipe)
            future.add_done_callback(lambda _, p=pipe: wake_reader(p))
            active.append((pipe, future))
            in_flight += 1
            next_index += 1

    def fetch(index, pipe):
        nonlocal in_flight
        try:
            produce(index, pipe)
        except Exception:
            failed.set()
            raise
        finally:
            with scheduling:
                in_flight -= 1
                fill()

    try:
        while saved_count < len(segments):
            writer.check()
            with scheduling:
                fill()
                pipe, future = active[0]
            while True:
                writer.check()
                if future.done() and pipe.empty():
                    break
                try:
                    data = pipe.get(timeout=.1)
                except queue.Empty:
                    continue
                if data is rewind:
                    output.seek(saved_size)
                    output.truncate(saved_size)
                    with owner.lock:
                        item['received'] = saved_size
                    continue
                if data is None:
                    break
                if isinstance(data, Exception):
                    raise data
                if output.write(data) != len(data):
                    raise DownloadError('io')
                with owner.lock:
                    item['received'] += len(data)
            future.result()
            with scheduling:
                active.popleft()
                fill()
            saved_count += 1
            saved_size = output.tell()
            if on_segment:
                on_segment(saved_size)
            if saved_count < len(segments) and time.monotonic() - last_save > 3:
                checkpoint()
                last_save = time.monotonic()
        writer.check()
        if saved_count != len(segments) or output.tell() != saved_size:
            raise DownloadError('incomplete')
    finally:
        with scheduling:
            writer.cancel.set()
        pool.shutdown(wait=True, cancel_futures=True)
        keys.clear()
        for session in sessions:
            session.close()
        output.truncate(saved_size)
        with owner.lock:
            item['received'] = saved_size
        checkpoint()
