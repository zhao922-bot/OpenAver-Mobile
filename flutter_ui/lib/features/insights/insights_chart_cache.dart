import 'analysis.dart';

/// Keep recent views together until the library or file inspection changes.
/// An isolate result can own a complete copy of the catalog, so use fewer
/// entries on large libraries and never retain a large collaboration matrix.
class InsightsChartCache {
  final _items = <String, InsightReport>{};

  InsightReport? lookup(String key) {
    final hit = _items.remove(key);
    if (hit != null) _items[key] = hit;
    return hit;
  }

  void store(String key, InsightReport report) {
    final count = report.snapshot.records.length;
    if (count > 300 &&
        report.options.page == 2 &&
        report.options.rank == 'pair') {
      return;
    }
    final capacity = count > 5000
        ? 1
        : count > 1500
        ? 2
        : 4;
    _items.remove(key);
    _items[key] = report;
    while (_items.length > capacity) {
      _items.remove(_items.keys.first);
    }
  }

  void clear() => _items.clear();
}
