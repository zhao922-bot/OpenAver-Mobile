import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/player_strings.dart';
import '../shared/thumbnail_warmup.dart';
import '../shared/frame_search.dart';
import '../../core/native_bridge.dart';
import '../../core/performance_metrics.dart';
import 'player_controls.dart';
import 'player_diagnostics.dart';
import 'player_subtitles.dart';
import 'subtitle_button.dart';

@visibleForTesting
Media localPlaybackMedia(
  String url,
  Map<String, String> headers,
  Duration bookmark,
) => Media(
  url,
  httpHeaders: headers,
  start: bookmark > Duration.zero ? bookmark : null,
);

@visibleForTesting
bool reachedBookmark(Duration position, Duration bookmark) =>
    position > Duration.zero &&
    position >= bookmark - const Duration(milliseconds: 750) &&
    position <= bookmark + const Duration(seconds: 2);

/// media_kit_video 1.3.x seeks to zero when binding the initial Android
/// surface. Use that one seek for the bookmark instead of decoding twice.
/// When switching parts on an existing surface, start natively at the bookmark.
class SurfaceStart {
  Duration? _next;
  bool get pending => _next != null;
  bool applied = false;

  Duration begin(Duration bookmark, {required bool awaitingSurface}) {
    applied = false;
    _next = awaitingSurface && bookmark > Duration.zero ? bookmark : null;
    return pending ? Duration.zero : bookmark;
  }

  Duration target(Duration requested, Duration length) {
    final saved = _next;
    cancel();
    if (saved == null ||
        requested != Duration.zero ||
        (length > Duration.zero && saved >= length)) {
      return requested;
    }
    applied = true;
    return saved;
  }

  void cancel() => _next = null;
}

/// Only local media is passed through the authenticated loopback server.
/// Some Android decoders reset the clock of a video-only MP4 when the
/// network demuxer cache fills. Re-evaluate for each part of a playlist.
@visibleForTesting
String androidPlaybackCache({required bool? hasAudio, required String path}) {
  final mp4 = RegExp(r'\.(mp4|m4v|mov)$', caseSensitive: false).hasMatch(path);
  return hasAudio == false || (hasAudio == null && mp4) ? 'no' : 'auto';
}

@visibleForTesting
class PlaybackProgress {
  Duration _saved = Duration.zero;
  Duration? _requested;

  void reset(Duration position) {
    _saved = position;
    _requested = null;
  }

  void seek(Duration position) {
    _requested = position < _saved ? position : null;
  }

  bool record(Duration position) {
    if (position <= Duration.zero || position == _saved) return false;
    if (position < _saved) {
      final target = _requested;
      if (target == null || position < target - const Duration(seconds: 1)) {
        return false;
      }
    }
    reset(position);
    return true;
  }
}

// A retry always switches the backend. Only one retry is allowed per session.
bool androidDirectVideoOutput(BootstrapInfo info, {required bool retried}) =>
    info.preferDirectVideo != retried;

@visibleForTesting
bool isVideoOutputFailure(String prefix, String message) {
  // EGL may try several configurations. Only fall back after the final
  // failure, never on a decoder warning or a single failed GLES attempt.
  return (prefix == 'vo/gpu' &&
          message.contains('Failed initializing any suitable GPU context')) ||
      (prefix == 'cplayer' &&
          (message.contains(
                'Error opening/initializing the selected video_out',
              ) ||
              message.contains('Error opening/initializing the VO window')));
}

@visibleForTesting
bool prematurePlaybackEnd(
  Duration elapsed,
  Duration length,
  Duration position,
) {
  if (length > Duration.zero && length <= const Duration(seconds: 2)) {
    return false;
  }
  return elapsed < const Duration(seconds: 1) &&
      position < const Duration(milliseconds: 400);
}

@visibleForTesting
class PlaybackWatch {
  Duration? _changedAt;
  Duration? _position;

  void reset() {
    _changedAt = null;
    _position = null;
  }

  bool stalled(Duration now, Duration position, {required bool active}) {
    if (!active) {
      reset();
      return false;
    }
    if (_position != position || _changedAt == null) {
      _position = position;
      _changedAt = now;
    }
    final seconds = position == Duration.zero ? 12 : 18;
    return now - _changedAt! >= Duration(seconds: seconds);
  }
}

class _LocalPlayer extends Player {
  final progress = PlaybackProgress();
  final surfaceStart = SurfaceStart();

