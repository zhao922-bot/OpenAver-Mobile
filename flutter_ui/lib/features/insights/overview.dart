part of 'insights_page.dart';

extension _Overview on _InsightsPageState {
  Widget overviewNumbers() {
    final length = switch (r.minutes) {
      <= 0 => '—',
      < 60 => '${r.minutes.round()} ${t("minutes")}',
      _ => '${(r.minutes / 60).round()} ${t("hours")}',
    };
    final entries = [
      (t('used'), prettyBytes(r.bytes)),
      (t('lengthTotal'), length),
      (s.favoriteTotal(r.liked), percent(r.liked, r.rows.length)),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Divider(height: 24, color: p.stroke),
        Table(
          border: TableBorder(verticalInside: BorderSide(color: p.stroke)),
          defaultVerticalAlignment: TableCellVerticalAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: [
            TableRow(
              children: [
                for (final (i, entry) in entries.indexed)
                  Padding(
                    padding: EdgeInsets.only(left: i == 0 ? 0 : 10, right: 4),
                    child: Text(
                      entry.$1,
                      style: TextStyle(fontSize: 12, color: p.textSecondary),
                    ),
                  ),
              ],
            ),
            TableRow(
              children: [
                for (final (i, entry) in entries.indexed)
                  Padding(
                    padding: EdgeInsets.only(
                      left: i == 0 ? 0 : 10,
                      right: 4,
                      top: 4,
                    ),
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      alignment: Alignment.centerLeft,
                      child: Text(
                        entry.$2,
                        style: const TextStyle(
                          fontSize: 18,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ],
        ),
      ],
    );
  }

  List<Widget> overview() {
    final label = t(o.filtered ? 'result' : 'library');
    return [
      summary(
        label,
        r.rows.length,
        null,
        r.rows.isEmpty ? null : () => browse(r.rows, label),
      ),
      if (r.years.isNotEmpty || r.buckets.isNotEmpty || o.filtered) _trend(),
      if (r.makers.isNotEmpty) _makerChart(),
      if (r.rows.isNotEmpty) ...[
        if (r.actors.isNotEmpty)
          card(
            title: t('actorBoard'),
            action: seeRanks('actor'),
            children: [
              for (final (i, actor) in r.actors.take(5).indexed)
                rankLine(actor, 'actor', i, r.actors.first.rows.length),
            ],
          ),
        if (r.tags.isNotEmpty)
          card(
            title: t('tagBoard'),
            action: seeRanks('tag'),
            children: [
              Wrap(
                spacing: 8,
                runSpacing: 3,
                children: [
                  for (final tag in r.tags.take(12))
                    ActionChip(
                      label: Text(
                        '${tag.label} (${tag.rows.length})',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      onPressed: () =>
                          browse(tag.rows, tag.label, tag: tag.label),
                    ),
                ],
              ),
            ],
          ),
        _media(),
        _details(),
      ],
    ];
  }

  Widget _details() {
    final makerCount = r.makerCount;
    final volumes = _liveVolumes ?? r.snapshot.storage;
    final fields = [
      (t('files'), '${r.files}'),
      (s.insightsActresses, '${r.actors.length}'),
      (t('actorGrade'), _withShare(r.favoriteActors, r.actors.length)),
      (s.insightsMakers, '$makerCount'),
      (t('average'), r.withSize > 0 ? prettyBytes(r.bytes ~/ r.withSize) : '—'),
      (t('new'), '${r.thisMonth}'),
      (
        t('lengthTotal'),
        r.withLength == 0
            ? '—'
            : '${(r.minutes / 1440).toStringAsFixed(1)} ${t("days")}',
      ),
    ];
    return card(
      title: t('storage'),
      children: [
        for (final e in fields)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 5),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    e.$1,
                    style: TextStyle(color: p.textSecondary, fontSize: 13),
                  ),
                ),
                Expanded(
                  child: Text(
                    e.$2,
                    textAlign: TextAlign.end,
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                ),
              ],
            ),
          ),
        if (r.withLength < r.rows.length)
          hint(
            '${t("lengthTotal")} · ${t("valid")}  ${r.withLength}/${r.rows.length}',
          ),
        if (volumes.isNotEmpty) const Divider(),
        for (final disk in volumes)
          meter(
            (disk['folders'] as List? ?? []).join(' · '),
            disk['free'] is int
                ? '${prettyBytes(disk['free'])} ${t('free')} / ${prettyBytes(disk['total'])}'
                : t('unknown'),
            (disk['total'] ?? 0) > 0
                ? (disk['free'] as int) / (disk['total'] as int)
                : 0,
            null,
          ),
      ],
    );
  }

