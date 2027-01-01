"""Bounded download diagnostics. Never emit URLs, IDs, headers or body text."""
from __future__ import annotations

import json
import re
import socket
import time
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlsplit

_STAGES = {'entry', 'variant', 'init', 'segment', 'direct', 'range', 'key'}
_MAX_ERROR = 4096


def _expiry(url, reply):
    # A timestamp alone is a hint, not proof of the reason for a refusal.
    try:
        now = parsedate_to_datetime(reply.headers['Date']).timestamp()
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        now = time.time()
    for key, value in parse_qsl(url.query, max_num_fields=256):
        if key.lower() not in ('expires', 'exp', 'expiry', 'expire', 'e', 'wstime'):
            continue
        if re.fullmatch(r'[0-9]{10}(?:[0-9]{3})?', value):
            end = int(value[:10])
        elif key.lower() == 'wstime' and re.fullmatch('[0-9a-fA-F]{8}', value):
            end = int(value, 16)
        else:
            continue
        if 946684800 <= end <= 4102444800:
            return 'past' if end < now else 'future'
    return 'unknown'


def _excerpt(reply):
    # Inspect only a small prefix of a denial. Never log, cache or decompress it.
    if reply.headers.get('Content-Encoding', 'identity').lower() != 'identity':
        return b''
    if reply.headers.get('Content-Length') == '0':
        return b''
    try:
        read = getattr(reply.raw, 'read1', None)
        if read:
            return read(_MAX_ERROR, decode_content=False)
        length = reply.headers.get('Content-Length', '')
        if length.isdecimal() and 0 < int(length) <= _MAX_ERROR:
            return reply.raw.read(int(length), decode_content=False)
    except Exception:
        pass
    return b''


def _reason(reply, excerpt):
    headers = reply.headers
    evidence = ' '.join(headers.get(k, '')[:120] for k in
                        ('X-Amz-Error-Code', 'X-Error-Code', 'X-OSS-Error-Code',
                         'X-Auth-Error', 'X-Ms-Error-Code', 'WWW-Authenticate'))
    text = (evidence + ' ' + excerpt.decode('utf-8', 'ignore')).lower()
    if headers.get('cf-mitigated', '').lower() == 'challenge':
        return 'challenge'
    if any(s in text for s in ('expiredtoken', 'requestexpired', 'token expired', 'token has expired',
                               'request has expired', 'link expired', 'url expired', 'expired url',
                               'signature expired', '链接过期', '链接已过期', '签名过期', '签名已过期')):
        return 'expired'
    if any(s in text for s in ('signaturedoesnotmatch', 'invalidsignature', 'invalid signature',
                               'signature mismatch', 'invalidtoken', 'invalid token', '签名不匹配')):
        return 'invalid_authorization'
    if any(s in text for s in ('requesttimetooskewed', 'request time too skewed')):
        return 'clock'
    if any(s in text for s in ('forbiddenreferer', 'invalid referer', 'invalid referrer',
                               'hotlink protection', 'referer denied', 'referer not allowed',
                               'referer is not allowed', 'missing referer', '防盗链')):
        return 'origin_policy'
    if any(s in text for s in ('captcha', '/cdn-cgi/challenge-platform/', 'verify you are human',
                               'enable javascript and cookies', 'security verification', '人机验证')):
        return 'challenge'
    if any(s in text for s in ('not available in your country', 'geo-blocked', 'geoblocked',
                               'blocked access from your country', 'not available in your region')):
        return 'region'
    if any(s in text for s in ('ip address mismatch', 'ip mismatch', 'ip not allowed', 'ipblocked')):
        return 'network_policy'
    if any(s in text for s in ('too many requests', 'rate limit exceeded', 'too many connections',
                               '请求过于频繁')):
        return 'rate_limit'
    if headers.get('WWW-Authenticate') or any(s in text for s in (
            'authentication required', 'login required', 'please sign in', '请先登录')):
        return 'login'
    if any(s in text for s in ('accessdenied', 'access denied', 'permission denied')):
        return 'access_denied'
    return 'unspecified'


def _source(headers):
    server = headers.get('Server', '').lower()
    if 'cf-ray' in headers or 'cloudflare' in server:
        return 'cloudflare'
    if 'x-amz-cf-id' in headers or 'cloudfront' in server:
        return 'cloudfront'
    if 'x-oss-request-id' in headers:
        return 'oss'
    if 'x-amz-request-id' in headers:
        return 's3'
    if 'x-cache' in headers or 'via' in headers:
        return 'proxy'
    if 'nginx' in server or 'tengine' in server:
        return 'nginx'
    return 'other'


