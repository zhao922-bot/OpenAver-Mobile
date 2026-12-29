import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/models/insights_models.dart';
import 'package:flutter_ui/features/insights/insights_chart_cache.dart';
import 'package:flutter_ui/features/insights/analysis.dart';

InsightReport _view(
  InsightsChartCache cache,
  InsightsSnapshot snapshot, {
  int? year,
  String? maker,
}) {
  final options = InsightOptions()
    ..year = year
    ..maker = maker;
  final key = options.encode().toString();
  final existing = cache.lookup(key);
  if (existing != null) return existing;
  final report = InsightReport.build(snapshot, options, DateTime(2026));
  cache.store(key, report);
  return report;
}

void main() {
  test('chart aggregation is reused by filter and scoped to a snapshot', () {
    final snapshot = InsightsSnapshot.fromJson({
      'records': [
        {
          'year': 2024,
          'maker': ' Studio ',
          'actresses': ['A'],
          'tags': ['Tag'],
        },
        {
          'year': 2024,
          'maker': 'Other',
          'actresses': ['A'],
        },
        {
          'year': 2023,
          'maker': 'Studio',
          'tags': ['Tag'],
        },
      ],
    });
    final cache = InsightsChartCache();
    final all = _view(cache, snapshot);
    final year = _view(cache, snapshot, year: 2024);
    final maker = _view(cache, snapshot, maker: 'Studio');
    final both = _view(cache, snapshot, year: 2024, maker: 'Studio');

    expect(all.rows.length, 3);
    expect(all.years, {2023: 1, 2024: 2});
    expect(all.makers.first.label, 'Studio');
    expect(all.makers.first.rows.length, 2);
    expect(year.rows.length, 2);
    expect(year.actors.single.rows.length, 2);
    expect(maker.rows.length, 2);
    expect(maker.tags.single.rows.length, 2);
    expect(both.rows.length, 1);
    expect(_view(cache, snapshot), same(all));
    expect(_view(cache, snapshot, year: 2024, maker: 'Studio'), same(both));

    cache.clear();
    final next = _view(cache, InsightsSnapshot.fromJson({}));
    expect(next, isNot(same(all)));
    expect(next.rows, isEmpty);
  });

  test(
    'chart aggregation cache evicts least recently used filter combinations',
    () {
      final cache = InsightsChartCache();
      final snapshot = InsightsSnapshot.fromJson({});
      final recent = _view(cache, snapshot);
      final oldest = _view(cache, snapshot, year: 2000);
      for (var year = 2001; year < 2008; year++) {
        expect(_view(cache, snapshot), same(recent));
        _view(cache, snapshot, year: year);
      }
      expect(_view(cache, snapshot, year: 2000), isNot(same(oldest)));
    },
  );
}
