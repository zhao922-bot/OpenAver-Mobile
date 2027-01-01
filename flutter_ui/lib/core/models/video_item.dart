import 'package:flutter/painting.dart';

class FileMedia {
  const FileMedia({
    this.tier = '',
    this.width = 0,
    this.height = 0,
    this.codec = '',
    this.fps = 0,
    this.durationMs = 0,
    this.bitrate = 0,
    this.audioCodec = '',
    this.audioTracks = 0,
    this.audioChannels = 0,
  });

  final String tier;
  final int width;
  final int height;
  final String codec;
  final double fps;
  final int durationMs;
  final int bitrate;
  final String audioCodec;
  final int audioTracks;
  final int audioChannels;

  String get firstAudio => [
    if (audioCodec.isNotEmpty) audioCodec,
    if (audioChannels > 0) '$audioChannels ch',
  ].join(' · ');

  bool get known => width > 0 && height > 0;
  String get description => [
    if (known) '$width × $height',
    if (codec.isNotEmpty) codec,
    if (fps > 0) '${fps == fps.round() ? fps.toInt() : fps} FPS',
    if (bitrate > 0) '${(bitrate / 1000000).toStringAsFixed(1)} Mbps',
  ].join(' · ');

  String get clock {
    if (durationMs <= 0) return '';
    final value = Duration(milliseconds: durationMs);
    String two(int n) => n.toString().padLeft(2, '0');
    return [
      if (value.inHours > 0) value.inHours.toString(),
      two(value.inMinutes % 60),
      two(value.inSeconds % 60),
    ].join(':');
  }

  factory FileMedia.fromJson(dynamic json) {
    if (json is! Map) return const FileMedia();
    return FileMedia(
      tier: (json['tier'] ?? '').toString(),
      width: (json['width'] as num?)?.toInt() ?? 0,
      height: (json['height'] as num?)?.toInt() ?? 0,
      codec: (json['codec'] ?? '').toString(),
      fps: (json['fps'] as num?)?.toDouble() ?? 0,
      durationMs: (json['duration_ms'] as num?)?.toInt() ?? 0,
      bitrate: (json['bitrate'] as num?)?.toInt() ?? 0,
      audioCodec: (json['audio_codec'] ?? '').toString(),
      audioTracks: (json['audio_tracks'] as num?)?.toInt() ?? 0,
      audioChannels: (json['audio_channels'] as num?)?.toInt() ?? 0,
    );
  }
}

class VideoItem {
  const VideoItem({
    required this.path,
    required this.title,
    required this.originalTitle,
    required this.actresses,
    required this.number,
    required this.maker,
    required this.releaseDate,
    required this.tags,
    required this.size,
    required this.coverUrl,
    required this.coverFullUrl,
    required this.mtime,
    required this.director,
    required this.duration,
    required this.series,
    required this.label,
    required this.sampleImages,
    required this.userTags,
    required this.userRating,
    required this.hasCover,
    required this.hasNfo,
    required this.needsTranslate,
    required this.canTranslate,
    required this.autoFocal,
    required this.cropMode,
    required this.partTokens,
    required this.partPaths,
    this.media = const FileMedia(),
    this.otherVersions = const [],
  });

  final String path;
  final String title;
  final String originalTitle;
  final List<String> actresses;
  final String number;
  final String maker;
  final String releaseDate;
  final List<String> tags;
  final int size;
  final String coverUrl;
  final String coverFullUrl;
  final int mtime;
  final String director;
  final int? duration;
  final String series;
  final String label;
  final List<String> sampleImages;
  final List<String> userTags;
  final int userRating;
  final bool hasCover;
  final bool hasNfo;
  final bool needsTranslate;
  final bool canTranslate;
  final String autoFocal;
  final String cropMode;
  final List<String> partTokens;
  final List<String> partPaths;
  final FileMedia media;
  final List<VideoItem> otherVersions;
  static final _subtitledSuffix = RegExp(
    r'(?:[-_. ](?:c|ch|zh|cht|chs)|中字|中文字幕)(?:[-_. ]|$)',
    caseSensitive: false,
  );
  bool get isSubtitledEdition => _subtitledSuffix.hasMatch(filename);