  @override
  Future<void> seek(Duration duration) async {
    final target = surfaceStart.target(duration, state.duration);
    await super.seek(target);
    progress.seek(target);
  }
}

class BuiltInPlayerPage extends StatefulWidget {
  const BuiltInPlayerPage({
    super.key,
    required this.api,
    required this.title,
    required this.partPaths,
    this.partTokens = const [],
    this.initialPartIndex = 0,
  });

  final ApiClient api;
  final String title;
  final List<String> partPaths;
  final List<String> partTokens;
  final int initialPartIndex;

  @override
  State<BuiltInPlayerPage> createState() => _BuiltInPlayerPageState();
}

class _BuiltInPlayerPageState extends State<BuiltInPlayerPage> {
  ({int part, double speed, bool landscape})? _fallback;

  void _retryOutput(int part, double speed, bool landscape) {
    if (!mounted || _fallback != null) return;
    setState(
      () => _fallback = (part: part, speed: speed, landscape: landscape),
    );
  }

  @override
  Widget build(BuildContext context) => _PlaybackSession(
    key: ValueKey(_fallback != null),
    options: widget,
    fallback: _fallback,
    retryOutput: _retryOutput,
  );
}

// A video controller binds its output backend at creation. Replacing the
// session disposes the old surface and subscriptions before retrying once.
class _PlaybackSession extends ConsumerStatefulWidget {
  const _PlaybackSession({
    required super.key,
    required this.options,
    required this.fallback,
    required this.retryOutput,
  });

  final BuiltInPlayerPage options;
  final ({int part, double speed, bool landscape})? fallback;
  final void Function(int, double, bool) retryOutput;
  ApiClient get api => options.api;
  String get title => options.title;
  List<String> get partPaths => options.partPaths;
  List<String> get partTokens => options.partTokens;
  int get initialPartIndex => fallback?.part ?? options.initialPartIndex;

  @override
  ConsumerState<_PlaybackSession> createState() => _PlaybackSessionState();
}

class _PlaybackSessionState extends ConsumerState<_PlaybackSession> {
  late final _LocalPlayer _player;
  late final PlayerSubtitles _subtitles;
  late final Future<void> _playbackSetup;
  late final VoidCallback _releaseWarmup;
  late final VideoController _controller;
  late final bool _directOutput;
  PlayerDiagnostics? _diagnostics;
  late final StreamSubscription<bool> _completedSub;
  late final StreamSubscription<String> _errorSub;
  StreamSubscription<PlayerLog>? _outputSub;
  final _watch = PlaybackWatch();
  final _openTime = Stopwatch();
  bool _switchingOutput = false;
  bool _stalled = false;
  late final AppLifecycleListener _lifecycleListener;
  late final Timer _saveTimer;
  late int _currentPart;
  double _rate = 1.0;
  bool _landscape = false;
  bool _playbackFailed = false;
  String? _activeStreamUrl;
  bool _disposed = false;
  bool _externalHandoffPending = false;
  bool _choosingFrame = false;
  int _loadGeneration = 0;
  int _orientationEpoch = 0;
  String? _loadedPath;
  String? _loadedIdentity;
  Duration _resumeFloor = Duration.zero;

