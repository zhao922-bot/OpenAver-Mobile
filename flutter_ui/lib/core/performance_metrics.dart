import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/scheduler.dart';

/// Opt-in local logcat telemetry. Only event names, counters, durations and
/// fixed enums cross this boundary. No media paths, text, URLs or exceptions.
const performanceEnabled = bool.fromEnvironment('OPENAVER_PERF');
typedef MetricSink = void Function(Map<String, Object?> values);

int _sequence = 0;
final _clock = Stopwatch()..start();
int _nowMs() => _clock.elapsedMilliseconds;
int _nowUs() => _clock.elapsedMicroseconds;

void logMetric(Map<String, Object?> values) {
  if (!performanceEnabled) return;
  debugPrintSynchronously('OA_PERF ${jsonEncode(values)}');
}

enum CoverKind { thumb, image, remote }

enum CoverSource { memory, disk, validated, fetch, pending, unknown }

class CoverTotals {
  int hits = 0;
  int lookups = 0;
  int errors = 0;
  static final byKind = {
    for (final kind in CoverKind.values) kind: CoverTotals(),
  };
}

class CoverMetrics {
  CoverMetrics(
    this.kind, {
    this.nowUs = _nowUs,
    this.emit = logMetric,
    CoverTotals? totals,
  }) : totals = totals ?? CoverTotals.byKind[kind]!,
       _start = nowUs();
  final int id = ++_sequence;
  final CoverKind kind;
  final int Function() nowUs;
  final MetricSink emit;
  final CoverTotals totals;
  final int _start;
  int? _offscreenUs;
  int? _queueUs;
  int? _sentUs;
  int? _waitUs;
  int? _fileUs;
  int? _readyUs;
  bool _sent = false;
  CoverSource source = CoverSource.unknown;

  void visible() => _offscreenUs ??= nowUs() - _start;

  void admitted() {
    _queueUs ??= nowUs() - _start;
    _offscreenUs ??= 0;
  }

  void dispatched() {
    if (_sent || _fileUs != null) return;
    _sentUs ??= nowUs() - _start;
  }

  void response() {
    if (_sent || _sentUs == null || _fileUs != null) return;
    _waitUs ??= nowUs() - _start - _sentUs!;
  }

  void file({required bool fromCache, required int status}) {
    if (_sent || _fileUs != null || _readyUs != null) return;
    _fileUs = nowUs() - _start;
    source = fromCache
        ? CoverSource.disk
        : status == 304
        ? CoverSource.validated
        : CoverSource.fetch;
  }

  bool ready() {
    if (_sent || _readyUs != null) return false;
    _readyUs = nowUs() - _start;
    return true;
  }

  void finish({bool failed = false}) {
    if (_sent) return;
    _sent = true;
    final shown = !failed && _readyUs != null;
    if (failed) totals.errors++;
    if (shown &&
        source != CoverSource.pending &&
        source != CoverSource.unknown) {
      totals.lookups++;
      if (source != CoverSource.fetch) totals.hits++;
    }
    final totalUs = nowUs() - _start;
    emit({
      'event': 'cover',
      'id': id,
      'kind': kind.name,
      'source': source.name,
      'result': failed
          ? 'error'
          : shown
          ? 'ready'
          : 'cancel',
      // Preserve the original cumulative timestamps as well as non-overlapping
      // phase durations. Never attribute deferred offscreen work to disk I/O.
      'queue_us': _queueUs,
      'visible_queue_us': _queueUs != null && _offscreenUs != null
          ? _queueUs! - _offscreenUs!
          : null,
      'cache_wait_us': _sentUs != null && _queueUs != null
          ? _sentUs! - _queueUs!
          : null,
      'file_read_us': _fileUs == null || _queueUs == null
          ? null
          : _fileUs! - (_sentUs ?? _queueUs!) - (_waitUs ?? 0),
      'decode_us': _fileUs != null && _readyUs != null
          ? _readyUs! - _fileUs!
          : null,
      'paint_us': shown ? totalUs - _readyUs! : null,
      'http_at_us': _sentUs,
      'http_wait_us': _waitUs,
      'file_us': _fileUs,
      'ready_us': _readyUs,
      'total_us': totalUs,
      'offscreen_us': _offscreenUs,
      'visible_us': shown && _offscreenUs != null
          ? totalUs - _offscreenUs!
          : null,
      'request_us': shown && _queueUs != null ? _readyUs! - _queueUs! : null,
      'hits': totals.hits,
      'lookups': totals.lookups,
      'errors': totals.errors,
      'hit_pct': totals.lookups == 0
          ? null
          : (totals.hits * 1000 / totals.lookups).round() / 10,
    });
  }
}

class _DropCounter {
  int? total;
  int? _last;
  void sample(int? value) {
    if (value == null || value < 0) return;
    final previous = _last;
    // mpv may reset counters on seek, stream changes or video reconfiguration.
    total =
        (total ?? 0) +
        (previous == null || value < previous ? value : value - previous);
    _last = value;
  }
}

