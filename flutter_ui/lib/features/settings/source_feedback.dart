import '../../core/l10n.dart';

String localTestTime(DateTime time) =>
    time.toLocal().toString().split('.').first;

String? localUnixTime(Object? value) {
  if (value is! num ||
      !value.isFinite ||
      value <= 0 ||
      value >= 8640000000000) {
    return null;
  }
  return localTestTime(
    DateTime.fromMillisecondsSinceEpoch((value * 1000).toInt()),
  );
}

class SourceFeedback {
  SourceFeedback.fromRow(Map row)
    : state = row['state']?.toString() ?? '',
      reason = row['reason']?.toString() ?? '',
      status = int.tryParse('${row['status']}'),
      lastDetail = localUnixTime(row['last_detail_at']),
      lastImage = localUnixTime(row['last_image_at']);

  final String state;
  final String reason;
  final int? status;
  final String? lastDetail;
  final String? lastImage;

  String summary(AppStrings strings) {
    final label = switch (state) {
      'ok' => strings.apiVerified,
      'reachable' => strings.siteReachable,
      'unverified' => strings.responseUnverified,
      'skipped' => switch (reason) {
        'mobile_verifier' || 'windows_verifier' => strings.manualNotTested,
        'self_hosted' => strings.metatubeSeparateTest,
        'custom_use_verify' => strings.customSeparateTest,
        _ => strings.sourceNotTested,
      },
      'blocked' => strings.sourceBlocked,
      'unreachable' => strings.sourceUnreachable,
      _ => strings.probeFailed,
    };
    return [
      label,
      if (status != null && state != 'skipped') 'HTTP $status',
      if (state == 'blocked' || state == 'unreachable')
        ?strings.sourceErrorReason(reason),
    ].join(' · ');
  }

  static Map<String, SourceFeedback> parse(Object? rows, List<String> ids) {
    final mapped = <String, SourceFeedback>{};
    void add(Object? id, Object? row) {
      if (id is String && ids.contains(id) && row is Map) {
        mapped[id] = SourceFeedback.fromRow(row);
      }
    }

    if (rows is Map) {
      rows.forEach(add);
    } else if (rows is List) {
      for (final row in rows.whereType<Map>()) {
        add(row['id'] ?? row['source'], row);
      }
    }
    return mapped;
  }
}

/// Preserve the local draft order and toggles while refreshing provider data.
List<Map<String, dynamic>> mergeConnectedSources(
  List<Map<String, dynamic>> draft,
  List<Map<String, dynamic>> refreshed,
) {
  String idOf(Map row) => (row['id'] ?? '').toString().trim();
  final remaining = {
    for (final row in refreshed)
      if (idOf(row).isNotEmpty) idOf(row): row,
  };
  final merged = <Map<String, dynamic>>[];
  final seen = <String>{};
  for (final existing in draft) {
    final id = idOf(existing);
    if (id.isEmpty || !seen.add(id)) continue;
    final fresh = remaining.remove(id);
    if (fresh == null && existing['type'] == 'metatube') continue;
    merged.add({
      ...(fresh ?? existing),
      'enabled': existing['enabled'] == true,
      'order': merged.length,
    });
  }
  for (final row in remaining.values) {
    merged.add({...row, 'order': merged.length});
  }
  return merged;
}