  // The library and an NFO may differ only in placement of the same ID.
  // Preserve both exact values for editing and compare only for display.
  bool get hasDistinctOriginalTitle {
    if (originalTitle.isEmpty || originalTitle == title) return false;
    final code = RegExp.escape(number.trim());
    final prefix = code.isEmpty
        ? null
        : RegExp('^(?:\\[$code\\]|【$code】|\\($code\\)|$code(?=[\\s_-]|\$))[\\s_-]*',
            caseSensitive: false);
    String body(String value) {
      final clean = value.trim().replaceAll(RegExp(r'\s+'), ' ');
      return prefix == null ? clean : clean.replaceFirst(prefix, '');
    }
    final original = body(originalTitle);
    return original.isNotEmpty && original != body(title);
  }

  bool containsPath(String uri) =>
      path == uri ||
      partPaths.contains(uri) ||
      otherVersions.any((v) => v.path == uri || v.partPaths.contains(uri));

  String get filename {
    final name = path.split('/').last;
    try {
      return Uri.decodeComponent(name);
    } on FormatException {
      return name;
    } on ArgumentError {
      return name;
    }
  }

  VideoItem selectVersion(VideoItem item) {
    if (item.path == path || !otherVersions.any((v) => v.path == item.path)) {
      return this;
    }
    return item.copyWith(
      otherVersions: [
        copyWith(otherVersions: const []),
        ...otherVersions.where((e) => e.path != item.path),
      ],
    );
  }

  VideoItem refreshedWith(VideoItem update) {
    if (path != update.path) return update;
    return update.copyWith(
      media: update.media.known ? update.media : media,
      otherVersions: update.otherVersions.isNotEmpty
          ? update.otherVersions
          : otherVersions,
      partPaths: isMultipart && !update.isMultipart
          ? partPaths
          : update.partPaths,
      partTokens: isMultipart && !update.isMultipart
          ? partTokens
          : update.partTokens,
    );
  }

  bool get isFavorite => userRating > 0;
  bool get isMultipart => partPaths.length > 1;
  List<String> get playbackPaths => partPaths.isEmpty ? [path] : partPaths;

  Alignment get focalAlignment {
    if (cropMode == 'default' || autoFocal.isEmpty) {
      return Alignment.centerRight;
    }
    final parts = autoFocal.split(',');
    if (parts.length != 2) return Alignment.centerRight;
    final x = double.tryParse(parts[0].trim());
    final y = double.tryParse(parts[1].trim());
    if (x == null || y == null) return Alignment.centerRight;
    return Alignment(
      (x.clamp(0.0, 1.0) * 2.0) - 1.0,
      (y.clamp(0.0, 1.0) * 2.0) - 1.0,
    );
  }

  String get formattedSize {
    if (size <= 0) return '';
    if (size < 1024) return '$size B';
    if (size < 1024 * 1024) return '${(size / 1024).toStringAsFixed(0)} KiB';
    const gb = 1024 * 1024 * 1024;
    if (size >= gb) {
      return '${(size / gb).toStringAsFixed(2)} GB';
    }
    return '${(size / (1024 * 1024)).toStringAsFixed(0)} MB';
  }

  VideoItem copyWith({
    List<String>? actresses,
    String? title,
    String? originalTitle,
    List<String>? userTags,
    int? userRating,
    bool? hasNfo,
    bool? needsTranslate,
    bool? canTranslate,
    String? autoFocal,
    String? cropMode,
    FileMedia? media,
    List<VideoItem>? otherVersions,
    List<String>? partTokens,
    List<String>? partPaths,
  }) {
    return VideoItem(
      path: path,
      title: title ?? this.title,
      originalTitle: originalTitle ?? this.originalTitle,
      actresses: actresses ?? this.actresses,
      number: number,
      maker: maker,
      releaseDate: releaseDate,
      tags: tags,
      size: size,
      coverUrl: coverUrl,
      coverFullUrl: coverFullUrl,
      mtime: mtime,
      director: director,
      duration: duration,
      series: series,
      label: label,
      sampleImages: sampleImages,
      userTags: userTags ?? this.userTags,
      userRating: userRating ?? this.userRating,
      hasCover: hasCover,
      hasNfo: hasNfo ?? this.hasNfo,
      needsTranslate: needsTranslate ?? this.needsTranslate,
      canTranslate: canTranslate ?? this.canTranslate,
      autoFocal: autoFocal ?? this.autoFocal,
      cropMode: cropMode ?? this.cropMode,
      partTokens: partTokens ?? this.partTokens,
      partPaths: partPaths ?? this.partPaths,
      media: media ?? this.media,
      otherVersions: otherVersions ?? this.otherVersions,
    );
  }

