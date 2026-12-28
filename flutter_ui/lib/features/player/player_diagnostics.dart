import 'dart:async';

import 'package:media_kit/media_kit.dart';

import '../../core/performance_metrics.dart';

/// Read-only observer for the existing player. No additional media requests,
/// playback commands, or per-frame log traffic.
class PlayerDiagnostics {
  PlayerDiagnostics(this._player, {required this.outputReady}) {
    _subscriptions.addAll([
      _player.stream.buffering.listen((v) => _armed?.buffering(v)),
      _player.stream.playing.listen((v) => _armed?.playing(v)),
    ]);
  }

  final Player _player;
  final bool Function() outputReady;
  final List<StreamSubscription<bool>> _subscriptions = [];
  PlaybackMetrics? _current;
  PlaybackMetrics? _armed;
  Timer? _timer;
  bool _observing = false;
  bool _disposed = false;

  NativePlayer? get _native {
    final platform = _player.platform;
    return platform is NativePlayer ? platform : null;
  }

  void start() {
    finish('switch');
    _current = PlaybackMetrics();
  }

  void opened() {
    final trace = _current;
    if (trace == null || _disposed) return;
    _armed = trace;
    trace.event('open_returned');
    trace.playing(_player.state.playing);
    trace.buffering(_player.state.buffering);
    if (!_observing) {
      _observing = true;
      unawaited(_observeSeek());
    }
    unawaited(_sample(trace));
  }

  Future<void> _observeSeek() async {
    try {
      await _native?.observeProperty('seeking', (value) async {
        _armed?.seeking(value == 'yes');
      }, waitForInitialization: false);
    } catch (_) {
      _armed?.event('seek_observer_unavailable');
    }
  }

  Future<String> _property(PlaybackMetrics trace, String name) async {
    if (_disposed || trace != _armed) return '';
    try {
      return await _native?.getProperty(name, waitForInitialization: false) ??
          '';
    } catch (_) {
      return '';
    }
  }

  Future<void> _sample(PlaybackMetrics trace) async {
    if (_disposed || trace != _armed) return;
    try {
      final state = _player.state;
      if (!trace.rendered && (state.width ?? state.videoParams.dw ?? 0) > 0) {
        // The Android controller can report texture dimensions before the
        // first picture. Read only the flag, never pixels or media metadata.
        final seeking = await _property(trace, 'seeking');
        final info = await _property(trace, 'video-frame-info/interlaced');
        // mpv can already decode frames while its Android output is vo=null.
        // A controller texture alone is not evidence of a presentable frame.
        final vo = await _property(trace, 'current-vo');
        if (_disposed || trace != _armed) return;
        trace.observeFrame(
          hasVideo: (state.height ?? state.videoParams.dh ?? 0) > 0,
          seeking: seeking == 'yes',
          interlaced: info,
          outputReady:
              outputReady() && !state.buffering && vo != 'null' && vo != 'no',
        );
      }
      if (!trace.rendered && trace.elapsed > 5000) {
        trace.event('waiting_first_frame', {'buffering': state.buffering});
      }
      if (trace.rendered || trace.elapsed > 5000) {
        final vo = int.tryParse(await _property(trace, 'frame-drop-count'));
        final decoder = int.tryParse(
          await _property(trace, 'decoder-frame-drop-count'),
        );
        final ahead = double.tryParse(
          await _property(trace, 'demuxer-cache-duration'),
        );
        final hw = await _property(trace, 'hwdec-current');
        final audio = await _property(trace, 'current-ao');
        trace.drops(vo, decoder);
        trace.event('video_sample', {
          ...trace.counters,
          'playing': state.playing,
          'buffering': state.buffering,
          'rate': state.rate,
          'ao': switch (audio) {
            'audiotrack' || 'opensles' => audio,
            _ => null,
          },
          'hw': hw.isEmpty ? null : hw != 'no',
          'cache_ms': ahead != null && ahead.isFinite
              ? (ahead * 1000).round()
              : null,
        });
      }
    } catch (_) {
      trace.event('probe_unavailable');
    }
    if (_disposed || trace != _armed) return;
    final delay = trace.rendered || trace.elapsed > 5000 ? 1000 : 20;
    _timer = Timer(
      Duration(milliseconds: delay),
      () => unawaited(_sample(trace)),
    );
  }

  void resume(String method) => _current?.event('resume', {'method': method});

  void error(String category) =>
      _current?.event('video_error', {'category': category});

  void finish(String reason) {
    _timer?.cancel();
    _armed = null;
    _current?.finish(reason: reason);
    _current = null;
  }

  void dispose() {
    _disposed = true;
    finish('closed');
    for (final sub in _subscriptions) {
      unawaited(sub.cancel());
    }
    // The owning route disposes mpv immediately after this observer.
  }
}
