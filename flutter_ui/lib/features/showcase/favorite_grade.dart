import 'package:flutter/material.dart';

import '../../core/l10n.dart';
import '../../core/api_client.dart';
import '../../core/models/video_item.dart';

const gradeKeys = ['none', 'gold', 'silver', 'bronze'];

String gradeName(AppStrings strings, int grade) => switch (grade) {
  1 => strings.gradeGold,
  2 => strings.gradeSilver,
  3 => strings.gradeBronze,
  _ => strings.gradeRemove,
};

Color gradeColor(int grade, {bool light = false}) => switch (grade) {
  2 => light ? const Color(0xff606060) : const Color(0xffd6d6d6),
  3 => light ? const Color(0xff862e13) : const Color(0xffec784b),
  _ => light ? const Color(0xff866600) : const Color(0xffffe13b),
};

VideoItem withVideoGrade(VideoItem item, int grade) => item.copyWith(
  userRating: grade,
  otherVersions: [for (final v in item.otherVersions) v.copyWith(userRating: grade)],
);

// Only for hearts drawn over gallery thumbnails. Detail controls stay opaque.
const previewHeartBackdrop = Color(0x58000000);
const previewHeartAlpha = 0.84;

Future<int?> chooseVideoGrade(
  BuildContext context, AppStrings strings, VideoItem video, {bool editGrade = false}
) async {
  if (!video.isFavorite || editGrade) {
    final choice = await chooseGrade(context, strings, current: video.userRating);
    if (choice == null || choice.grade == video.userRating) return null;
    if (choice.grade != 0) return choice.grade;
    if (!context.mounted) return null;
  }
  final confirmed = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(strings.gradeRemove),
      content: Text(strings.confirmUnfavoriteVideo),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text(strings.cancel)),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: Text(strings.confirm)),
      ],
    ),
  );
  return confirmed == true ? 0 : null;
}

Future<({bool ok, bool missing, String? error})> saveVideoGrade(
  ApiClient api, String path, int? grade,
) async {
  final resp = await api.postJson('/api/user-rating', data: {
    'file_path': path,
    'picked': (grade ?? 0) > 0,
    if (grade != null) 'tier': gradeKeys[grade],
  });
  final results = resp['results'];
  final item = resp['success'] == true && results is List
      ? results.whereType<Map>().where((row) => row['path'] == path).firstOrNull
      : null;
  return (ok: item?['ok'] == true, missing: item?['reason'] == 'not_found', error: resp['error']?.toString());
}

typedef FavoriteFilter = ({int grade, String op});

String gradeLabel(AppStrings strings, FavoriteFilter filter) {
  if (filter.grade == 0) return strings.favoritesOnly;
  final symbol = switch (filter.op) {
    'gte' => '≥',
    'lte' => '≤',
    _ => '',
  };
  return '$symbol${gradeName(strings, filter.grade)}';
}

Future<FavoriteFilter?> chooseGrade(
  BuildContext context,
  AppStrings s, {
  required int current,
  String? filterOp,
}) {
  final filter = filterOp != null;
  var op = filterOp ?? 'eq';
  final light = Theme.of(context).brightness == Brightness.light;
  return showModalBottomSheet<FavoriteFilter>(
    context: context,
    useSafeArea: true,
    showDragHandle: true,
    builder: (context) => StatefulBuilder(
      builder: (context, rebuild) => SafeArea(
        top: false,
        child: ListView(
          shrinkWrap: true,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 0, 20, 10),
              child: Text(
                filter ? s.gradeFilter : s.gradeChoose,
                style: Theme.of(context).textTheme.titleLarge,
              ),
            ),
            if (filter)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 18),
                child: Wrap(
                  spacing: 8,
                  children: [
                    for (final entry in {
                      'eq': s.gradeEq,
                      'gte': s.gradeGte,
                      'lte': s.gradeLte,
                    }.entries)
                      ChoiceChip(
                        label: Text(entry.value),
                        selected: op == entry.key,
                        onSelected: (_) => rebuild(() => op = entry.key),
                      ),
                  ],
                ),
              ),
            for (final grade in [1, 2, 3, if (filter || current != 0) 0])
              ListTile(
                leading: Icon(
                  grade == 0
                      ? (filter
                            ? Icons.favorite_rounded
                            : Icons.favorite_border_rounded)
                      : Icons.workspace_premium_rounded,
                  color: grade == 0 ? null : gradeColor(grade, light: light),
                ),
                title: Text(
                  grade == 0 && filter ? s.gradeEvery : gradeName(s, grade),
                  style: grade == 0 ? null : TextStyle(
                    color: gradeColor(grade, light: light),
                    fontWeight: FontWeight.w600,
                  ),
                ),
                trailing: current == grade
                    ? const Icon(Icons.check_rounded)
                    : null,
                onTap: () => Navigator.pop(context, (
                  grade: grade,
                  op: grade == 0 ? 'eq' : op,
                )),
              ),
            if (filter)
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 16),
                child: Text(
                  s.gradeHint,
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              ),
          ],
        ),
      ),
    ),
  );
}
