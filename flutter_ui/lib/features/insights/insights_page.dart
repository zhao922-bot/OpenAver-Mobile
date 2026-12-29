import 'dart:async';
import 'dart:math' as math;
import 'package:flutter/foundation.dart';
import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/models/insights_models.dart';
import '../shared/openaver_image.dart';
import '../../core/l10n.dart';
import '../../core/ui_choices.dart';
import '../../core/models/actress_models.dart';
import '../../core/actor_source_strings.dart';
import '../downloads/downloads.dart' show showDownloads;
import '../scanner/name_check_page.dart';
import '../showcase/actor_editor.dart';
import '../showcase/actress_detail_page.dart';
import '../showcase/favorite_grade.dart';
import 'analysis.dart';
import 'insights_chart_cache.dart';
import '../../core/insights_labels.dart';

part 'overview.dart';
part 'rankings.dart';
part 'health.dart';

// Adjacent slices alternate between light and deep tones of the same hue.
// The legend also shows counts so color is never the only identifier.
List<Color> makerChartColors(OpenAverPalette palette) {
  final accent = palette.accent;
  final end = palette.brightness == Brightness.dark
      ? Colors.white
      : Colors.black;
  if (contrastRatio(accent, end) < 1.3) {
    // White on dark (or black on light) leaves no room to lighten further.
    return [
      for (final t in [0.0, .36, .14, .49, .22, .42, .075, .29])
        Color.lerp(accent, palette.surface, t)!,
    ];
  }
  return [
    accent,
    Color.lerp(accent, palette.surface, .44)!,
    Color.lerp(accent, end, .36)!,
    Color.lerp(accent, palette.surface, .21)!,
    Color.lerp(accent, end, .60)!,
    Color.lerp(accent, palette.surface, .33)!,
    Color.lerp(accent, end, .19)!,
    Color.lerp(accent, palette.surface, .53)!,
  ];
}

class InsightsPage extends ConsumerStatefulWidget {
  const InsightsPage({super.key});

  @override
  ConsumerState<InsightsPage> createState() => _InsightsPageState();
}

