import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'l10n.dart';

class BootstrapInfo {
  const BootstrapInfo({
    required this.ready,
    required this.port,
    required this.token,
    required this.cookieName,
    required this.dataDir,
    required this.version,
    required this.openaverRelease,
    required this.abi,
    required this.uiLocale,
    required this.theme,
    required this.hasStorageAccess,
    required this.hasTreeAccess,
    required this.treeDescription,
    this.openaverCommit = '',
    this.preferDirectVideo = false,
    this.accentColor = '',
    this.galleryRevision = 0,
    this.uiChoices = '',
  });

  final bool ready;
  final int port;
  final String token;
  final String cookieName;
  final String dataDir;
  final String version;
  final String openaverRelease;
  final String openaverCommit;
  final bool preferDirectVideo;
  final String abi;
  final String uiLocale;
  final String theme;
  final String accentColor;
  final int galleryRevision;
  final String uiChoices;
  final bool hasStorageAccess;
  final bool hasTreeAccess;
  final String treeDescription;

  factory BootstrapInfo.fromMap(Map<Object?, Object?> map) {
    return BootstrapInfo(
      ready: map['ready'] == true,
      port: (map['port'] as int?) ?? 8765,
      token: (map['token'] as String?) ?? '',
      cookieName: (map['cookieName'] as String?) ?? 'openaver_loopback',
      dataDir: (map['dataDir'] as String?) ?? '',
      version: (map['version'] as String?) ?? '',
      openaverRelease: (map['openaverRelease'] as String?) ?? '',
      openaverCommit: (map['openaverCommit'] as String?) ?? '',
      abi: (map['abi'] as String?) ?? '',
      preferDirectVideo: map['preferDirectVideo'] == true,
      uiLocale: (map['uiLocale'] as String?) ?? 'zh-CN',
      theme: (map['theme'] as String?) ?? 'dim',
      accentColor: map['accentColor'] is String ? map['accentColor'] as String : '',
      uiChoices: map['uiChoices'] is String ? map['uiChoices'] as String : '',
      galleryRevision: map['galleryRevision'] is int ? map['galleryRevision'] as int : 0,
      hasStorageAccess: map['hasStorageAccess'] == true,
      hasTreeAccess: map['hasTreeAccess'] == true,
      treeDescription: (map['treeDescription'] as String?) ?? '',
    );
  }
}

class PickedFileInfo {
  const PickedFileInfo({
    required this.path,
    required this.name,
    required this.size,
    this.mimeType,
  });

  final String path;
  final String name;
  final int size;
  final String? mimeType;
}

class TreeAccessInfo {
  const TreeAccessInfo({
    required this.granted,
    required this.description,
    this.saved = false,
    this.error,
  });

  final bool granted;
  final String description;
  final bool saved;
  final String? error;

  factory TreeAccessInfo.fromMap(Map<Object?, Object?> raw) {
    final granted = raw['granted'] == true;
    final description = (raw['description'] as String?) ?? '';
    return TreeAccessInfo(
      granted: granted,
      description: description,
      saved: raw['saved'] as bool? ?? (granted || description.isNotEmpty),
      error: raw['error'] as String?,
    );
  }
}

class BuiltInPlayerPart {
  const BuiltInPlayerPart({
    required this.path,
    this.label = '',
  });

  final String path;
  final String label;

  static List<BuiltInPlayerPart> parseList(
    Object? rawParts, {
    String fallbackPath = '',
  }) {
    final parsed = <BuiltInPlayerPart>[];
    if (rawParts is List) {
      for (final entry in rawParts) {
        if (entry is Map) {
          final p = (entry['path'] ?? '').toString().trim();
          final l = (entry['label'] ?? '').toString().trim();
          if (p.isNotEmpty) {
            parsed.add(BuiltInPlayerPart(path: p, label: l));
          }
        }
      }
    }
    if (parsed.isEmpty && fallbackPath.trim().isNotEmpty) {
      parsed.add(BuiltInPlayerPart(path: fallbackPath.trim()));
    }
    return parsed;
  }
}

class LatestPlayback {
  const LatestPlayback({
    required this.path,
    required this.title,
    required this.partLabel,
    required this.partIndex,
    this.duration = Duration.zero,
    required this.position,
    required this.revision,
    this.identity = '',
  });

  final String path;
  final String identity;
  final String title;
  final String partLabel;
  final int partIndex;
  final Duration position;
  final Duration duration;
  final int revision;
}

