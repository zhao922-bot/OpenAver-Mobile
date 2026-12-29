import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app_providers.dart';
import 'native_bridge.dart';

enum ChoiceGroup { browse, actressDisplay, backfill, rescrape, tags, originals, photos, insights }

final uiChoicesProvider = Provider<UiChoices>((ref) {
  final raw = ref.watch(bootstrapProvider.select((b) => b.uiChoices));
  return UiChoices(raw);
});

/// Loaded with bootstrap, so the first library request uses the saved filters.
/// Save only display controls and source IDs. No queries, files or task arguments.
class UiChoices {
  final _values = <String, Map<String, Object>>{};

  UiChoices(String raw) {
    if (raw.isEmpty || raw.length > 8192) return;
    try {
      final data = jsonDecode(raw);
      if (data is! Map) return;
      for (final group in ChoiceGroup.values) {
        final row = data[group.name];
        if (row is! Map) continue;
        _values[group.name] = {
          for (final entry in row.entries)
            if (entry.key is String && _scalar(entry.value))
              entry.key as String: entry.value as Object,
        };
      }
    } on FormatException {
      // A damaged preferences entry must not prevent startup.
    }
  }

  static bool _scalar(Object? value) =>
      value is bool || value is int || (value is String && value.length <= 128);

  bool has(ChoiceGroup group) => _values.containsKey(group.name);

  Map<String, Object> read(ChoiceGroup group) =>
      Map.unmodifiable(_values[group.name] ?? const <String, Object>{});

  String? source(ChoiceGroup group) {
    final value = read(group)['source'];
    return value is String ? value : null;
  }

  void setSource(ChoiceGroup group, String source) =>
      save(group, {'source': source});

  void save(ChoiceGroup group, Map<String, Object> values) {
    _values[group.name] = {
      for (final entry in values.entries)
        if (_scalar(entry.value)) entry.key: entry.value,
    };
    unawaited(NativeBridge.instance.saveUiChoices(jsonEncode(_values)));
  }
}
