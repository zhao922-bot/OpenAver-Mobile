import 'package:flutter/foundation.dart' show compute;
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/models/insights_models.dart';
import 'package:flutter_ui/features/insights/analysis.dart';

void main() {
  test(
    'file size bands follow byte thresholds, omit empty bands and put unknown last',
    () {
      const gb = 1 << 30;
      Map<String, List<InsightsRecord>> groups(List<int> sizes) {
        final report = computeInsights((
          response: <String, dynamic>{
            'revision': 'fixture',
            'records': [
              for (var i = 0; i < sizes.length; i++)
                {'id': i + 1, 'bytes': sizes[i]},
            ],
          },
          options: InsightOptions.restore({'media': 'size'}),
          previous: null,
          inspected: <int, InspectedWork>{},
          now: DateTime(2026, 8, 6),
          skipped: <String>{},
        ));
        return report.mediaGroups('size');
      }

      final result = groups([
        0,
        8 * gb,
        2 * gb,
        1,
        4 * gb,
        gb,
        8 * gb - 1,
        gb - 1,
        4 * gb - 1,
        2 * gb - 1,
        -1,
      ]);
      expect(result.keys, [
        '< 1 GB',
        '1–2 GB',
        '2–4 GB',
        '4–8 GB',
        '≥ 8 GB',
        'unknown',
      ]);
      expect(result.values.map((rows) => rows.map((v) => v.id).toList()), [
        [4, 8],
        [6, 10],
        [3, 9],
        [5, 7],
        [2],
        [1, 11],
      ]);
      expect(groups([9 * gb, 0, gb]).keys, ['1–2 GB', '≥ 8 GB', 'unknown']);
      expect(groups([gb, 8 * gb]).keys, ['1–2 GB', '≥ 8 GB']);
      expect(groups([]), isEmpty);
    },
  );

  test('cast breakdown leads with solo and keeps unknown credits separate', () {
    expect(mediaKinds, [
      'quality',
      'length',
      'size',
      'castType',
      'codec',
      'format',
      'subtitle',
    ]);
    expect(InsightOptions().media, 'castType');
    expect(InsightOptions.restore({}).media, 'castType');
    expect(InsightOptions.restore({'media': 'removed'}).media, 'castType');
    for (final key in mediaKinds) {
      expect(InsightOptions.restore({'media': key}).media, key);
    }
    for (final includeSolo in [true, false]) {
      final report = computeInsights((
        response: <String, dynamic>{
          'revision': 'fixture',
          'records': [
            {'id': 1, 'actresses': <String>[]},
            for (var i = 2; i <= 4; i++)
              {
                'id': i,
                'actresses': ['A', 'B'],
              },
            if (includeSolo)
              {
                'id': 5,
                'actresses': ['A'],
              },
          ],
        },
        options: InsightOptions(),
        previous: null,
        inspected: <int, InspectedWork>{},
        now: DateTime(2026, 8, 6),
        skipped: <String>{},
      ));
      final groups = report.mediaGroups('castType');
      expect(groups.keys, ['solo', 'ensemble', 'unknown']);
      expect(groups['solo']!.length, includeSolo ? 1 : 0);
      expect(groups['ensemble']!.map((e) => e.id), [2, 3, 4]);
      expect(groups['unknown']!.single.id, 1);
      expect(groups.values.expand((rows) => rows).length, report.rows.length);
    }
  });

  test(
    'large collaboration ranking is isolate-safe, stable and ignores anthology-size casts',
    () async {
      final input = (
        response: <String, dynamic>{
          'revision': 'fixture',
          'records': [
            for (var i = 1; i <= 2500; i++)
              {
                'id': i,
                'grade': i % 4,
                'year': 2000 + i % 24,
                'actresses': ['A', 'B', 'Person ${i % 300}'],
                'maker': 'Studio ${i % 20}',
              },
            {
              'id': 2501,
              'actresses': [for (var i = 0; i < 62; i++) 'Artist $i'],
            },
          ],
        },
        options: InsightOptions.restore({'page': 2, 'rank': 'pair'}),
        previous: null,
        inspected: <int, InspectedWork>{},
        now: DateTime(2026, 8, 6),
        skipped: <String>{},
      );
      final report = await compute<AnalysisInput, InsightReport>(
        computeInsights,
        input,
      );
      expect(report.rows.length, 2501);
      expect(report.ranking('pair').first.pair, ('A', 'B'));
      expect(report.ranking('pair').first.rows.length, 2500);
      expect(report.largeCasts, 1);
      expect(report.makerCount, 20);
      expect(report.unknownMakers.length, 1);
      expect(report.actors.first.label, 'A');
    },
  );

  test(
    'unprobed titles stay distinct from known absence and internal plus external subtitles',
    () {
      final snapshot = InsightsSnapshot.fromJson({
        'records': [
          for (var i = 1; i <= 6; i++)
            {'id': i, if (i != 6) 'embedded': i.isEven},
        ],
      });
      final report = InsightReport.build(
        snapshot,
        InsightOptions(),
        DateTime(2026),
        inspected: {
          1: InspectedWork.fromJson({'external': false}),
          2: InspectedWork.fromJson({'external': true}),
          3: InspectedWork.fromJson({'external': true}),
          6: InspectedWork.fromJson({'external': false}),
        },
      );
      final groups = report.mediaGroups('subtitle');
      expect(groups['both']!.single.id, 2);
      expect(groups['embedded']!.single.id, 4);
      expect(groups['external']!.single.id, 3);
      expect(groups['noSubs']!.single.id, 1);
      expect(groups['unchecked']!.map((r) => r.id), [5, 6]);
    },
  );
  final data = {
    'revision': 'first',
    'records': [
      {
        'id': 1,
        'year': 2020,
        'date': '2020-06-01',
        'added': '2025-03-10',
        'maker': 'A',
        'grade': 1,
        'actresses': ['M', 'M', 'J'],
        'tags': ['X', 'X'],
        'bytes': 120,
        'minutes': 30,
        'files': 2,
        'issues': ['tags', 'nfo'],
      },
      {
        'id': 2,
        'year': 2021,
        'date': '2021-06-02',
        'added': '2025-03-03',
        'maker': 'B',
        'grade': 2,
        'actresses': ['J', 'M'],
        'tags': ['Y'],
        'bytes': 80,
        'issues': ['tags'],
      },
      {
        'id': 3,
        'year': 2021,
        'date': '2021-02-29',
        'added': '2025-03-04',
        'maker': 'A',
        'grade': 3,
        'actresses': ['M'],
        'tags': ['X'],
        'bytes': 50,
      },
      {
        'id': 4,
        'date': null,
        'grade': 0,
        'actresses': ['R'],
        'bytes': 0,
      },
    ],
    'actors': {
      'M': {'birth': '1996-06-02', 'grade': 0, 'height': '150cm'},
      'J': {'birth': '2001-03-10', 'grade': 2, 'cup': 'F', 'height': '161'},
      'R': {'grade': 1, 'height': '?'},
    },
  };
  final snap = InsightsSnapshot.fromJson(data);
  final now = DateTime(2025, 3, 10, 23);
  InsightReport report([Map<String, Object> choices = const {}]) =>
      InsightReport.build(snap, InsightOptions.restore(choices), now);

  test('cross filters use independent chart axes and distinct work IDs', () {
    final r = report({'year': 2021, 'maker': 'A'});
    expect(r.rows.map((v) => v.id), [3]);
    expect(r.years, {2020: 1, 2021: 1});
    expect(r.makers.map((e) => e.label), ['A', 'B']);
    final all = report();
    expect(all.files, 5);
    expect(all.bytes, 250);
    expect(all.actors.first.rows.length, 3);
    expect(all.tags.first.rows.length, 2);
    expect(all.missing.values.first.isNotEmpty, true);
    expect(all.affected.map((r) => r.id), [1, 2]);
  });
  test('gold/silver/bronze weights, rates and favorite suggestions', () {
    final r = report({'weighted': true, 'minimum': 3});
    final actor = r.actors.first;
    expect(actor.label, 'M');
    expect(actor.score, 6);
    expect(r.suggestions.single.label, 'M');
    expect(r.ranking('rate').single.label, 'M');
    expect(r.ranking('pair').single.rows.length, 2);
    expect(r.ranking('actorGrade').first.label, 'R');
    expect(r.preference('tag').first.score, 4);
    expect(report().preference('tag').first.score, 2);
    expect(r.ranking('actorBytes').first.bytes, 250);
  });
  test(
    'body measurements count each saved actress once and film preferences use only film grades',
    () {
      final snapshot = InsightsSnapshot.fromJson({
        'revision': 'body',
        'records': [
          {
            'id': 1,
            'grade': 2,
            'year': 2023,
            'actresses': ['A', 'D'],
          },
          {
            'id': 2,
            'grade': 3,
            'year': 2024,
            'actresses': ['A', 'A'],
          },
          {
            'id': 3,
            'grade': 0,
            'year': 2024,
            'actresses': ['B'],
          },
          {
            'id': 4,
            'grade': 1,
            'year': 2023,
            'actresses': ['C'],
          },
        ],
        'actors': {
          'A': {'grade': 1, 'bust': '88', 'waist': '60', 'hip': '89'},
          'B': {'grade': 2, 'bust': '86cm', 'waist': '65', 'hip': '90'},
          'C': {'grade': 3, 'bust': '90', 'waist': '', 'hip': '84'},
          'D': {'grade': 0, 'bust': '87'},
          'E': {'grade': 1, 'bust': '89'},
        },
      });
      InsightReport sample(bool weighted, {int? year}) => InsightReport.build(
        snapshot,
        InsightOptions()
          ..weighted = weighted
          ..year = year,
        now,
      );
      final weighted = sample(true);
      expect(
        weighted
            .preference('actor')
            .firstWhere((row) => row.label == 'A')
            .score,
        3,
      );
      for (final kind in ['age', 'height', 'cup', 'bust', 'waist', 'hip']) {
        final values = weighted.distribution(kind);
        expect(
          values.counts,
          sample(false).distribution(kind).counts,
          reason: kind,
        );
        expect(
          values.counts.values.reduce((a, b) => a + b),
          values.total,
          reason: kind,
        );
      }
      expect(weighted.distribution('bust').counts, {'85–89': 2, '90–94': 1});
      expect(weighted.distribution('bust').people['85–89'], ['A', 'B']);
      expect(weighted.distribution('waist').counts, {
        '60–64': 1,
        '65–69': 1,
        'unknown': 1,
      });
      expect(weighted.distribution('waist').valid, 2);
      expect(weighted.distribution('hip').counts, {
        '85–89': 1,
        '90–94': 1,
        '80–84': 1,
      });
      expect(sample(true, year: 2023).distribution('bust').counts, {
        '85–89': 1,
        '90–94': 1,
      });
    },
  );

  test('full valid dates, missing values and birthday boundaries', () {
    expect(ageAtRelease('1996-06-02', '2020-06-01'), 23);
    expect(ageAtRelease('1996-06-02', '2020-06-02'), 24);
    expect(ageAtRelease('1996-06-02', '2021-02-29'), null);
    expect(ageAtRelease('2000', '2021-02-01'), null);
    expect(ageAtRelease('1996-06-02', '2021-02'), null);
    expect(report().distribution('age').valid, 4);
    expect(report().distribution('age').total, 5);
    final weighted = report({'weighted': true});
    expect(
      weighted.distribution('age').counts,
      report().distribution('age').counts,
    );
    expect(weighted.distribution('height').counts, {
      '160–164': 1,
      'unknown': 1,
    });
    expect(weighted.distribution('cup').counts, {'F': 1, 'unknown': 1});
    expect(report().distribution('height').valid, 1);
    expect(report().distribution('height').total, 2);
    expect(report().distribution('cup').valid, 1);
  });
  test(
    'calendar periods include today and both inclusive custom endpoints',
    () {
      expect(report({'period': 'week'}).rows.map((e) => e.id), [1, 3]);
      expect(report({'period': 'month'}).rows.length, 3);
      expect(
        report({
          'period': 'custom',
          'start': '2025-03-03',
          'end': '2025-03-04',
        }).rows.map((e) => e.id),
        [2, 3],
      );
      expect(
        report({
          'period': 'custom',
          'start': '2025-02-29',
          'end': '2025-02-01',
        }).rows.length,
        4,
      );
      expect(report({'period': 'year'}).buckets.length, 12);
    },
  );
  test(
    'delta replaces removed works without hiding missing metadata or skipped fields',
    () {
      final next = InsightsSnapshot.fromJson({
        'changes': [
          {
            'id': 2,
            'grade': 1,
            'issues': ['tags'],
          },
        ],
        'removed': [1],
      }, previous: snap);
      expect(next.records.map((r) => r.id), [2, 3, 4]);
      expect(next.records.first.grade, 1);
      expect(next.actors['J']?.grade, 2);
      final r = InsightReport.build(
        next,
        InsightOptions.restore({'hideSkipped': true}),
        now,
        skipped: {'tags'},
      );
      expect(r.affected, isEmpty);
      expect(
        InsightOptions.restore({
          'page': -2,
          'limit': -20,
          'rank': 'xx',
          'minimum': 0,
        }).encode()['page'],
        0,
      );
    },
  );
}
