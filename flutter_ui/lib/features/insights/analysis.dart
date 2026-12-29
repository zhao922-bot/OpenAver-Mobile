import 'dart:math' as math;
import '../../core/models/actress_models.dart';
import '../../core/models/insights_models.dart';

const rankKinds = [
  'actor',
  'actorGrade',
  'rate',
  'maker',
  'series',
  'director',
  'tag',
  'pair',
  'bytes',
  'actorBytes',
  'actorTime',
  'makerTime',
];
const profileKinds = ['age', 'height', 'cup', 'bust', 'waist', 'hip'];
const preferenceKinds = ['actor', 'tag', 'maker', 'series', ...profileKinds];
const mediaKinds = [
  'quality',
  'length',
  'size',
  'castType',
  'codec',
  'format',
  'subtitle',
];

const _gb = 1024 * 1024 * 1024;
const _sizeBands = [
  (from: 1, label: '< 1 GB'),
  (from: _gb, label: '1–2 GB'),
  (from: 2 * _gb, label: '2–4 GB'),
  (from: 4 * _gb, label: '4–8 GB'),
  (from: 8 * _gb, label: '≥ 8 GB'),
];

const periods = ['all', 'week', 'month', 'year', 'custom'];
const grades = [1, 2, 3, 0];
const topLimits = [10, 20, 50, 0];
const indexIssues = [
  'cover',
  'nfo',
  'original',
  'cast',
  'tags',
  'date',
  'duplicate',
  'versions',
  'probe',
];
const auditIssues = ['name', 'reviewName', 'unreadable', 'badNfo'];

class InsightOptions {
  int page = 0, minimum = 3, limit = 10;
  String rank = 'actor',
      preference = 'actor',
      media = 'castType',
      period = 'all',
      trend = 'release',
      order = 'count';
  String? maker, bucket;
  int? year;
  DateTime? start, end;
  bool weighted = false, hideSkipped = false;

  static InsightOptions restore(Map<String, Object> saved) {
    final o = InsightOptions();
    String pick(String k, List<String> values) =>
        values.firstWhere((x) => x == saved[k], orElse: () => values.first);
    int number(String k, int fallback, int max) {
      final x = saved[k];
      return x is int && x >= 0 && x <= max ? x : fallback;
    }

    String? text(String k) =>
        saved[k] is String && (saved[k] as String).isNotEmpty
        ? saved[k] as String
        : null;
    o.page = number('page', 0, 3);
    o.minimum = math.max(1, number('minimum', 3, 9999));
    if (topLimits.contains(saved['limit'])) o.limit = saved['limit'] as int;
    o.rank = pick('rank', rankKinds);
    o.order = pick('order', ['count', 'liked', 'score']);
    o.preference = pick('preference', preferenceKinds);
    final media = saved['media'];
    if (media is String && mediaKinds.contains(media)) o.media = media;
    o.trend = pick('trend', ['release', 'added']);
    o.period = pick('period', periods);
    o.start = calendarDate(saved['start']);
    o.end = calendarDate(saved['end']);
    if (o.period == 'custom' &&
        (o.start == null || o.end == null || o.start!.isAfter(o.end!))) {
      o.period = 'all';
    }
    final y = number('year', 0, 2199);
    if (y >= 1900) o.year = y;
    o.maker = text('maker');
    o.bucket = text('bucket');
    o.weighted = saved['weighted'] == true;
    o.hideSkipped = saved['hideSkipped'] == true;
    return o;
  }

  Map<String, Object> encode() => {
    'page': page,
    'minimum': minimum,
    'limit': limit,
    'rank': rank,
    'order': order,
    'preference': preference,
    'media': media,
    'trend': trend,
    'period': period,
    'weighted': weighted,
    'hideSkipped': hideSkipped,
    'maker': ?maker,
    'year': ?year,
    'bucket': ?bucket,
    if (start != null) 'start': dayKey(start!),
    if (end != null) 'end': dayKey(end!),
  };
  void clear() {
    year = null;
    maker = null;
    period = 'all';
    bucket = null;
  }

  bool get filtered =>
      year != null || maker != null || period != 'all' || bucket != null;
}

