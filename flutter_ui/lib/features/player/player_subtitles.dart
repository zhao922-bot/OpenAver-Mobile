import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:media_kit/media_kit.dart';

import '../../core/api_client.dart';
import '../../core/player_strings.dart';

class SubtitleOption {
  SubtitleOption.sidecar(this.id) : native = null;
  SubtitleOption.track(SubtitleTrack track) : native = track, id = track.id;

  final String id;
  final SubtitleTrack? native;

  String get label => native == null && id.toLowerCase() != '.srt'
      ? id.substring(0, id.length - 4)
      : id;

  String? get language {
    final code = native == null
        ? (label == id ? null : label.substring(1).split('.').first)
        : native?.language;
    return subtitleLanguageCode(code);
  }
}

/// One player's choice survives part changes, even across parts with no subs.
/// Track numbers, file contents and available options belong to one part only.
class PlayerSubtitles extends ChangeNotifier {
  PlayerSubtitles(this.api, this.player);
  final ApiClient api;
  final Player player;

  List<SubtitleOption> _options = const [];
  List<SubtitleOption> get options => _options;
  SubtitleOption? _selected;
  SubtitleOption? get selected => _selected;
  SubtitleOption? _preferred;
  String? _path;
  CancelToken? _request;
  StreamSubscription<Tracks>? _waiting;

  void _cancel() {
    unawaited(_waiting?.cancel());
    _waiting = null;
    _request?.cancel();
    _path = null;
  }

  void clearPart() {
    _cancel();
    _selected = null;
    _options = const [];
    notifyListeners();
  }

  @override
  void dispose() {
    _cancel();
    super.dispose();
  }

  bool _ready(Tracks tracks) =>
      tracks.video.any((track) => track.id != 'auto' && track.id != 'no') ||
      tracks.audio.any((track) => track.id != 'auto' && track.id != 'no');

  Future<void> openPart(String path) async {
    clearPart();
    // open() returns before mpv can accept sub-add. Wait for the native
    // media tracks, not just "playing", and do not block video or bookmarks.
    if (!_ready(player.state.tracks)) {
      _waiting = player.stream.tracks.listen((tracks) {
        if (_ready(tracks)) unawaited(_discover(path));
      });
      return;
    }
    await _discover(path);
  }

  Future<void> _discover(String path) async {
    unawaited(_waiting?.cancel());
    _waiting = null;
    _path = path;
    final token = _request = CancelToken();
    final off = SubtitleOption.track(SubtitleTrack.no());
    var suppressed = false;
    if (_preferred?.id == 'no') {
      // mpv may automatically select an embedded track at the start of a
      // part. Silence it before waiting for an SD card directory listing.
      try {
        await player.setSubtitleTrack(off.native!);
        suppressed = true;
      } catch (_) {
        // Retry with the other track choices once discovery finishes.
      }
      if (token.isCancelled) return;
    }
    final sidecars = <SubtitleOption>[];
    try {
      final response = await api.dio.get<Map<String, dynamic>>(
        '/api/gallery/subtitles',
        queryParameters: {'path': path},
        options: Options(
          followRedirects: false,
          receiveTimeout: const Duration(seconds: 8),
        ),
        cancelToken: token,
      );
      final entries = response.data?['subtitles'];
      if (response.statusCode == 200 && entries is List) {
        for (final row in entries.whereType<Map>()) {
          final name = row['name'];
          if (name is String &&
              name.startsWith('.') &&
              name.toLowerCase().endsWith('.srt')) {
            sidecars.add(SubtitleOption.sidecar(name));
          }
        }
      }
    } catch (_) {
      // A missing sidecar service must not disable embedded tracks or playback.
    }
    if (token.isCancelled) return;
    final embedded = [
      for (final track in player.state.tracks.subtitle)
        if (!track.uri && !track.data && track.id != 'auto' && track.id != 'no')
          SubtitleOption.track(track),
    ];
    if (sidecars.isEmpty && embedded.isEmpty) return;
    final auto = SubtitleOption.track(SubtitleTrack.auto());
    _options = [off, ...sidecars, if (embedded.isNotEmpty) auto, ...embedded];
    final target = _matchPreferred() ?? sidecars.firstOrNull ?? auto;
    _selected = suppressed || embedded.isEmpty ? off : auto;
    notifyListeners();
    // Default selection is only for this part. A fallback cannot replace the
    // language the user picked for the rest of the video.
    if (!suppressed) await _activate(target);
  }

  SubtitleOption? _matchPreferred() {
    final wanted = _preferred;
    if (wanted == null) return null;
    final native = wanted.native;
    if (native == null || wanted.id == 'auto' || wanted.id == 'no') {
      final exact = _options
          .where((o) => o.id.toLowerCase() == wanted.id.toLowerCase())
          .firstOrNull;
      if (exact != null) return exact;
    } else {
      // Embedded IDs can change order between files. Prefer metadata over ID.
      final same = _options
          .where(
            (o) =>
                o.native != null &&
                o.id != 'auto' &&
                o.id != 'no' &&
                o.language == wanted.language &&
                o.native?.title == native.title &&
                (wanted.language != null ||
                    native.title != null ||
                    o.id == wanted.id),
          )
          .firstOrNull;
      if (same != null) return same;
    }
    if (wanted.language == null) return null;
    final language = _options.where((o) => o.language == wanted.language);
    return language
            .where((o) => (o.native == null) == (native == null))
            .firstOrNull ??
        language.firstOrNull;
  }

  Future<bool> select(SubtitleOption option) async {
    // Option identity also invalidates a sheet left open during auto-advance.
    if (_path == null || !_options.contains(option)) return false;
    final previous = _preferred;
    // Record the user's choice before file I/O. A new part may start while
    // the previous part's subtitle is still being read.
    _preferred = option;
    final ok = await _activate(option);
    if (!ok && _preferred == option && _options.contains(option)) {
      _preferred = previous;
    }
    return ok;
  }

  Future<bool> _activate(SubtitleOption option) async {
    final path = _path;
    if (path == null) return false;
    _request?.cancel();
    final token = _request = CancelToken();
    try {
      final track = option.native ?? await _externalTrack(option, path, token);
      if (token.isCancelled || track == null) return false;
      await player.setSubtitleTrack(track);
      if (token.isCancelled) return false;
      _selected = option;
      notifyListeners();
      return true;
    } catch (_) {
      return false;
    }
  }

  Future<SubtitleTrack?> _externalTrack(
    SubtitleOption option,
    String path,
    CancelToken token,
  ) async {
    // mpv assigns a numeric ID after sub-add. Re-select that ID instead of
    // accumulating files and duplicate tracks every time the user switches.
    final title = 'OpenAver ${option.id}';
    final existing = player.state.tracks.subtitle
        .where(
          (track) =>
              track.title == title &&
              !_options.any((o) => o.native?.id == track.id),
        )
        .firstOrNull;
    if (existing != null) return existing;

    // Never hand an arbitrary URL or the loopback bearer token to a subtitle
    // demuxer. Only the authenticated local client can fetch this WebVTT.
    final response = await api.dio.get<String>(
      '/api/gallery/subtitle',
      queryParameters: {'path': path, 'name': option.id},
      options: Options(
        responseType: ResponseType.plain,
        followRedirects: false,
        receiveTimeout: const Duration(seconds: 8),
      ),
      cancelToken: token,
    );
    final text = response.data;
    if (response.statusCode != 200 ||
        text == null ||
        !text.startsWith('WEBVTT\n\n')) {
      return null;
    }
    return SubtitleTrack.data(text, title: title, language: option.language);
  }
}
