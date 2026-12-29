import 'actress_models.dart';

int _n(Object? value, [int fallback = 0]) =>
    value is num && value.isFinite ? value.toInt() : fallback;
List<String> _strings(Object? raw) => raw is List
    ? raw
          .whereType<String>()
          .map((s) => s.trim())
          .where((s) => s.isNotEmpty)
          .toSet()
          .toList()
    : const [];

DateTime? calendarDate(Object? raw) {
  if (raw is! String || !RegExp(r'^\d{4}-\d\d-\d\d$').hasMatch(raw)) {
    return null;
  }
  final date = DateTime.tryParse(raw);
  if (date == null || date.toIso8601String().split('T').first != raw) {
    return null;
  }
  return date;
}

String dayKey(DateTime d) => d.toIso8601String().split('T').first;

class InsightsRecord {
  InsightsRecord.fromJson(Map json)
    : id = _n(json['id']),
      auditKey = json['auditKey'] as String?,
      year = json['year'] is int && json['year'] >= 1900 && json['year'] <= 2199
          ? json['year'] as int
          : null,
      date = json['date'] as String?,
      added = _localDate(json['added']),
      minutes = (json['minutes'] as num? ?? json['duration'] as num? ?? 0)
          .toDouble(),
      bytes = _n(json['bytes']),
      files = _n(json['files'], 1),
      versions = _n(json['versions'], 1),
      grade = _n(json['grade']).clamp(0, 3),
      actresses = _strings(json['actresses']),
      maker = (json['maker'] as String?)?.trim(),
      director = (json['director'] as String?)?.trim(),
      series = (json['series'] as String?)?.trim(),
      tags = _strings(json['tags']),
      quality = (json['quality'] as String?) ?? '',
      codec = (json['codec'] as String?) ?? '',
      format = (json['format'] as String?) ?? '',
      embedded = json['embedded'] as bool?,
      issues = _strings(json['issues']);

  final int id, bytes, files, versions, grade;
  final int? year;
  final String? date, maker, director, series, auditKey;
  final DateTime? added;
  final double minutes;
  final List<String> actresses, tags, issues;
  final String quality, codec, format;
  final bool? embedded;
  int get weight => grade == 0 ? 0 : 4 - grade;

  static DateTime? _localDate(Object? value) {
    if (value is! String ||
        value.length < 10 ||
        calendarDate(value.substring(0, 10)) == null) {
      return null;
    }
    final stamp = DateTime.tryParse(value)?.toLocal();
    return stamp == null ? null : DateTime(stamp.year, stamp.month, stamp.day);
  }
}

class InspectedWork {
  InspectedWork.fromJson(Map json)
    : auditKey = json['auditKey'] as String?,
      issues = _strings(json['issues']),
      external = json['external'] as bool?;
  final List<String> issues;
  final String? auditKey;
  final bool? external;
}

class InsightsSnapshot {
  const InsightsSnapshot({
    required this.records,
    required this.actors,
    required this.revision,
    required this.storage,
    required this.media,
    required this.duplicates,
  });
  final List<InsightsRecord> records;
  final Map<String, ActressProfile> actors;
  final String revision;
  final List<Map> storage, duplicates;
  final Map media;

  factory InsightsSnapshot.fromJson(
    Map<String, dynamic> json, {
    InsightsSnapshot? previous,
  }) {
    final List<InsightsRecord> rows;
    if (json['changes'] is List && previous != null) {
      if ((json['changes'] as List).isEmpty &&
          (json['removed'] as List? ?? const []).isEmpty) {
        rows = previous.records;
      } else {
        final byId = {for (final row in previous.records) row.id: row};
        for (final id in (json['removed'] as List? ?? const [])) {
          byId.remove(id);
        }
        for (final map in (json['changes'] as List).whereType<Map>()) {
          final row = InsightsRecord.fromJson(map);
          byId[row.id] = row;
        }
        rows = byId.values.toList();
      }
    } else {
      rows = (json['records'] as List? ?? const [])
          .whereType<Map>()
          .map(InsightsRecord.fromJson)
          .toList();
    }
    final raw = json['actors'] ?? json['actressFavorites'];
    final people = <String, ActressProfile>{};
    if (raw is Map) {
      for (final entry in raw.entries) {
        if (entry.value is! Map || entry.key is! String) continue;
        final actor = Map<String, dynamic>.from(entry.value as Map);
        final grade = _n(actor['grade'], 1).clamp(0, 3);
        final photo = actor['photoName'] ?? entry.key;
        people[entry.key as String] = ActressProfile.fromJson({
          ...actor,
          'name': entry.key,
          'grade': grade,
          'is_favorite': grade > 0,
          if (actor['hasPhoto'] == true)
            'photo_url':
                '/api/actresses/photo/${Uri.encodeComponent(photo.toString())}',
        });
      }
    }
    return InsightsSnapshot(
      revision: json['revision']?.toString() ?? '',
      actors: raw == null && previous != null && json['changes'] is List
          ? previous.actors
          : people,
      records: rows,
      storage: (json['storage'] as List? ?? const []).whereType<Map>().toList(),
      media: json['media'] as Map? ?? const {},
      duplicates:
          json['duplicates'] == null &&
              previous != null &&
              json['changes'] is List
          ? previous.duplicates
          : (json['duplicates'] as List? ?? const []).whereType<Map>().toList(),
    );
  }
}
