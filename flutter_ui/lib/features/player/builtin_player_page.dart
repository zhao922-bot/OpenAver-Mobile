import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:media_kit/media_kit.dart';
import 'package:media_kit_video/media_kit_video.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../shared/thumbnail_warmup.dart';
import '../shared/frame_search.dart';
import '../../core/native_bridge.dart';
import '../../core/performance_metrics.dart';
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

class _LocalPlayer extends Player {
  final surfaceStart = SurfaceStart();

  @override
  Future<void> seek(Duration duration) =>
      super.seek(surfaceStart.target(duration, state.duration));
}

class BuiltInPlayerPage extends ConsumerStatefulWidget {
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
  ConsumerState<BuiltInPlayerPage> createState() => _BuiltInPlayerPageState();
}

class _BuiltInPlayerPageState extends ConsumerState<BuiltInPlayerPage> {
  late final _LocalPlayer _player;
  late final PlayerSubtitles _subtitles;
  late final Future<void> _playbackSetup;
  late final VoidCallback _releaseWarmup;
  late final VideoController _controller;
  PlayerDiagnostics? _diagnostics;
  late final StreamSubscription<bool> _completedSub;
  late final StreamSubscription<String> _errorSub;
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
  Duration _lastSavedPosition = Duration.zero;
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
    _controller = VideoController(_player);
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
    _saveTimer = Timer.periodic(const Duration(seconds: 5), (_) {
      _savePosition();
    });
    unawaited(_loadPart(_currentPart));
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
    _player.surfaceStart.cancel();
    _subtitles.clearPart();
    _loadedPath = null;
    _activeStreamUrl = null;
    setState(() {
      _currentPart = index;
      _playbackFailed = widget.partPaths.isEmpty;
    });
    if (widget.partPaths.isEmpty) return;
    _diagnostics?.start();

