import 'package:flutter/widgets.dart';

/// Wait until layout identifies visible cells. Offscreen cells in the sliver
/// cache don't start HTTP requests. Their owners can drop them at no cost.
class ThumbnailQueue {
  // On a phone, overlap file and decode work for two rows of three cards.
  // The backend still limits CPU-heavy WebP generation independently.
  ThumbnailQueue({this.limit = 6}) : assert(limit > 0);

  static final shared = ThumbnailQueue();
  final int limit;
  final _running = <Object>{};
  final _pending = <Object, ({bool Function() visible, VoidCallback start})>{};
  bool _scheduled = false;

  bool get busy => _running.isNotEmpty;

  void add(Object token, bool Function() visible, VoidCallback start) {
    if (_running.contains(token)) return;
    _pending[token] = (visible: visible, start: start);
    schedule();
  }

  void remove(Object token) {
    _pending.remove(token);
    if (_running.remove(token)) schedule();
  }

  void schedule() {
    if (_scheduled || _pending.isEmpty) return;
    _scheduled = true;
    final binding = WidgetsBinding.instance;
    binding.addPostFrameCallback((_) {
      _scheduled = false;
      for (final token in _pending.keys.toList(growable: false)) {
        final job = _pending[token];
        // Observe visibility while all slots are occupied, so visible queue
        // time is included in the measurement.
        if (job == null || !job.visible() || _running.length >= limit) continue;
        _pending.remove(token);
        _running.add(token);
        job.start();
      }
    });
    binding.ensureVisualUpdate();
  }
}