int? ageAtRelease(String? birth, String? release) {
  final b = calendarDate(birth), d = calendarDate(release);
  if (b == null || d == null) return null;
  final age =
      d.year -
      b.year -
      (d.month < b.month || (d.month == b.month && d.day < b.day) ? 1 : 0);
  return age >= 0 && age <= 110 ? age : null;
}

class Rank {
  Rank(this.label, {this.pair});
  final String label;
  final (String, String)? pair;
  final rows = <InsightsRecord>[];
  int bytes = 0, liked = 0, score = 0;
  final byGrade = [0, 0, 0, 0];
  double get rate => rows.isEmpty ? 0 : liked / rows.length;
  void add(InsightsRecord row, {bool weighted = true}) {
    rows.add(row);
    bytes += row.bytes;
    byGrade[row.grade]++;
    if (row.grade > 0) liked++;
    score += weighted ? row.weight : 1;
  }
}

typedef Sample = ({
  int valid,
  int total,
  Map<String, List<String>> people,
  Map<String, List<InsightsRecord>> films,
  Map<String, int> counts,
});

class _Period {
  _Period(InsightOptions options, DateTime now) {
    final today = DateTime(now.year, now.month, now.day);
    switch (options.period) {
      case 'week':
        first = DateTime(today.year, today.month, today.day - 6);
        last = today;
      case 'month':
        first = DateTime(today.year, today.month, today.day - 29);
        last = today;
      case 'year':
        first = DateTime(today.year, today.month - 11);
        last = today;
      case 'custom':
        first = options.start;
        last = options.end;
    }
    if (first != null) {
      final span = last!.difference(first!).inDays;
      final months =
          (last!.year - first!.year) * 12 + last!.month - first!.month;
      precision = span < 32
          ? 10
          : months <= 36
          ? 7
          : 4;
    }
  }
  DateTime? first, last;
  int precision = 4;
  bool includes(DateTime? stamp) =>
      first == null ||
      stamp != null && !stamp.isBefore(first!) && !stamp.isAfter(last!);
  String? key(DateTime? d) =>
      d == null ? null : dayKey(d).substring(0, precision);
  Map<String, int> emptyBuckets() {
    final buckets = <String, int>{};
    if (first == null) return buckets;
    for (var dt = first!; !dt.isAfter(last!);) {
      buckets[key(dt)!] = 0;
      dt = switch (precision) {
        10 => DateTime(dt.year, dt.month, dt.day + 1),
        7 => DateTime(dt.year, dt.month + 1),
        _ => DateTime(dt.year + 1),
      };
    }
    return buckets;
  }
}

/// Built from one immutable set of scoped library rows. The source axis excludes
/// its own selection, so a tap highlights a bar instead of collapsing the chart.
class InsightReport {
  InsightReport._(this.snapshot, this.options, this.now, this.inspections);
  final InsightsSnapshot snapshot;
  final InsightOptions options;
  final DateTime now;
  final Map<int, InspectedWork> inspections;
  final rows = <InsightsRecord>[];
  final years = <int, int>{};
  final buckets = <String, int>{};
  final makers = <Rank>[];
  final missing = <String, List<InsightsRecord>>{};
  final affected = <InsightsRecord>[];
  final gradeRows = {for (final g in grades) g: <InsightsRecord>[]};
  final actorGrades = {for (final g in grades) g: <String>[]};
  final _rankings = <String, List<Rank>>{};
  final _preferences = <String, List<Rank>>{};
  final _preferenceSamples = <String, int>{};
  int knownSamples(String kind) => _preferenceSamples[kind] ?? 0;
  final saved = <InsightsRecord>[];
  final _distributions = <String, Sample>{};
  final _media = <String, Map<String, List<InsightsRecord>>>{};
  final _actors = <String, Rank>{};
  final _tags = <String, Rank>{};
  late final List<Rank> actors, tags;
  final peopleWithoutPhotos = <String>[];
  final pairs = <Map>[];
  int files = 0,
      bytes = 0,
      withSize = 0,
      withLength = 0,
      thisMonth = 0,
      unknownAdded = 0;
  int makerTotal = 0, missingYear = 0, checked = 0;
  final unknownMakers = <InsightsRecord>[];
  int get makerUnknown => unknownMakers.length;
  int get makerCount => options.maker == null
      ? makers.length
      : rows.isEmpty
      ? 0
      : 1;
  double minutes = 0;