def record(reply, op, stage, seq, redirects, changed_host, original=None):
    """Report only bounded counters, booleans and locally defined categories."""
    try:
        if op not in ('probe', 'download') or stage not in _STAGES:
            return
        status = int(reply.status_code)
        if stage == 'key':
            # Do not read, describe or log key responses. Keep only failures by status.
            if status >= 400:
                print('OA_DL ' + json.dumps(dict(op=op, stage=stage, status=status)), flush=True)
            return
        if status < 400 and stage in ('segment', 'range', 'init') and seq != 1:
            return
        dest = urlsplit(reply.request.url)
        headers = reply.headers
        kind = headers.get('Content-Type', '').partition(';')[0].strip().lower()
        kind = ('hls' if 'mpegurl' in kind else 'html' if 'html' in kind
                else 'json' if 'json' in kind else 'xml' if 'xml' in kind
                else 'text' if kind.startswith('text/') else 'media' if kind.startswith('video/')
                else 'other' if kind else 'none')
        event = dict(op=op, stage=stage, status=status, seq=int(seq), redirects=int(redirects),
                     changed_host=bool(changed_host), query=bool(dest.query),
                     range='Range' in reply.request.headers, cookie='Cookie' in reply.request.headers,
                     source=_source(headers), kind=kind, ms=round(reply.elapsed.total_seconds()*1000))
        if original is not None:
            event['type'] = ('unchanged' if (dest.path, dest.query) == (original.path, original.query)
                             else 'normalized')
        if status in (401, 403, 429):
            data = _excerpt(reply)
            event.update(reason=_reason(reply, data), hint='body' if data else 'no_body',
                         retry='Retry-After' in headers)
            try:
                event['ttl'] = _expiry(dest, reply)
            except (ValueError, OverflowError):
                event['ttl'] = 'unknown'
        print('OA_DL ' + json.dumps(event, separators=(',', ':')), flush=True)
    except Exception:
        # Diagnostics are best effort, and must never affect the file or status.
        pass


def protected_media(method, keyformat, *, init=False):
    """A manifest declaration only. Never log the key URI or arbitrary attributes."""
    try:
        event = dict(event='playlist', stage='init' if init else 'media',
                     reason='protected', type='identity' if keyformat=='identity' else 'other',
                     kind=method if method in ('AES-128', 'SAMPLE-AES', 'SAMPLE-AES-CTR') else 'other')
        print('OA_DL ' + json.dumps(event, separators=(',', ':')), flush=True)
    except Exception:
        pass


def failure_reason(error):
    """Classify chained transport errors without examining user-controlled strings."""
    from requests import exceptions as http
    from urllib3 import exceptions as net
    from http.client import IncompleteRead
    pending = [error]
    seen = set()
    fallback = 'unknown'
    while pending and len(seen) < 16:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, (http.SSLError, net.SSLError)):
            return 'tls'
        if isinstance(current, (socket.gaierror, net.NameResolutionError)):
            return 'dns'
        if isinstance(current, (http.ConnectTimeout, net.ConnectTimeoutError)) and not isinstance(current, net.NewConnectionError):
            return 'connect_timeout'
        if isinstance(current, (http.ReadTimeout, net.ReadTimeoutError, TimeoutError)):
            return 'read_timeout'
        if isinstance(current, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return 'reset'
        if isinstance(current, ConnectionRefusedError):
            return 'refused'
        if isinstance(current, (IncompleteRead, net.IncompleteRead)):
            return 'truncated'
        if isinstance(current, http.ChunkedEncodingError):
            fallback = 'truncated'
        elif isinstance(current, (http.ConnectionError, net.NewConnectionError)) and fallback == 'unknown':
            fallback = 'connection'
        pending.extend([current.__cause__, current.__context__, getattr(current, 'reason', None)])
        pending.extend(arg for arg in current.args[:4] if isinstance(arg, BaseException))
    return fallback


def transfer_event(event, stage, reason, *, sequence=0, retry=0, delay=0, threads=0):
    """Closed fields only: never interpolate exceptions, source data or paths."""
    try:
        if event not in ('retry', 'failure', 'concurrency') or stage not in _STAGES:
            return
        if reason not in {'tls', 'dns', 'connect_timeout', 'read_timeout', 'reset', 'refused',
                          'truncated', 'connection', 'http', 'stable', 'unknown'}:
            reason = 'unknown'
        fields = dict(event=event, stage=stage, reason=reason, seq=int(sequence),
                      retry=int(retry), delay_ms=round(delay * 1000), threads=int(threads))
        print('OA_DL ' + json.dumps(fields, separators=(',', ':')), flush=True)
    except Exception:
        pass


def pipeline(stage, item, started=None, *, sync_ms=None):
    """Timing for local HLS work. No arbitrary identifiers, paths or HTTP values."""
    try:
        if stage not in ('start', 'progress', 'received', 'fallback', 'sealed',
                         'published', 'indexed') or not item.get('hls_id'):
            return
        elapsed = max(0, round((time.monotonic() - started) * 1000)) if started else 0
        fields = dict(stage=stage, ms=elapsed, overlap=bool(item.get('inline_mux')),
                      done=int(item.get('segments_done', 0)), total=int(item.get('segments_total', 0)),
                      bytes=int(item.get('received', 0)), speed=int(item.get('speed', 0)),
                      threads=int(item.get('thread_limit', 0)), retries=int(item.get('retries', 0)))
        if sync_ms is not None:
            fields['sync_ms'] = max(0, int(sync_ms))
        print('OA_PIPE ' + json.dumps(fields, separators=(',', ':')), flush=True)
    except Exception:
        pass
