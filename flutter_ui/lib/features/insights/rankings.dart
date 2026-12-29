part of 'insights_page.dart';

extension _Rankings on _InsightsPageState {
  Widget seeRanks(String kind) => TextButton(
    onPressed: () => change(() {
      o.rank = kind;
      o.page = 2;
      o.order = 'count';
    }, top: true),
    child: Text(t('more')),
  );

  Future<void> openPerson(String name) async {
    final profile =
        r.snapshot.actors[name] ?? ActressProfile.fromJson({'name': name});
    final works = r.actor(name)?.rows ?? [];
    final actor = profile.copyWith(videoCount: works.length);
    var changed = false;
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (_) => ActressDetailPage(
          actresses: [actor],
          initialIndex: 0,
          onActressUpdated: (p) {
            if (p.grade != profile.grade || p.photoUrl != profile.photoUrl) {
              changed = true;
            }
          },
          onViewVideos: (n) {
            if (mounted) browse(works, n, actor: n);
          },
        ),
      ),
    );
    if (!mounted) return;
    if (changed) {
      ref.read(libraryRevisionProvider.notifier).bump();
    } else {
      _load();
    }
  }

  Widget portrait(String name, int i) {
    final actor = r.snapshot.actors[name];
    final url = actor?.photoUrl ?? '';
    return Tooltip(
      message: t('profile'),
      child: InkResponse(
        onTap: () => openPerson(name),
        child: Stack(
          clipBehavior: Clip.none,
          children: [
            CircleAvatar(
              radius: 19,
              backgroundColor: p.surfaceHigh,
              child: url.isEmpty
                  ? (i < 0
                        ? Icon(Icons.person_outline_rounded, color: p.textMuted)
                        : Text(
                            '${i + 1}',
                            style: TextStyle(
                              fontSize: 13,
                              color: p.textSecondary,
                            ),
                          ))
                  : ClipOval(
                      child: OpenAverNetworkImage(
                        api: ref.read(apiClientProvider),
                        url: url,
                        alignment: actor!.focalAlignment,
                        width: 38,
                        height: 38,
                        targetDecodeWidth: 112,
                        errorIcon: Icons.person_rounded,
                      ),
                    ),
            ),
            if (actor != null && actor.grade > 0)
              Positioned(
                bottom: -3,
                right: -2,
                child: CircleAvatar(
                  backgroundColor: p.surface,
                  radius: 9,
                  child: Icon(
                    Icons.favorite_rounded,
                    size: 14,
                    semanticLabel: gradeName(s, actor.grade),
                    color: gradeColor(
                      actor.grade,
                      light: p.brightness == Brightness.light,
                    ),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  void people(List<String> names, String title) {
    showModalBottomSheet<void>(
      context: context,
      useSafeArea: true,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        top: false,
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(ctx).height * .72,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                '$title (${names.length})',
                style: Theme.of(ctx).textTheme.titleMedium,
              ),
              Flexible(
                child: ListView.builder(
                  shrinkWrap: true,
                  itemCount: names.length,
                  itemBuilder: (_, i) {
                    final name = names[i], items = r.actor(name)?.rows ?? [];
                    return ListTile(
                      leading: portrait(name, -1),
                      title: Text(name),
                      subtitle: Text(s.videosUnit(items.length)),
                      onTap: () {
                        Navigator.pop(ctx);
                        openPerson(name);
                      },
                      trailing: IconButton(
                        tooltip: t('view'),
                        icon: const Icon(Icons.video_library_outlined),
                        onPressed: () {
                          Navigator.pop(ctx);
                          browse(items, name, actor: name);
                        },
                      ),
                    );
                  },
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  num amount(Rank e, String kind, {bool pref = false}) {
    if (pref) return e.score;
    return switch (kind) {
      'actorBytes' || 'bytes' => e.bytes,
      'rate' => e.rate,
      'actorGrade' => e.rows.length,
      _ => switch (o.page == 2 ? o.order : 'count') {
        'liked' => e.liked,
        'score' => e.score,
        _ => e.rows.length,
      },
    };
  }

  Widget rankLine(
    Rank e,
    String kind,
    int i,
    num maxValue, {
    bool pref = false,
    String? name,
  }) {
    final actor = ['actor', 'actorGrade', 'actorBytes', 'rate'].contains(kind);
    final value = amount(e, kind, pref: pref);
    final saved = pref ? e.rows.length : e.liked;
    final caption = switch (kind) {
      'actorBytes' || 'bytes' => prettyBytes(e.bytes),
      'rate' => _withShare(
        saved,
        e.rows.length,
        label: '$saved / ${e.rows.length}',
      ),
      _ =>
        pref && o.weighted ||
                !pref &&
                    o.page == 2 &&
                    o.order == 'score' &&
                    kind != 'actorGrade'
            ? '${s.scoreUnit(value)} (${s.videosUnit(e.rows.length)})'
            : !pref && o.page == 2 && o.order == 'liked' && kind != 'actorGrade'
            ? '$saved / ${e.rows.length}'
            : s.videosUnit(e.rows.length),
    };
    final note = kind == 'actorGrade'
        ? gradeName(s, r.gradeOf(e.label))
        : pref || kind == 'rate' || kind == 'bytes' || o.page == 0
        ? null
        : _withShare(saved, e.rows.length, label: s.favoriteTotal(saved));
    final label = name ?? e.label;
    return meter(
      label,
      caption,
      maxValue > 0 ? value / maxValue : 0,
      () => browse(
        e.rows,
        label,
        actor: actor ? e.label : null,
        tag: kind == 'tag' ? label : null,
      ),
      leading: actor
          ? portrait(e.label, i)
          : SizedBox(
              width: 28,
              child: FittedBox(
                fit: BoxFit.scaleDown,
                child: Text(
                  '${i + 1}'.padLeft(2, '0'),
                  style: TextStyle(
                    color: p.textMuted,
                    fontWeight: FontWeight.w600,
                    fontSize: 13,
                  ),
                ),
              ),
            ),
      note: note,
    );
  }

  Widget _minimum() => picker('${t("min")} ${o.minimum}', () async {
    final choice = await choose(t('min'), {
      for (final k in [1, 2, 3, 5, 8, 10, 15, 20, 30, 50]) k: s.videosUnit(k),
    }, o.minimum);
    if (choice != null && mounted) change(() => o.minimum = choice);
  });

  List<Widget> rankings() {
    final kind = o.rank, list = r.ranking(kind);
    final length = o.limit == 0 ? list.length : math.min(list.length, o.limit);
    final time = kind.endsWith('Time');
    final order = [
      'actor',
      'maker',
      'tag',
      'director',
      'series',
      'pair',
    ].contains(kind);
    final maxValue = list
        .take(length)
        .fold<num>(0, (m, e) => math.max(m, amount(e, kind)));
    final head = card(
      children: [
        picker(
          t(kind),
          () => selectKey(t('ranks'), rankKinds, kind, (v) => o.rank = v),
          key: const Key('rank-mode'),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 7,
          runSpacing: 7,
          children: [
            if (order)
              picker(
                t(o.order),
                () => selectKey(
                  t('ranks'),
                  ['count', 'liked', 'score'],
                  o.order,
                  (v) => o.order = v,
                ),
              ),
            if (kind == 'rate') _minimum(),
            picker(o.limit == 0 ? t('allRank') : 'Top ${o.limit}', () async {
              final n = await choose(t('limit'), {
                for (final n in topLimits) n: n == 0 ? t('allRank') : 'Top $n',
              }, o.limit);
              if (n != null && mounted) change(() => o.limit = n);
            }),
          ],
        ),
        if (order && o.order == 'score') hint(t('weight')),
        if (kind == 'actorBytes') hint(t('spaceNote')),
        if (kind == 'pair' && r.largeCasts > 0)
          hint('${t("castLimit")} · ${r.largeCasts}'),
        if (length == 0) hint(t('noData')),
      ],
    );
    return [
      head,
      if (time)
        _timeline(list.take(length).toList())
      else if (kind == 'bytes' && length > 0) ...[
        for (var i = 0; i < length; i += 20)
          Builder(
            builder: (_) => _SizeBlock(
              key: ValueKey((r.snapshot.revision, i, list[i].label)),
              state: this,
              items: list.skip(i).take(math.min(20, length - i)).toList(),
              start: i,
              maxValue: maxValue,
            ),
          ),
      ] else ...[
        for (var start = 0; start < length; start += 10)
          Builder(
            builder: (_) => card(
              children: [
                for (var i = start; i < math.min(start + 10, length); i++)
                  rankLine(list[i], kind, i, maxValue),
              ],
            ),
          ),
      ],
    ];
  }

  Widget _timeline(List<Rank> list) {
    final years = r.rows.map((v) => v.year).whereType<int>().toSet().toList()
      ..sort();
    if (years.isEmpty || list.isEmpty) return hint(t('noData'));
    return _Timeline(
      key: ValueKey((o.rank, years.last)),
      state: this,
      list: list,
      years: years,
    );
  }

  List<Widget> favorites() {
    final saved = r.saved;
    String label(int grade) =>
        grade == 0 ? t('unstarred') : gradeName(s, grade);
    Color tint(int grade) => grade == 0
        ? p.textMuted
        : gradeColor(grade, light: p.brightness == Brightness.light);
    final suggestions = r.suggestions;
    return [
      summary(
        t('filmGrades'),
        r.liked,
        r.rows.length,
        saved.isEmpty ? null : () => browse(saved, t('filmGrades')),
      ),
      card(
        children: [
          Row(
            children: [
              Expanded(
                flex: 4,
                child: Text(
                  t('favorites'),
                  style: const TextStyle(fontWeight: FontWeight.bold),
                ),
              ),
              Expanded(flex: 3, child: Center(child: Text(s.insightsVideos))),
              Expanded(flex: 3, child: Center(child: Text(t('actor')))),
            ],
          ),
          const Divider(),
          for (final g in grades)
            Row(
              children: [
                Expanded(
                  flex: 4,
                  child: Row(
                    children: [
                      Icon(
                        g == 0
                            ? Icons.favorite_border_rounded
                            : Icons.workspace_premium_rounded,
                        size: 18,
                        color: tint(g),
                      ),
                      const SizedBox(width: 5),
                      Expanded(
                        child: Text(
                          label(g),
                          style: g == 0
                              ? null
                              : TextStyle(
                                  color: tint(g),
                                  fontWeight: FontWeight.w600,
                                ),
                        ),
                      ),
                    ],
                  ),
                ),
                Expanded(
                  flex: 3,
                  child: _countButton(
                    r.gradeRows[g]!.length,
                    r.rows.length,
                    () => browse(r.gradeRows[g]!, label(g)),
                  ),
                ),
                Expanded(
                  flex: 3,
                  child: _countButton(
                    r.actorGrades[g]!.length,
                    r.actors.length,
                    () => people(r.actorGrades[g]!, label(g)),
                  ),
                ),
              ],
            ),
        ],
      ),
      _preferences(),
      card(
        title: t('suggest'),
        action: _minimum(),
        children: [
          hint(t('suggestHint')),
          if (suggestions.isEmpty) hint(t('noData')),
          for (final (i, e) in suggestions.indexed) rankLine(e, 'rate', i, 1),
        ],
      ),
    ];
  }

  Widget _countButton(int count, int total, VoidCallback tap) => TextButton(
    onPressed: count == 0 ? null : tap,
    child: Column(
      children: [
        Text(
          '$count',
          style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 17),
        ),
        Text(
          percent(count, total),
          style: TextStyle(fontSize: 11, color: p.textSecondary),
        ),
      ],
    ),
  );

  Widget _preferences() {
    final kind = o.preference;
    final numeric = profileKinds.contains(kind);
    final distribution = numeric ? r.distribution(kind) : null;
    final list = numeric ? <Rank>[] : r.preference(kind);
    final counts = distribution?.counts ?? const <String, int>{};
    final options = counts.keys.toList();
    int order(String key) => key == 'unknown'
        ? 9999
        : int.tryParse(key.split('–').first) ?? key.codeUnitAt(0);
    options.sort((a, b) => order(a).compareTo(order(b)));
    String band(String key) => s.profileBand(kind, key);
    final maximum = counts.values.fold(1, math.max);
    final known = r.knownSamples(kind);
    return card(
      title: t('preferences'),
      action: picker(
        t(kind),
        () => selectKey(
          t('preferences'),
          preferenceKinds,
          kind,
          (v) => o.preference = v,
        ),
        key: const Key('preference-mode'),
      ),
      children: [
        if (distribution != null) ...[
          hint(t(kind == 'age' ? 'sampleAge' : 'sampleActors')),
          hint('${t("valid")}  ${distribution.valid} / ${distribution.total}'),
          for (final key in options)
            meter(
              band(key),
              s.sampleCount(counts[key]!, credits: kind == 'age'),
              counts[key]! / maximum,
              () {
                if (kind == 'age') {
                  browse(distribution.films[key]!, '${t(kind)} ${band(key)}');
                } else {
                  people(distribution.people[key]!, '${t(kind)} ${band(key)}');
                }
              },
            ),
          if (options.isEmpty) hint(t('noData')),
        ] else ...[
          Wrap(
            spacing: 8,
            children: [
              for (final weight in [false, true])
                ChoiceChip(
                  label: Text(t(weight ? 'score' : 'liked')),
                  selected: weight == o.weighted,
                  onSelected: (_) => change(() => o.weighted = weight),
                ),
            ],
          ),
          if (o.weighted) hint(t('weight')),
          hint(t('sampleWorks')),
          hint('${t("valid")}  $known / ${r.liked}'),
          for (final (i, e) in list.take(10).indexed)
            rankLine(e, kind, i, list.first.score, pref: true),
          if (list.isEmpty) hint(t('noData')),
        ],
      ],
    );
  }
}

/// Pages of years keep the leading name column fixed on small displays.
class _Timeline extends StatefulWidget {
  const _Timeline({
    super.key,
    required this.state,
    required this.list,
    required this.years,
  });
  final _InsightsPageState state;
  final List<Rank> list;
  final List<int> years;
  @override
  State<_Timeline> createState() => _TimelineState();
}

class _TimelineState extends State<_Timeline> {
  int _back = 0, _page = 0;
  static const rows = 12;
  @override
  Widget build(BuildContext context) {
    final view = widget.state, years = widget.years, all = widget.list;
    final pages = (all.length / rows).ceil();
    final page = math.min(_page, pages - 1);
    final list = all.skip(page * rows).take(rows);
    final maxValue = all.first.rows.length;
    return view.card(
      children: [
        view.hint(view.t('timeline')),
        LayoutBuilder(
          builder: (context, box) {
            final count = math.min(
              years.length,
              ((box.maxWidth - 90) / 48).floor().clamp(2, 9),
            );
            final offset = math.min(_back, years.length - count);
            final active = years
                .skip(years.length - count - offset)
                .take(count);
            final label = (box.maxWidth - count * 48).clamp(70.0, 175.0);
            void older() => setState(
              () => _back = math.min(years.length - count, offset + count),
            );
            void newer() => setState(() => _back = math.max(0, offset - count));
            return GestureDetector(
              onHorizontalDragEnd: (d) {
                if ((d.primaryVelocity ?? 0) > 100) older();
                if ((d.primaryVelocity ?? 0) < -100) newer();
              },
              child: Column(
                children: [
                  if (count < years.length)
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        IconButton(
                          tooltip: view.s.prevPage,
                          icon: const Icon(Icons.arrow_back_rounded),
                          onPressed: offset < years.length - count
                              ? older
                              : null,
                        ),
                        Expanded(
                          child: FittedBox(
                            fit: BoxFit.scaleDown,
                            child: Text('${active.first} – ${active.last}'),
                          ),
                        ),
                        IconButton(
                          tooltip: view.s.nextPage,
                          icon: const Icon(Icons.arrow_forward_rounded),
                          onPressed: offset > 0 ? newer : null,
                        ),
                      ],
                    ),
                  Row(
                    children: [
                      SizedBox(width: label),
                      for (final y in active)
                        Expanded(
                          child: Padding(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 3,
                              vertical: 8,
                            ),
                            child: FittedBox(
                              fit: BoxFit.scaleDown,
                              child: Text(
                                '$y',
                                style: const TextStyle(fontSize: 12),
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                  for (final e in list)
                    Row(
                      children: [
                        SizedBox(
                          width: label,
                          child: InkWell(
                            onTap: () => view.browse(e.rows, e.label),
                            child: Padding(
                              padding: const EdgeInsets.symmetric(vertical: 10),
                              child: Text(
                                e.label,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 12),
                              ),
                            ),
                          ),
                        ),
                        for (final y in active)
                          Expanded(
                            child: Builder(
                              builder: (_) {
                                final group = e.rows
                                    .where((v) => v.year == y)
                                    .toList();
                                final color = group.isEmpty
                                    ? view.p.surfaceHigh
                                    : Color.lerp(
                                        view.p.surfaceHigh,
                                        view.p.accent,
                                        .24 +
                                            .76 *
                                                math.sqrt(
                                                  group.length / maxValue,
                                                ),
                                      )!;
                                return Padding(
                                  padding: const EdgeInsets.all(2),
                                  child: Material(
                                    color: color,
                                    borderRadius: BorderRadius.circular(7),
                                    child: InkWell(
                                      borderRadius: BorderRadius.circular(7),
                                      onTap: group.isEmpty
                                          ? null
                                          : () => view.browse(
                                              group,
                                              '${e.label} ($y)',
                                            ),
                                      child: SizedBox(
                                        height: 40,
                                        child: Center(
                                          child: Text(
                                            group.isEmpty
                                                ? '–'
                                                : '${group.length}',
                                            semanticsLabel:
                                                '${e.label} $y (${view.s.videosUnit(group.length)})',
                                            style: TextStyle(
                                              color:
                                                  ThemeData.estimateBrightnessForColor(
                                                        color,
                                                      ) ==
                                                      Brightness.dark
                                                  ? Colors.white
                                                  : Colors.black,
                                              fontWeight: FontWeight.bold,
                                              fontSize: 12,
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                );
                              },
                            ),
                          ),
                      ],
                    ),
                  if (pages > 1)
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        IconButton(
                          tooltip: view.s.prevPage,
                          onPressed: page > 0
                              ? () => setState(() => _page = page - 1)
                              : null,
                          icon: const Icon(Icons.chevron_left_rounded),
                        ),
                        Expanded(
                          child: FittedBox(
                            fit: BoxFit.scaleDown,
                            child: Text('${page + 1} / $pages'),
                          ),
                        ),
                        IconButton(
                          tooltip: view.s.nextPage,
                          onPressed: page < pages - 1
                              ? () => setState(() => _page = page + 1)
                              : null,
                          icon: const Icon(Icons.chevron_right_rounded),
                        ),
                      ],
                    ),
                ],
              ),
            );
          },
        ),
      ],
    );
  }
}

/// Load names only for visible file-size rankings. Neither paths nor titles
/// need to travel in every snapshot.
class _SizeBlock extends ConsumerStatefulWidget {
  const _SizeBlock({
    super.key,
    required this.state,
    required this.items,
    required this.start,
    required this.maxValue,
  });
  final _InsightsPageState state;
  final List<Rank> items;
  final int start;
  final num maxValue;
  @override
  ConsumerState<_SizeBlock> createState() => _SizeBlockState();
}

class _SizeBlockState extends ConsumerState<_SizeBlock> {
  int _generation = 0;
  Map _labels = {};
  bool failed = false;
  @override
  void initState() {
    super.initState();
    load();
  }

  @override
  void didUpdateWidget(_SizeBlock previous) {
    super.didUpdateWidget(previous);
    if (!listEquals(
      previous.items.map((e) => e.label).toList(),
      widget.items.map((e) => e.label).toList(),
    )) {
      load();
    }
  }

  Future<void> load() async {
    final id = ++_generation;
    try {
      final result = await ref
          .read(apiClientProvider)
          .postJson(
            '/api/insights/labels',
            data: [for (final e in widget.items) e.rows.first.id],
          );
      if (mounted && id == _generation) {
        setState(() {
          _labels = result['labels'] as Map;
          failed = false;
        });
      }
    } catch (_) {
      if (mounted && id == _generation) setState(() => failed = true);
    }
  }

  @override
  Widget build(BuildContext context) => widget.state.card(
    children: [
      if (failed)
        TextButton(onPressed: load, child: Text(widget.state.s.retry)),
      for (final (i, e) in widget.items.indexed)
        widget.state.rankLine(
          e,
          'bytes',
          widget.start + i,
          widget.maxValue,
          name: _labels[e.rows.first.id.toString()]?.toString(),
        ),
    ],
  );
}