typedef BuiltInPlayerCallback = void Function(
  String path,
  int part,
  List<BuiltInPlayerPart> parts,
);

typedef RuntimeReadyCallback = void Function(BootstrapInfo info);

class TaskKeepAliveLease {
  TaskKeepAliveLease._(this._bridge);

  final NativeBridge _bridge;

  void updateProgress(int? current, int? total) =>
      _bridge._updateTaskProgress(this, current, total);

  void release() => _bridge._releaseTaskKeepAlive(this);
}

class NativeBridge {
  NativeBridge._() {
    _channel.setMethodCallHandler(_handleIncoming);
  }

  static final NativeBridge instance = NativeBridge._();
  static const MethodChannel _channel = MethodChannel('dev.openaver.mobile/bridge');

  BuiltInPlayerCallback? onOpenBuiltInPlayer;
  RuntimeReadyCallback? onRuntimeReady;
  VoidCallback? onTaskCenterRequested;

  Future<bool> consumeTaskCenterRequest() async {
    try {
      return await _channel.invokeMethod<bool>('consumeTaskCenterRequest') == true;
    } catch (e) {
      debugPrint('Task Center request unavailable: ${e.runtimeType}');
      return false;
    }
  }

  Future<void> _handleIncoming(MethodCall call) async {
    if (call.method == 'openBuiltInPlayer') {
      final args = call.arguments as Map<Object?, Object?>?;
      final path = (args?['path'] as String?) ?? '';
      final part = (args?['part'] as int?) ?? 1;
      final parts = BuiltInPlayerPart.parseList(args?['parts'], fallbackPath: path);
      if (parts.isNotEmpty) {
        onOpenBuiltInPlayer?.call(path.isNotEmpty ? path : parts.first.path, part, parts);
      }
    } else if (call.method == 'taskCenterRequested') {
      onTaskCenterRequested?.call();
    } else if (call.method == 'onRuntimeReady') {
      final raw = call.arguments as Map<Object?, Object?>?;
      if (raw != null) {
        onRuntimeReady?.call(BootstrapInfo.fromMap(raw));
      }
    }
  }

  Future<BootstrapInfo> getBootstrapInfo() async {
    final raw = await _channel.invokeMapMethod<Object?, Object?>('getBootstrapInfo');
    return BootstrapInfo.fromMap(raw ?? const {});
  }

  Future<bool?> playbackHasAudio(String path) async {
    try {
      return await _channel.invokeMethod<bool>(
        'playbackHasAudio',
        {'path': path},
      ).timeout(const Duration(milliseconds: 350));
    } catch (_) {
      // A slow card must not delay the first frame indefinitely.
      return null;
    }
  }

  Future<Duration> readPlaybackPosition(String path, {
    String? identity, String? title, String? originalTitle,
  }) async {
    try {
      final milliseconds = await _channel.invokeMethod<int>(
        'readPlaybackPosition',
        {'path': path, 'identity': ?identity, 'title': ?title, 'originalTitle': ?originalTitle},
      );
      return Duration(milliseconds: milliseconds ?? 0);
    } catch (_) {
      return Duration.zero;
    }
  }

