import 'package:flutter/foundation.dart' show compute;
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/models/insights_models.dart';
import 'package:flutter_ui/features/insights/analysis.dart';

void main() {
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
  test('full valid dates, missing values and birthday boundaries', () {
    expect(ageAtRelease('1996-06-02', '2020-06-01'), 23);
    expect(ageAtRelease('1996-06-02', '2020-06-02'), 24);
    expect(ageAtRelease('1996-06-02', '2021-02-29'), null);
    expect(ageAtRelease('2000', '2021-02-01'), null);
    expect(ageAtRelease('1996-06-02', '2021-02'), null);
    expect(report().distribution('age').valid, 4);
    expect(report().distribution('age').total, 5);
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