  Widget _trend() {
    final added = o.trend == 'added';
    final values = added
        ? r.buckets
        : {for (final e in r.years.entries) '${e.key}': e.value};
    final keys = values.keys.toList()..sort();
    final selected = added ? o.bucket : o.year?.toString();
    final unknown = added ? r.unknownAdded : r.missingYear;
    final maxY = values.values.fold<int>(1, math.max);
    String short(String k) => k.length == 10 ? k.substring(5) : k;
    void tap(String key) => change(() {
      if (added) {
        o.bucket = selected == key ? null : key;
      } else {
        o.year = selected == key ? null : int.parse(key);
      }
    });
    return card(
      children: [
        Wrap(
          spacing: 5,
          crossAxisAlignment: WrapCrossAlignment.center,
          alignment: WrapAlignment.spaceBetween,
          children: [
            Text(
              added ? t('added') : s.insightsYearDistribution,
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
            ),
            TextButton.icon(
              key: const Key('switch-trend'),
              onPressed: () =>
                  change(() => o.trend = added ? 'release' : 'added'),
              icon: const Icon(Icons.swap_horiz_rounded, size: 17),
              label: Text(t(added ? 'release' : 'added')),
            ),
          ],
        ),
        if (keys.isEmpty)
          hint(t('noData'))
        else
          LayoutBuilder(
            builder: (ctx, box) {
              final step =
                  (keys.length <= 8 ? 42.0 : 29.0) *
                  MediaQuery.textScalerOf(ctx).scale(1).clamp(1, 1.4);
              final width = math.max(box.maxWidth, keys.length * step);
              final interval = (width / keys.length) < 48 ? 2 : 1;
              final chart = SizedBox(
                width: width,
                height: 162,
                child: BarChart(
                  BarChartData(
                    maxY: maxY * 1.27,
                    alignment: BarChartAlignment.spaceAround,
                    borderData: FlBorderData(show: false),
                    gridData: FlGridData(
                      show: true,
                      drawVerticalLine: false,
                      horizontalInterval: math.max(1, maxY / 3),
                      getDrawingHorizontalLine: (_) => FlLine(
                        color: p.stroke,
                        strokeWidth: .65,
                        dashArray: [4, 4],
                      ),
                    ),
                    titlesData: FlTitlesData(
                      topTitles: const AxisTitles(
                        sideTitles: SideTitles(showTitles: false),
                      ),
                      leftTitles: const AxisTitles(
                        sideTitles: SideTitles(showTitles: false),
                      ),
                      rightTitles: const AxisTitles(
                        sideTitles: SideTitles(showTitles: false),
                      ),
                      bottomTitles: AxisTitles(
                        sideTitles: SideTitles(
                          showTitles: true,
                          reservedSize: 28,
                          getTitlesWidget: (x, meta) {
                            final i = x.toInt();
                            if (i < 0 ||
                                i >= keys.length ||
                                i % interval != 0) {
                              return const SizedBox.shrink();
                            }
                            final k = keys[i];
                            return Padding(
                              padding: const EdgeInsets.only(top: 5),
                              child: Text(
                                short(k),
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: selected == k
                                      ? FontWeight.w700
                                      : FontWeight.w400,
                                  color: selected == k
                                      ? p.accent
                                      : p.textSecondary,
                                ),
                              ),
                            );
                          },
                        ),
                      ),
                    ),
                    barTouchData: BarTouchData(
                      handleBuiltInTouches: false,
                      touchExtraThreshold: const EdgeInsets.fromLTRB(
                        3,
                        14,
                        3,
                        8,
                      ),
                      touchTooltipData: BarTouchTooltipData(
                        tooltipPadding: EdgeInsets.zero,
                        tooltipMargin: 4,
                        fitInsideHorizontally: true,
                        getTooltipColor: (_) => Colors.transparent,
                        getTooltipItem: (group, index, rod, _) =>
                            BarTooltipItem(
                              rod.toY.toInt().toString(),
                              TextStyle(
                                color: p.textPrimary,
                                fontWeight: FontWeight.w600,
                                fontSize: 11,
                              ),
                            ),
                      ),
                      touchCallback: (event, resp) {
                        final i = resp?.spot?.touchedBarGroupIndex;
                        if (event is FlTapUpEvent &&
                            i != null &&
                            i >= 0 &&
                            i < keys.length) {
                          tap(keys[i]);
                        }
                      },
                    ),
                    barGroups: [
                      for (final (i, k) in keys.indexed)
                        BarChartGroupData(
                          x: i,
                          showingTooltipIndicators: [if (values[k]! > 0) 0],
                          barRods: [
                            BarChartRodData(
                              toY: values[k]!.toDouble(),
                              color: selected == null || selected == k
                                  ? p.accent
                                  : Color.lerp(p.accent, p.surface, .64),
                              width: (width / keys.length * .62).clamp(9, 34),
                              borderRadius: const BorderRadius.vertical(
                                top: Radius.circular(6),
                              ),
                            ),
                          ],
                        ),
                    ],
                  ),
                  duration: Duration.zero,
                ),
              );
              return width <= box.maxWidth
                  ? chart
                  : SingleChildScrollView(
                      key: ValueKey('trend-$added-${o.period}'),
                      scrollDirection: Axis.horizontal,
                      reverse: true,
                      child: chart,
                    );
            },
          ),
        hint(
          [
            t(selected == null ? 'tapBar' : 'compareBar'),
            if (unknown != 0) '${t("unknown")} $unknown',
          ].join('  ·  '),
        ),
      ],
    );
  }

  Widget _makerChart() {
    final top = r.makers.take(5).toList();
    final remaining =
        r.makerTotal -
        r.makerUnknown -
        top.fold<int>(0, (n, e) => n + e.rows.length);
    final items = [
      for (final e in top) (e.label, e.rows.length),
      if (remaining > 0) (t('other'), remaining),
      if (r.makerUnknown > 0) (t('unknown'), r.makerUnknown),
    ];
    final colors = makerChartColors(p);
    void onTap(int i) {
      if (i < 0 || i >= items.length) return;
      if (i < top.length) {
        final label = items[i].$1;
        change(() => o.maker = o.maker == label ? null : label);
      } else if (i == top.length && remaining > 0) {
        final rest = r.makers.skip(5).expand((item) => item.rows).toList();
        browse(rest, t('other'), includeMaker: false);
      } else {
        browse(r.unknownMakers, t('unknown'), includeMaker: false);
      }
    }

    final chart = SizedBox.square(
      dimension: 117,
      child: Stack(
        alignment: Alignment.center,
        children: [
          PieChart(
            PieChartData(
              centerSpaceRadius: 34,
              sectionsSpace: 2,
              pieTouchData: PieTouchData(
                touchCallback: (event, data) {
                  if (event is FlTapUpEvent) {
                    onTap(data?.touchedSection?.touchedSectionIndex ?? -1);
                  }
                },
              ),
              sections: [
                for (final (i, e) in items.indexed)
                  PieChartSectionData(
                    color: colors[i],
                    value: e.$2.toDouble(),
                    showTitle: false,
                    radius: i < top.length && e.$1 == o.maker ? 24 : 19,
                  ),
              ],
            ),
            duration: Duration.zero,
          ),
          IgnorePointer(
            child: SizedBox(
              width: 60,
              child: FittedBox(
                fit: BoxFit.scaleDown,
                child: Text(
                  '${r.makerTotal}',
                  style: const TextStyle(
                    fontSize: 19,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
    final labels = Column(
      children: [
        for (final (i, e) in items.indexed)
          InkWell(
            key: ValueKey('maker-$i'),
            onTap: () => onTap(i),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: 40),
              child: Row(
                children: [
                  Container(
                    width: 9,
                    height: 9,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: colors[i],
                    ),
                  ),
                  const SizedBox(width: 7),
                  Expanded(
                    child: Text(
                      e.$1,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 13,
                        color: i < top.length && e.$1 == o.maker
                            ? p.accent
                            : p.textPrimary,
                      ),
                    ),
                  ),
                  const SizedBox(width: 6),
                  Text(
                    _withShare(e.$2, r.makerTotal),
                    style: TextStyle(color: p.textSecondary, fontSize: 12),
                  ),
                ],
              ),
            ),
          ),
      ],
    );
    return card(
      title: t('makerShare'),
      action: seeRanks('maker'),
      children: [
        LayoutBuilder(
          builder: (ctx, box) =>
              box.maxWidth < 340 || MediaQuery.textScalerOf(ctx).scale(1) > 1.15
              ? Column(children: [chart, labels])
              : Row(
                  children: [
                    chart,
                    const SizedBox(width: 13),
                    Expanded(child: labels),
                  ],
                ),
        ),
        hint(t(o.maker == null ? 'makerHint' : 'compareMaker')),
      ],
    );
  }

  Widget _media() {
    final groups = r.mediaGroups(o.media);
    String label(String k) => switch (k) {
      'HD' => '720p · HD',
      'FHD' => '1080p · FHD',
      '2K' => '1440p · 2K',
      '4K' => '2160p · 4K',
      '8K' => '4320p · 8K',
      'AVC' => 'H.264 / AVC',
      'HEVC' => 'H.265 / HEVC',
      _ => t(k),
    };
    return card(
      title: t('media'),
      action: picker(
        t(o.media),
        () => selectKey(t('media'), mediaKinds, o.media, (v) => o.media = v),
        key: const Key('media-mode'),
      ),
      children: [
        for (final e in groups.entries)
          meter(
            label(e.key),
            _withShare(
              e.value.length,
              r.rows.length,
              label: s.videosUnit(e.value.length),
              shareFirst: o.media == 'castType',
            ),
            r.rows.isEmpty ? 0 : e.value.length / r.rows.length,
            e.value.isEmpty ? null : () => browse(e.value, label(e.key)),
          ),
        hint(
          t(switch (o.media) {
            'castType' => 'castShareHint',
            'size' => 'sizeHint',
            _ => 'mediaHint',
          }),
        ),
        const SizedBox(height: 7),
        if (o.media == 'subtitle') auditButton(),
        probeButton(),
      ],
    );
  }
}