  int get liked => rows.length - gradeRows[0]!.length;
  int get favoriteActors => actors.length - actorGrades[0]!.length;
  int gradeOf(String name) => snapshot.actors[name]?.grade ?? 0;
  Rank? actor(String name) => _actors[name];
  List<Rank> get suggestions => ranking('rate')
      .where((e) => gradeOf(e.label) == 0 && e.liked >= 2 && e.rate >= .5)
      .take(6)
      .toList();

  static InsightReport build(
    InsightsSnapshot snapshot,
    InsightOptions options,
    DateTime now, {
    Set<String> skipped = const {},
    Map<int, InspectedWork> inspected = const {},
  }) {
    final r = InsightReport._(snapshot, options, now, inspected);
    final period = _Period(options, now);
    final makerCounts = <String, Rank>{};
    r.buckets.addAll(period.emptyBuckets());
    for (final row in snapshot.records) {
      if (!period.includes(row.added)) continue;
      final stamp = period.key(row.added);
      final yearMatch = options.year == null || options.year == row.year;
      final dateMatch = options.bucket == null || options.bucket == stamp;
      final makerMatch = options.maker == null || options.maker == row.maker;
      if (yearMatch && dateMatch) {
        r.makerTotal++;
        final maker = row.maker;
        if (maker != null && maker.isNotEmpty) {
          (makerCounts[maker] ??= Rank(maker)).add(row);
        } else {
          r.unknownMakers.add(row);
        }
      }
      if (!makerMatch) continue;
      if (dateMatch) {
        final year = row.year;
        if (year != null) {
          r.years[year] = (r.years[year] ?? 0) + 1;
        } else {
          r.missingYear++;
        }
      }
      if (!yearMatch) continue;
      if (stamp != null) {
        r.buckets[stamp] = (r.buckets[stamp] ?? 0) + 1;
      } else {
        r.unknownAdded++;
      }
      if (!dateMatch) continue;
      r.rows.add(row);
      r.files += row.files;
      r.bytes += row.bytes;
      if (row.bytes > 0) r.withSize++;
      if (row.minutes > 0) {
        r.minutes += row.minutes;
        r.withLength++;
      }
      if (row.added?.year == now.year && row.added?.month == now.month) {
        r.thisMonth++;
      }
      r.gradeRows[row.grade]!.add(row);
      if (row.grade > 0) r.saved.add(row);
      for (final name in row.actresses) {
        (r._actors[name] ??= Rank(name)).add(row);
      }
      for (final tag in row.tags) {
        (r._tags[tag] ??= Rank(tag)).add(row);
      }
      final checks = inspected[row.id];
      final flags = {...row.issues};
      if (checks != null) {
        r.checked++;
        if (!checks.issues.contains('unreadable')) {
          flags.remove('cover');
          if (!checks.issues.contains('badNfo')) {
            flags.removeAll(['nfo', 'original', 'tags']);
          }
        }
        flags.addAll(checks.issues);
      }
      if (options.hideSkipped) flags.removeAll(skipped);
      for (final key in flags) {
        (r.missing[key] ??= []).add(row);
      }
      if (flags.isNotEmpty) r.affected.add(row);
    }
    r.makers.addAll(makerCounts.values.toList()..sort(_byCount));
    r.actors = r._actors.values.toList()..sort(_byCount);
    r.tags = r._tags.values.toList()..sort(_byCount);
    for (final item in r.actors) {
      r.actorGrades[r.gradeOf(item.label)]!.add(item.label);
      if (snapshot.actors[item.label]?.photoUrl.isEmpty ?? true) {
        r.peopleWithoutPhotos.add(item.label);
      }
    }
    r.pairs.addAll(
      snapshot.duplicates.where(
        (pair) =>
            r._actors.containsKey(pair['name']) &&
            r._actors.containsKey(pair['other']),
      ),
    );
    return r;
  }

  static int _byCount(Rank a, Rank b) {
    final count = b.rows.length.compareTo(a.rows.length);
    return count != 0 ? count : a.label.compareTo(b.label);
  }

