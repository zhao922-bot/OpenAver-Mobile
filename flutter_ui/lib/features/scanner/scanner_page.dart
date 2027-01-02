import 'dart:async';
import 'dart:math' as math;

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/library_maintenance_strings.dart';
import '../../core/metadata_labels.dart';
import '../../core/name_check_strings.dart';
import '../../core/native_bridge.dart';
import '../../core/rating_audit_page.dart';
import '../../core/rating_audit_strings.dart';
import '../settings/ai_backfill_bar.dart';
import '../shared/browse_dir_sheet.dart';
import '../shared/openaver_image.dart';
import '../shared/hidden_tags.dart';
import '../shared/thumbnail_warmup.dart';
import '../shared/prompt_dialog.dart';
import '../task_center/task_center.dart';
import 'library_maintenance.dart';
import 'metadata_source_sheet.dart';
import 'name_check_page.dart';
import 'title_review.dart';

class ScannerPage extends ConsumerStatefulWidget {
  const ScannerPage({super.key});

  @override
  ConsumerState<ScannerPage> createState() => _ScannerPageState();
}

enum _LibraryTranslation { titles, plots }

class _ScannerPageState extends ConsumerState<ScannerPage> {
  int _totalVideos = 0, _versions = 0, _files = 0;
  bool _resetting = false;
  bool _choosingFolder = false;
  bool _needsFolder = false;
  (ApiClient, int)? _statsFor;
  int _statsRequest = 0;
  bool _choosingSources = false;
  _LibraryTranslation? _loadingTranslation;
  String? _loadError;

  CancelToken? _taskCancel;
  TaskJob? _centerJob;
  bool _taskFinished = false;
  bool get _runningTask => _taskCancel != null;
  String _taskLabel = '';
  double? _progress;
  String _statusLine = '';
  final List<String> _logs = [];
  final _translationFailures = <String, String>{};

  @override
  void dispose() {
    final cancel = _taskCancel;
    if (cancel != null && !cancel.isCancelled) cancel.cancel();
    super.dispose();
  }

  Future<void> _loadStats() async {
    final api = ref.read(apiClientProvider);
    final request = ++_statsRequest;
    _statsFor = (api, ref.read(libraryRevisionProvider));
    bool current() => mounted && request == _statsRequest && identical(ref.read(apiClientProvider), api);
    try {
      final resp = await api.getJson('/api/gallery/stats');
      if (!current()) return;
      final data = (resp['data'] as Map?) ?? const {};
      setState(() {
        _totalVideos = (data['total'] as num?)?.toInt() ?? 0;
        _versions = _taskInt(data['versions']) ?? 0;
        _files = _taskInt(data['files']) ?? 0;
        _needsFolder = data['has_directories'] == false;
        _loadError = null;
      });
    } catch (e) {
      debugPrint('Scanner _loadStats error: $e');
      if (current()) {
        setState(() => _loadError = e.toString());
      }
    }
  }

