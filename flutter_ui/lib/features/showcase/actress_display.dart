import 'dart:math';

import 'package:flutter/material.dart';

import '../../core/actor_source_strings.dart';
import '../../core/l10n.dart';
import '../../core/models/actress_models.dart';
import 'favorite_grade.dart';

enum ActressSort {
  works,
  latest,
  alphabetical,
  random,
  age,
  height,
  cup,
  bust,
  waist,
  hip;

  String label(AppStrings s) => switch (this) {
    works => s.workCount,
    latest => s.latestWork,
    alphabetical => s.actorName,
    random => s.sortRandom,
    age => s.actressAge,
    height => s.heightLabel,
    cup => s.cupLabel,
    bust => s.profileBust,
    waist => s.profileWaist,
    hip => s.profileHip,
  };
}

typedef _SortKey = ({ActressProfile actor, int grade, String name, int? value});

class ActressDisplay {
  const ActressDisplay({
    this.sort = ActressSort.works,
    this.descending = true,
    this.seed = 0,
    this.columns,
    this.listView = false,
  });

  final ActressSort sort;
  final bool descending;
  final int seed;
  final int? columns;
  final bool listView;

  factory ActressDisplay.restore(Map<String, Object> saved) {
    final columns = saved['columns'];
    final seed = saved['seed'];
    return ActressDisplay(
      sort:
          ActressSort.values
              .where((s) => s.name == saved['sort'])
              .firstOrNull ??
          ActressSort.works,
      descending: saved['order'] != 'asc',
      columns: columns is int && columns >= 2 && columns <= 4 ? columns : null,
      seed: seed is int && seed >= 0 && seed < 1 << 31 ? seed : 0,
      listView: saved['list'] == true,
    );
  }

  Map<String, Object> encode() => {
    'sort': sort.name,
    'order': descending ? 'desc' : 'asc',
    'seed': seed,
    'list': listView,
    'columns': ?columns,
  };

  ActressDisplay reshuffled() => ActressDisplay(
    sort: ActressSort.random,
    descending: descending,
    listView: listView,
    columns: columns,
    seed: (seed + 1 + Random().nextInt((1 << 31) - 1)) & 0x7fffffff,
  );

  // A stable rank per name keeps a filtered subset in the same relative order.
  int _rank(String name) {
    var h = seed;
    for (final unit in name.codeUnits) {
      h = (h + unit) & 0xffffffff;
      h = (h + (h << 10)) & 0xffffffff;
      h ^= h >> 6;
    }
    h = (h + (h << 3)) & 0xffffffff;
    h ^= h >> 11;
    return (h + (h << 15)) & 0xffffffff;
  }

  int? _value(ActressProfile a) => switch (sort) {
    ActressSort.works => a.videoCount,
    ActressSort.latest => a.latestAddedAt?.millisecondsSinceEpoch,
    ActressSort.alphabetical => null,
    ActressSort.random => _rank(a.name),
    ActressSort.age =>
      a.age != null && a.age! > 0 && a.age! < 125 ? a.age : null,
    ActressSort.height => ActressProfile.centimeters(a.height, 100, 220),
    ActressSort.cup => ActressProfile.cupIndex(a.cup),
    ActressSort.bust => ActressProfile.centimeters(a.bust, 50, 150),
    ActressSort.waist => ActressProfile.centimeters(a.waist, 40, 120),
    ActressSort.hip => ActressProfile.centimeters(a.hip, 50, 150),
  };

  String caption(ActressProfile a, AppStrings s) {
    final count = s.videosUnit(a.videoCount);
    if (sort == ActressSort.works ||
        sort == ActressSort.alphabetical ||
        sort == ActressSort.random) {
      return count;
    }
    final v = _value(a);
    final text = v == null
        ? '—'
        : switch (sort) {
            ActressSort.cup => String.fromCharCode(v),
            ActressSort.age => s.ageInYears(v),
            ActressSort.latest => a.latestAddedAt!.toIso8601String().substring(
              0,
              10,
            ),
            ActressSort.height => '$v cm',
            _ => '${sort.label(s)} $v',
          };
    return '$text · $count';
  }

  _SortKey _key(ActressProfile a) => (
    actor: a,
    grade: a.isFavorite ? a.grade.clamp(1, 3) : 4,
    name: a.name.toLowerCase(),
    value: _value(a),
  );