  static Iterable<String> _field(InsightsRecord v, String k) => switch (k) {
    'actor' ||
    'actorGrade' ||
    'rate' ||
    'actorBytes' ||
    'actorTime' => v.actresses,
    'tag' => v.tags,
    'maker' || 'makerTime' => [?v.maker],
    'series' => [?v.series],
    'director' => [?v.director],
    _ => const [],
  };

  int largeCasts = 0;
  List<Rank> ranking(String kind) => _rankings.putIfAbsent(kind, () {
    final map = <Object, Rank>{};
    if ([
      'actor',
      'actorGrade',
      'rate',
      'actorBytes',
      'actorTime',
    ].contains(kind)) {
      map.addAll(_actors);
    } else if (kind == 'tag') {
      map.addAll(_tags);
    } else {
      for (final v in rows) {
        if (kind == 'pair') {
          // Avoid quadratic allocation for compilation/anthology credits.
          if (v.actresses.length > 60) {
            largeCasts++;
            continue;
          }
          final cast = v.actresses.toList()..sort();
          for (var i = 0; i < cast.length; i++) {
            for (var j = i + 1; j < cast.length; j++) {
              final pair = (cast[i], cast[j]);
              (map[pair] ??= Rank(
                '${pair.$1} × ${pair.$2}',
                pair: pair,
              )).add(v);
            }
          }
        } else if (kind == 'bytes') {
          if (v.bytes > 0) map[v.id] = Rank('#${v.id}')..add(v);
        } else {
          for (final value in _field(v, kind)) {
            if (value.isNotEmpty) (map[value] ??= Rank(value)).add(v);
          }
        }
      }
    }
    final ranked = map.values
        .where(
          (e) => switch (kind) {
            'rate' => e.rows.length >= options.minimum,
            'actorGrade' => gradeOf(e.label) > 0,
            _ => true,
          },
        )
        .toList();
    int grade(Rank e) => gradeOf(e.label);
    ranked.sort((a, b) {
      final diff = switch (kind) {
        'rate' => b.rate.compareTo(a.rate),
        'actorGrade' => grade(a).compareTo(grade(b)),
        'actorBytes' || 'bytes' => b.bytes.compareTo(a.bytes),
        'actorTime' || 'makerTime' => 0,
        _ => switch (options.order) {
          'liked' => b.liked.compareTo(a.liked),
          'score' => b.score.compareTo(a.score),
          _ => 0,
        },
      };
      return diff != 0 ? diff : _byCount(a, b);
    });
    return ranked;
  });

  List<Rank> preference(String kind) => _preferences.putIfAbsent(kind, () {
    final groups = <String, Rank>{};
    var known = 0;
    for (final v in saved) {
      var counted = false;
      for (final name in _field(v, kind)) {
        if (name.isNotEmpty) {
          (groups[name] ??= Rank(name)).add(v, weighted: options.weighted);
          counted = true;
        }
      }
      if (counted) known++;
    }
    _preferenceSamples[kind] = known;
    return groups.values.toList()..sort(
      (a, b) =>
          a.score == b.score ? _byCount(a, b) : b.score.compareTo(a.score),
    );
  });

  Sample distribution(String kind) => _distributions.putIfAbsent(kind, () {
    final people = <String, List<String>>{},
        films = <String, List<InsightsRecord>>{},
        counts = <String, int>{};
    var valid = 0, total = 0;
    // Each age sample is a credit at release. Other attributes count one
    // saved performer each. The title ranking mode never changes either.
    void add(String? bucket, String name, InsightsRecord? row) {
      total++;
      if (bucket != null) valid++;
      final k = bucket ?? 'unknown';
      counts[k] = (counts[k] ?? 0) + 1;
      if (row != null) {
        final group = films[k] ??= [];
        if (group.isEmpty || group.last.id != row.id) group.add(row);
      } else {
        (people[k] ??= []).add(name);
      }
    }

    String? band(int? value, int step) {
      if (value == null) return null;
      final start = value ~/ step * step;
      return '$start–${start + step - 1}';
    }

    if (kind == 'age') {
      for (final v in saved) {
        for (final name in v.actresses) {
          final age = ageAtRelease(snapshot.actors[name]?.birth, v.date);
          add(band(age, 5), name, v);
        }
      }
    } else {
      for (final item in actors) {
        final name = item.label;
        final p = snapshot.actors[name];
        if (p == null || p.grade == 0) continue;
        final cup = ActressProfile.cupIndex(p.cup);
        final bucket = switch (kind) {
          'cup' => cup == null ? null : String.fromCharCode(cup),
          'height' => band(ActressProfile.centimeters(p.height, 100, 220), 5),
          'bust' => band(ActressProfile.centimeters(p.bust, 50, 150), 5),
          'waist' => band(ActressProfile.centimeters(p.waist, 40, 120), 5),
          'hip' => band(ActressProfile.centimeters(p.hip, 50, 150), 5),
          _ => null,
        };
        add(bucket, name, null);
      }
    }
    return (
      valid: valid,
      total: total,
      people: people,
      films: films,
      counts: counts,
    );
  });