  factory VideoItem.fromJson(Map<String, dynamic> json) {
    List<String> splitCsv(dynamic raw) {
      if (raw is List) {
        return raw
            .map((e) => e.toString().trim())
            .where((e) => e.isNotEmpty)
            .toList();
      }
      final text = (raw ?? '').toString();
      if (text.trim().isEmpty) return const [];
      return text
          .split(',')
          .map((e) => e.trim())
          .where((e) => e.isNotEmpty)
          .toList();
    }

    List<String> stringList(dynamic raw) {
      if (raw is! List) return const [];
      return raw.map((e) => e.toString()).where((e) => e.isNotEmpty).toList();
    }

    return VideoItem(
      path: (json['path'] as String?) ?? '',
      title: (json['title'] as String?) ?? '',
      originalTitle: (json['original_title'] as String?) ?? '',
      actresses: splitCsv(json['actresses']),
      number: (json['number'] as String?) ?? '',
      maker: (json['maker'] as String?) ?? '',
      releaseDate: (json['release_date'] as String?) ?? '',
      tags: splitCsv(json['tags']),
      size: (json['size'] as num?)?.toInt() ?? 0,
      coverUrl: (json['cover_url'] as String?) ?? '',
      coverFullUrl: (json['cover_full_url'] as String?) ?? '',
      mtime: (json['mtime'] as num?)?.toInt() ?? 0,
      director: (json['director'] as String?) ?? '',
      duration: (json['duration'] as num?)?.toInt(),
      series: (json['series'] as String?) ?? '',
      label: (json['label'] as String?) ?? '',
      sampleImages: stringList(json['sample_images']),
      userTags: stringList(json['user_tags']),
      userRating: (json['user_rating'] as num?)?.toInt() ?? 0,
      hasCover: json['has_cover'] == true,
      hasNfo: json['has_nfo'] == true,
      needsTranslate: json['needs_translate'] == true,
      canTranslate: json['can_translate'] == true,
      autoFocal: (json['auto_focal'] as String?) ?? '',
      cropMode: (json['crop_mode'] as String?) ?? 'auto',
      partTokens: stringList(json['part_tokens']),
      partPaths: stringList(json['part_paths']),
      media: FileMedia.fromJson(json['media']),
      otherVersions: [
        for (final v
            in (json['other_versions'] as List? ?? const []).whereType<Map>())
          if (v['path'] is String && v['path'] != json['path'])
            VideoItem.fromJson(
              Map<String, dynamic>.from(v)..remove('other_versions'),
            ),
      ],
    );
  }
}

class VideosPageResponse {
  const VideosPageResponse({
    required this.videos,
    required this.total,
    required this.page,
    required this.perPage,
    required this.totalPages,
    required this.paged,
  });

  final List<VideoItem> videos;
  final int total;
  final int page;
  final int perPage;
  final int totalPages;
  final bool paged;

  factory VideosPageResponse.fromJson(Map<String, dynamic> json) {
    final rawList = (json['videos'] as List?) ?? const [];
    return VideosPageResponse(
      videos: rawList
          .whereType<Map>()
          .map((e) => VideoItem.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      total: (json['total'] as num?)?.toInt() ?? rawList.length,
      page: (json['page'] as num?)?.toInt() ?? 1,
      perPage: (json['per_page'] as num?)?.toInt() ?? 0,
      totalPages: (json['total_pages'] as num?)?.toInt() ?? 1,
      paged: json['paged'] == true,
    );
  }
}

class LibraryActressGroup {
  const LibraryActressGroup({
    required this.primaryName,
    required this.aliases,
    required this.videoCount,
    required this.isFavorite,
    required this.photoUrl,
  });

  final String primaryName;
  final List<String> aliases;
  final int videoCount;
  final bool isFavorite;
  final String photoUrl;

  factory LibraryActressGroup.fromJson(Map<String, dynamic> json) {
    final name =
        (json['primary_name'] as String?) ?? (json['name'] as String?) ?? '';
    final rawAliases =
        (json['aliases'] as List?) ?? (json['names'] as List?) ?? const [];
    final aliases = rawAliases
        .map((e) => e.toString().trim())
        .where((e) => e.isNotEmpty && e != name)
        .toList();
    return LibraryActressGroup(
      primaryName: name,
      aliases: aliases,
      videoCount: (json['video_count'] as num?)?.toInt() ?? 0,
      isFavorite: json['is_favorite'] == true,
      photoUrl: (json['photo_url'] as String?) ?? '',
    );
  }
}
