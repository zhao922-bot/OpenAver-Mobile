import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/ui_choices.dart';
import '../../core/name_check_strings.dart';
import '../../core/native_bridge.dart';
import '../../core/performance_metrics.dart';
import '../downloads/downloads.dart';
import 'title_review.dart';

part 'name_nfo_sheet.dart';

class NameCheckPage extends ConsumerStatefulWidget {
  const NameCheckPage({super.key});
  @override
  ConsumerState<NameCheckPage> createState() => _NameCheckPageState();
}

class _Item {
  _Item(Map row)
    : id = row['key'] as String,
      number = row['number'] as String,
      status = row['status'] as String,
      reason = row['reason'] as String,
      numberEvidence = {
        if (row['number_evidence'] is Map)
          for (final key in const ['folder', 'file', 'catalog', 'nfo'])
            if (row['number_evidence'][key] is String)
              key: row['number_evidence'][key] as String,
      },
      source = row['source'] as String,
      provider = row['provider'] as String? ?? '',
      cached = row['cached'] == true,
      localName = row['local_name'] as String? ?? '',
      localSource = row['local_source'] as String? ?? '',
      original = row['original_name'] as String? ?? '',
      limited = row['limited'] == true,
      oldFolder = row['old_folder'] as String,
      newFolder = row['new_folder'] as String,
      companions = row['companions'] as int,
      files = [
        for (final f in row['files'] as List)
          (f['old'] as String, f['new'] as String),
      ];
  final String id,
      number,
      status,
      reason,
      source,
      provider,
      localName,
      localSource,
      original,
      oldFolder,
      newFolder;
  final bool limited, cached;
  final Map<String, String> numberEvidence;
  final int companions;
  final List<(String, String)> files;
  bool get ready => status == 'ready';
  bool get metadataDiff => status == 'matched' && localName.isNotEmpty;
  String get bucket => status != 'missing'
      ? status
      : switch (reason) {
          'offline' || 'version_rejected' => 'failed',
          'not_checked' => 'pending',
          'unverified' || 'notFound' => 'unconfirmed',
          _ => status,
        };
  late final _changes = <(String, String), _NameDiff>{};
  _NameDiff diff(String oldName, String newName) => _changes.putIfAbsent((
    oldName,
    newName,
  ), () => _NameDiff(oldName, newName));
  String get difference {
    final file = files.any((p) => p.$1 != p.$2);
    if (oldFolder == newFolder) return 'fileMismatch';
    return file ? 'bothMismatch' : 'folderMismatch';
  }
}

class _NameDiff {
  _NameDiff(String before, String after) {
    final left = before.characters.toList(), right = after.characters.toList();
    var start = 0;
    while (start < left.length &&
        start < right.length &&
        left[start] == right[start]) {
      start++;
    }
    var end = left.length, tail = right.length;
    while (end > start && tail > start && left[end - 1] == right[tail - 1]) {
      end--;
      tail--;
    }
    prefix = left.take(start).join();
    oldText = left.sublist(start, end).join();
    newText = right.sublist(start, tail).join();
    suffix = left.skip(end).join();
  }
  late final String prefix, oldText, newText, suffix;
}

String _category(String key) => switch (key) {
  'failed' => 'queryFailed',
  'pending' => 'queryPending',
  'unconfirmed' => 'queryUnknown',
  _ => key,
};

class _TitleJob {
  _TitleJob(Map row)
    : id = row['job_id'] as String,
      state = row['state'] as String,
      source = row['source'] as String,
      total = row['total'] as int,
      done = row['done'] as int,
      matched = row['matched'] as int,
      failed = row['failed'] as int? ?? 0,
      pending =
          row['pending'] as int? ??
          (row['total'] as int) - (row['done'] as int),
      unverified = row['unverified'] as int? ?? 0,
      cached = row['cached'] as int? ?? 0,
      missingOnly = row['missing_only'] == true,
      reused = row['reused'] as int? ?? 0,
      stopReason = row['stop_reason'] as String? ?? '';
  final String id, state, source, stopReason;
  final bool missingOnly;
  final int total, done, matched, failed, pending, unverified, cached, reused;
  bool sameProgress(_TitleJob? other) =>
      other != null &&
      id == other.id &&
      state == other.state &&
      done == other.done &&
      total == other.total &&
      matched == other.matched &&
      failed == other.failed &&
      cached == other.cached &&
      unverified == other.unverified &&
      pending == other.pending &&
      stopReason == other.stopReason &&
      source == other.source &&
      reused == other.reused;
  bool get running => state == 'running' || state == 'cancelling';
}

class _FlatChoice extends StatefulWidget {
  const _FlatChoice({
    required super.key,
    required this.palette,
    required this.selected,
    required this.onTap,
    required this.label,
    this.grid = false,
  });
  final OpenAverPalette palette;
  final bool selected, grid;
  final VoidCallback? onTap;
  final String label;
  @override
  State<_FlatChoice> createState() => _FlatChoiceState();
}

class _FlatChoiceState extends State<_FlatChoice> {
  bool _focus = false;
  late final _actions = <Type, Action<Intent>>{
    ActivateIntent: CallbackAction<ActivateIntent>(
      onInvoke: (_) {
        widget.onTap?.call();
        return null;
      },
    ),
  };