  Future<void> _startScan() async {
    if (_runningTask || _choosingFolder) return;
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    if (_needsFolder) {
      setState(() => _choosingFolder = true);
      try {
        final native = NativeBridge.instance;
        if (!await native.hasStorageAccess() && !await native.openStoragePermission()) {
          if (mounted) _toast(strings.grantFolderAccess);
          return;
        }
        if (!mounted || ref.read(apiClientProvider) != api) return;
        final path = await BrowseDirSheet.pickFolder(context, api);
        if (!mounted || path == null || path.isEmpty || ref.read(apiClientProvider) != api) return;
        final response = await api.putJson('/api/config/first-library-folder', data: {'path': path});
        if (!mounted || ref.read(apiClientProvider) != api) return;
        if (response['success'] != true) {
          if (response['reason'] == 'configured') {
            await _loadStats();
          } else {
            _toast((response['error'] ?? strings.saveFailed).toString());
          }
          return;
        }
        setState(() => _needsFolder = false);
        ref.read(firstLibraryFolderProvider.notifier).added(path);
        ref.read(libraryRevisionProvider.notifier).bump();
        final scan = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: Text(strings.saved),
            scrollable: true,
            content: Text(path),
            actions: [
              TextButton(onPressed: () => Navigator.pop(ctx, false), child: Text(strings.cancel)),
              FilledButton(onPressed: () => Navigator.pop(ctx, true), child: Text(strings.scanNow)),
            ],
          ),
        );
        if (scan != true || !mounted || ref.read(apiClientProvider) != api) return;
      } catch (_) {
        if (mounted) _toast(strings.saveFailed);
        return;
      } finally {
        if (mounted) setState(() => _choosingFolder = false);
      }
    }
    await _runSseTask(label: strings.scanLibrary, path: '/api/gallery/generate');
  }

  Future<void> _runSseTask({
    required String label,
    required String path,
    String method = 'GET',
    Object? data,
    Map<String, dynamic>? queryParameters,
    String? taskSubject,
  }) async {
    if (!mounted || _runningTask) return;
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final center = TaskCenter.forApi(api);
    final kind = switch (path) {
      '/api/gallery/generate' => TaskKind.scan,
      metadataBackfillPath => TaskKind.metadataBackfill,
      _ => null,
    };
    var partialFields = 0;
    final translatedPaths = <String>{};
    final isTranslation = path == '/api/gallery/backfill-titles' ||
        path == '/api/gallery/translate-library-plots';
    final progressClock = Stopwatch()..start();
    var lastProgressMs = -120;
    final cancel = CancelToken();
    setState(() {
      _taskCancel = cancel;
      _taskFinished = false;
      _taskLabel = label;
      _progress = null;
      _statusLine = strings.starting;
      _logs.clear();
      _translationFailures.clear();
    });
    final keepAlive = NativeBridge.instance.acquireTaskKeepAlive();
    final job = kind == null ? null : center.begin(kind, subject: taskSubject);
    _centerJob = job;
    if (job != null) {
      job.setCancel(() async => _cancelTask(), available: () => !_taskFinished);
    } else {
      center.actionsChanged();
    }

    if (job != null) {
      job.setRetry(
        () async {
          unawaited(_runSseTask(
            label: label,
            path: path,
            method: method,
            data: data,
            taskSubject: taskSubject,
          ));
        },
        available: () => mounted && !_runningTask && !_choosingSources &&
            identical(api, ref.read(apiClientProvider)),
      );
    }

    final warmup = ref.read(thumbnailWarmupProvider);
    var artworkUpdated = false;
    final changesLibrary = kind == TaskKind.scan || kind == TaskKind.metadataBackfill;
    final releaseIdle = changesLibrary ? warmup.pause() : null;
    try {
      await for (final event in api.streamSse(
        path,
        method: method,
        queryParameters: queryParameters,
        data: data,
        cancelToken: cancel,
      )) {
        if (!mounted || cancel.isCancelled) break;
        // The server closes the stream after its terminal event and cleanup.
        if (_taskFinished) continue;
        final msg = _taskText(event.data['message'] ?? event.data['status']);
        if (event.type == 'done') {
          final rawSummary = event.data['summary'];
          final summary = rawSummary is Map ? rawSummary : const {};
          final cancelled = event.data['cancelled'] == true ||
              summary['cancelled'] == true;
          // Metadata progress counts videos, while its summary counts fields.
          final total = kind == TaskKind.metadataBackfill
              ? job?.total
              : _taskInt(summary['total']);
          final failed = _taskInt(summary['failed'] ?? event.data['scan_errors']);
          final failedItems = summary['failed_items'];
          final items = failedItems is List ? failedItems.whereType<Map>() : null;
          final hasFailures = failed != null && failed > 0;
          if (isTranslation && items != null) {
            for (final item in items) {
              _recordTranslationFailure(item, strings);
            }
          }
          var doneLine = msg;
          final skipped = _taskInt(summary['skipped']) ?? 0;
          final savedFields = summary['fields_filled'];
          if (kind == TaskKind.metadataBackfill && savedFields is Map) {
            artworkUpdated = (_taskInt(savedFields['cover']) ?? 0) > 0 ||
                (_taskInt(savedFields['samples']) ?? 0) > 0;
          }
          final success = _taskInt(summary['success']);
          var allFailed = false;
          if (!cancelled && kind == TaskKind.metadataBackfill) {
            // Partial writes count in fields_filled and failed, but not success.
            // Use the result events as a fallback, never add them twice.
            final counts = summary['fields_filled'];
            final saved = counts is Map
                ? MetadataField.values.fold<int>(0, (sum, field) =>
                    sum + (_taskInt(counts[field.name]) ?? 0))
                : 0;
            final updated = math.max(saved, (success ?? 0) + partialFields);
            allFailed = hasFailures && updated == 0;
            if (updated > (success ?? 0)) {
              doneLine = strings.rescrapeSummary(updated, failed ?? 0, skipped);
            } else if (success != null) {
              doneLine = strings.metadataSummary(success, failed ?? 0, skipped);
            }
            if (summary.containsKey('title_candidates') && api == ref.read(apiClientProvider)) {
              final suggestions = TitleCandidate.read(summary['title_candidates']);
              ref.read(batchTitleReviewsProvider.notifier).replace(suggestions);
              if (suggestions.isNotEmpty) {
                doneLine = '$doneLine\n${strings.titleSuggestionCount(suggestions.length)}';
              }
            }
            final details = _taskInt(summary['details_count']) ?? 0;
            if (details > 0) doneLine = '$doneLine\n${strings.detailsFilled(details)}';
            if (summary['tag_results'] case {
              'source': final String source,
              'fetched': final int fetched,
              'kept': final int kept,
              'failed': final int tagFailures,
            }) {
              final tags = strings.tagSourceSummary(source, fetched, kept, tagFailures);
              doneLine = '$doneLine\n$tags';
            }
          }
          if (!cancelled && doneLine.isEmpty &&
              (event.data['video_count'] is num || event.data['stats'] is Map)) {
            final value = event.data['work_stats'] ?? event.data['stats'];
            final stats = value is Map ? value : const {};
            doneLine = strings.scanSummary(
              _taskInt(event.data['video_count']) ?? 0,
              _taskInt(stats['inserted']) ?? 0,
              _taskInt(stats['updated']) ?? 0,
              _taskInt(stats['deleted']) ?? 0,
            );
            if (event.data['file_stats'] case {
              'scanned': final int scanned,
              'cached': final int cached,
              'parsed': final int parsed,
            }) {
              doneLine = '$doneLine\n${strings.scanFileSummary(scanned, cached, parsed)}';
            }
            if (hasFailures) doneLine = '$doneLine\n${strings.scanSkipped(failed)}';
          }
          final status = switch ((cancelled, allFailed)) {
            (true, _) => TaskStatus.cancelled,
            (_, true) => TaskStatus.failed,
            _ => TaskStatus.succeeded,
          };
          job?.report(
            status: status,
            message: doneLine,
            current: cancelled ? null : total ?? job.total,
            total: total,
            failureCount: failed,
            failureExamples: items?.map((item) {
              final number = _taskText(item['number'] ?? item['file_path']);
              final field = MetadataField.values.asNameMap()[item['element']]?.label(strings) ?? '';
              final source = _taskText(item['source']);
              final error = _taskText(item['error']);
              return [number, field, source, error].where((text) => text.isNotEmpty).join(' · ');
            }),
          );
          _finishTask(
            doneLine.isNotEmpty ? doneLine : switch (status) {
              TaskStatus.cancelled => strings.taskCancelled,
              TaskStatus.failed => strings.taskFailed,
              _ => hasFailures ? strings.taskCenterCompletedWithFailures : strings.taskDone,
            },
            marker: switch (status) {
              TaskStatus.cancelled => '■',
              TaskStatus.failed => '✖',
              _ => hasFailures ? '⚠' : '✔',
            },
            completed: status == TaskStatus.succeeded,
          );
        } else if (event.type == 'error') {
          final message = msg.isNotEmpty ? msg : strings.taskFailed;
          job?.report(status: TaskStatus.failed, message: message);
          _finishTask(message, marker: '✖');
        } else if (event.type == 'progress' || event.type == 'result-item') {
          final current = _taskInt(event.data['current']);
          final total = _taskInt(event.data['total']);
          final failedTranslation = isTranslation && event.type == 'result-item' &&
              event.data['success'] == false && event.data['skipped'] != true;
          final errorText = failedTranslation
              ? _recordTranslationFailure(event.data, strings)
              : _taskText(event.data['error']);
          if (path == '/api/gallery/backfill-titles' && event.type == 'result-item' &&
              event.data['success'] == true) {
            if (event.data['file_path'] case final String file) translatedPaths.add(file);
            if (event.data['member_paths'] case final List files) {
              translatedPaths.addAll(files.whereType<String>());
            }
          }
          if (kind == TaskKind.metadataBackfill && event.type == 'result-item' &&
              event.data['partial'] == true) {
            partialFields++;
          }
          // One movie may emit multiple field events in the same frame. Count
          // all writes, but limit ordinary redraws and notification updates.
          if (kind == TaskKind.metadataBackfill && errorText.isEmpty &&
              event.data['cf_wait'] != true && event.data['partial'] != true &&
              total != null && total >= 10 && current != total) {
            final now = progressClock.elapsedMilliseconds;
            if (now - lastProgressMs < 120) continue;
            lastProgressMs = now;
          }
          if (current != null && total != null && total > 0) {
            keepAlive.updateProgress(current, total);
          }
          job?.report(
            current: current,
            total: total,
            message: msg.isNotEmpty ? msg : null,
            failureCount: _taskInt(event.data['failed']),
            failureExample: event.type == 'result-item' ? errorText : null,
          );
          setState(() {
            if (current != null && total != null && total > 0) {
              _progress = (current / total).clamp(0.0, 0.99);
            }
            if (msg.isNotEmpty) {
              _statusLine = msg;
            } else if (current != null && total != null && total > 0) {
              _statusLine = '$current / $total';
            }
            if (event.type == 'result-item' && errorText.isNotEmpty) {
              _appendTaskLog(errorText);
            }
          });
        } else if (event.type == 'log' && msg.isNotEmpty) {
          if (kind == TaskKind.scan) {
            switch (event.data['level']) {
              case 'error':
                job?.report(failureExample: msg);
              case 'warn' || 'warning':
                job?.report(warningExample: msg);
            }
          }
          setState(() => _appendTaskLog(msg));
        }
      }
      if (mounted && !cancel.isCancelled && !_taskFinished) {
        job?.report(status: TaskStatus.interrupted, message: strings.taskStreamInterrupted);
        _finishTask(strings.taskStreamInterrupted, marker: '✖');
      }
    } catch (e) {
      if (mounted && !cancel.isCancelled && !_taskFinished) {
        debugPrint('Scanner SSE error: ${e.runtimeType}');
        job?.report(status: TaskStatus.interrupted, message: strings.taskStreamInterrupted);
        _finishTask(strings.requestFailed('$e'), marker: '✖');
      }
    } finally {
      if (job?.isActive == true) {
        job!.report(
          status: mounted && cancel.isCancelled ? TaskStatus.cancelled : TaskStatus.interrupted,
          message: mounted && cancel.isCancelled ? strings.taskAborted : strings.taskStreamInterrupted,
        );
      }
      keepAlive.release();
      releaseIdle?.call();
      if (mounted) {
        setState(() {
          _centerJob = null;
          _taskCancel = null;
        });
        center.actionsChanged();
        if (translatedPaths.isNotEmpty && ref.read(apiClientProvider) == api) {
          ref.read(batchTitleReviewsProvider.notifier).discardPaths(translatedPaths);
        }
        final scanned = kind == TaskKind.scan && job?.status == TaskStatus.succeeded;
        if ((scanned || artworkUpdated) && ref.read(apiClientProvider) == api) {
          final revision = OpenAverNetworkImage.refreshGallery(api);
          unawaited(NativeBridge.instance.saveGalleryRevision(revision));
          warmup.afterScan();
          if (scanned) unawaited(AiBackfillTask.refreshKnown(api));
        }
        ref.read(libraryRevisionProvider.notifier).bump();
      }
    }
  }

  void _cancelTask() {
    final cancel = _taskCancel;
    if (cancel == null || _taskFinished) return;
    final message = ref.read(stringsProvider).taskAborted;
    _finishTask(message);
    _centerJob?.report(status: TaskStatus.cancelling);
    cancel.cancel();
  }

  String _recordTranslationFailure(Map item, AppStrings strings) {
    final path = _taskText(item['file_path'] ?? item['path']);
    final number = _taskText(item['number']);
    final file = path.replaceAll('\\', '/').split('/').last;
    final id = number.isNotEmpty ? number : file;
    final reason = _taskText(item['error']);
    final detail = reason.isEmpty ? strings.translateFailed : reason;
    final line = id.isEmpty ? detail : '$id · $detail';
    _translationFailures[path.isNotEmpty ? path : line] = line;
    return line;
  }

  Future<void> _showTranslationFailures(AppStrings strings) async {
    final rows = _translationFailures.values.toList(growable: false);
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (context) => SafeArea(
        top: false,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * .7),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ListTile(
                title: Text(_taskLabel),
                subtitle: Text(strings.taskCenterFailureCount(rows.length)),
                trailing: IconButton(
                  tooltip: strings.close,
                  icon: const Icon(Icons.close_rounded),
                  onPressed: () => Navigator.pop(context),
                ),
              ),
              const Divider(height: 1),
              Flexible(
                child: ListView.separated(
                  padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 12),
                  shrinkWrap: true,
                  itemCount: rows.length,
                  separatorBuilder: (_, _) => const Divider(height: 25),
                  itemBuilder: (_, i) => SelectableText(rows[i]),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  static String _taskText(Object? value) => value?.toString().trim() ?? '';
  static int? _taskInt(Object? value) => value is num ? value.toInt() : null;


  void _finishTask(String message, {String marker = '', bool completed = false}) {
    setState(() {
      _taskFinished = true;
      if (completed) _progress = 1.0;
      _statusLine = message;
      _appendTaskLog(marker.isEmpty ? message : '$marker $message');
    });
  }

  void _appendTaskLog(String message) {
    _logs.add(message);
    if (_logs.length > 200) _logs.removeAt(0);
  }

  Future<void> _openMetadataSources() async {
    if (_runningTask || _choosingSources) return;
    final api = ref.read(apiClientProvider);
    final strings = ref.read(stringsProvider);
    _choosingSources = true;
    try {
      final selection = await showModalBottomSheet<SourceSelection>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (_) => MetadataSourceSheet(api: api, strings: strings),
      );
      if (selection == null || selection.isEmpty || !mounted ||
          !identical(api, ref.read(apiClientProvider))) {
        return;
      }
      unawaited(_runSseTask(
        label: strings.metadataBackfill,
        path: metadataBackfillPath,
        method: 'POST',
        data: selection.request,
        taskSubject: selection.entries
            .map((entry) => '${entry.key.label(strings)} · ${entry.value.label}')
            .join(', '),
      ));
    } finally {
      _choosingSources = false;
    }
  }

  Future<void> _previewTranslation(_LibraryTranslation kind) async {
    if (_runningTask || _loadingTranslation != null) return;
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final titles = kind == _LibraryTranslation.titles;
    final label = titles ? strings.backfillTitles : strings.translatePendingPlots;
    setState(() => _loadingTranslation = kind);
    try {
      final resp = await api.getJson(
        titles ? '/api/gallery/title-translation-preview' : '/api/gallery/plot-translation-preview',
        queryParameters: titles ? {'check_files': true} : null,
      );
      if (!mounted || ref.read(apiClientProvider) != api || _runningTask) return;
      if (resp['success'] != true) {
        _toast((resp['error'] ?? strings.taskFailed).toString());
        return;
      }
      final data = resp['data'] as Map? ?? resp;
      final count = _taskInt(data[titles ? 'untranslated_titles' : 'untranslated_plots']);
      final scope = _taskText(data['scope_id']);
      if (count == null || count < 0 || (count > 0 && scope.isEmpty)) {
        _toast(strings.taskFailed);
        return;
      }
      final emptyLabel = titles ? strings.noPendingTitles : strings.noPendingPlots;
      final description = titles
          ? strings.libraryTitlesConfirm
          : count > 0 ? strings.libraryPlotsConfirm : strings.libraryPlotsEmpty;
      final summary = [_translationSummary(kind, data, strings), strings.scopeSummary(data)]
          .where((text) => text.isNotEmpty).join('\n');
      final skippedTitles = <String, String>{
        if (titles && (_taskInt(data['number_only_titles']) ?? 0) > 0)
          'number_only_numbers': strings.numberOnlyTitles(_taskInt(data['number_only_titles'])!),
        if (titles && (_taskInt(data['blocked_titles']) ?? 0) > 0)
          'blocked_numbers': strings.blockedTitles(_taskInt(data['blocked_titles'])!),
      };
      final reviewCount = _taskInt(data['review_count']) ?? 0;
      final numbers = (data['review_numbers'] as List?)?.whereType<String>().join('  ·  ') ?? '';
      final shortNumbers = !titles && data['short_plot_numbers'] is List
          ? (data['short_plot_numbers'] as List).whereType<String>().toList()
          : const <String>[];
      setState(() => _loadingTranslation = null);
      final confirmed = await showModalBottomSheet<bool>(
        context: context,
        showDragHandle: true,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (ctx) {
          final theme = Theme.of(ctx);
          return SafeArea(
            top: false,
            child: ConstrainedBox(
              constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(ctx).height * .75),
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(20, 0, 20, 16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(count > 0 ? label : emptyLabel, style: theme.textTheme.titleLarge),
                    const SizedBox(height: 10),
                    Text(description, style: theme.textTheme.bodyMedium),
                    if (summary.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Text(!titles && data['has_multipart'] == true
                              ? '$summary\n${strings.plotCountNote}'
                              : summary,
                          style: theme.textTheme.bodySmall?.copyWith(color: OpenAverPalette.of(ctx).textMuted)),
                    ],
                    for (final group in skippedTitles.entries)
                      _skippedTitleGroup(ctx, group.key, group.value, data[group.key]),
                    if (reviewCount > 0) ...[
                      const SizedBox(height: 12),
                      DecoratedBox(
                        key: const Key('translation-review'),
                        decoration: BoxDecoration(
                          color: theme.colorScheme.surfaceContainerHigh,
                          borderRadius: BorderRadius.circular(12),
                        ),
                        child: Padding(
                          padding: const EdgeInsets.all(12),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Icon(Icons.info_outline_rounded, size: 20, color: theme.colorScheme.primary),
                              const SizedBox(width: 10),
                              Expanded(child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(strings.translationReview(reviewCount), style: theme.textTheme.bodySmall),
                                  if (numbers.isNotEmpty) ...[
                                    const SizedBox(height: 6),
                                    SelectableText(numbers, minLines: 1, maxLines: 4, style: theme.textTheme.labelLarge),
                                  ],
                                ],
                              )),
                            ],
                          ),
                        ),
                      ),
                    ],
                    if (shortNumbers.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      ExpansionTile(
                        key: const Key('short-plot-hint'),
                        tilePadding: EdgeInsets.zero,
                        shape: const Border(),
                        collapsedShape: const Border(),
                        title: Text(strings.shortPlotHint(shortNumbers.length), style: theme.textTheme.bodyMedium),
                        childrenPadding: const EdgeInsets.only(bottom: 8),
                        expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Text(strings.shortPlotNote, style: theme.textTheme.bodySmall),
                          const SizedBox(height: 8),
                          SelectableText(shortNumbers.join('  ·  '), style: theme.textTheme.labelLarge),
                        ],
                      ),
                    ],
                    const SizedBox(height: 16),
                    if (count > 0)
                      FilledButton.icon(
                        key: Key(titles ? 'translate-library-titles' : 'translate-library-plots'),
                        icon: const Icon(Icons.translate_rounded),
                        label: Text(titles ? strings.translateAllTitles(count) : strings.translateAllPlots(count)),
                        onPressed: () => Navigator.pop(ctx, true),
                      ),
                    TextButton(
                      onPressed: () => Navigator.pop(ctx),
                      child: Text(count > 0 ? strings.cancel : strings.close),
                    ),
                  ],
                ),
              ),
            ),
          );
        },
      );
      if (confirmed != true || !mounted || ref.read(apiClientProvider) != api || _runningTask) return;
      await _runSseTask(
        label: label,
        path: titles ? '/api/gallery/backfill-titles' : '/api/gallery/translate-library-plots',
        method: 'POST',
        data: {
          'scope_id': scope,
          if (titles && data['checked_files'] == true) 'check_files': true,
        },
      );
    } catch (e) {
      if (mounted) _toast(strings.requestFailed('$e'));
    } finally {
      if (mounted && _loadingTranslation == kind) setState(() => _loadingTranslation = null);
    }
  }

  Widget _skippedTitleGroup(BuildContext context, String key, String label, Object? raw) {
    final theme = Theme.of(context).textTheme;
    final numbers = raw is List ? raw.whereType<String>().toList() : const <String>[];
    final title = Text(label, style: theme.bodySmall);
    final entries = SelectableText(
      numbers.join('  ·  '),
      minLines: 1,
      maxLines: 8,
      style: theme.labelLarge,
    );
    if (numbers.length <= 12) {
      return Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [title, if (numbers.isNotEmpty) entries],
        ),
      );
    }
    return ExpansionTile(
      key: Key('translation-$key'),
      tilePadding: EdgeInsets.zero,
      collapsedShape: const Border(),
      shape: const Border(),
      title: title,
      expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
      children: [entries],
    );
  }

  String _translationSummary(_LibraryTranslation kind, Map data, AppStrings strings) {
    int count(String key) => _taskInt(data[key]) ?? 0;
    if (kind == _LibraryTranslation.titles) {
      return strings.titleScanSummary(
        count('matched_titles'), count('empty_titles'), count('multipart_titles'),
      );
    }
    final protected = count('protected_plots');
    final other = count('other_plots');
    final empty = count('empty_plots');
    final unavailable = count('unavailable_nfos');
    return protected + other + empty + unavailable > 0
        ? strings.plotScanSkipped(protected, other, empty, unavailable)
        : '';
  }

  Future<void> _openRenameSheet() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    try {
      final resp = await api.getJson('/api/gallery/rename-preview', queryParameters: {'scope': 'files'});
      if (!mounted) return;
      if (resp['success'] != true) {
        _toast((resp['error'] ?? strings.taskFailed).toString());
        return;
      }
      final data = (resp['data'] as Map?)?.cast<String, dynamic>() ?? const {};
      final planId = (data['plan_id'] ?? '').toString();
      final summary = (data['summary'] as Map?)?.cast<String, dynamic>() ?? const {};
      final allItems = ((data['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final conflictItems = allItems.where((e) => e['status'] == 'conflict').toList();
      final readyItems = allItems.where((e) => e['status'] == 'ready').toList();
      final summaryConflicts = (summary['conflicts'] as num?)?.toInt() ?? 0;
      final conflictCount = conflictItems.length > summaryConflicts ? conflictItems.length : summaryConflicts;
      final displayItems = [...conflictItems, ...readyItems];

      await showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (ctx) => SizedBox(
          height: MediaQuery.of(ctx).size.height * 0.72,
          child: Column(
            children: [
              ListTile(
                title: Text(strings.renamePreviewTitle(readyItems.length), style: const TextStyle(fontWeight: FontWeight.w700)),
                trailing: IconButton(icon: const Icon(Icons.close_rounded), onPressed: () => Navigator.of(ctx).pop()),
              ),
              if (conflictCount > 0)
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
                  child: Row(
                    children: [
                      Icon(Icons.warning_amber_rounded, color: Theme.of(ctx).colorScheme.error, size: 18),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          strings.renameConflictsBlocked(conflictCount),
                          style: TextStyle(color: Theme.of(ctx).colorScheme.error, fontSize: 12.5, fontWeight: FontWeight.w600),
                        ),
                      ),
                    ],
                  ),
                ),
              const Divider(height: 1),
              Expanded(
                child: displayItems.isEmpty && conflictCount == 0
                    ? Center(child: Text(strings.renameAllClean))
                    : ListView.builder(
                        itemCount: displayItems.length,
                        itemBuilder: (_, idx) {
                          final item = displayItems[idx];
                          final isConflict = item['status'] == 'conflict';
                          if (isConflict) {
                            final conflictsList = (item['conflicts'] as List?)?.join(', ') ?? '';
                            final reasonText = conflictsList.isNotEmpty
                                ? conflictsList
                                : (item['reason'] ?? '').toString();
                            return ListTile(
                              leading: Icon(Icons.error_outline_rounded, color: Theme.of(ctx).colorScheme.error, size: 20),
                              title: Text((item['old_name'] ?? '').toString(), style: const TextStyle(fontSize: 12.5)),
                              subtitle: Text(
                                reasonText.isNotEmpty ? reasonText : '→ ${item['new_name'] ?? ''}',
                                style: TextStyle(fontSize: 12, color: Theme.of(ctx).colorScheme.error),
                              ),
                            );
                          }
                          return ListTile(
                            title: Text((item['old_name'] ?? '').toString(), style: const TextStyle(fontSize: 12.5)),
                            subtitle: Text('→ ${item['new_name'] ?? ''}', style: const TextStyle(fontSize: 12.5)),
                          );
                        },
                      ),
              ),
              if (readyItems.isNotEmpty || conflictCount > 0)
                SafeArea(
                  top: false,
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: SizedBox(
                      width: double.infinity,
                      child: FilledButton(
                        onPressed: (conflictCount > 0 || readyItems.isEmpty)
                            ? null
                            : () async {
                                Navigator.of(ctx).pop();
                                try {
                                  final execResp = await api.postJson('/api/gallery/rename-execute', data: {
                                    'plan_id': planId,
                                    'scope': 'files',
                                  });
                                  if (!mounted) return;
                                  if (execResp['success'] == true) {
                                    ref.read(libraryRevisionProvider.notifier).bump();
                                  }
                                  _toast(execResp['success'] == true
                                      ? strings.renameCompleted
                                      : (execResp['error'] ?? execResp['detail'] ?? strings.taskFailed).toString());
                                } catch (e) {
                                  debugPrint('renameExecute error: $e');
                                  if (mounted) _toast(strings.requestFailed('$e'));
                                }
                              },
                        child: Text(strings.renameExecute),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      );
    } catch (e) {
      debugPrint('openRenameSheet error: $e');
      _toast(strings.requestFailed('$e'));
    }
  }

  Future<void> _openCollectionAnalysisSheet() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    try {
      final resp = await api.getJson('/api/collection/analysis');
      if (!mounted) return;
      if (resp['success'] == false) {
        _toast((resp['error'] ?? strings.taskFailed).toString());
        return;
      }
      final data = (resp['data'] as Map?)?.cast<String, dynamic>() ?? resp;
      final rows = <(String, String)>[];
      final rawGroups = data['groups'] as List?;
      if (rawGroups != null && rawGroups.isNotEmpty) {
        for (final g in rawGroups.whereType<Map>()) {
          final title = (g['label'] ?? g['type'] ?? g['name'] ?? '').toString();
          final count = (g['count'] ?? '').toString();
          if (title.isNotEmpty) rows.add((title, count));
        }
      } else {
        if (data['total_videos'] is num) {
          rows.add((strings.analysisTotalVideos, '${(data['total_videos'] as num).toInt()}'));
        }
        final nfoStatus = data['nfo_status'];
        if (nfoStatus is Map && nfoStatus['missing_nfo'] is num) {
          rows.add((strings.analysisMissingNfo, '${(nfoStatus['missing_nfo'] as num).toInt()}'));
        }
        final corrupted = data['corrupted_numbers'];
        if (corrupted is Map && corrupted['total'] is num) {
          rows.add((strings.analysisCorruptedNumbers, '${(corrupted['total'] as num).toInt()}'));
        }
        final jpTags = data['japanese_tags'];
        if (jpTags is Map && jpTags['total'] is num) {
          rows.add((strings.analysisJapaneseTags, '${(jpTags['total'] as num).toInt()}'));
        }
        final emptyArr = data['empty_array_fields'];
        if (emptyArr is Map) {
          if (emptyArr['actresses'] is num) {
            rows.add((strings.analysisEmptyActresses, '${(emptyArr['actresses'] as num).toInt()}'));
          }
          if (emptyArr['tags'] is num) {
            rows.add((strings.analysisEmptyTags, '${(emptyArr['tags'] as num).toInt()}'));
          }
        }
        final missingFields = data['missing_fields'];
        if (missingFields is Map) {
          missingFields.forEach((k, v) {
            final count = (v is num) ? v.toInt() : 0;
            if (count > 0) {
              rows.add((strings.analysisMissingField(k.toString()), '$count'));
            }
          });
        }
      }
      await showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (ctx) => SizedBox(
          height: MediaQuery.of(ctx).size.height * 0.72,
          child: Column(
            children: [
              ListTile(
                title: Text(strings.collectionAnalysis, style: const TextStyle(fontWeight: FontWeight.w700)),
                trailing: IconButton(icon: const Icon(Icons.close_rounded), onPressed: () => Navigator.of(ctx).pop()),
              ),
              const Divider(height: 1),
              Expanded(
                child: rows.isEmpty
                    ? Center(child: Text(strings.renameAllClean))
                    : ListView.builder(
                        itemCount: rows.length,
                        itemBuilder: (_, idx) {
                          final (title, count) = rows[idx];
                          return ListTile(
                            title: Text(title),
                            trailing: count.isNotEmpty
                                ? Text(count, style: const TextStyle(fontWeight: FontWeight.w600))
                                : null,
                          );
                        },
                      ),
              ),
              SafeArea(
                top: false,
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: SizedBox(
                    width: double.infinity,
                    child: FilledButton.tonal(
                      onPressed: () async {
                        try {
                          final preview = await api.postJson(
                            '/api/collection/fix-numbers/preview',
                            data: {'rules': <String>[]},
                          );
                          if (!ctx.mounted) return;
                          if (preview['success'] == false) {
                            _toast((preview['error'] ?? preview['detail'] ?? strings.taskFailed).toString());
                            return;
                          }
                          final affected = ((preview['affected'] ?? preview['items']) as List?)
                                  ?.whereType<Map>()
                                  .map((e) => Map<String, dynamic>.from(e))
                                  .toList() ??
                              const <Map<String, dynamic>>[];
                          if (affected.isEmpty) {
                            Navigator.of(ctx).pop();
                            _toast(strings.renameAllClean);
                            return;
                          }
                          final confirm = await showDialog<bool>(
                            context: ctx,
                            builder: (dCtx) => AlertDialog(
                              title: Text(strings.fixNumbersPreviewTitle(affected.length)),
                              content: SizedBox(
                                width: double.maxFinite,
                                child: ListView.builder(
                                  shrinkWrap: true,
                                  itemCount: affected.length > 30 ? 30 : affected.length,
                                  itemBuilder: (_, i) {
                                    final row = affected[i];
                                    return Padding(
                                      padding: const EdgeInsets.symmetric(vertical: 2),
                                      child: Text(
                                        '${row['old_number']} -> ${row['new_number']}',
                                        style: const TextStyle(fontSize: 12.5),
                                      ),
                                    );
                                  },
                                ),
                              ),
                              actions: [
                                TextButton(
                                  onPressed: () => Navigator.of(dCtx).pop(false),
                                  child: Text(strings.cancel),
                                ),
                                FilledButton(
                                  onPressed: () => Navigator.of(dCtx).pop(true),
                                  child: Text(strings.apply),
                                ),
                              ],
                            ),
                          );
                          if (confirm != true || !ctx.mounted) return;
                          final ids = affected
                              .map((e) => (e['id'] as num?)?.toInt())
                              .whereType<int>()
                              .toList();
                          final applied = await api.postJson(
                            '/api/collection/fix-numbers/apply',
                            data: {'ids': ids},
                          );
                          final rawUpdated = applied['updated'];
                          final isOk = applied['success'] != false && rawUpdated is num;
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (!mounted) return;
                          if (!isOk) {
                            _toast((applied['error'] ?? applied['detail'] ?? strings.taskFailed).toString());
                            return;
                          }
                          final updated = rawUpdated.toInt();
                          final failed = (applied['failed'] as num?)?.toInt() ?? 0;
                          _toast(strings.fixNumbersApplied(updated, failed));
                          ref.read(libraryRevisionProvider.notifier).bump();
                        } catch (e) {
                          debugPrint('fixNumbers error: $e');
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (mounted) _toast(strings.requestFailed('$e'));
                        }
                      },
                      child: Text(strings.fixNumbersBtn),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      );
    } catch (e) {
      debugPrint('openCollectionAnalysisSheet error: $e');
      _toast(strings.requestFailed('$e'));
    }
  }

  Future<void> _openAliasManager({required bool actressMode}) async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (_) => _AliasManagerSheet(
        api: api,
        strings: strings,
        actressMode: actressMode,
      ),
    );
    if (mounted && ref.read(apiClientProvider) == api) {
      ref.invalidate(tagMaskProvider);
      ref.read(libraryRevisionProvider.notifier).bump();
    }
  }

  Future<void> _confirmReset() async {
    if (_resetting || _runningTask) return;
    final api = ref.read(apiClientProvider);
    final strings = ref.read(stringsProvider);
    bool current() => mounted && identical(api, ref.read(apiClientProvider)) && !_runningTask;
    setState(() => _resetting = true);
    try {
      final impact = await api.getJson('/api/gallery/cache/impact');
      if (!mounted || !current()) return;
      if (impact['files'] is! num) {
        _toast(strings.resetStopped);
        return;
      }
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          scrollable: true,
          title: Text(strings.resetIndex),
          content: Text('${strings.resetHint}\n\n${strings.resetImpact(impact)}'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx), child: Text(strings.cancel)),
            FilledButton(
              style: FilledButton.styleFrom(backgroundColor: Theme.of(ctx).colorScheme.error,
                  foregroundColor: Theme.of(ctx).colorScheme.onError),
              onPressed: () => Navigator.pop(ctx, true), child: Text(strings.saveAndReset),
            ),
          ],
        ),
      );
      if (ok != true || !current()) return;
      final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
      final backup = await backupAndResetIndex(api, current);
      if (backup != null) refresh();
      if (current()) _toast(backup == null ? strings.resetStopped : '${strings.taskDone} · $backup');
    } catch (_) {
      if (current()) _toast(strings.resetStopped);
    } finally {
      if (mounted) setState(() => _resetting = false);
    }
  }

  Future<void> _confirmClearCache() async {
    final api = ref.read(apiClientProvider);
    final strings = ref.read(stringsProvider);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(strings.clearCache),
        content: Text(strings.clearCacheConfirm),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: Text(strings.cancel)),
          FilledButton(onPressed: () => Navigator.of(ctx).pop(true), child: Text(strings.confirm)),
        ],
      ),
    );
    if (!mounted || ok != true || ref.read(apiClientProvider) != api) return;
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    try {
      final resp = await api.deleteJson('/api/gallery/cache');
      if (resp['success'] == true) refresh();
      if (!mounted || ref.read(apiClientProvider) != api) return;
      if (resp['success'] != true) {
        _toast((resp['error'] ?? resp['detail'] ?? strings.taskFailed).toString());
        return;
      }
    } catch (e) {
      debugPrint('clearCache error: $e');
      _toast(strings.requestFailed('$e'));
    }
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  @override
  Widget build(BuildContext context) {
    // The tab stays mounted while downloads finish elsewhere. Coalesce those
    // imports and count once when visible, without polling or loading per frame.
    if (TickerMode.valuesOf(context).enabled && !_runningTask) {
      final key = (ref.watch(apiClientProvider), ref.watch(libraryRevisionProvider));
      if (_statsFor != key) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && !_runningTask && _statsFor != key) unawaited(_loadStats());
        });
      }
    }
    final titleCandidates = ref.watch(batchTitleReviewsProvider);
    if (ref.watch(openMetadataChoicesProvider)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || !ref.read(openMetadataChoicesProvider)) return;
        ref.read(openMetadataChoicesProvider.notifier).clear();
        if (ref.read(activeTabProvider) == 2 && !_runningTask) _openMetadataSources();
      });
    }
    final strings = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);

    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(14, 12, 14, 28),
          children: [
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: palette.surface,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: palette.stroke),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(Icons.folder_copy_outlined, color: palette.accent),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          strings.libraryTotalHeader(_totalVideos),
                          style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: palette.textPrimary),
                        ),
                      ),
                      IconButton(
                        onPressed: _loadStats,
                        icon: const Icon(Icons.refresh_rounded, size: 20),
                      ),
                    ],
                  ),
                  if (_versions > 0 && (_versions != _totalVideos || _files != _totalVideos))
                    Padding(
                      padding: const EdgeInsets.only(left: 32, bottom: 6),
                      child: Text(strings.fileTotals(_versions, _files),
                          style: TextStyle(color: palette.textMuted, fontSize: 13)),
                    ),
                  if (_loadError != null) ...[
                    const SizedBox(height: 6),
                    Text(_loadError!, style: TextStyle(color: palette.danger, fontSize: 12)),
                  ],
                  const SizedBox(height: 12),
                  Row(
                    children: [
                      Expanded(
                        child: FilledButton.icon(
                          onPressed: _runningTask || _choosingFolder ? null : _startScan,
                          icon: Icon(_needsFolder ? Icons.create_new_folder_outlined : Icons.radar_rounded),
                          label: Text(_needsFolder ? strings.firstLibraryFolder : strings.scanLibrary),
                        ),
                      ),
                      if (_runningTask) ...[
                        const SizedBox(width: 10),
                        FilledButton.tonalIcon(
                          onPressed: _taskFinished ? null : _cancelTask,
                          icon: const Icon(Icons.stop_rounded),
                          label: Text(strings.stopTask),
                        ),
                      ],
                    ],
                  ),
                ],
              ),
            ),

            if (titleCandidates.isNotEmpty)
              TitleReviewButton(
                items: titleCandidates,
                enabled: !_runningTask,
                onSaved: ref.read(batchTitleReviewsProvider.notifier).saved,
              ),
            if (_taskLabel.isNotEmpty) ...[
              const SizedBox(height: 12),
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                  color: palette.surface,
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(color: palette.stroke),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(_taskLabel, style: TextStyle(fontWeight: FontWeight.w700, color: palette.accent)),
                        ),
                        const SizedBox(width: 8),
                        if (_progress != null)
                          Text('${(_progress! * 100).toStringAsFixed(0)}%', style: TextStyle(color: palette.textMuted, fontSize: 12)),
                      ],
                    ),
                    const SizedBox(height: 6),
                    LinearProgressIndicator(
                      value: _progress ?? (_taskFinished ? 0.0 : null),
                      minHeight: 5,
                    ),
                    const SizedBox(height: 6),
                    Text(_statusLine, style: TextStyle(fontSize: 12, color: palette.textSecondary)),
                    if (_translationFailures.isNotEmpty)
                      Align(
                        alignment: AlignmentDirectional.centerStart,
                        child: TextButton.icon(
                          key: const Key('translation-failures'),
                          icon: const Icon(Icons.error_outline_rounded, size: 18),
                          label: Text(strings.translationFailures(_translationFailures.length)),
                          onPressed: () => _showTranslationFailures(strings),
                        ),
                      ),
                    if (_logs.isNotEmpty) ...[
                      const SizedBox(height: 8),
                      Container(
                        height: 140,
                        width: double.infinity,
                        padding: const EdgeInsets.all(8),
                        decoration: BoxDecoration(
                          color: palette.canvas,
                          borderRadius: BorderRadius.circular(8),
                        ),
                        child: ListView.builder(
                          reverse: true,
                          itemCount: _logs.length,
                          itemBuilder: (_, idx) {
                            final line = _logs[_logs.length - 1 - idx];
                            return Text(line, style: TextStyle(fontSize: 11, color: palette.textSecondary));
                          },
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ],

            const SizedBox(height: 16),
            _BackfillTile(
              icon: Icons.library_books_outlined,
              title: strings.metadataBackfill,
              subtitle: strings.metadataFieldsDescription,
              onTap: _runningTask ? null : _openMetadataSources,
            ),
            _BackfillTile(
              key: const Key('check-original-names'),
              icon: Icons.find_in_page_outlined,
              title: strings.nameText('heading'),
              subtitle: strings.nameText('hint'),
              onTap: _runningTask
                  ? null
                  : () => Navigator.of(context).push<void>(
                        MaterialPageRoute(builder: (_) => const NameCheckPage()),
                      ),
            ),
            // Keep maintenance actions together for keyboard and accessibility focus.
            Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                _BackfillTile(
                  key: const Key('check-nfo-ratings'),
                  icon: Icons.star_border_rounded,
                  title: strings.ratingAuditText('heading'),
                  subtitle: strings.ratingAuditText('hint'),
                  onTap: _runningTask
                      ? null
                      : () => Navigator.of(context).push<void>(
                            MaterialPageRoute(builder: (_) => const RatingAuditPage()),
                          ),
                ),
                _BackfillTile(
                  key: const Key('open-library-plot-translation'),
                  icon: Icons.g_translate_rounded,
                  title: strings.translatePendingPlots,
                  subtitle: _loadingTranslation == _LibraryTranslation.plots ? strings.loading : strings.libraryPlotsHint,
                  onTap: _runningTask || _loadingTranslation != null
                      ? null
                      : () => _previewTranslation(_LibraryTranslation.plots),
                ),
                _BackfillTile(
                  key: const Key('open-library-title-translation'),
                  icon: Icons.translate_rounded,
                  title: strings.backfillTitles,
                  subtitle: _loadingTranslation == _LibraryTranslation.titles ? strings.loading : strings.libraryTitlesHint,
                  onTap: _runningTask || _loadingTranslation != null
                      ? null
                      : () => _previewTranslation(_LibraryTranslation.titles),
                ),
                _BackfillTile(
                  icon: Icons.image_outlined,
                  title: strings.backfillJellyfin,
                  subtitle: strings.backfillJellyfinDesc,
                  onTap: _runningTask
                      ? null
                      : () => _runSseTask(label: strings.backfillJellyfin, path: '/api/gallery/jellyfin-update'),
                ),

                const SizedBox(height: 14),
                ExpansionTile(
                  key: const PageStorageKey('scannerMaintenance'),
                  title: Text(strings.advancedMaintenance, style: const TextStyle(fontWeight: FontWeight.w700)),
                  children: [
                    _BackfillTile(
                      key: const Key('scan-recheck-files'),
                      icon: Icons.manage_search_outlined,
                      title: strings.forceScan,
                      subtitle: strings.forceScanHelp,
                      onTap: _runningTask || _needsFolder
                          ? null
                          : () => _runSseTask(
                              label: strings.forceScan,
                              path: '/api/gallery/generate',
                              queryParameters: {'force': true},
                            ),
                    ),
                    _BackfillTile(
                      icon: Icons.drive_file_rename_outline_rounded,
                      title: strings.renameNormalize,
                      subtitle: strings.renameNormalizeDesc,
                      onTap: _runningTask ? null : _openRenameSheet,
                    ),
                    _BackfillTile(
                      icon: Icons.health_and_safety_outlined,
                      title: strings.collectionAnalysis,
                      subtitle: strings.collectionAnalysis,
                      onTap: _runningTask ? null : _openCollectionAnalysisSheet,
                    ),
                    _BackfillTile(
                      icon: Icons.face_retouching_natural_outlined,
                      title: strings.actressAliasesManage,
                      subtitle: strings.actressAliasesManage,
                      onTap: _runningTask ? null : () => _openAliasManager(actressMode: true),
                    ),
                    _BackfillTile(
                      icon: Icons.label_outline_rounded,
                      title: strings.tagAliasesManage,
                      subtitle: strings.tagAliasesManage,
                      onTap: _runningTask ? null : () => _openAliasManager(actressMode: false),
                    ),
                    _BackfillTile(
                      icon: Icons.visibility_off_outlined,
                      title: strings.tagBlacklist,
                      subtitle: strings.tagMaskAbout,
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const HiddenTagsPage())),
                    ),
                    _BackfillTile(
                      icon: Icons.delete_sweep_outlined,
                      title: strings.clearCache,
                      subtitle: strings.clearCacheDesc,
                      onTap: _runningTask || _resetting ? null : _confirmClearCache,
                    ),
                    _BackfillTile(
                      key: const Key('reset-video-index'),
                      icon: Icons.settings_backup_restore_rounded,
                      title: strings.resetIndex,
                      subtitle: _resetting ? strings.loading : strings.resetHint,
                      onTap: _runningTask || _resetting ? null : _confirmReset,
                    ),
                  ],
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _BackfillTile extends StatelessWidget {
  const _BackfillTile({
    super.key,
    required this.icon,
    required this.title,
    this.subtitle,
    required this.onTap,
  });

  final IconData icon;
  final String title;
  final String? subtitle;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: ListTile(
        leading: Icon(icon, color: palette.accent),
        title: Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: subtitle == null ? null : Text(subtitle!, style: TextStyle(fontSize: 12, color: palette.textMuted)),
        trailing: const Icon(Icons.play_circle_outline_rounded),
        onTap: onTap,
      ),
    );
  }
}