  Map<String, List<InsightsRecord>> mediaGroups(String kind) =>
      _media.putIfAbsent(kind, () {
        // Use the same ordered bands for classification and display. Unknowns
        // are added last, irrespective of which record was scanned first.
        final map = <String, List<InsightsRecord>>{
          if (kind == 'castType') ...{'solo': [], 'ensemble': []},
          if (kind == 'size')
            for (final band in _sizeBands) band.label: [],
        };
        for (final v in rows) {
          final ext = inspections[v.id]?.external, sub = v.embedded;
          final value = switch (kind) {
            'quality' => v.quality,
            'codec' => v.codec,
            'format' => v.format,
            'castType' => switch (v.actresses.length) {
              0 => 'unknown',
              1 => 'solo',
              _ => 'ensemble',
            },
            'subtitle' => switch ((sub, ext)) {
              (true, true) => 'both',
              (true, _) => 'embedded',
              (_, true) => 'external',
              (false, false) => 'noSubs',
              _ => 'unchecked',
            },
            'length' => switch (v.minutes) {
              <= 0 => 'unknown',
              < 30 => '< 30',
              < 60 => '30–59',
              < 90 => '60–89',
              < 120 => '90–119',
              < 180 => '120–179',
              _ => '≥ 180',
            },
            'size' when v.bytes > 0 =>
              _sizeBands.lastWhere((band) => v.bytes >= band.from).label,
            _ => 'unknown',
          };
          (map[value.isEmpty ? 'unknown' : value] ??= []).add(v);
        }
        if (kind == 'size') map.removeWhere((_, group) => group.isEmpty);
        return map;
      });

  // Do this work in the isolate before handing calculated data back to the UI.
  void prepare() {
    switch (options.page) {
      case 0:
        mediaGroups(options.media);
      case 1:
        ranking('rate');
        if (!profileKinds.contains(options.preference)) {
          preference(options.preference);
        } else {
          distribution(options.preference);
        }
      case 2:
        ranking(options.rank);
    }
  }
}

typedef AnalysisInput = ({
  Map<String, dynamic>? response,
  InsightsSnapshot? previous,
  InsightOptions options,
  DateTime now,
  Set<String> skipped,
  Map<int, InspectedWork> inspected,
});

InsightReport computeInsights(AnalysisInput input) {
  final snapshot = input.response == null
      ? input.previous!
      : InsightsSnapshot.fromJson(input.response!, previous: input.previous);
  final options = input.options;
  if (options.year != null &&
      !snapshot.records.any((r) => r.year == options.year)) {
    options.year = null;
  }
  if (options.maker != null &&
      !snapshot.records.any((r) => r.maker == options.maker)) {
    options.maker = null;
  }
  if (options.bucket != null) {
    final period = _Period(options, input.now);
    if (!snapshot.records.any(
      (v) => period.includes(v.added) && period.key(v.added) == options.bucket,
    )) {
      options.bucket = null;
    }
  }
  // A different probe result or favorite tier is independent of the file audit.
  // Validate against the whole library, including works hidden by filters.
  final retained = input.inspected.isEmpty || input.response == null
      ? input.inspected
      : <int, InspectedWork>{
          for (final row in snapshot.records)
            if (input.inspected[row.id] case final result?
                when result.auditKey != null && result.auditKey == row.auditKey)
              row.id: result,
        };
  final report = InsightReport.build(
    snapshot,
    options,
    input.now,
    skipped: input.skipped,
    inspected: retained,
  );
  report.prepare();
  return report;
}