    final path = widget.partPaths[index];
    var savedPosition = await NativeBridge.instance.readPlaybackPosition(path);
    await _playbackSetup;
    if (!_ownsLoad(generation)) return;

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
      await _player.open(media);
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
      _lastSavedPosition = savedPosition;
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
    if (position == _lastSavedPosition) return;
    _lastSavedPosition = position;
    unawaited(
      NativeBridge.instance.savePlaybackPosition(
        path,
        position,
        title: widget.title,
        partIndex: _currentPart,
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
    _lastSavedPosition = Duration.zero;
    _diagnostics?.finish('completed');
    unawaited(NativeBridge.instance.savePlaybackPosition(path, Duration.zero));
    if (_currentPart + 1 < widget.partPaths.length) {
      unawaited(_loadPart(_currentPart + 1));
    }
  }

  void _onAppHide() {
    _savePosition();
    if (_player.state.playing) {
      unawaited(_player.pause());
    }
  }

  void _showPlaybackFailure() {
    if (!mounted || _playbackFailed) return;
    _diagnostics?.error('open');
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
      await findByFrame(context, widget.api, ref.read(stringsProvider), widget.partPaths,
        initialPart: _currentPart, position: _player.state.position,
        capture: () async {
          if (!_ownsLoad(generation)) return null;
          final video = _player.state;
          // Prefer the decoder's current image. For 4K or larger use the
          // platform's scaled timestamp path to avoid a large RGBA buffer.
          if ((video.width ?? 0) * (video.height ?? 0) > 2560 * 1440) return null;
          return _player.screenshot(format: 'image/jpeg', includeLibassSubtitles: false);
        },
      );
      if (mounted && resume && _ownsLoad(generation) && !_playbackFailed &&
          WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed &&
          ModalRoute.of(context)?.isCurrent == true) {
        await _player.play();
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(ref.read(stringsProvider).frameFail)));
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
    if (_loadedPath != null && _player.state.completed) {
      unawaited(
        NativeBridge.instance.savePlaybackPosition(_loadedPath!, Duration.zero),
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
    _subtitles.dispose();
    _diagnostics?.dispose();
    SystemChrome.setPreferredOrientations(const []);
    SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
    _player.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final strings = ref.watch(stringsProvider);
    final isMultipart = widget.partPaths.length > 1;
    final palette = OpenAverPalette.of(context);
    final accent = palette.overVideo;
    final videoSurface = Color.alphaBlend(
      accent.withValues(alpha: .10),
      Colors.black,
    );
    final selectedSurface = Color.alphaBlend(
      accent.withValues(alpha: .22),
      Colors.black,
    );
    final activeText = readableAccent(accent, selectedSurface);
    final controlsTheme = MaterialVideoControlsThemeData(
      seekBarPositionColor: accent,
      seekBarThumbColor: accent,
      seekBarBufferColor: accent.withValues(alpha: .4),
      buttonBarButtonColor: accent,
      shiftSubtitlesOnControlsVisibilityChange: true,
      bottomButtonBar: [
        const Expanded(
          child: Align(
            alignment: Alignment.centerLeft,
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: MaterialPositionIndicator(),
            ),
          ),
        ),
        IconButton(
          tooltip: strings.frameTitle,
          onPressed: _identifyFrame,
          icon: Icon(Icons.image_search_rounded, color: accent),
        ),
        SubtitleButton(subtitles: _subtitles, strings: strings, color: accent),
        const MaterialFullscreenButton(),
      ],
      displaySeekBar: true,
      volumeGesture: true,
      brightnessGesture: true,
      seekGesture: true,
      seekOnDoubleTap: true,
      speedUpOnLongPress: true,
      padding: EdgeInsets.only(bottom: _landscape ? 8.0 : 24.0),
      bottomButtonBarMargin: EdgeInsets.only(
        left: 16.0,
        right: 8.0,
        bottom: _landscape ? 8.0 : 12.0,
      ),
      seekBarMargin: EdgeInsets.only(
        left: 16.0,
        right: 16.0,
        bottom: _landscape ? 48.0 : 54.0,
      ),
      seekBarContainerHeight: 36.0,
    );

    final page = Scaffold(
      backgroundColor: Colors.black,
      appBar: _landscape
          ? null
          : AppBar(
              backgroundColor: Colors.black,
              foregroundColor: Colors.white,
              iconTheme: IconThemeData(color: accent),
              actionsIconTheme: IconThemeData(color: accent),
              title: Text(
                widget.title.isEmpty ? 'OpenAver Player' : widget.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 15, color: Colors.white),
              ),
              actions: [
                PopupMenuButton<double>(
                  initialValue: _rate,
                  icon: Text(
                    '${_rate}x',
                    style: TextStyle(
                      color: accent,
                      fontWeight: FontWeight.w600,
                      fontSize: 13,
                    ),
                  ),
                  onSelected: (value) {
                    setState(() => _rate = value);
                    _player.setRate(value);
                  },
                  itemBuilder: (_) => const [
                    PopupMenuItem(value: 0.75, child: Text('0.75x')),
                    PopupMenuItem(value: 1.0, child: Text('1.0x')),
                    PopupMenuItem(value: 1.25, child: Text('1.25x')),
                    PopupMenuItem(value: 1.5, child: Text('1.5x')),
                    PopupMenuItem(value: 2.0, child: Text('2.0x')),
                  ],
                ),
                IconButton(
                  color: accent,
                  icon: const Icon(Icons.screen_rotation_rounded),
                  onPressed: _toggleLandscape,
                ),
                IconButton(
                  color: accent,
                  tooltip: strings.externalPlayer,
                  icon: const Icon(Icons.open_in_new_rounded),
                  onPressed: _externalHandoffPending
                      ? null
                      : _openInExternalPlayer,
                ),
              ],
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
                    Center(
                      child: Card(
                        color: videoSurface,
                        margin: const EdgeInsets.all(24),
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                strings.playbackFailed,
                                textAlign: TextAlign.center,
                                style: const TextStyle(color: Colors.white),
                              ),
                              if (widget.partPaths.isNotEmpty) ...[
                                const SizedBox(height: 8),
                                FilledButton.icon(
                                  onPressed: () => _loadPart(_currentPart),
                                  icon: const Icon(Icons.refresh_rounded),
                                  label: Text(strings.retry),
                                ),
                              ],
                            ],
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
                          foregroundColor: accent,
                        ),
                        icon: const Icon(Icons.fullscreen_exit_rounded),
                        onPressed: _toggleLandscape,
                      ),
                    ),
                ],
              ),
            ),
            if (isMultipart)
              SizedBox(
                height: 54,
                child: ListView.separated(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 14,
                    vertical: 8,
                  ),
                  scrollDirection: Axis.horizontal,
                  itemCount: widget.partPaths.length,
                  separatorBuilder: (_, _) => const SizedBox(width: 8),
                  itemBuilder: (_, index) {
                    final active = index == _currentPart;
                    final label =
                        index < widget.partTokens.length &&
                            widget.partTokens[index].isNotEmpty
                        ? widget.partTokens[index].toUpperCase()
                        : 'Part ${index + 1}';
                    return ChoiceChip(
                      label: Text(label),
                      backgroundColor: videoSurface,
                      selectedColor: selectedSurface,
                      side: BorderSide(
                        color: active
                            ? accent.withValues(alpha: .6)
                            : Colors.white24,
                      ),
                      checkmarkColor: activeText,
                      labelStyle: TextStyle(
                        color: active ? activeText : Colors.white70,
                        fontSize: 13,
                      ),
                      selected: active,
                      onSelected: (selected) {
                        if (selected) unawaited(_loadPart(index));
                      },
                    );
                  },
                ),
              ),
          ],
        ),
      ),
    );
    return PopScope<void>(
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) _finishPlayback();
      },
      child: page,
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