  @override
  void initState() {
    super.initState();
    _currentPart = widget.initialPartIndex.clamp(
      0,
      widget.partPaths.isEmpty ? 0 : widget.partPaths.length - 1,
    );
    _releaseWarmup = ref.read(thumbnailWarmupProvider).pause();
    _player = _LocalPlayer();
    _subtitles = PlayerSubtitles(widget.api, _player);
    final fallback = widget.fallback;
    _rate = fallback?.speed ?? 1.0;
    _landscape = fallback?.landscape ?? false;
    _directOutput = defaultTargetPlatform == TargetPlatform.android &&
        androidDirectVideoOutput(ref.read(bootstrapProvider), retried: fallback != null);
    _controller = VideoController(
      _player,
      configuration: !_directOutput
          ? const VideoControllerConfiguration()
          : const VideoControllerConfiguration(
              vo: 'mediacodec_embed',
              hwdec: 'mediacodec',
            ),
    );
    if (defaultTargetPlatform == TargetPlatform.android) {
      _outputSub = _player.stream.log.listen((event) {
        if ((event.level == 'error' || event.level == 'fatal') &&
            isVideoOutputFailure(event.prefix, event.text)) {
          _onOutputFailure();
        }
      });
    }
    _playbackSetup = _configureAndroidPlayer();
    if (performanceEnabled) {
      _diagnostics = PlayerDiagnostics(
        _player,
        // A load is committed only after its saved start has been checked.
        outputReady: () =>
            !_disposed &&
            _loadedPath != null &&
            (defaultTargetPlatform != TargetPlatform.android ||
                (_controller.id.value != null &&
                    _controller.rect.value?.isEmpty == false)),
      );
    }
    _completedSub = _player.stream.completed.listen(_onCompleted);
    _errorSub = _player.stream.error.listen((err) {
      if (isPlaybackOpenFailure(err, _player.state, _activeStreamUrl)) {
        debugPrint('BuiltInPlayer: could not open the current video');
        _showPlaybackFailure();
      } else {
        _diagnostics?.error('player_signal');
      }
    });
    _lifecycleListener = AppLifecycleListener(onHide: _onAppHide);
    _saveTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (timer.tick % 5 == 0) _savePosition();
      _checkPlayback();
    });
    unawaited(_loadPart(_currentPart));
  }

  void _onOutputFailure() {
    if (_disposed || _switchingOutput || !mounted || _activeStreamUrl == null) {
      return;
    }
    if (widget.fallback != null || _externalHandoffPending || _choosingFrame) {
      _showPlaybackFailure();
      return;
    }
    _switchingOutput = true;
    _diagnostics?.error('video_output');
    _savePosition();
    _loadGeneration++;
    _loadedPath = null;
    _activeStreamUrl = null;
    unawaited(_player.pause());
    widget.retryOutput(_currentPart, _rate, _landscape);
  }

  void _checkPlayback() {
    final video = _player.state;
    final active =
        !_disposed &&
        !_switchingOutput &&
        !_playbackFailed &&
        !_externalHandoffPending &&
        !_choosingFrame &&
        widget.partPaths.isNotEmpty &&
        WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
        (_loadedPath == null || (video.playing && !video.completed));
    if (_watch.stalled(_openTime.elapsed, video.position, active: active)) {
      _showPlaybackFailure(stalled: true);
    }
  }

  Future<void> _configureAndroidPlayer() async {
    final native = _player.platform;
    if (defaultTargetPlatform != TargetPlatform.android ||
        native is! NativePlayer) {
      return;
    }
    // These are authenticated local range requests. Keep the read-ahead
    // window in memory; avoid a second stream of writes on the same phone.
    for (final entry in const {
      'ao': 'audiotrack,opensles',
      'cache-on-disk': 'no',
      'cache-secs': '12',
      'hr-seek-framedrop': 'yes',
    }.entries) {
      if (_disposed) return;
      try {
        await native.setProperty(entry.key, entry.value);
      } catch (_) {
        // Some builds lack an option. The player's own defaults still work.
        if (!_disposed) _diagnostics?.error('player_option');
      }
    }
  }

  Future<void> _loadPart(int index) async {
    _savePosition();
    final generation = ++_loadGeneration;
    _watch.reset();
    _openTime
      ..reset()
      ..start();
    _player.surfaceStart.cancel();
    _subtitles.clearPart();
    _loadedPath = null;
    _activeStreamUrl = null;
    setState(() {
      _currentPart = index;
      _playbackFailed = widget.partPaths.isEmpty;
      _stalled = false;
    });
    if (widget.partPaths.isEmpty) return;
    _diagnostics?.start();

    final path = widget.partPaths[index];
    final native = _player.platform;
    final audio =
        defaultTargetPlatform == TargetPlatform.android &&
            native is NativePlayer
        ? NativeBridge.instance.playbackHasAudio(path)
        : null;
    // One bounded file probe per open, in parallel with the native audio
    // probe. No identity reads on progress ticks or the Android UI thread.
    String? identity;
    String? originalTitle;
    try {
      final result = await widget.api.getJson('/api/showcase/video/playback-identity',
          queryParameters: {'path': path}).timeout(const Duration(seconds: 2));
      identity = result['identity'] as String?;
      originalTitle = result['original_title'] as String?;
    } catch (_) {
      // An unavailable source must not overwrite a verified bookmark.
    }
    if (!_ownsLoad(generation)) return;
    var savedPosition = await NativeBridge.instance.readPlaybackPosition(
      path, identity: identity, title: widget.title, originalTitle: originalTitle,
    );
    await _playbackSetup;
    if (!_ownsLoad(generation)) return;
    if (audio != null && native is NativePlayer) {
      final cache = androidPlaybackCache(hasAudio: await audio, path: path);
      if (!_ownsLoad(generation)) return;
      try {
        await native.setProperty('cache', cache);
      } catch (_) {
        if (!_disposed) _diagnostics?.error('player_option');
      }
      if (!_ownsLoad(generation)) return;
    }

    final streamUrl = widget.api.resolveUrl(
      '/api/gallery/video?path=${Uri.encodeQueryComponent(path)}',
    );
    try {
      final start = _player.surfaceStart.begin(
        savedPosition,
        awaitingSurface:
            defaultTargetPlatform == TargetPlatform.android &&
            (_controller.rect.value?.isEmpty ?? true),
      );
      final media = localPlaybackMedia(
        streamUrl,
        widget.api.authHeaders,
        start,
      );
      _activeStreamUrl = media.uri;
      await _player.open(media, play: !_directOutput);
      if (_directOutput) {
        // MediaCodec direct output needs a valid Android surface before
        // unpausing, particularly on the first part of a silent clip.
        await _waitForPlayerState(
          generation,
          const Duration(seconds: 2),
          (state) =>
              _controller.rect.value?.isEmpty == false &&
              (state.width ?? state.videoParams.dw ?? 0) > 0,
        );
        if (!_ownsLoad(generation)) return;
        if (WidgetsBinding.instance.lifecycleState ==
            AppLifecycleState.resumed) {
          await _player.play();
        }
      }
      if (!_ownsLoad(generation)) return;
      _diagnostics?.opened();

      var restored =
          savedPosition <= Duration.zero ||
          await _restorePosition(generation, savedPosition);
      if (!_ownsLoad(generation)) return;
      _player.surfaceStart.cancel();
      // A replaced file may be shorter than its saved position. Open it
      // once from the beginning, with auto-advance still disarmed.
      if (_player.state.duration > Duration.zero &&
          savedPosition >= _player.state.duration) {
        savedPosition = Duration.zero;
        await _player.open(
          localPlaybackMedia(streamUrl, widget.api.authHeaders, savedPosition),
        );
        restored = true;
        _diagnostics?.resume('expired');
      }
      if (!_ownsLoad(generation)) return;
      if (!restored) {
        _diagnostics?.error('bookmark');
        debugPrint('Could not restore playback position.');
      }
      _loadedPath = path;
      _loadedIdentity = identity;
      _player.progress.reset(savedPosition);
      _resumeFloor = restored ? Duration.zero : savedPosition;
      if (_player.state.completed) {
        _onCompleted(true);
        return;
      }
      unawaited(_subtitles.openPart(path));
      if (_rate != 1.0) await _player.setRate(_rate);
    } catch (_) {
      if (generation == _loadGeneration) _showPlaybackFailure();
    }
  }

  bool _ownsLoad(int generation) =>
      mounted && generation == _loadGeneration && !_playbackFailed;

  Future<bool> _restorePosition(int generation, Duration bookmark) async {
    final ready = await _waitForPlayerState(
      generation,
      const Duration(seconds: 6),
      (state) =>
          state.duration > Duration.zero &&
          (state.position > Duration.zero || state.completed),
    );
    if (!ready) return false;
    // A previously saved position can outlast a shortened or replaced file.
    if (bookmark >= _player.state.duration) return false;
    if (_player.surfaceStart.pending) {
      // Wait for the controller's surface event. If a different backend
      // doesn't issue a reset, fall through to the checked seek below.
      await _waitForPlayerState(
        generation,
        const Duration(milliseconds: 750),
        (state) => !_player.surfaceStart.pending,
      );
      if (!_ownsLoad(generation)) return false;
      _player.surfaceStart.cancel();
    }
    if (_player.surfaceStart.applied) {
      await _waitForPlayerState(
        generation,
        const Duration(milliseconds: 1200),
        (state) =>
            !state.buffering && reachedBookmark(state.position, bookmark),
      );
      if (!_ownsLoad(generation)) return false;
    }
    if (reachedBookmark(_player.state.position, bookmark)) {
      _diagnostics?.resume(_player.surfaceStart.applied ? 'surface' : 'native');
      return true;
    }

    // media_kit can accept a seek before the decoder can apply it.
    for (var attempt = 0; attempt < 2 && _ownsLoad(generation); attempt++) {
      await _player.seek(bookmark);
      if (await _waitForPlayerState(
        generation,
        const Duration(milliseconds: 1500),
        (state) => reachedBookmark(state.position, bookmark),
      )) {
        _diagnostics?.resume('seek');
        return true;
      }
    }
    return false;
  }

  Future<bool> _waitForPlayerState(
    int generation,
    Duration timeout,
    bool Function(PlayerState) matches,
  ) async {
    final elapsed = Stopwatch()..start();
    while (_ownsLoad(generation)) {
      if (matches(_player.state)) return true;
      if (elapsed.elapsed >= timeout) break;
      await Future<void>.delayed(const Duration(milliseconds: 100));
    }
    return false;
  }

  void _savePosition() {
    final path = _loadedPath;
    if (path == null || _player.state.completed || _playbackFailed) return;
    final position = _player.state.position;
    // Keep an unrestored bookmark until playback reaches it.
    if (position <= Duration.zero || position < _resumeFloor) return;
    _resumeFloor = Duration.zero;
    if (!_player.progress.record(position)) return;
    unawaited(
      NativeBridge.instance.savePlaybackPosition(
        path,
        position,
        identity: _loadedIdentity,
        title: widget.title,
        partIndex: _currentPart,
        duration: _player.state.duration,
        partLabel: _currentPart < widget.partTokens.length
            ? widget.partTokens[_currentPart]
            : '',
      ),
    );
  }

  void _onCompleted(bool completed) {
    final path = _loadedPath;
    if (!mounted ||
        !completed ||
        !_player.state.completed ||
        path == null ||
        _playbackFailed) {
      return;
    }
    if (prematurePlaybackEnd(
      _openTime.elapsed,
      _player.state.duration,
      _player.state.position,
    )) {
      _showPlaybackFailure();
      return;
    }
    _player.progress.reset(Duration.zero);
    _diagnostics?.finish('completed');
    unawaited(NativeBridge.instance.savePlaybackPosition(path, Duration.zero, identity: _loadedIdentity));
    if (_currentPart + 1 < widget.partPaths.length) {
      unawaited(_loadPart(_currentPart + 1));
    }
  }

  void _onAppHide() {
    _watch.reset();
    _savePosition();
    if (_player.state.playing) {
      unawaited(_player.pause());
    }
  }

  void _showPlaybackFailure({bool stalled = false}) {
    if (!mounted || _disposed || _playbackFailed || _switchingOutput) return;
    _stalled = stalled;
    _diagnostics?.error(stalled ? 'stalled' : 'open');
    _diagnostics?.finish('failed');
    _subtitles.clearPart();
    _savePosition();
    unawaited(_player.pause());
    setState(() => _playbackFailed = true);
  }

  Future<void> _openInExternalPlayer() async {
    if (_externalHandoffPending || _currentPart >= widget.partPaths.length) {
      return;
    }
    final part = _currentPart;
    final path = widget.partPaths[part];
    final generation = _loadGeneration;
    final messenger = ScaffoldMessenger.of(context);
    final strings = ref.read(stringsProvider);

    bool isCurrent() =>
        mounted &&
        !_disposed &&
        generation == _loadGeneration &&
        part == _currentPart &&
        part < widget.partPaths.length &&
        widget.partPaths[part] == path;

    setState(() => _externalHandoffPending = true);
    try {
      await handOffPlayback(
        wasPlaying: _player.state.playing && !_player.state.completed,
        isCurrent: isCurrent,
        pause: _player.pause,
        open: () async {
          try {
            return await NativeBridge.instance.openExternalPlayer(
              path: path,
              allowFallback: false,
            );
          } catch (_) {
            if (isCurrent()) {
              messenger.showSnackBar(
                SnackBar(
                  content: Text(strings.externalPlayerUnavailable),
                  duration: const Duration(seconds: 2),
                ),
              );
            }
            rethrow;
          }
        },
        resume: () async {
          final lifecycle = WidgetsBinding.instance.lifecycleState;
          if (!_playbackFailed &&
              !_player.state.playing &&
              !_player.state.completed &&
              (lifecycle == AppLifecycleState.resumed ||
                  lifecycle == AppLifecycleState.inactive)) {
            await _player.play();
          }
        },
      );
    } finally {
      if (mounted && !_disposed) {
        setState(() => _externalHandoffPending = false);
      }
    }
  }

  Future<void> _identifyFrame() async {
    if (_choosingFrame || _disposed || _loadedPath == null) return;
    final generation = _loadGeneration;
    final resume = _player.state.playing;
    _choosingFrame = true;
    try {
      if (resume) await _player.pause();
      if (!mounted || !_ownsLoad(generation)) return;
      _savePosition();
      await findByFrame(
        context,
        widget.api,
        ref.read(stringsProvider),
        widget.partPaths,
        initialPart: _currentPart,
        position: _player.state.position,
        capture: () async {
          if (!_ownsLoad(generation)) return null;
          final video = _player.state;
          // Prefer the decoder's current image. For 4K or larger use the
          // platform's scaled timestamp path to avoid a large RGBA buffer.
          if ((video.width ?? 0) * (video.height ?? 0) > 2560 * 1440) {
            return null;
          }
          return _player.screenshot(
            format: 'image/jpeg',
            includeLibassSubtitles: false,
          );
        },
      );
      if (mounted &&
          resume &&
          _ownsLoad(generation) &&
          !_playbackFailed &&
          WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
          ModalRoute.of(context)?.isCurrent == true) {
        await _player.play();
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(ref.read(stringsProvider).frameFail)),
        );
      }
    } finally {
      _choosingFrame = false;
    }
  }

  Future<void> _toggleLandscape() async {
    final epoch = ++_orientationEpoch;
    _landscape = !_landscape;
    if (_landscape) {
      await SystemChrome.setPreferredOrientations([
        DeviceOrientation.landscapeLeft,
        DeviceOrientation.landscapeRight,
      ]);
      if (_disposed || !mounted || epoch != _orientationEpoch) return;
      await SystemChrome.setEnabledSystemUIMode(SystemUiMode.immersiveSticky);
    } else {
      await SystemChrome.setPreferredOrientations([
        DeviceOrientation.portraitUp,
        DeviceOrientation.portraitDown,
        DeviceOrientation.landscapeLeft,
        DeviceOrientation.landscapeRight,
      ]);
      if (_disposed || !mounted || epoch != _orientationEpoch) return;
      await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    }
    if (!_disposed && mounted && epoch == _orientationEpoch) setState(() {});
  }

  void _finishPlayback() {
    _diagnostics?.finish('closed');
    // A popped route stays mounted during its exit transition. Flush before
    // Showcase reads the bookmark and prevent a late load from saving again.
    if (!_playbackFailed &&
        _loadedPath != null &&
        _player.state.completed &&
        !prematurePlaybackEnd(
          _openTime.elapsed,
          _player.state.duration,
          _player.state.position,
        )) {
      unawaited(
        NativeBridge.instance.savePlaybackPosition(_loadedPath!, Duration.zero, identity: _loadedIdentity),
      );
    } else {
      _savePosition();
    }
    _loadGeneration++;
    _subtitles.clearPart();
    _player.surfaceStart.cancel();
    _loadedPath = null;
    _activeStreamUrl = null;
  }

  @override
  void dispose() {
    _disposed = true;
    _orientationEpoch++;
    _finishPlayback();
    _saveTimer.cancel();
    _releaseWarmup();
    _lifecycleListener.dispose();
    unawaited(_completedSub.cancel());
    unawaited(_errorSub.cancel());
    unawaited(_outputSub?.cancel());
    _subtitles.dispose();
    _diagnostics?.dispose();
    if (!_switchingOutput) {
      SystemChrome.setPreferredOrientations(const []);
      SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    }
    _player.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final strings = ref.watch(stringsProvider);
    final isMultipart = widget.partPaths.length > 1;
    final controlsTheme = playbackControls(
      context,
      landscape:
          _landscape ||
          MediaQuery.orientationOf(context) == Orientation.landscape,
      frameLabel: strings.frameTitle,
      onIdentify: _identifyFrame,
      subtitles: SubtitleButton(subtitles: _subtitles, strings: strings),
    );
    final page = Scaffold(
      backgroundColor: Colors.black,
      appBar: _landscape
          ? null
          : playerAppBar(
              context,
              title: widget.title,
              rate: _rate,
              strings: strings,
              onSpeed: (value) {
                setState(() => _rate = value);
                _player.setRate(value);
              },
              onRotate: _toggleLandscape,
              onExternal: _externalHandoffPending
                  ? null
                  : _openInExternalPlayer,
            ),
      body: SafeArea(
        top: _landscape,
        bottom: true,
        child: Column(
          children: [
            Expanded(
              child: Stack(
                children: [
                  Center(
                    child: MaterialVideoControlsTheme(
                      normal: controlsTheme,
                      fullscreen: controlsTheme,
                      child: Video(
                        controller: _controller,
                        controls: playerVideoControls,
                        subtitleViewConfiguration:
                            const SubtitleViewConfiguration(
                              textScaler: TextScaler.noScaling,
                              style: TextStyle(
                                fontSize: 18,
                                height: 1.3,
                                color: Colors.white,
                                backgroundColor: Colors.black54,
                                shadows: [
                                  Shadow(blurRadius: 3, color: Colors.black),
                                ],
                              ),
                            ),
                      ),
                    ),
                  ),
                  if (_playbackFailed)
                    Positioned.fill(
                      child: Center(
                        child: SingleChildScrollView(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 20,
                            vertical: 16,
                          ),
                          child: Card(
                            color: playerSurface,
                            child: Padding(
                              padding: const EdgeInsets.all(16),
                              child: Column(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Text(
                                    _stalled
                                        ? strings.playbackStalled
                                        : strings.playbackFailed,
                                    textAlign: TextAlign.center,
                                    style: const TextStyle(color: Colors.white),
                                  ),
                                  if (widget.partPaths.isNotEmpty) ...[
                                    const SizedBox(height: 12),
                                    OutlinedButtonTheme(
                                      data: OutlinedButtonThemeData(
                                        style: OutlinedButton.styleFrom(
                                          foregroundColor: Colors.white,
                                          iconColor: Colors.white,
                                          side: const BorderSide(
                                            color: Colors.white54,
                                          ),
                                          minimumSize: const Size(96, 48),
                                        ),
                                      ),
                                      child: Wrap(
                                        alignment: WrapAlignment.center,
                                        spacing: 12,
                                        runSpacing: 8,
                                        children: [
                                          OutlinedButton.icon(
                                            onPressed: () =>
                                                _loadPart(_currentPart),
                                            icon: const Icon(
                                              Icons.refresh_rounded,
                                            ),
                                            label: Text(strings.retry),
                                          ),
                                          OutlinedButton.icon(
                                            onPressed: _externalHandoffPending
                                                ? null
                                                : _openInExternalPlayer,
                                            icon: const Icon(
                                              Icons.open_in_new_rounded,
                                            ),
                                            label: Text(strings.externalPlayer),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ],
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  if (_landscape)
                    Positioned(
                      top: 8,
                      right: 12,
                      child: IconButton.filled(
                        style: IconButton.styleFrom(
                          backgroundColor: Colors.black87,
                          foregroundColor: Colors.white,
                        ),
                        tooltip: strings.leaveLandscape,
                        icon: const Icon(Icons.fullscreen_exit_rounded),
                        onPressed: _toggleLandscape,
                      ),
                    ),
                ],
              ),
            ),
            if (isMultipart)
              playerParts(
                context,
                count: widget.partPaths.length,
                tokens: widget.partTokens,
                currentPart: _currentPart,
                onSelect: (index) => unawaited(_loadPart(index)),
              ),
          ],
        ),
      ),
    );
    return PopScope<void>(
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) _finishPlayback();
      },
      child: Theme(data: playerTheme, child: page),
    );
  }
}

@visibleForTesting
bool isPlaybackOpenFailure(String error, PlayerState state, String? activeUrl) {
  if (activeUrl == null ||
      state.duration > Duration.zero ||
      state.position > Duration.zero) {
    return false;
  }
  // media_kit sets playing before mpv opens the file. Match only this part,
  // since a delayed error from the previous one can arrive during a switch.
  if (error.startsWith('Failed to open ')) {
    return error == 'Failed to open $activeUrl.' ||
        error == 'Failed to open $activeUrl';
  }
  return !state.playing;
}

@visibleForTesting
Future<bool> handOffPlayback({
  required bool wasPlaying,
  required bool Function() isCurrent,
  required Future<void> Function() pause,
  required Future<bool> Function() open,
  required Future<void> Function() resume,
}) async {
  try {
    if (wasPlaying) await pause();
    if (!isCurrent()) return false;
    if (await open()) return true;
  } catch (error) {
    debugPrint('External player handoff failed: ${error.runtimeType}');
  }
  if (wasPlaying && isCurrent()) {
    try {
      await resume();
    } catch (error) {
      debugPrint('Could not resume built-in playback: ${error.runtimeType}');
    }
  }
  return false;
}