class _AliasManagerSheet extends StatefulWidget {
  const _AliasManagerSheet({
    required this.api,
    required this.strings,
    required this.actressMode,
  });

  final ApiClient api;
  final AppStrings strings;
  final bool actressMode;

  @override
  State<_AliasManagerSheet> createState() => _AliasManagerSheetState();
}

class _AliasManagerSheetState extends State<_AliasManagerSheet> {
  final TextEditingController _primaryCtrl = TextEditingController();
  final TextEditingController _aliasesCtrl = TextEditingController();
  List<Map<String, dynamic>> _groups = const [];
  bool _loading = true;
  bool _busy = false;
  String? _error;

  String get _baseEndpoint => widget.actressMode ? '/api/actress-aliases' : '/api/tag-aliases';

  @override
  void initState() {
    super.initState();
    _loadGroups();
  }

  @override
  void dispose() {
    _primaryCtrl.dispose();
    _aliasesCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadGroups() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final resp = await widget.api.getJson(_baseEndpoint);
      if (!mounted) return;
      final list = ((resp['groups'] ?? resp['aliases'] ?? resp['data']) as List?) ?? const [];
      setState(() {
        _groups = list.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
        _loading = false;
      });
    } catch (e) {
      debugPrint('AliasManagerSheet load error: $e');
      if (mounted) {
        setState(() {
          _loading = false;
          _error = widget.strings.requestFailed('$e');
        });
      }
    }
  }

  Future<void> _searchOnline() async {
    final name = _primaryCtrl.text.trim();
    if (!widget.actressMode || name.isEmpty || _busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final resp = await widget.api.postJson(
        '/api/actress-aliases/search-online',
        data: {'name': name},
      );
      if (!mounted) return;
      final suggested = (resp['suggested_aliases'] as List?)
              ?.map((e) => e.toString().trim())
              .where((e) => e.isNotEmpty)
              .toList() ??
          const <String>[];
      if (suggested.isNotEmpty) {
        _aliasesCtrl.text = suggested.join(', ');
      } else {
        setState(() => _error = (resp['message'] ?? widget.strings.aliasEmptyList).toString());
      }
    } catch (e) {
      debugPrint('AliasManagerSheet searchOnline error: $e');
      if (mounted) setState(() => _error = widget.strings.requestFailed('$e'));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _createGroup() async {
    final primary = _primaryCtrl.text.trim();
    if (primary.isEmpty || _busy) return;
    final aliases = _aliasesCtrl.text
        .split(RegExp(r'[,，\n]'))
        .map((e) => e.trim())
        .where((e) => e.isNotEmpty)
        .toList();
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final resp = await widget.api.postJson(
        _baseEndpoint,
        data: {'primary_name': primary, 'aliases': aliases},
      );
      if (!mounted) return;
      if (resp['success'] == true) {
        _primaryCtrl.clear();
        _aliasesCtrl.clear();
        await _loadGroups();
      } else {
        setState(() => _error = (resp['error'] ?? widget.strings.saveFailed).toString());
      }
    } catch (e) {
      debugPrint('AliasManagerSheet createGroup error: $e');
      if (mounted) setState(() => _error = widget.strings.requestFailed('$e'));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _addAliasToGroup(String primaryName) async {
    final raw = await showPromptTextDialog(
      context: context,
      title: '${widget.strings.addSingleAlias}: $primaryName',
      cancelLabel: widget.strings.cancel,
      confirmLabel: widget.strings.confirm,
    );
    final alias = raw?.trim();
    if (alias == null || alias.isEmpty) return;
    try {
      final resp = await widget.api.postJson(
        '$_baseEndpoint/${Uri.encodeComponent(primaryName)}/alias',
        data: {'alias': alias},
      );
      if (!mounted) return;
      if (resp['success'] == true) {
        await _loadGroups();
      } else {
        setState(() => _error = (resp['error'] ?? widget.strings.saveFailed).toString());
      }
    } catch (e) {
      if (mounted) setState(() => _error = widget.strings.requestFailed('$e'));
    }
  }

  Future<void> _removeAlias(String primaryName, String alias) async {
    try {
      final resp = await widget.api.deleteJson(
        '$_baseEndpoint/${Uri.encodeComponent(primaryName)}/alias/${Uri.encodeComponent(alias)}',
      );
      if (!mounted) return;
      if (resp['success'] == true) {
        await _loadGroups();
      } else {
        setState(() => _error = (resp['error'] ?? resp['detail'] ?? widget.strings.taskFailed).toString());
      }
    } catch (e) {
      if (mounted) setState(() => _error = widget.strings.requestFailed('$e'));
    }
  }

  Future<void> _deleteGroup(String primaryName) async {
    try {
      final resp = await widget.api.deleteJson('$_baseEndpoint/${Uri.encodeComponent(primaryName)}');
      if (!mounted) return;
      if (resp['success'] == true) {
        await _loadGroups();
      } else {
        setState(() => _error = (resp['error'] ?? resp['detail'] ?? widget.strings.taskFailed).toString());
      }
    } catch (e) {
      if (mounted) setState(() => _error = widget.strings.requestFailed('$e'));
    }
  }

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    final title = widget.actressMode
        ? widget.strings.actressAliasesManage
        : widget.strings.tagAliasesManage;

    return SizedBox(
      height: MediaQuery.of(context).size.height * 0.82,
      child: Column(
        children: [
          ListTile(
            title: Text('$title (${_groups.length})', style: const TextStyle(fontWeight: FontWeight.w700)),
            trailing: IconButton(
              icon: const Icon(Icons.close_rounded),
              onPressed: () => Navigator.of(context).pop(),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 0, 14, 8),
            child: Column(
              children: [
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _primaryCtrl,
                        decoration: InputDecoration(
                          isDense: true,
                          labelText: widget.strings.aliasPrimaryHint,
                        ),
                      ),
                    ),
                    if (widget.actressMode) ...[
                      const SizedBox(width: 8),
                      OutlinedButton(
                        onPressed: _busy ? null : _searchOnline,
                        child: Text(widget.strings.aliasSearchOnline),
                      ),
                    ],
                  ],
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _aliasesCtrl,
                        decoration: InputDecoration(
                          isDense: true,
                          labelText: widget.strings.aliasValuesHint,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    FilledButton(
                      onPressed: _busy ? null : _createGroup,
                      child: Text(widget.strings.addAliasGroup),
                    ),
                  ],
                ),
                if (_error != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: Text(_error!, style: TextStyle(color: palette.danger, fontSize: 12)),
                    ),
                  ),
              ],
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _groups.isEmpty
                    ? Center(child: Text(widget.strings.aliasEmptyList, style: TextStyle(color: palette.textMuted)))
                    : ListView.builder(
                        itemCount: _groups.length,
                        itemBuilder: (_, idx) {
                          final g = _groups[idx];
                          final primary = (g['primary_name'] ?? g['name'] ?? '').toString();
                          final aliases = ((g['aliases'] as List?) ?? const [])
                              .map((e) => e.toString())
                              .where((e) => e.isNotEmpty)
                              .toList();
                          return Card(
                            margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                            child: Padding(
                              padding: const EdgeInsets.fromLTRB(12, 8, 8, 8),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(primary, style: const TextStyle(fontWeight: FontWeight.w700)),
                                      ),
                                      IconButton(
                                        icon: const Icon(Icons.add_rounded, size: 18),
                                        tooltip: widget.strings.addSingleAlias,
                                        onPressed: () => _addAliasToGroup(primary),
                                      ),
                                      IconButton(
                                        icon: Icon(Icons.delete_outline_rounded, size: 18, color: palette.danger),
                                        onPressed: () => _deleteGroup(primary),
                                      ),
                                    ],
                                  ),
                                  if (aliases.isNotEmpty)
                                    Wrap(
                                      spacing: 6,
                                      runSpacing: 4,
                                      children: aliases
                                          .map(
                                            (a) => InputChip(
                                              label: Text(a, style: const TextStyle(fontSize: 12)),
                                              visualDensity: VisualDensity.compact,
                                              onDeleted: () => _removeAlias(primary, a),
                                            ),
                                          )
                                          .toList(),
                                    ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
          ),
        ],
      ),
    );
  }
}