  @override
  Widget build(BuildContext context) {
    final c = widget.palette;
    final selected = widget.selected;
    final enabled = widget.onTap != null;
    // Immediate feedback avoids a physical layer and two independent ink
    // animations per selection, including those behind a modal barrier.
    return Semantics(
      selected: selected,
      button: true,
      enabled: enabled,
      child: FocusableActionDetector(
        enabled: enabled,
        actions: _actions,
        mouseCursor: enabled ? SystemMouseCursors.click : MouseCursor.defer,
        onShowFocusHighlight: (value) => setState(() => _focus = value),
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onTap,
          child: Container(
            alignment: widget.grid ? Alignment.center : null,
            constraints: BoxConstraints(minHeight: widget.grid ? 46 : 40),
            padding: widget.grid
                ? const EdgeInsets.symmetric(horizontal: 4, vertical: 6)
                : const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
            decoration: BoxDecoration(
              color: selected
                  ? c.accent.withValues(alpha: .14)
                  : widget.grid
                  ? c.surfaceHigh
                  : Colors.transparent,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(
                color: selected || _focus ? c.accent : c.stroke,
                width: _focus ? 2 : 1,
              ),
            ),
            child: Text(
              widget.label,
              maxLines: widget.grid ? 2 : null,
              textAlign: TextAlign.center,
              overflow: widget.grid ? TextOverflow.ellipsis : null,
              style: TextStyle(
                fontWeight: FontWeight.w600,
                fontSize: widget.grid ? 14 : 13,
                color: selected
                    ? c.accent
                    : enabled
                    ? c.textPrimary
                    : c.textMuted,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

const _queryButtonStyle = ButtonStyle(
  splashFactory: NoSplash.splashFactory,
  animationDuration: Duration.zero,
);

// A single route and a bounded scrolling body keep the action buttons visible
// on small displays. Changing a source only invalidates the choices and note.
class _QueryDialog extends StatefulWidget {
  const _QueryDialog({
    super.key,
    required this.s,
    required this.sources,
    required this.initial,
    required this.count,
  });
  final AppStrings s;
  final Map<String, String> sources;
  final String initial;
  final int count;

  @override
  State<_QueryDialog> createState() => _QueryDialogState();
}

class _QueryDialogState extends State<_QueryDialog> {
  late final _choice = ValueNotifier(widget.initial);
  final _refresh = ValueNotifier(false);
  final _visible = ValueNotifier(false);
  final _scroll = ScrollController(keepScrollOffset: false);
  final _focus = FocusScopeNode(
    traversalEdgeBehavior: TraversalEdgeBehavior.closedLoop,
  );
  Completer<(String, bool)?>? _answer;
  Timer? _prepare;
  bool _ready = false;
  String? _number;
  int? _retryCount;
  int? _missingCount;

  @override
  void initState() {
    super.initState();
    // Lay out the common batch picker after the results have appeared.
    // Nothing is painted, accessible or actionable before present().
    _prepare = Timer(const Duration(milliseconds: 250), () {
      if (mounted && !_ready) setState(() => _ready = true);
    });
  }

  Future<(String, bool)?> present({
    String? number,
    int? retryCount,
    int? missingCount,
  }) {
    if (_answer != null) return Future.value(null);
    final pending = _answer = Completer<(String, bool)?>();
    _prepare?.cancel();
    _choice.value = widget.initial;
    _refresh.value = false;
    if (_scroll.hasClients && _scroll.offset != 0) _scroll.jumpTo(0);
    if (!_ready ||
        _number != number ||
        _retryCount != retryCount ||
        _missingCount != missingCount) {
      setState(() {
        _ready = true;
        _number = number;
        _retryCount = retryCount;
        _missingCount = missingCount;
      });
    }
    _visible.value = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _answer == pending) _focus.requestFocus();
    });
    return pending.future;
  }

  void _close([(String, bool)? answer]) {
    final pending = _answer;
    if (pending == null) return;
    _answer = null;
    _visible.value = false;
    _focus.unfocus(disposition: UnfocusDisposition.previouslyFocusedChild);
    _choice.value = widget.initial;
    _refresh.value = false;
    pending.complete(answer);
  }

  @override
  void dispose() {
    _prepare?.cancel();
    _answer?.complete();
    _scroll.dispose();
    _focus.dispose();
    _visible.dispose();
    _choice.dispose();
    _refresh.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!_ready) return const SizedBox.shrink();
    final labels = MaterialLocalizations.of(context);
    return ValueListenableBuilder<bool>(
      valueListenable: _visible,
      child: Stack(
        fit: StackFit.expand,
        children: [
          ModalBarrier(
            color: Colors.black54,
            onDismiss: _close,
            semanticsLabel: labels.modalBarrierDismissLabel,
          ),
          SafeArea(
            child: Semantics(
              scopesRoute: true,
              namesRoute: true,
              explicitChildNodes: true,
              label: labels.dialogLabel,
              child: CallbackShortcuts(
                bindings: {
                  const SingleActivator(LogicalKeyboardKey.escape): _close,
                },
                child: RepaintBoundary(child: _panel(context)),
              ),
            ),
          ),
        ],
      ),
      builder: (context, visible, panel) => PopScope<Object?>(
        canPop: !visible,
        onPopInvokedWithResult: (didPop, _) {
          if (!didPop && visible) _close();
        },
        child: Offstage(
          offstage: !visible,
          child: TickerMode(
            enabled: visible,
            child: FocusScope(
              node: _focus,
              canRequestFocus: visible,
              descendantsAreFocusable: visible,
              child: panel!,
            ),
          ),
        ),
      ),
    );
  }

  Widget _panel(BuildContext context) {
    final s = widget.s;
    final c = OpenAverPalette.of(context);
    final single = _number != null;
    final heading = single
        ? 'lookup'
        : _missingCount != null
        ? 'queryMissing'
        : _retryCount != null
        ? 'retryOnline'
        : 'allOnline';
    final note = TextStyle(color: c.textSecondary, fontSize: 13, height: 1.4);
    final choices = {'auto': s.nameText('autoSource'), ...widget.sources};
    return Dialog(
      backgroundColor: c.surface,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      insetAnimationDuration: Duration.zero,
      insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 18),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(22)),
      clipBehavior: Clip.none,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 440),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Flexible(
              child: SingleChildScrollView(
                controller: _scroll,
                padding: const EdgeInsets.fromLTRB(20, 20, 20, 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      s.nameText(heading),
                      style: TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.w700,
                        color: c.textPrimary,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      _number ??
                          s
                              .nameText('numberCount')
                              .replaceFirst(
                                '@n',
                                '${_missingCount ?? _retryCount ?? widget.count}',
                              ),
                      style: TextStyle(
                        fontSize: 14,
                        color: c.accent,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 18),
                    Text(
                      s.nameText('pickSource'),
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w600,
                        color: c.textPrimary,
                      ),
                    ),
                    const SizedBox(height: 8),
                    ValueListenableBuilder<String>(
                      valueListenable: _choice,
                      builder: (ctx, current, _) => Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          LayoutBuilder(
                            builder: (context, box) {
                              final minWidth = MediaQuery.textScalerOf(
                                context,
                              ).scale(82);
                              final columns =
                                  ((box.maxWidth + 8) / (minWidth + 8))
                                      .floor()
                                      .clamp(1, 3);
                              final width =
                                  (box.maxWidth - 8 * (columns - 1)) / columns;
                              return Wrap(
                                key: const Key('name-source'),
                                spacing: 8,
                                runSpacing: 8,
                                children: [
                                  for (final e in choices.entries)
                                    SizedBox(
                                      width: width,
                                      child: _option(c, e, current == e.key),
                                    ),
                                ],
                              );
                            },
                          ),
                          const SizedBox(height: 10),
                          Text(
                            s.nameText(
                              current == 'auto' ? 'autoNote' : 'specificNote',
                            ),
                            style: note,
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 14),
                    Divider(height: 1, color: c.stroke),
                    ValueListenableBuilder<bool>(
                      valueListenable: _refresh,
                      builder: (ctx, force, _) => Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Row(
                            children: [
                              Expanded(
                                child: Text(
                                  s.nameText('forceRefresh'),
                                  style: TextStyle(
                                    color: c.textPrimary,
                                    fontWeight: FontWeight.w600,
                                    fontSize: 14,
                                  ),
                                ),
                              ),
                              Switch(
                                key: const Key('force-refresh'),
                                value: force,
                                onChanged: (v) => _refresh.value = v,
                              ),
                            ],
                          ),
                          Text(
                            s.nameText(force ? 'skipCacheNote' : 'cacheNote'),
                            style: note,
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),
                    Text(
                      s.nameText(
                        single
                            ? 'confirmSource'
                            : _missingCount != null
                            ? 'missingPrivacy'
                            : _retryCount != null
                            ? 'retryPrivacy'
                            : 'batchPrivacy',
                      ),
                      style: note,
                    ),
                  ],
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 14),
              child: OverflowBar(
                alignment: MainAxisAlignment.end,
                spacing: 8,
                children: [
                  TextButton(onPressed: _close, child: Text(s.cancel)),
                  FilledButton(
                    key: Key(
                      single ? 'confirm-source' : 'confirm-online-check',
                    ),
                    onPressed: () => _close((_choice.value, _refresh.value)),
                    child: Text(s.confirm),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _option(
    OpenAverPalette c,
    MapEntry<String, String> entry,
    bool current,
  ) {
    return _FlatChoice(
      key: Key('name-source-${entry.key}'),
      palette: c,
      selected: current,
      grid: true,
      onTap: () => _choice.value = entry.key,
      label: entry.value,
    );
  }
}

class _NameCheckPageState extends ConsumerState<NameCheckPage> {
  final _picker = GlobalKey<_QueryDialogState>();
  final _selected = <String>{};
  int _cachedTitles = 0;
  List<_Item> _items = const [];
  Map<String, List<_Item>> _groups = const {};
  Set<String> _readyIds = const {};

  void _index(List<_Item> rows) {
    final groups = <String, List<_Item>>{};
    final ready = <String>{};
    _cachedTitles = 0;
    for (final item in rows) {
      if (item.cached) _cachedTitles++;
      (groups[item.bucket] ??= []).add(item);
      if (item.status != 'matched') (groups['results'] ??= []).add(item);
      if (item.metadataDiff) (groups['metadata'] ??= []).add(item);
      if (item.ready) ready.add(item.id);
    }
    _items = rows;
    _groups = groups;
    _readyIds = ready;
    _selected.retainAll(ready);
  }

  String _plan = '';
  String _filter = 'results';
  static const _rank = {'ready': 0, 'missing': 1, 'blocked': 2, 'limited': 3};
  String? _busy = 'preview', _error;
  int _checked = 0, _catalogCount = 0, _retryCount = 0;
  int _missingCount = 0;
  List<_NfoRepair> _repairs = const [];
  Map<String, String> _sources = {};
  String _source = 'auto';
  bool _online = false, _reconnecting = false;
  _TitleJob? _job;
  Timer? _poll;
  int _generation = 0;

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  @override
  void initState() {
    super.initState();
    unawaited(_request('preview'));
  }

  void _notify(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(text)));
  }

  Future<void> _request(
    String action, {
    _Item? item,
    String? title,
    List<String>? nfoSelection,
    bool forceRefresh = false,
  }) async {
    if (!mounted) return;
    final s = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final timer = performanceEnabled ? (Stopwatch()..start()) : null;
    final fresh = action == 'preview' || action == 'online-result';
    if (fresh) {
      _poll?.cancel();
      _generation++;
      _selected.clear();
      _filter = 'results';
      _plan = '';
      _index(const []);
    }
    setState(() {
      _busy = action;
      _error = null;
    });
    try {
      if (action == 'apply') {
        // Initialize the native journal so completed shortcuts participate in the rename.
        final error = await ref.read(downloadsProvider.notifier).send('list');
        if (!mounted) return;
        if (error != null) {
          setState(() => _error = 'failed');
          return;
        }
      }
      final res = await api.postJson(
        '/api/gallery/name-check/$action',
        data: {
          if (!fresh) ...{
            'plan_id': _plan,
            'selection':
                nfoSelection ?? (item == null ? _selected.toList() : [item.id]),
            if (action == 'repair-nfo') 'confirmed': true,
          },
          if (action == 'online-result') 'job_id': _job!.id,
          if (action == 'lookup' && title == null && _source != 'auto')
            'source': _source,
          if (action == 'lookup' && title == null && forceRefresh)
            'force_refresh': true,
          'title': ?title,
        },
      );
      if (!mounted) return;
      if (res['success'] != true) {
        final key = switch (res['error']) {
          'busy' => 'busy',
          'offline' => 'offline',
          'version_rejected' => 'version_rejected',
          'no_sources' => 'no_sources',
          'invalid' || 'notFound' => 'notFound',
          'selection' || 'plan_expired' || 'changed' => 'changed',
          'rollback_failed' => 'rollback_failed',
          'nfo_write_failed' => 'nfo_write_failed',
          'nfo' => 'badNfo',
          _ => 'failed',
        };
        if (key == 'offline' ||
            key == 'notFound' ||
            key == 'version_rejected') {
          _notify(s.nameText(key));
        } else {
          setState(() {
            _error = key;
            _selected.clear();
          });
        }
        return;
      }
      if (action == 'repair-nfo') {
        ref.read(libraryRevisionProvider.notifier).bump();
        _notify("${s.nameText('wroteNfo')} · ${res['updated']}");
        await _request(_online ? 'online-result' : 'preview');
        return;
      }
      if (action == 'apply') {
        await NativeBridge.instance.movePlaybackPositions(res['paths']);
        if (!mounted) return;
        if (res['paths'] is Map) {
          ref.read(batchTitleReviewsProvider.notifier).discardPaths((res['paths'] as Map).keys.whereType<String>());
        }
        ref.read(libraryRevisionProvider.notifier).bump();
        await ref.read(downloadsProvider.notifier).send('list');
        if (!mounted) return;
        _notify(
          res['log_saved'] == false
              ? s.nameText('logMissing')
              : "${s.nameText('done')} · ${res['updated']}",
        );
        await _request(_online ? 'online-result' : 'preview');
        return;
      }
      final rows = (res['items'] as List)
          .whereType<Map>()
          .map(_Item.new)
          .toList();
      rows.sort((a, b) {
        final diff = (_rank[a.status] ?? 4).compareTo(_rank[b.status] ?? 4);
        return diff != 0 ? diff : a.number.compareTo(b.number);
      });
      final resolved = item == null
          ? null
          : rows.where((e) => e.id == item.id).firstOrNull;
      setState(() {
        _checked = res['checked'] as int;
        _catalogCount = res['catalog_count'] as int? ?? 0;
        _missingCount = res['missing_count'] as int? ?? 0;
        _repairs =
            (res['nfo_repairs'] as List? ?? const [])
                .whereType<Map>()
                .map(_NfoRepair.new)
                .toList()
              ..sort((a, b) => a.target.compareTo(b.target));
        _retryCount = res['retry_count'] as int? ?? 0;
        _sources = {
          for (final row in (res['sources'] as List? ?? const []))
            row['id'] as String: row['name'] as String,
        };
        if (fresh) {
          _online = res['online'] is Map;
          final job = res['online'] ?? res['online_job'];
          _job = job is Map ? _TitleJob(job) : null;
          final saved = ref.read(uiChoicesProvider).source(ChoiceGroup.originals);
          _source = saved ?? _job?.source ?? 'auto';
          _reconnecting = false;
          if (_job?.running == true) _schedulePoll();
        }
        _plan = res['plan_id'] as String;
        // Approval never carries over to a replacement title.
        if (item != null) _selected.remove(item.id);
        _index(rows);
        if (_filter != 'results' && resolved != null) {
          _filter = resolved.bucket;
        } else if (!_groups.containsKey(_filter)) {
          _filter = 'results';
        }
      });
      if (timer != null) {
        final job = _online ? _job : null;
        final readyMs = timer.elapsedMilliseconds;
        final count = _catalogCount;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted) return;
          logMetric({
            'event': 'name_check',
            'action': action,
            'ms': timer.elapsedMilliseconds,
            'ready_ms': readyMs,
            'total': job?.total ?? count,
            if (job != null) ...{
              'matched': job.matched,
              'failed': job.failed,
              'unverified': job.unverified,
              'pending': job.pending,
              'cached': job.cached,
              'reused': job.reused,
            },
          });
        });
      }
      if (item != null && resolved == null) {
        _notify(s.nameText('verified'));
      } else if (resolved?.status == 'missing') {
        _notify(s.nameText('notFound'));
      }
    } catch (_) {
      if (mounted) setState(() => _error = 'failed');
    } finally {
      if (mounted) setState(() => _busy = null);
    }
  }

  Future<void> _confirmApply() async {
    final s = ref.read(stringsProvider);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text("${s.nameText('apply')} (${_selected.length})"),
        scrollable: true,
        content: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              _items
                  .where((r) => _selected.contains(r.id))
                  .map((r) => r.number)
                  .join('  ·  '),
              style: TextStyle(
                fontWeight: FontWeight.w700,
                color: Theme.of(ctx).colorScheme.primary,
              ),
            ),
            const SizedBox(height: 12),
            Text(s.nameText('confirmApply')),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: Text(s.cancel),
          ),
          FilledButton(
            key: const Key('confirm-names'),
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(s.confirm),
          ),
        ],
      ),
    );
    if (mounted && ok == true) {
      await _request('apply');
    }
  }

  Future<void> _showRepairs() async {
    if (_busy != null || _repairs.isEmpty) return;
    final plan = _plan;
    final s = ref.read(stringsProvider);
    final keys = await showModalBottomSheet<List<String>>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: OpenAverPalette.of(context).surface,
      constraints: const BoxConstraints(maxWidth: 600),
      builder: (ctx) => _NfoRepairSheet(s, _repairs),
    );
    if (!mounted ||
        keys == null ||
        keys.isEmpty ||
        _busy != null ||
        plan != _plan) {
      return;
    }
    await _request('repair-nfo', nfoSelection: keys);
  }

  Future<void> _confirmQuery({
    _Item? item,
    bool retry = false,
    bool missingOnly = false,
  }) async {
    final s = ref.read(stringsProvider);
    if (_sources.isEmpty) {
      _notify(s.nameText('no_sources'));
      return;
    }
    final picked = await _picker.currentState?.present(
      number: item?.number,
      retryCount: retry ? _retryCount : null,
      missingCount: missingOnly ? _missingCount : null,
    );
    if (!mounted || picked == null || _busy != null) return;
    _source = picked.$1;
    ref.read(uiChoicesProvider).setSource(ChoiceGroup.originals, _source);
    if (item != null) {
      await _request('lookup', item: item, forceRefresh: picked.$2);
    } else {
      await _updateJob(
        retry
            ? 'online-retry'
            : missingOnly
            ? 'online-missing'
            : 'online-start',
        forceRefresh: picked.$2,
      );
    }
  }

  void _schedulePoll() {
    _poll?.cancel();
    _poll = Timer(
      Duration(seconds: _reconnecting ? 3 : 1),
      () => unawaited(_updateJob('online-status')),
    );
  }

  Future<void> _updateJob(String action, {bool forceRefresh = false}) async {
    final start =
        action == 'online-start' ||
        action == 'online-retry' ||
        action == 'online-missing';
    final polling = action == 'online-status';
    _poll?.cancel();
    final generation = ++_generation;
    if (!polling) setState(() => _busy = action);
    try {
      final res = await ref
          .read(apiClientProvider)
          .postJson(
            '/api/gallery/name-check/$action',
            data: start
                ? {
                    'plan_id': _plan,
                    'source': _source,
                    'confirmed': true,
                    if (forceRefresh) 'force_refresh': true,
                  }
                : {'job_id': _job!.id},
          );
      // A cancel request can overtake a pending status response.
      if (!mounted || generation != _generation) return;
      if (res['success'] != true) {
        setState(() {
          _job = null;
          _error = switch (res['error']) {
            'no_sources' => 'no_sources',
            'busy' => 'busy',
            _ => 'changed',
          };
        });
        return;
      }
      final job = _TitleJob(res);
      if (polling && job.running && !_reconnecting && job.sameProgress(_job)) {
        _schedulePoll();
        return;
      }
      setState(() {
        _job = job;
        _reconnecting = false;
        _selected.clear();
        _busy = null;
      });
      if (job.running) {
        _schedulePoll();
      } else {
        await _request('online-result');
      }
    } catch (_) {
      if (!mounted || generation != _generation) return;
      if (polling) {
        if (!_reconnecting) setState(() => _reconnecting = true);
        _schedulePoll();
      } else {
        // Starting a new network check automatically after a lost response
        // could repeat it. Reopen the local preview to find the current job.
        await _request('preview');
        if (mounted) _notify(ref.read(stringsProvider).nameText('failed'));
      }
    } finally {
      if (mounted && generation == _generation && !polling) {
        setState(() => _busy = null);
      }
    }
  }

  Future<void> _manual(_Item item) async {
    final s = ref.read(stringsProvider);
    var name = '';
    final title = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(s.nameText('manual')),
        scrollable: true,
        content: TextField(
          autofocus: true,
          maxLines: 3,
          minLines: 1,
          maxLength: 500,
          onChanged: (value) => name = value,
          decoration: InputDecoration(
            labelText: item.number,
            hintText: s.nameText('manual'),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: Text(s.cancel),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, name.trim()),
            child: Text(s.confirm),
          ),
        ],
      ),
    );
    if (mounted && title != null && title.isNotEmpty) {
      await _request('lookup', item: item, title: title);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final colors = OpenAverPalette.of(context);
    final busy = _busy != null;
    final running = _job?.running == true;
    final visible = _groups[_filter] ?? const <_Item>[];
    final ready = _filter == 'results' || _filter == 'ready'
        ? _readyIds
        : const <String>{};
    final page = PopScope(
      canPop: _busy != 'apply' && _busy != 'repair-nfo',
      child: Scaffold(
        appBar: AppBar(
          title: Text(s.nameText('heading')),
          actions: [
            IconButton(
              icon: Icon(
                _online && _error == null
                    ? Icons.folder_open_rounded
                    : Icons.refresh_rounded,
              ),
              tooltip: _online && _error == null
                  ? s.nameText('viewLocal')
                  : s.refresh,
              onPressed: busy || running ? null : () => _request('preview'),
            ),
          ],
        ),
        body: SafeArea(
          top: false,
          child: Column(
            children: [
              if (busy && !running) const LinearProgressIndicator(minHeight: 3),
              if (running && _error == null)
                Expanded(child: _progress(s, colors, _job!))
              else if (_error != null || _plan.isEmpty)
                Expanded(
                  child: Center(
                    child: Padding(
                      padding: const EdgeInsets.all(22),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            _error == null
                                ? Icons.folder_open_rounded
                                : Icons.info_outline,
                            size: 38,
                            color: colors.accent,
                          ),
                          const SizedBox(height: 12),
                          Text(
                            _error == null ? s.loading : s.nameText(_error!),
                            textAlign: TextAlign.center,
                          ),
                          if (_error != null)
                            TextButton(
                              onPressed: () => _request('preview'),
                              child: Text(s.refresh),
                            ),
                        ],
                      ),
                    ),
                  ),
                )
              else ...[
                Expanded(
                  child: ListView.separated(
                    key: ValueKey((_filter, _plan)),
                    padding: const EdgeInsets.all(14),
                    itemCount: 1 + visible.length,
                    separatorBuilder: (_, _) => const SizedBox(height: 12),
                    itemBuilder: (ctx, i) {
                      if (i == 0) return _summary(s, colors);
                      final item = visible[i - 1];
                      return _card(s, colors, item);
                    },
                  ),
                ),
                if (ready.isNotEmpty)
                  Material(
                    color: colors.surface,
                    shape: Border(top: BorderSide(color: colors.stroke)),
                    child: Padding(
                      padding: const EdgeInsets.fromLTRB(14, 8, 14, 12),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          CheckboxListTile(
                            controlAffinity: ListTileControlAffinity.leading,
                            contentPadding: EdgeInsets.zero,
                            dense: true,
                            title: Text(
                              "${s.nameText('all')} (${ready.length})",
                            ),
                            value: _selected.length == ready.length,
                            onChanged: busy
                                ? null
                                : (v) => setState(() {
                                    _selected.clear();
                                    if (v == true) _selected.addAll(ready);
                                  }),
                          ),
                          FilledButton.icon(
                            key: const Key('apply-names'),
                            onPressed: busy || _selected.isEmpty
                                ? null
                                : _confirmApply,
                            icon: const Icon(
                              Icons.drive_file_rename_outline_rounded,
                              size: 18,
                            ),
                            label: Text(
                              "${s.nameText('apply')} (${_selected.length})",
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
              ],
            ],
          ),
        ),
      ),
    );
    return Stack(
      fit: StackFit.expand,
      children: [
        RepaintBoundary(child: page),
        if (!running &&
            _error == null &&
            _plan.isNotEmpty &&
            _sources.isNotEmpty)
          _QueryDialog(
            key: _picker,
            s: s,
            sources: _sources,
            initial: _sources.containsKey(_source) ? _source : 'auto',
            count: _catalogCount,
          ),
      ],
    );
  }

  Widget _progress(AppStrings s, OpenAverPalette c, _TitleJob job) {
    final waiting = job.state == 'cancelling' || _busy == 'online-cancel';
    final source = job.source == 'auto'
        ? s.nameText('autoSource')
        : _sources[job.source] ?? job.source;
    return ListView(
      padding: const EdgeInsets.all(20),
      children: [
        Text(
          s.nameText('checking'),
          style: Theme.of(context).textTheme.titleLarge,
        ),
        const SizedBox(height: 10),
        Text(
          "${s.nameText('pickSource')} · $source",
          style: TextStyle(color: c.textSecondary),
        ),
        const SizedBox(height: 24),
        Text(
          "${job.done} / ${job.total}",
          style: TextStyle(
            color: c.accent,
            fontWeight: FontWeight.w700,
            fontSize: 26,
          ),
        ),
        const SizedBox(height: 10),
        LinearProgressIndicator(
          value: job.total == 0 ? 0 : job.done / job.total,
          minHeight: 7,
          borderRadius: BorderRadius.circular(8),
        ),
        const SizedBox(height: 12),
        _counters(s, c, job, interactive: false),
        const SizedBox(height: 18),
        Text(
          s.nameText(
            _reconnecting
                ? 'pollError'
                : waiting
                ? 'cancelling'
                : 'background',
          ),
          style: TextStyle(color: c.textSecondary, fontSize: 13, height: 1.5),
        ),
        const SizedBox(height: 18),
        OutlinedButton.icon(
          key: const Key('cancel-names-job'),
          icon: const Icon(Icons.stop_circle_outlined),
          label: Text(s.nameText('stopOnline')),
          onPressed: waiting ? null : () => _updateJob('online-cancel'),
        ),
      ],
    );
  }

  Widget _counters(
    AppStrings s,
    OpenAverPalette c,
    _TitleJob job, {
    required bool interactive,
  }) {
    final counts = {
      'failed': job.failed,
      'pending': job.pending,
      'unconfirmed': job.unverified,
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: 12,
          runSpacing: 4,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text(
              "${s.nameText('foundTitles')}  ${job.matched} / ${job.total}",
              style: TextStyle(color: c.accent, fontWeight: FontWeight.w600),
            ),
            Text(
              "${s.nameText('cacheHits')} ${job.cached}",
              style: TextStyle(fontSize: 13, color: c.textSecondary),
            ),
            if (job.reused > 0)
              Text(
                "${s.nameText('retained')} ${job.reused}",
                style: TextStyle(fontSize: 13, color: c.textSecondary),
              ),
          ],
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            for (final entry in counts.entries)
              if (interactive)
                _filterChip(s, c, entry.key, ids: entry.value)
              else
                Text(
                  '${s.nameText(_category(entry.key))} ${entry.value}',
                  style: TextStyle(color: c.textSecondary, fontSize: 13),
                ),
          ],
        ),
      ],
    );
  }

  Widget _summary(AppStrings s, OpenAverPalette c) {
    final differences = _groups['metadata']?.length ?? 0;
    final localHits = _online ? 0 : _cachedTitles;
    final subset = _online && _job?.missingOnly == true;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text(
              s.nameText(
                subset
                    ? 'missingReport'
                    : _online
                    ? 'onlineReport'
                    : 'local',
              ),
              style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w700),
            ),
            Text(
              "${s.nameText('checked')} · ${subset ? _job!.done : _checked}",
              style: TextStyle(color: c.textSecondary),
            ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          s.nameText(_online ? 'onlineNote' : 'note'),
          style: TextStyle(color: c.textSecondary, fontSize: 13, height: 1.5),
        ),
        if (localHits > 0)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              s.nameText('localCache').replaceFirst('@n', localHits.toString()),
              style: TextStyle(
                color: c.textSecondary,
                fontSize: 13,
                height: 1.5,
              ),
            ),
          ),
        if (_online && _job != null) ...[
          const SizedBox(height: 8),
          _counters(s, c, _job!, interactive: true),
          if (_job!.state == 'cancelled' ||
              _job!.state == 'interrupted' ||
              _job!.stopReason.isNotEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 8),
              child: Text(
                s.nameText(switch (_job!.stopReason) {
                  'version_rejected' => 'version_rejected',
                  'blocked' => 'accessPaused',
                  _ => _job!.state == 'cancelled' ? 'cancelled' : 'interrupted',
                }),
                style: TextStyle(color: c.warning, fontSize: 13),
              ),
            ),
          if (differences > 0)
            Align(
              alignment: AlignmentDirectional.centerStart,
              child: TextButton.icon(
                key: const Key('metadata-differences'),
                icon: Icon(
                  _filter == 'metadata'
                      ? Icons.close_rounded
                      : Icons.info_outline_rounded,
                  size: 18,
                ),
                onPressed: _busy == null
                    ? () => setState(() {
                        _filter = _filter == 'metadata'
                            ? 'results'
                            : 'metadata';
                      })
                    : null,
                label: Text("${s.nameText('localDiff')} ($differences)"),
              ),
            ),
          if (_retryCount > 0)
            FilledButton.tonalIcon(
              key: const Key('retry-names-job'),
              style: _queryButtonStyle,
              onPressed: _busy != null
                  ? null
                  : () => _confirmQuery(retry: true),
              icon: const Icon(Icons.replay_rounded, size: 18),
              label: Text("${s.nameText('retryOnline')} ($_retryCount)"),
            ),
        ],
        if (_catalogCount > 0 ||
            _online ||
            _job != null ||
            _repairs.isNotEmpty) ...[
          const SizedBox(height: 8),
          Wrap(
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 6,
            children: [
              if (_repairs.isNotEmpty)
                FilledButton.icon(
                  key: const Key('repair-nfo'),
                  style: _queryButtonStyle,
                  onPressed: _busy == null ? _showRepairs : null,
                  icon: const Icon(Icons.description_outlined, size: 18),
                  label: Text(
                    "${s.nameText('repairNfo')} (${_repairs.length})",
                  ),
                ),
              if (!_online && _missingCount > 0)
                FilledButton.tonalIcon(
                  key: const Key('online-missing'),
                  style: _queryButtonStyle,
                  onPressed: _busy == null
                      ? () => _confirmQuery(missingOnly: true)
                      : null,
                  icon: const Icon(Icons.manage_search_rounded, size: 18),
                  label: Text("${s.nameText('queryMissing')} ($_missingCount)"),
                ),
              if (_catalogCount > 0)
                FilledButton.tonalIcon(
                  key: const Key('online-all'),
                  style: _queryButtonStyle,
                  onPressed: _busy == null ? () => _confirmQuery() : null,
                  icon: const Icon(Icons.travel_explore_rounded, size: 18),
                  label: Text(
                    s.nameText(_online ? 'onlineAgain' : 'allOnline'),
                  ),
                ),
              if (_online)
                TextButton(
                  key: const Key('local-names'),
                  onPressed: _busy == null ? () => _request('preview') : null,
                  child: Text(s.nameText('viewLocal')),
                )
              else if (_job != null)
                TextButton(
                  key: const Key('last-online-report'),
                  onPressed: _busy == null
                      ? () => _request('online-result')
                      : null,
                  child: Text(s.nameText('lastReport')),
                ),
            ],
          ),
        ],
        if (_items.isEmpty ||
            (_filter == 'results' && !_groups.containsKey('results')))
          Padding(
            padding: const EdgeInsets.only(top: 20, bottom: 8),
            child: Column(
              children: [
                Icon(
                  _checked > 0
                      ? Icons.check_circle_outline_rounded
                      : Icons.folder_open,
                  size: 42,
                  color: c.accent,
                ),
                const SizedBox(height: 12),
                Text(
                  s.nameText(_checked > 0 ? 'passed' : 'noItems'),
                  textAlign: TextAlign.center,
                ),
              ],
            ),
          ),
        if (!_online && _missingCount > 0 && _repairs.isEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              s.nameText('nfoHelp'),
              style: TextStyle(color: c.textSecondary, fontSize: 12),
            ),
          ),
        if (_items.isNotEmpty) ...[
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              for (final key in [
                'results',
                'ready',
                if (!_online || _groups.containsKey('missing')) 'missing',
                'limited',
                'blocked',
                if (_online || _groups.containsKey('matched')) 'matched',
              ])
                _filterChip(s, c, key),
            ],
          ),
        ],
      ],
    );
  }

  Widget _filterChip(AppStrings s, OpenAverPalette c, String key, {int? ids}) {
    final rows = _groups[key]?.length ?? 0;
    final label = key == 'results' && _online ? 'review' : _category(key);
    final selected = _filter == key;
    return _FlatChoice(
      key: Key('names-filter-$key'),
      palette: c,
      selected: selected,
      label: "${s.nameText(label)} ${ids ?? rows}",
      onTap: _busy == null && rows > 0
          ? () => setState(() => _filter = selected ? 'results' : key)
          : null,
    );
  }

  // Split changed pairs once, on first display. Unchanged names avoid
  // segmenting potentially long Unicode titles altogether.
  Widget _diffText(
    _Item item,
    String before,
    String after,
    bool target,
    OpenAverPalette c,
  ) {
    final style = TextStyle(
      fontSize: target ? 14 : 13,
      fontWeight: target ? FontWeight.w600 : FontWeight.normal,
      height: 1.42,
      color: target ? c.textPrimary : c.textSecondary,
    );
    if (before == after) return Text(before, style: style);
    final diff = item.diff(before, after);
    final color = target ? c.accent : c.warning;
    return Text.rich(
      TextSpan(
        children: [
          TextSpan(text: (target ? '→ ' : '') + diff.prefix),
          TextSpan(
            text: target ? diff.newText : diff.oldText,
            style: TextStyle(
              color: color,
              fontWeight: FontWeight.w700,
              backgroundColor: color.withValues(alpha: .12),
            ),
          ),
          TextSpan(text: diff.suffix),
        ],
      ),
      style: style,
    );
  }

  Widget _card(AppStrings s, OpenAverPalette c, _Item item) {
    final busy = _busy != null;
    final checked = _selected.contains(item.id);
    final missing = item.status == 'missing';
    final tone = item.ready
        ? c.accent
        : item.status == 'limited' || item.status == 'matched'
        ? c.textSecondary
        : c.warning;
    Widget names(IconData icon, String type, String oldName, String newName) {
      return Padding(
        padding: const EdgeInsets.only(top: 9),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Icon(
                icon,
                size: 18,
                color: c.textSecondary,
                semanticLabel: s.nameText(type),
              ),
            ),
            const SizedBox(width: 9),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _diffText(
                    item,
                    oldName,
                    item.ready ? newName : oldName,
                    false,
                    c,
                  ),
                  if (item.ready && oldName != newName)
                    Padding(
                      padding: const EdgeInsets.only(top: 4),
                      child: _diffText(item, oldName, newName, true, c),
                    ),
                ],
              ),
            ),
          ],
        ),
      );
    }

    return DecoratedBox(
      decoration: BoxDecoration(
        color: c.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: checked ? c.accent : c.stroke),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Wrap(
                    spacing: 10,
                    runSpacing: 6,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      if (item.number.isNotEmpty)
                        Text(
                          item.number,
                          style: const TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 9,
                          vertical: 4,
                        ),
                        decoration: BoxDecoration(
                          color: tone.withValues(alpha: .12),
                          borderRadius: BorderRadius.circular(8),
                        ),
                        child: Text(
                          s.nameText(
                            item.ready
                                ? item.source == 'manual'
                                      ? 'manualSource'
                                      : item.source
                                : _online && missing
                                ? _category(item.bucket)
                                : item.status,
                          ),
                          style: TextStyle(
                            color: tone,
                            fontWeight: FontWeight.w600,
                            fontSize: 12,
                          ),
                        ),
                      ),
                      if (item.provider.isNotEmpty)
                        Text(
                          item.cached
                              ? "${item.provider} · ${s.nameText('cachedTitle')}"
                              : item.provider,
                          style: TextStyle(
                            color: c.textSecondary,
                            fontSize: 12,
                          ),
                        ),
                    ],
                  ),
                ),
                if (item.ready)
                  Checkbox(
                    key: Key('select-${item.id}'),
                    value: checked,
                    semanticLabel: item.number,
                    onChanged: busy
                        ? null
                        : (v) => setState(() {
                            if (v == true) {
                              _selected.add(item.id);
                            } else {
                              _selected.remove(item.id);
                            }
                          }),
                  ),
              ],
            ),
            if (item.ready)
              Text(
                s.nameText(item.difference),
                style: TextStyle(
                  color: c.textPrimary,
                  fontWeight: FontWeight.w600,
                  fontSize: 13,
                ),
              ),
            names(
              Icons.folder_open_rounded,
              'folder',
              item.oldFolder,
              item.newFolder,
            ),
            for (final pair in item.files)
              names(Icons.movie_outlined, 'file', pair.$1, pair.$2),
            if (item.original.isNotEmpty && (!item.ready || item.limited)) ...[
              const SizedBox(height: 10),
              Text(
                s.nameText('original'),
                style: TextStyle(
                  color: c.textMuted,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
              const SizedBox(height: 3),
              Text(
                item.original,
                style: TextStyle(
                  color: c.textPrimary,
                  fontSize: 13,
                  height: 1.42,
                ),
              ),
            ],
            if (item.localName.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  "${s.nameText(item.localSource)} · ${item.localName}",
                  style: TextStyle(
                    color: c.textSecondary,
                    fontSize: 13,
                    height: 1.4,
                  ),
                ),
              ),
            if (item.ready && item.limited)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  s.nameText('fit'),
                  style: TextStyle(color: c.textSecondary, fontSize: 13),
                ),
              ),
            if (item.companions > 0 && item.ready)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  "+ ${item.companions}  ${s.nameText('files')}",
                  style: TextStyle(color: c.textMuted, fontSize: 12),
                ),
              ),
            if (item.reason == 'number' && item.numberEvidence.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Wrap(
                  spacing: 12,
                  runSpacing: 4,
                  children: [
                    for (final e in item.numberEvidence.entries)
                      Text(
                        "${e.key == 'nfo' ? 'NFO' : s.nameText(e.key)} · ${e.value}",
                        style: TextStyle(color: c.textSecondary, fontSize: 13),
                      ),
                  ],
                ),
              ),
            if (!item.ready && item.reason.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Text(
                  s.nameText(switch (item.reason) {
                    'nfo' => 'badNfo',
                    'notFound' => 'noHit',
                    _ => item.reason,
                  }),
                  style: TextStyle(
                    color: missing || item.limited
                        ? c.textSecondary
                        : c.warning,
                    fontSize: 13,
                  ),
                ),
              ),
            if (!_online &&
                (missing || (item.cached && item.status != 'blocked')))
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Wrap(
                  alignment: WrapAlignment.end,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: 6,
                  children: [
                    TextButton(
                      onPressed: busy ? null : () => _manual(item),
                      child: Text(s.nameText('manual')),
                    ),
                    FilledButton.tonalIcon(
                      key: Key('lookup-${item.id}'),
                      style: _queryButtonStyle,
                      onPressed: busy ? null : () => _confirmQuery(item: item),
                      icon: const Icon(Icons.travel_explore_rounded, size: 18),
                      label: Text(s.nameText('lookup')),
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}