/// A new instance is created on each open, including part changes.
class PlaybackMetrics {
  PlaybackMetrics({this.nowMs = _nowMs, this.emit = logMetric})
    : _start = nowMs() {
    event('video_start');
  }
  final int Function() nowMs;
  final MetricSink emit;
  final int _start;
  final int id = ++_sequence;
  final _vo = _DropCounter();
  final _decoder = _DropCounter();
  int? _available;
  int? _first;
  int? _wait;
  int? _seek;
  bool _playing = false;
  bool _finished = false;
  String _reason = 'startup';
  int _rebuffers = 0;
  int _stallMs = 0;
  int _seeks = 0;
  int get elapsed => nowMs() - _start;
  bool get rendered => _first != null;
  bool get closed => _finished;

  void event(String name, [Map<String, Object?> details = const {}]) {
    if (!_finished) emit({'event': name, 'id': id, 'ms': elapsed, ...details});
  }

  /// mpv supplies video-frame-info only for a current video output frame.
  /// Both progressive and interlaced frames count. Neither a moving playhead
  /// nor the creation of a texture establishes that a frame exists.
  void observeFrame({
    required bool hasVideo,
    required bool seeking,
    required String interlaced,
    bool outputReady = true,
  }) {
    if (rendered || _finished || !hasVideo || seeking) return;
    if (interlaced != 'yes' && interlaced != 'no') return;
    if (_available == null) {
      _available = elapsed;
      if (!outputReady) event('frame_available');
    }
    if (!outputReady) return;
    _first = elapsed;
    event('first_frame', {'basis': 'frameInfo'});
  }

  void playing(bool value) {
    if (_finished || _playing == value) return;
    _playing = value;
    if (!value && _wait != null && _reason == 'rebuffer') _reason = 'paused';
    event(value ? 'playing' : 'paused');
  }

  void seeking(bool value) {
    if (_finished) return;
    if (value) {
      if (_seek != null || !rendered) return;
      _seek = elapsed;
      _seeks++;
      if (_wait != null && _reason == 'rebuffer') _reason = 'seek';
      event('seek_start');
    } else if (_seek != null) {
      event('seek_end', {'wait_ms': elapsed - _seek!});
      _seek = null;
    }
  }

  void buffering(bool value) {
    if (_finished) return;
    if (value) {
      if (_wait != null) return;
      _wait = elapsed;
      _reason = !rendered
          ? 'startup'
          : _seek != null
          ? 'seek'
          : !_playing
          ? 'paused'
          : 'rebuffer';
      event('buffer_start', {'reason': _reason});
    } else if (_wait != null) {
      final delta = elapsed - _wait!;
      if (_reason == 'rebuffer' && delta > 0) {
        _stallMs += delta;
        _rebuffers++;
      }
      event('buffer_end', {'reason': _reason, 'wait_ms': delta});
      _wait = null;
    }
  }

  void drops(int? vo, int? decoder) {
    if (_finished) return;
    _vo.sample(vo);
    _decoder.sample(decoder);
  }

  Map<String, Object?> get counters => {
    'vo': _vo.total,
    'decoder': _decoder.total,
    'seeks': _seeks,
    'rebuffers': _rebuffers,
    'stall_ms': _stallMs,
  };

  void finish({String reason = 'closed'}) {
    if (_finished) return;
    buffering(false);
    event('video_end', {
      'reason': reason,
      'first_ms': _first,
      'available_ms': _available,
      ...counters,
    });
    _finished = true;
  }
}

/// Count pipeline work over budget, never the time between user interactions.
class UiWindow {
  int _frames = 0, _slow = 0, _build = 0, _raster = 0, _span = 0;

  void add({
    required int buildUs,
    required int rasterUs,
    required int spanUs,
    required int budgetUs,
  }) {
    _frames++;
    if (buildUs > budgetUs || rasterUs > budgetUs) _slow++;
    _build = math.max(_build, buildUs);
    _raster = math.max(_raster, rasterUs);
    _span = math.max(_span, spanUs);
  }

  Map<String, Object?> take() {
    final row = {
      'event': 'ui',
      'frames': _frames,
      'slow': _slow,
      'build_max_us': _build,
      'raster_max_us': _raster,
      'span_max_us': _span,
    };
    _frames = _slow = _build = _raster = _span = 0;
    return row;
  }

  static void install() {
    logMetric({'event': 'ready', 'schema': 1});
    final window = UiWindow();
    SchedulerBinding.instance.addTimingsCallback((List<FrameTiming> timings) {
      final hz =
          SchedulerBinding
              .instance
              .platformDispatcher
              .views
              .firstOrNull
              ?.display
              .refreshRate ??
          60;
      final budget = (1000000 / (hz > 0 ? hz : 60)).round();
      for (final frame in timings) {
        window.add(
          buildUs: frame.buildDuration.inMicroseconds,
          rasterUs: frame.rasterDuration.inMicroseconds,
          spanUs: frame.totalSpan.inMicroseconds,
          budgetUs: budget,
        );
      }
      if (timings.isNotEmpty) {
        logMetric({...window.take(), 'budget_us': budget});
      }
    });
  }
}
