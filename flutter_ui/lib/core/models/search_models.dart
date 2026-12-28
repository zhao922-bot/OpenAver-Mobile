class SearchResultItem {
  const SearchResultItem({
    required this.number,
    required this.title,
    required this.originalTitle,
    required this.translatedTitle,
    required this.actors,
    required this.tags,
    required this.maker,
    required this.director,
    required this.series,
    required this.label,
    required this.date,
    required this.duration,
    required this.cover,
    required this.sampleImages,
    required this.source,
    required this.url,
    required this.raw,
  });

  final String number;
  final String title;
  final String originalTitle;
  final String translatedTitle;
  final List<String> actors;
  final List<String> tags;
  final String maker;
  final String director;
  final String series;
  final String label;
  final String date;
  final int? duration;
  final String cover;
  final List<String> sampleImages;
  final String source;
  final String url;
  final Map<String, dynamic> raw;

  // DMM's resize parameter is only supported on this CDN path. Leave
  // signed URLs, relay previews and the original metadata untouched.
  String get listCover {
    const prefix = 'https://awsimgsrc.dmm.co.jp/pics_dig/';
    if (!cover.startsWith(prefix) || cover.length == prefix.length ||
        cover.contains('?') || cover.contains('#')) {
      return cover;
    }
    return '$cover?w=800';
  }

  factory SearchResultItem.fromJson(Map<String, dynamic> json) {
    List<String> parseList(dynamic v) {
      if (v is List) return v.map((e) => e.toString().trim()).where((e) => e.isNotEmpty).toList();
      if (v is String && v.trim().isNotEmpty) {
        return v.split(',').map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
      }
      return const [];
    }

    String firstNonEmpty(List<dynamic> candidates) {
      for (final c in candidates) {
        if (c is String) {
          final trimmed = c.trim();
          if (trimmed.isNotEmpty) return trimmed;
        }
      }
      return '';
    }

    List<String> resolveSamples() {
      final rawSamples = json['sample_images'];
      final rawPreviews = json['preview_sample_images'];
      if (rawSamples is List) {
        final previewList = rawPreviews is List ? rawPreviews : const <dynamic>[];
        final resolved = <String>[];
        for (var i = 0; i < rawSamples.length; i++) {
          final preview = i < previewList.length ? previewList[i] : null;
          final url = firstNonEmpty([preview, rawSamples[i]]);
          if (url.isNotEmpty) resolved.add(url);
        }
        return resolved;
      }
      return parseList(rawSamples);
    }

    return SearchResultItem(
      number: (json['number'] as String?) ?? '',
      title: (json['title'] as String?) ?? '',
      originalTitle: (json['original_title'] as String?) ?? '',
      translatedTitle: (json['translated_title'] as String?) ?? '',
      actors: parseList(json['actors']),
      tags: parseList(json['tags']),
      maker: (json['maker'] as String?) ?? '',
      director: (json['director'] as String?) ?? '',
      series: (json['series'] as String?) ?? '',
      label: (json['label'] as String?) ?? '',
      date: (json['date'] as String?) ?? '',
      duration: (json['duration'] as num?)?.toInt(),
      cover: firstNonEmpty([json['preview_cover_url'], json['cover'], json['cover_url']]),
      sampleImages: resolveSamples(),
      source: (json['source'] as String?) ?? '',
      url: (json['url'] as String?) ?? '',
      raw: json,
    );
  }
}

typedef _PlaybackGroup = ({
  String path,
  List<String> partPaths,
  List<String> partTokens,
});

class LocalStatusInfo {
  const LocalStatusInfo._(this.exists, this.count, this._playback, this._groups);

  static const _noPlayback = (path: '', partPaths: <String>[], partTokens: <String>[]);

  final bool exists;
  final int count;
  final _PlaybackGroup _playback;
  final List<_PlaybackGroup> _groups;

  String get primaryPath => _playback.path;
  List<String> get partPaths => _playback.partPaths;
  List<String> get partTokens => _playback.partTokens;

  factory LocalStatusInfo.fromJson(Map<String, dynamic> json) {
    final rawPlayback = json['playback'];
    final playback = _parseGroup(
      rawPlayback is Map ? rawPlayback : const {},
      fallbackPaths: json['paths'],
    );
    final rawGroups = json['groups'];
    final groups = rawGroups is List
        ? rawGroups.whereType<Map>().map(_parseGroup).where((group) {
            return group.path.isNotEmpty && group.partPaths.contains(group.path);
          }).toList()
        : const <_PlaybackGroup>[];
    return LocalStatusInfo._(
      json['exists'] == true,
      (json['count'] as num?)?.toInt() ?? playback.partPaths.length,
      playback,
      groups,
    );
  }

  static _PlaybackGroup _parseGroup(Map json, {Object? fallbackPaths}) {
    List<String> strings(Object? raw) =>
        raw is List ? raw.map((value) => value.toString()).toList() : const [];
    final paths = strings(json['paths'] ?? fallbackPaths);
    return (
      path: (json['path'] as String?) ?? paths.firstOrNull ?? '',
      partPaths: paths,
      partTokens: strings(json['part_tokens']),
    );
  }

  LocalStatusInfo withoutEditionContaining(String path) {
    bool containsPath(_PlaybackGroup group) =>
        group.path == path || group.partPaths.contains(path);

    final removedPlayback = containsPath(_playback);
    final survivors = _groups.where((group) => !containsPath(group)).toList();
    if (!removedPlayback && survivors.length == _groups.length) return this;
    if (survivors.isEmpty) return const LocalStatusInfo._(false, 0, _noPlayback, []);

    // Match the server's preference for a multipart edition when choosing a fallback.
    final playback = removedPlayback
        ? survivors.firstWhere(
            (group) => group.partPaths.length > 1,
            orElse: () => survivors.first,
          )
        : _playback;
    return LocalStatusInfo._(true, survivors.length, playback, survivors);
  }
}

class FavoriteFileItem {
  const FavoriteFileItem({
    required this.path,
    required this.name,
    required this.number,
    required this.size,
  });

  final String path;
  final String name;
  final String number;
  final int size;

  factory FavoriteFileItem.fromJson(Map<String, dynamic> json) {
    return FavoriteFileItem(
      path: (json['path'] as String?) ?? '',
      name: (json['filename'] ?? json['name'] ?? '').toString(),
      number: (json['number'] as String?) ?? '',
      size: (json['size'] as num?)?.toInt() ?? 0,
    );
  }

  factory FavoriteFileItem.fromPath(String rawPath) {
    final trimmed = rawPath.trim();
    final normalized = trimmed.replaceAll('\\', '/');
    final slash = normalized.lastIndexOf('/');
    final name = slash >= 0 && slash + 1 < normalized.length
        ? normalized.substring(slash + 1)
        : trimmed;
    return FavoriteFileItem(
      path: trimmed,
      name: name,
      number: '',
      size: 0,
    );
  }
}