  int _compare(_SortKey a, _SortKey b) {
    final tier = a.grade.compareTo(b.grade);
    if (tier != 0) return tier;
    final va = a.value, vb = b.value;
    if ((va == null) != (vb == null)) return va == null ? 1 : -1;
    final byName = a.name.compareTo(b.name);
    final primary = sort == ActressSort.alphabetical
        ? byName
        : va != null && vb != null
        ? va.compareTo(vb)
        : 0;
    if (primary != 0) {
      return descending && sort != ActressSort.random ? -primary : primary;
    }
    final count = b.actor.videoCount.compareTo(a.actor.videoCount);
    if (count != 0) return count;
    return byName != 0 ? byName : a.actor.name.compareTo(b.actor.name);
  }

  List<ActressProfile> sorted(Iterable<ActressProfile> rows) {
    // Parse localized units once per row instead of for each comparison.
    final keys = rows.map(_key).toList()..sort(_compare);
    return [for (final key in keys) key.actor];
  }

  void insertSorted(List<ActressProfile> rows, ActressProfile actor) {
    // One late lookup or grade change must not re-sort the entire wall.
    final key = _key(actor);
    int lo = 0, hi = rows.length;
    while (lo < hi) {
      final mid = (lo + hi) >> 1;
      if (_compare(_key(rows[mid]), key) < 0) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    rows.insert(lo, actor);
  }
}

class ActressDisplayPage extends StatefulWidget {
  const ActressDisplayPage({
    super.key,
    required this.initial,
    required this.strings,
    required this.favoritesOnly,
  });
  final ActressDisplay initial;
  final AppStrings strings;
  final bool favoritesOnly;

  @override
  State<ActressDisplayPage> createState() => _ActressDisplayPageState();
}

class _ActressDisplayPageState extends State<ActressDisplayPage> {
  late ActressSort sort = widget.initial.sort;
  late bool descending = widget.initial.descending;
  late int seed = widget.initial.seed;
  late int? columns = widget.initial.columns;
  late bool listView = widget.initial.listView;

  ActressDisplay get settings => ActressDisplay(
    sort: sort,
    descending: descending,
    seed: seed,
    columns: columns,
    listView: listView,
  );