class _InsightsPageState extends ConsumerState<InsightsPage>
    with WidgetsBindingObserver {
  static const sections = ['overview', 'favorites', 'ranks', 'health'];
  late InsightOptions o;
  InsightReport? _report;
  InsightReport get r => _report!;
  AppStrings get s => ref.read(stringsProvider);
  String t(String key) => s.ix(key);
  OpenAverPalette get p => OpenAverPalette.of(context);
  final _cache = InsightsChartCache();
  List<Widget> _lastItems = const [];
  List<Map>? _liveVolumes;
  double? _pendingOffset;
  final _scroll = ScrollController();
  final _offsets = [0.0, 0.0, 0.0, 0.0];
  bool _loading = true, _calculating = false;
  String? _error;
  int _generation = 0, _calculation = 0;
  Map<int, InspectedWork> _inspected = {};
  Map? _temporary;
  int _job = 0, _done = 0, _total = 0;
  String? _task;
  bool _active = true, _foreground = true;
  bool get _available => mounted && _active && _foreground;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    o = InsightOptions.restore(
      ref.read(uiChoicesProvider).read(ChoiceGroup.insights),
    );
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final visible = TickerMode.valuesOf(context).enabled;
    if (visible == _active) return;
    _active = visible;
    if (visible) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (_available) _load();
      });
    } else {
      if (_task == 'probeNow') unawaited(_pauseReading());
      _halt();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    if (!_foreground && mounted && _task != null) stopTask();
    if (_available) _load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _job++;
    _scroll.dispose();
    super.dispose();
  }

  void refreshUI(VoidCallback update) => setState(update);

  void _halt() {
    _job++;
    _task = null;
  }

  Future<void> _load({bool forced = false}) async {
    if (!_available) return;
    final ticket = ++_generation;
    final previous = _report?.snapshot;
    final api = ref.read(apiClientProvider);
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final response = await api.getJson(
        '/api/insights/snapshot',
        queryParameters: {
          'mobile_view': true,
          if (previous != null && previous.revision.isNotEmpty && !forced)
            'after': previous.revision,
        },
      );
      if (!mounted ||
          ticket != _generation ||
          ref.read(apiClientProvider) != api) {
        return;
      }
      if (response['success'] != true) throw const FormatException();
      // An identical local revision needs only a volume update. Do not
      // reconstruct thousands of records just because the tab was reopened.
      final unchanged =
          previous != null &&
          previous.revision.isNotEmpty &&
          response['revision'] == previous.revision &&
          response['changes'] is List &&
          (response['changes'] as List).isEmpty &&
          response['removed'] is List &&
          (response['removed'] as List).isEmpty &&
          response['actors'] == null &&
          response['duplicates'] == null;
      _liveVolumes = (response['storage'] as List?)?.whereType<Map>().toList();
      await _calculate(response: unchanged ? null : response, request: ticket);
    } catch (_) {
      if (mounted && ticket == _generation) {
        setState(() {
          _error = s.loadLibraryFailed;
        });
      }
    } finally {
      if (mounted && ticket == _generation) {
        setState(() {
          _loading = false;
        });
      }
    }
  }

  Set<String> _skipped() {
    final choices = ref.read(uiChoicesProvider);
    final backfill = choices.read(ChoiceGroup.backfill);
    return choices.has(ChoiceGroup.backfill)
        ? ({'cover', 'tags'}..removeAll(backfill.keys))
        : <String>{};
  }

  Future<void> _calculate({
    Map<String, dynamic>? response,
    int? request,
  }) async {
    final sequence = ++_calculation;
    final previous = _report?.snapshot;
    final now = DateTime.now();
    final skipped = _skipped();
    final settings = o.encode();
    final key = '${dayKey(now)}|$settings|$skipped';
    final cached = response == null ? _cache.lookup(key) : null;
    if (cached != null) {
      setState(() {
        _report = cached;
        _calculating = false;
      });
      _restoreOffset();
      return;
    }
    final input = (
      response: response,
      previous: previous,
      options: InsightOptions.restore(settings),
      now: now,
      skipped: skipped,
      inspected: _inspected,
    );
    final count =
        (response?['records'] as List?)?.length ??
        previous?.records.length ??
        0;
    final background =
        count > 300 || (o.page == 2 && o.rank == 'pair' && count > 50);
    if (background) {
      setState(() {
        _calculating = true;
      });
    }
    try {
      final next = background
          ? await compute(
              computeInsights,
              input,
              debugLabel: 'Local library analysis',
            )
          : computeInsights(input);
      if (!mounted || request != null && request != _generation) return;
      if (sequence != _calculation) {
        // A filter changed while a new snapshot was being parsed.
        if (response != null) {
          await _calculate(response: response, request: request);
        }
        return;
      }
      if (response != null) _cache.clear();
      final normalized = next.options.encode();
      _cache.store('${dayKey(now)}|$normalized|$skipped', next);
      final corrected = !mapEquals(settings, normalized);
      setState(() {
        _report = next;
        _inspected = next.inspections;
        o = InsightOptions.restore(normalized);
      });
      if (corrected) _save();
      _restoreOffset();
    } catch (_) {
      if (mounted && sequence == _calculation) {
        setState(() {
          if (_report != null) o = InsightOptions.restore(r.options.encode());
          _error = s.loadLibraryFailed;
        });
      }
    } finally {
      if (mounted && sequence == _calculation && _calculating) {
        setState(() {
          _calculating = false;
        });
      }
    }
  }

  void _save() =>
      ref.read(uiChoicesProvider).save(ChoiceGroup.insights, o.encode());
  void change(VoidCallback update, {bool top = false}) {
    if (!mounted) return;
    final old = o.page;
    if (_scroll.hasClients) _offsets[old] = _scroll.offset;
    setState(update);
    _save();
    if (old != o.page || top) _pendingOffset = top ? 0.0 : _offsets[o.page];
    unawaited(_calculate());
  }

  void _restoreOffset() {
    final offset = _pendingOffset;
    if (offset == null) return;
    _pendingOffset = null;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _scroll.hasClients) {
        _scroll.jumpTo(offset.clamp(0.0, _scroll.position.maxScrollExtent));
      }
    });
  }

  void browse(
    List<InsightsRecord> rows,
    String label, {
    String? tag,
    String? actor,
    bool includeMaker = true,
  }) {
    if (rows.isEmpty) return;
    final ids = rows.map((r) => r.id).where((id) => id > 0).toSet().toList();
    ref
        .read(showcaseTagFilterProvider.notifier)
        .setTag(ids.isEmpty ? tag : null);
    ref
        .read(showcaseActressFilterProvider.notifier)
        .setActress(ids.isEmpty ? actor : null);
    ref.read(showcaseSearchTextFilterProvider.notifier).setText(null);
    final filters = [
      if (o.year != null) '${o.year}',
      if (includeMaker) ?o.maker,
      ?o.bucket,
      if (o.period != 'all') periodName(o.period),
      label,
    ];
    ref
        .read(insightSelectionProvider.notifier)
        .set(
          ids.isEmpty ? null : (ids: ids, label: filters.toSet().join(' · ')),
        );
    ref.read(activeTabProvider.notifier).setTab(0);
  }

  Future<T?> choose<T>(String title, Map<T, String> choices, T current) {
    final items = choices.entries.toList();
    return showModalBottomSheet<T>(
      context: context,
      useSafeArea: true,
      showDragHandle: true,
      isScrollControlled: true,
      builder: (ctx) => SafeArea(
        top: false,
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(ctx).height * .7,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(18, 0, 18, 8),
                child: Text(title, style: Theme.of(ctx).textTheme.titleLarge),
              ),
              Flexible(
                child: ListView.builder(
                  shrinkWrap: true,
                  itemCount: items.length,
                  itemBuilder: (_, i) {
                    final e = items[i];
                    return ListTile(
                      title: Text(e.value),
                      trailing: e.key == current
                          ? const Icon(Icons.check_rounded)
                          : null,
                      selected: e.key == current,
                      onTap: () => Navigator.pop(ctx, e.key),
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

  String periodName(String key) =>
      key == 'custom' && o.start != null && o.end != null
      ? '${dayKey(o.start!)} – ${dayKey(o.end!)}'
      : t(key);

  Future<void> _selectPeriod() async {
    final selected = await choose(t('period'), {
      for (final k in periods) k: t(k),
    }, o.period);
    if (!mounted || selected == null) return;
    if (selected == 'custom') {
      final now = DateTime.now();
      final period = await showDateRangePicker(
        context: context,
        firstDate: DateTime(1970),
        lastDate: now,
        helpText: t('period'),
        saveText: s.confirm,
        cancelText: s.cancel,
        initialDateRange:
            o.start != null &&
                o.end != null &&
                !o.end!.isAfter(now) &&
                !o.start!.isAfter(o.end!) &&
                o.start!.year >= 1970
            ? DateTimeRange(start: o.start!, end: o.end!)
            : null,
      );
      if (!mounted || period == null) return;
      o.start = period.start;
      o.end = period.end;
    }
    change(() {
      o.period = selected;
      o.bucket = null;
      if (selected != 'all') o.trend = 'added';
    }, top: true);
  }

  Future<void> selectKey(
    String title,
    List<String> keys,
    String current,
    ValueChanged<String> use,
  ) async {
    final selected = await choose(title, {
      for (final k in keys) k: t(k),
    }, current);
    if (mounted && selected != null) change(() => use(selected));
  }

  Widget picker(String label, VoidCallback action, {IconData? icon, Key? key}) {
    return TextButton(
      key: key,
      onPressed: action,
      style: TextButton.styleFrom(
        padding: const EdgeInsets.symmetric(horizontal: 9),
        minimumSize: const Size(0, 40),
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        backgroundColor: p.surfaceHigh,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (icon != null) ...[Icon(icon, size: 16), const SizedBox(width: 5)],
          Flexible(
            child: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 13),
            ),
          ),
          const Icon(Icons.expand_more_rounded, size: 17),
        ],
      ),
    );
  }

  Widget hint(String body) => Padding(
    padding: const EdgeInsets.only(top: 7),
    child: Text(
      body,
      style: TextStyle(fontSize: 12, color: p.textSecondary, height: 1.5),
    ),
  );

  Widget card({
    String? title,
    Widget? action,
    required List<Widget> children,
    bool hero = false,
    Key? key,
  }) {
    final accent = p.accent;
    return Container(
      key: key,
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.fromLTRB(15, 13, 15, 15),
      decoration: BoxDecoration(
        color: p.surface,
        border: Border.all(color: p.stroke),
        gradient: hero
            ? LinearGradient(
                colors: [
                  Color.alphaBlend(accent.withValues(alpha: .13), p.surface),
                  p.surface,
                ],
              )
            : null,
        borderRadius: BorderRadius.circular(18),
      ),
      child: Material(
        type: MaterialType.transparency,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (title != null) ...[
              Row(
                children: [
                  Expanded(
                    child: Text(
                      title,
                      style: TextStyle(
                        fontSize: 16,
                        color: p.textPrimary,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  if (action != null) ...[
                    const SizedBox(width: 6),
                    Expanded(
                      child: Align(
                        alignment: Alignment.centerRight,
                        child: action,
                      ),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 7),
            ],
            ...children,
          ],
        ),
      ),
    );
  }

  Widget meter(
    String name,
    String amount,
    double ratio,
    VoidCallback? tap, {
    Color? color,
    String? note,
    Widget? leading,
    Key? key,
  }) {
    final bar = color ?? p.accent;
    return Semantics(
      button: tap != null,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          key: key,
          onTap: tap,
          borderRadius: BorderRadius.circular(9),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 9),
            child: Row(
              children: [
                if (leading != null) ...[leading, const SizedBox(width: 9)],
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              name,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontWeight: FontWeight.w600,
                                color: color == null
                                    ? p.textPrimary
                                    : readableAccent(color, p.surface),
                                fontSize: 14,
                              ),
                            ),
                          ),
                          const SizedBox(width: 9),
                          Expanded(
                            child: Text(
                              amount,
                              textAlign: TextAlign.right,
                              style: TextStyle(
                                fontWeight: FontWeight.w600,
                                color: p.textPrimary,
                                fontSize: 13,
                              ),
                            ),
                          ),
                        ],
                      ),
                      if (note != null)
                        Text(
                          note,
                          style: TextStyle(
                            color: p.textSecondary,
                            fontSize: 12,
                          ),
                        ),
                      const SizedBox(height: 6),
                      ClipRRect(
                        borderRadius: BorderRadius.circular(8),
                        child: ColoredBox(
                          color: p.surfaceHigh,
                          child: SizedBox(
                            height: 5,
                            width: double.infinity,
                            child: FractionallySizedBox(
                              widthFactor: ratio.clamp(0.0, 1.0),
                              alignment: Alignment.centerLeft,
                              child: ColoredBox(color: bar),
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                SizedBox(
                  width: 18,
                  child: tap == null
                      ? null
                      : Icon(
                          Icons.chevron_right_rounded,
                          size: 18,
                          color: p.textMuted,
                        ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget summary(
    String title,
    int count,
    int? total,
    VoidCallback? tap, {
    String? annotation,
  }) {
    return card(
      hero: true,
      children: [
        Text(
          title,
          style: TextStyle(
            fontSize: 13,
            color: p.textSecondary,
            fontWeight: FontWeight.w600,
          ),
        ),
        Row(
          children: [
            Expanded(
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.centerLeft,
                child: Text.rich(
                  TextSpan(
                    children: [
                      TextSpan(
                        text: '$count',
                        style: TextStyle(
                          fontSize: 36,
                          fontWeight: FontWeight.w800,
                          color: p.textPrimary,
                        ),
                      ),
                      TextSpan(
                        text: total == null
                            ? '  ${s.insightsVideos}'
                            : ' / $total',
                        style: TextStyle(fontSize: 14, color: p.textSecondary),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Align(
                alignment: Alignment.centerRight,
                child: FilledButton(
                  onPressed: tap,
                  style: FilledButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 14),
                  ),
                  child: Text(t('view'), textAlign: TextAlign.center),
                ),
              ),
            ),
          ],
        ),
        if (annotation != null) hint(annotation),
        if (total == null) overviewNumbers(),
      ],
    );
  }

  void _about() {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(t('details')),
        content: SingleChildScrollView(
          child: Text(
            [
              t('about'),
              t('history'),
              t('mediaHint'),
              t('weight'),
              t('profileCounts'),
            ].join('\n\n'),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: Text(s.confirm),
          ),
        ],
      ),
    );
  }

  Future<void> _pickAxis() async {
    // Each axis includes the other active filters, matching the chart.
    final makers = r.makers;
    final yearCounts = r.years;
    final years = yearCounts.keys.toList()..sort((a, b) => b.compareTo(a));
    bool yearMode = makers.isEmpty;
    var query = '';
    final chosen = await showModalBottomSheet<Object>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, redraw) {
          final matches = query.isEmpty
              ? makers
              : makers
                    .where((m) => m.label.toLowerCase().contains(query))
                    .toList();
          final count = yearMode ? years.length : matches.length;
          final keyboard = MediaQuery.viewInsetsOf(ctx).bottom;
          return Padding(
            padding: EdgeInsets.only(bottom: keyboard),
            child: SafeArea(
              top: false,
              child: SizedBox(
                height: MediaQuery.sizeOf(ctx).height * .65,
                child: Column(
                  children: [
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 14),
                      child: Row(
                        children: [
                          for (final year in [false, true])
                            Expanded(
                              child: TextButton(
                                key: Key(
                                  year
                                      ? 'insight-year-mode'
                                      : 'insight-maker-mode',
                                ),
                                onPressed: () {
                                  FocusScope.of(ctx).unfocus();
                                  redraw(() {
                                    yearMode = year;
                                    query = '';
                                  });
                                },
                                style: TextButton.styleFrom(
                                  backgroundColor: year == yearMode
                                      ? Theme.of(
                                          ctx,
                                        ).colorScheme.primaryContainer
                                      : null,
                                  foregroundColor: year == yearMode
                                      ? Theme.of(
                                          ctx,
                                        ).colorScheme.onPrimaryContainer
                                      : null,
                                ),
                                child: Text(
                                  t(year ? 'release' : 'maker'),
                                  textAlign: TextAlign.center,
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                    if (!yearMode)
                      Padding(
                        padding: const EdgeInsets.fromLTRB(14, 8, 14, 6),
                        child: TextField(
                          key: const Key('insight-maker-search'),
                          decoration: InputDecoration(
                            prefixIcon: const Icon(Icons.search_rounded),
                            hintText: t('findMaker'),
                          ),
                          onChanged: (value) =>
                              redraw(() => query = value.trim().toLowerCase()),
                        ),
                      ),
                    if (count == 0) hint(t('noData')),
                    Expanded(
                      child: ListView.builder(
                        key: ValueKey((yearMode, query)),
                        keyboardDismissBehavior:
                            ScrollViewKeyboardDismissBehavior.onDrag,
                        itemCount: count,
                        itemBuilder: (ctx, i) {
                          final value = yearMode ? years[i] : matches[i].label;
                          final n = yearMode
                              ? yearCounts[value]!
                              : matches[i].rows.length;
                          final selected = yearMode
                              ? o.year == value
                              : o.maker == value;
                          return ListTile(
                            selected: selected,
                            title: Text(
                              value.toString(),
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                            ),
                            trailing: Text('$n'),
                            leading: Icon(
                              selected
                                  ? Icons.check_circle_rounded
                                  : Icons.circle_outlined,
                              size: 18,
                            ),
                            onTap: () => Navigator.pop(ctx, value),
                          );
                        },
                      ),
                    ),
                  ],
                ),
              ),
            ),
          );
        },
      ),
    );
    if (!mounted || chosen == null) return;
    change(() {
      if (chosen is int) o.year = o.year == chosen ? null : chosen;
      if (chosen is String) o.maker = o.maker == chosen ? null : chosen;
    }, top: true);
  }

  Widget _header() {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(14, 5, 14, 5),
      child: Column(
        children: [
          Row(
            children: [
              Expanded(
                child: FittedBox(
                  alignment: Alignment.centerLeft,
                  fit: BoxFit.scaleDown,
                  child: Text(
                    s.tabInsights,
                    style: const TextStyle(
                      fontSize: 23,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                ),
              ),
              Expanded(
                flex: 2,
                child: Align(
                  alignment: Alignment.centerRight,
                  child: picker(
                    periodName(o.period),
                    _selectPeriod,
                    icon: Icons.calendar_month_outlined,
                    key: const Key('insight-period'),
                  ),
                ),
              ),
              IconButton(
                key: const Key('insight-filters'),
                onPressed:
                    _report == null ||
                        _calculating ||
                        (r.makers.isEmpty && r.years.isEmpty)
                    ? null
                    : _pickAxis,
                tooltip: t('scope'),
                icon: Badge(
                  isLabelVisible: o.year != null || o.maker != null,
                  backgroundColor: p.accent,
                  child: const Icon(Icons.filter_list_rounded, size: 22),
                ),
              ),
              IconButton(
                onPressed: _about,
                tooltip: t('details'),
                icon: const Icon(Icons.info_outline_rounded, size: 21),
              ),
            ],
          ),
          Row(
            children: [
              for (final (idx, key) in sections.indexed)
                Expanded(
                  child: Semantics(
                    selected: o.page == idx,
                    button: true,
                    child: InkWell(
                      key: ValueKey('insight-$key'),
                      borderRadius: BorderRadius.circular(8),
                      onTap: () =>
                          change(() => o.page = idx, top: o.page == idx),
                      child: Container(
                        padding: const EdgeInsets.fromLTRB(3, 10, 3, 10),
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          border: Border(
                            bottom: BorderSide(
                              color: o.page == idx ? scheme.primary : p.stroke,
                              width: o.page == idx ? 3 : 1,
                            ),
                          ),
                        ),
                        child: FittedBox(
                          fit: BoxFit.scaleDown,
                          child: Text(
                            t(key),
                            style: TextStyle(
                              color: o.page == idx
                                  ? scheme.primary
                                  : p.textSecondary,
                              fontSize: 14,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _filters() {
    Widget chip(String name, VoidCallback remove) => InputChip(
      label: Text(name, overflow: TextOverflow.ellipsis, maxLines: 1),
      onDeleted: () => change(remove),
      visualDensity: VisualDensity.compact,
    );
    return Wrap(
      spacing: 6,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        if (o.year != null)
          chip('${s.insightsYears}: ${o.year}', () => o.year = null),
        if (o.maker != null)
          chip('${s.makerLabel}: ${o.maker}', () => o.maker = null),
        if (o.bucket != null)
          chip('${t('period')} · ${o.bucket}', () => o.bucket = null),
        if (o.period != 'all')
          chip(periodName(o.period), () {
            o.period = 'all';
            o.bucket = null;
          }),
        TextButton(
          onPressed: () => change(o.clear, top: true),
          child: Text(s.clear),
        ),
      ],
    );
  }

  List<Widget> _items() {
    if (_report == null) return [];
    if (r.snapshot.records.isEmpty) {
      return [
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 66),
          child: Column(
            children: [
              Icon(Icons.pie_chart_outline_rounded, size: 48, color: p.accent),
              const SizedBox(height: 12),
              Text(s.insightsEmpty),
            ],
          ),
        ),
      ];
    }
    final result = <Widget>[
      if (o.filtered) _filters(),
      if (r.rows.isEmpty)
        card(
          children: [
            Text(t('empty')),
            TextButton(onPressed: () => change(o.clear), child: Text(s.clear)),
          ],
        ),
    ];
    if (r.rows.isNotEmpty || o.page == 0) {
      result.addAll(switch (o.page) {
        1 => favorites(),
        2 => rankings(),
        3 => health(),
        _ => overview(),
      });
    }
    return result;
  }

  @override
  Widget build(BuildContext context) {
    ref.watch(stringsProvider);
    ref.listen<int>(libraryRevisionProvider, (a, b) {
      if (a != b && _active) _load();
    });
    ref.listen(apiClientProvider, (a, b) {
      if (a == b) return;
      _generation++;
      _calculation++;
      _halt();
      _cache.clear();
      _report = null;
      _inspected = {};
      _temporary = null;
      _liveVolumes = null;
      _lastItems = const [];
      _calculating = false;
      if (_active) _load();
    });
    // Keep the last completed view while an isolate computes a new ranking.
    // Building with a new mode and the previous report would run it twice.
    if (!_calculating) _lastItems = _items();
    final items = _lastItems;
    return Scaffold(
      body: SafeArea(
        child: Column(
          children: [
            _header(),
            if (_loading || _calculating) const LinearProgressIndicator(),
            if (_task != null) progress(),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 14),
                child: Row(
                  children: [
                    Expanded(
                      child: Semantics(
                        liveRegion: true,
                        child: Text(_error!, style: TextStyle(color: p.danger)),
                      ),
                    ),
                    TextButton(
                      onPressed: () => _load(forced: true),
                      child: Text(s.retry),
                    ),
                  ],
                ),
              ),
            Expanded(
              child: _report == null
                  ? Center(
                      child: _error == null
                          ? const CircularProgressIndicator()
                          : const Icon(Icons.error_outline),
                    )
                  : AbsorbPointer(
                      absorbing: _calculating,
                      child: RefreshIndicator(
                        onRefresh: () async {
                          if (_task == null) await _load(forced: true);
                        },
                        child: ListView.builder(
                          controller: _scroll,
                          physics: const AlwaysScrollableScrollPhysics(),
                          padding: const EdgeInsets.fromLTRB(14, 7, 14, 32),
                          itemCount: items.length,
                          itemBuilder: (context, i) => items[i],
                        ),
                      ),
                    ),
            ),
          ],
        ),
      ),
    );
  }
}

String prettyBytes(int bytes) {
  if (bytes <= 0) return '—';
  const labels = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  var size = bytes.toDouble(), unit = 0;
  while (size >= 1024 && unit < labels.length - 1) {
    size /= 1024;
    unit++;
  }
  return '${size.toStringAsFixed(unit == 0 || size >= 100 ? 0 : 1)} ${labels[unit]}';
}

String percent(int count, int total) {
  if (total <= 0) return '—';
  final tenths = (1000 * count / total).round();
  if (count > 0 && tenths == 0) return '<0.1%';
  if (count < total && tenths == 1000) return '>99.9%';
  if (tenths % 10 == 0) return '${tenths ~/ 10}%';
  return '${tenths ~/ 10}.${tenths % 10}%';
}

String _withShare(
  int count,
  int total, {
  String? label,
  bool shareFirst = false,
}) {
  final amount = label ?? '$count';
  final share = percent(count, total);
  return shareFirst ? '$share ($amount)' : '$amount ($share)';
}