  Future<bool> movePlaybackPositions(Object? paths) async {
    if (paths is! Map || paths.isEmpty) return true;
    try {
      return await _channel.invokeMethod<bool>(
        'movePlaybackPositions', Map<String, String>.from(paths),
      ) ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<LatestPlayback?> readLatestPlayback() async {
    try {
      final raw = await _channel.invokeMapMethod<Object?, Object?>('readLatestPlayback');
      final path = raw?['path'];
      final milliseconds = raw?['milliseconds'];
      final revision = raw?['revision'];
      if (path is! String || path.isEmpty || milliseconds is! int ||
          milliseconds <= 0 || revision is! int) {
        return null;
      }
      return LatestPlayback(
        path: path,
        identity: raw?['identity'] as String? ?? '',
        position: Duration(milliseconds: milliseconds),
        duration: Duration(milliseconds: raw?['durationMs'] as int? ?? 0),
        revision: revision,
        title: raw?['title'] as String? ?? '',
        partLabel: raw?['partLabel'] as String? ?? '',
        partIndex: raw?['partIndex'] as int? ?? 0,
      );
    } catch (error) {
      debugPrint('Unable to read latest playback: ${error.runtimeType}');
      return null;
    }
  }

  Future<bool> removeLatestPlayback(LatestPlayback entry) async {
    return await _channel.invokeMethod<bool>('removeLatestPlayback', {
      'path': entry.path,
      'revision': entry.revision,
    }) == true;
  }

  Future<void> savePlaybackPosition(String path, Duration position, {
    String? identity,
    String? title,
    String? partLabel,
    int? partIndex,
    Duration? duration,
  }) async {
    try {
      await _channel.invokeMethod<void>('savePlaybackPosition', {
        'path': path,
        'milliseconds': position.inMilliseconds,
        'identity': ?identity,
        'title': ?title,
        'partLabel': ?partLabel,
        'partIndex': ?partIndex,
        'durationMs': ?duration?.inMilliseconds,
      });
    } catch (error) {
      debugPrint('Unable to save playback position: ${error.runtimeType}');
    }
  }

  Future<bool> openExternalPlayer({
    required String path,
    String? partsJson,
    bool allowFallback = true,
  }) async {
    final result = await _channel.invokeMethod<bool>('openExternalPlayer', {
      'path': path,
      'parts': ?partsJson,
      'allowFallback': allowFallback,
    });
    return result ?? false;
  }

  final _taskKeepAliveLeases = <TaskKeepAliveLease, (int, int)?>{};
  (int, (int, int)?, String)? _lastTaskNotification;
  AppStrings _taskNotificationStrings = AppStrings('zh-CN');

  void setTaskNotificationStrings(AppStrings strings) {
    _taskNotificationStrings = strings;
    _publishTaskNotification();
  }

  TaskKeepAliveLease acquireTaskKeepAlive() {
    final lease = TaskKeepAliveLease._(this);
    _taskKeepAliveLeases[lease] = null;
    if (_taskKeepAliveLeases.length == 1) {
      unawaited(_setTaskKeepAlive(true));
    }
    _publishTaskNotification();
    return lease;
  }

  void _updateTaskProgress(TaskKeepAliveLease lease, int? current, int? total) {
    if (!_taskKeepAliveLeases.containsKey(lease)) return;
    _taskKeepAliveLeases[lease] = current != null && total != null && total > 0
        ? (current.clamp(0, total), total)
        : null;
    _publishTaskNotification();
  }

  void _releaseTaskKeepAlive(TaskKeepAliveLease lease) {
    if (!_taskKeepAliveLeases.containsKey(lease)) return;
    _taskKeepAliveLeases.remove(lease);
    if (_taskKeepAliveLeases.isEmpty) {
      _lastTaskNotification = null;
      unawaited(_setTaskKeepAlive(false));
    } else {
      _publishTaskNotification();
    }
  }

  void _publishTaskNotification() {
    final count = _taskKeepAliveLeases.length;
    if (count == 0) return;
    // Different workers may count different units. Display the task count
    // when several are active, and the remaining worker's progress when alone.
    final progress = count == 1 ? _taskKeepAliveLeases.values.single : null;
    final summary = _taskNotificationStrings.taskCenterNotificationCount(count);
    final notification = (count, progress, summary);
    if (notification == _lastTaskNotification) return;
    _lastTaskNotification = notification;
    unawaited(_sendTaskNotification(count, progress, summary));
  }

  Future<void> _sendTaskNotification(int count, (int, int)? progress, String summary) async {
    try {
      await _channel.invokeMethod<void>('updateTaskNotification', {
        'taskCount': count,
        if (progress != null) 'progressCurrent': progress.$1,
        if (progress != null) 'progressTotal': progress.$2,
        'taskSummary': summary,
      });
    } catch (e) {
      debugPrint('Task notification update unavailable: ${e.runtimeType}');
    }
  }

  Future<void> _setTaskKeepAlive(bool active) async {
    try {
      await _channel.invokeMethod<void>('setTaskKeepAlive', {'active': active});
    } catch (e) {
      debugPrint('setTaskKeepAlive error: $e');
    }
  }

  Future<Map<String, dynamic>> videoDownloads(Map<String, dynamic> request) async {
    final method = request['op'] == 'probe' ? 'probeVideoDownload' : 'videoDownloads';
    final raw = await _channel.invokeMethod<String>(method, {
      'request': jsonEncode(request),
    });
    return jsonDecode(raw!) as Map<String, dynamic>;
  }

  Future<bool> hasStorageAccess() async {
    final result = await _channel.invokeMethod<bool>('hasStorageAccess');
    return result ?? false;
  }

  Future<bool> openStoragePermission() async {
    final result = await _channel.invokeMethod<bool>('openStoragePermission');
    return result ?? false;
  }

  Future<TreeAccessInfo> getStorageTreeInfo() async {
    final raw = await _channel.invokeMapMethod<Object?, Object?>('getStorageTreeInfo');
    return raw == null
        ? const TreeAccessInfo(granted: false, description: '', error: 'unavailable')
        : TreeAccessInfo.fromMap(raw);
  }

  Future<Map<String, String>> directoryAccess(List<String> paths) async {
    if (paths.isEmpty) return const {};
    final raw = await _channel.invokeMapMethod<Object?, Object?>(
      'directoryAccess', {'paths': paths},
    );
    return {
      for (final path in paths)
        if (raw?[path] case final String status) path: status,
    };
  }

  Future<TreeAccessInfo?> openStorageTreePicker() async {
    final raw = await _channel.invokeMapMethod<Object?, Object?>('openStorageTreePicker');
    return raw == null ? null : TreeAccessInfo.fromMap(raw);
  }

  Future<void> clearStorageTree() async {
    await _channel.invokeMethod<void>('clearStorageTree');
  }

  Future<PickedFileInfo?> pickFile({List<String>? mimeTypes}) async {
    final raw = await _channel.invokeMapMethod<Object?, Object?>('pickFile', {
      'mimeTypes': ?mimeTypes,
    });
    if (raw == null) return null;
    return PickedFileInfo(
      path: (raw['path'] as String?) ?? '',
      name: (raw['name'] as String?) ?? 'upload.bin',
      size: (raw['size'] as int?) ?? 0,
      mimeType: raw['mimeType'] as String?,
    );
  }

  /// Flutter's process temp directory need not be the host application's
  /// cache directory. Keep the native canonical-path check strict.
  Future<Directory> createExportDirectory() async {
    final path = await _channel.invokeMethod<String>('getExportCacheDirectory');
    if (path == null || path.isEmpty) {
      if (Platform.isAndroid) throw const FileSystemException('No export cache');
      return Directory.systemTemp.createTemp('openaver-export-');
    }
    return Directory(path).createTemp('openaver-export-');
  }

  Future<String?> saveTempFileToDownloads({
    required String tempPath,
    required String filename,
    required String mimeType,
    bool verifyCopy = false,
  }) async {
    return _channel.invokeMethod<String>('saveTempFileToDownloads', {
      if (verifyCopy) 'verifyCopy': true,
      'tempPath': tempPath,
      'filename': filename,
      'mimeType': mimeType,
    });
  }

  Future<void> saveUiChoices(String json) async {
    try {
      await _channel.invokeMethod<void>('saveUiChoices', {'json': json});
    } catch (_) {
      debugPrint('Could not persist display and source choices');
    }
  }

  Future<void> saveGalleryRevision(int revision) async {
    try {
      await _channel.invokeMethod<void>('saveGalleryRevision', {'revision': revision});
    } catch (_) {
      debugPrint('Could not persist the artwork cache revision');
    }
  }

  Future<void> syncNativeAccent(String value) async {
    try {
      await _channel.invokeMethod<void>('syncNativeAccent', {'accentColor': value});
    } catch (error) {
      debugPrint('Cannot mirror the accent to the native launch screen');
    }
  }

  Future<void> syncNativeTheme(String theme, {bool preview = false}) async {
    try {
      await _channel.invokeMethod<void>('syncNativeTheme', {'theme': theme, if (preview) 'preview': true});
    } catch (e) {
      debugPrint('syncNativeTheme error: $e');
    }
  }

  Future<void> syncUiLocale(String locale) async {
    try {
      await _channel.invokeMethod<void>('syncUiLocale', {'locale': locale});
    } catch (e) {
      debugPrint('syncUiLocale error: $e');
    }
  }

  Future<bool> openExternalUrl(String url) async {
    final result = await _channel.invokeMethod<bool>('openExternalUrl', {'url': url});
    return result ?? false;
  }

  Future<void> switchToClassicWeb({String path = '/showcase'}) async {
    await _channel.invokeMethod<void>('switchToClassicWeb', {'path': path});
  }

  Future<void> exitApp() async {
    await _channel.invokeMethod<void>('exitApp');
  }
}