  Widget _sortChoices(AppStrings s) => LayoutBuilder(
    builder: (context, constraints) {
      final scale = MediaQuery.textScalerOf(context).scale(14) / 14;
      final columns = constraints.maxWidth / scale;
      final general = columns >= (s.locale.startsWith('zh') ? 310 : 510)
          ? 4
          : 2;
      final metrics = columns >= 235 ? 3 : 2;
      Widget group(Iterable<ActressSort> keys, int across) => Wrap(
        spacing: 8,
        runSpacing: 4,
        children: [
          for (final key in keys)
            SizedBox(
              width: (constraints.maxWidth - 8 * (across - 1)) / across,
              child: ChoiceChip(
                key: ValueKey('actress-sort-${key.name}'),
                labelPadding: const EdgeInsets.symmetric(horizontal: 4),
                padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
                label: SizedBox(
                  width: double.infinity,
                  child: Text(key.label(s), textAlign: TextAlign.center),
                ),
                selected: key == sort,
                showCheckmark: false,
                onSelected: (_) {
                  if (sort == key) return;
                  setState(() {
                    sort = key;
                    if (sort == ActressSort.random && seed == 0) {
                      seed = settings.reshuffled().seed;
                    }
                    if (sort == ActressSort.alphabetical) descending = false;
                  });
                },
              ),
            ),
        ],
      );
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          group(ActressSort.values.take(4), general),
          const SizedBox(height: 4),
          group(ActressSort.values.skip(4), metrics),
        ],
      );
    },
  );

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final light = theme.brightness == Brightness.light;
    final heading = theme.textTheme.titleSmall?.copyWith(
      fontWeight: FontWeight.w700,
    );
    final small = theme.textTheme.bodySmall?.copyWith(
      color: colors.onSurfaceVariant,
      height: 1.5,
    );
    final grades = [1, 2, 3, if (!widget.favoritesOnly) 0];
    return Scaffold(
      appBar: AppBar(title: Text(s.actressDisplay)),
      body: SafeArea(
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(20, 8, 20, 32),
              children: [
                DecoratedBox(
                  decoration: BoxDecoration(
                    color: colors.surfaceContainerHigh,
                    borderRadius: BorderRadius.circular(16),
                  ),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      vertical: 16,
                      horizontal: 12,
                    ),
                    child: Wrap(
                      alignment: WrapAlignment.center,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      spacing: 6,
                      runSpacing: 8,
                      children: [
                        for (final grade in grades) ...[
                          if (grade != 1)
                            Icon(
                              Icons.chevron_right_rounded,
                              size: 16,
                              color: colors.outline,
                            ),
                          Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              if (grade != 0)
                                Icon(
                                  Icons.workspace_premium_rounded,
                                  color: gradeColor(grade, light: light),
                                  size: 18,
                                ),
                              const SizedBox(width: 2),
                              Text(
                                grade == 0 ? s.unstarred : gradeName(s, grade),
                                style: theme.textTheme.labelLarge?.copyWith(
                                  color: grade == 0
                                      ? null
                                      : gradeColor(grade, light: light),
                                ),
                              ),
                            ],
                          ),
                        ],
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 22),
                Text(s.sortWithinGrade, style: heading),
                const SizedBox(height: 10),
                _sortChoices(s),
                const SizedBox(height: 14),
                if (sort == ActressSort.random)
                  OutlinedButton.icon(
                    onPressed: () =>
                        setState(() => seed = settings.reshuffled().seed),
                    icon: const Icon(Icons.shuffle_rounded),
                    label: Text(s.reshuffle),
                  )
                else ...[
                  SegmentedButton<bool>(
                    showSelectedIcon: false,
                    segments: [
                      ButtonSegment(
                        value: true,
                        icon: const Icon(Icons.south_rounded, size: 16),
                        label: Text(s.sortDesc),
                      ),
                      ButtonSegment(
                        value: false,
                        icon: const Icon(Icons.north_rounded, size: 16),
                        label: Text(s.sortAsc),
                      ),
                    ],
                    selected: {descending},
                    onSelectionChanged: (v) =>
                        setState(() => descending = v.first),
                  ),
                  const SizedBox(height: 10),
                  Text(s.unknownLast, style: small),
                ],
                const Divider(height: 36),
                Text(s.viewMode, style: heading),
                const SizedBox(height: 10),
                SegmentedButton<bool>(
                  showSelectedIcon: false,
                  segments: [
                    ButtonSegment(
                      value: false,
                      icon: const Icon(Icons.grid_view_rounded, size: 17),
                      label: Text(s.viewGrid),
                    ),
                    ButtonSegment(
                      value: true,
                      icon: const Icon(Icons.view_list_rounded, size: 18),
                      label: Text(s.viewList),
                    ),
                  ],
                  selected: {listView},
                  onSelectionChanged: (v) => setState(() => listView = v.first),
                ),
                if (!listView) ...[
                  const SizedBox(height: 18),
                  Text(s.columnsPerRow, style: heading),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 4,
                    children: [
                      for (final n in <int?>[null, 2, 3, 4])
                        ChoiceChip(
                          selected: columns == n,
                          showCheckmark: false,
                          label: Text(
                            n == null ? s.autoLabel : s.columnsCount(n),
                          ),
                          onSelected: (_) => setState(() => columns = n),
                        ),
                    ],
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
      bottomNavigationBar: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 8, 20, 14),
          child: FilledButton(
            onPressed: () => Navigator.pop(context, settings),
            child: Text(s.apply),
          ),
        ),
      ),
    );
  }
}

Future<bool?> chooseFeaturedType(
  BuildContext context,
  AppStrings s, {
  bool? current,
}) => showModalBottomSheet<bool>(
  context: context,
  useSafeArea: true,
  showDragHandle: true,
  builder: (ctx) => SafeArea(
    top: false,
    child: ListView(
      shrinkWrap: true,
      padding: const EdgeInsets.fromLTRB(10, 0, 10, 14),
      children: [
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
          child: Text(
            s.favoritesOnly,
            style: Theme.of(ctx).textTheme.titleLarge,
          ),
        ),
        for (final actors in [false, true])
          ListTile(
            key: Key(actors ? 'featured-actresses' : 'featured-videos'),
            selected: current == actors,
            leading: Icon(
              actors ? Icons.people_alt_outlined : Icons.movie_outlined,
            ),
            title: Text(actors ? s.featuredActresses : s.featuredVideos),
            trailing: current == actors
                ? const Icon(Icons.check_rounded)
                : null,
            onTap: () => Navigator.pop(ctx, actors),
          ),
      ],
    ),
  ),
);
