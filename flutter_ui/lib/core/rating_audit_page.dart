import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';
import 'app_providers.dart';
import 'app_theme.dart';
import 'l10n.dart';
import 'rating_audit_strings.dart';

class RatingAuditPage extends ConsumerStatefulWidget {
  const RatingAuditPage({super.key});

  @override
  ConsumerState<RatingAuditPage> createState() => _RatingAuditPageState();
}

enum _Phase { idle, checking, done, stopped, interrupted, failed }

typedef _Row = ({String path, String rating, String source});

class _RatingAuditPageState extends ConsumerState<RatingAuditPage> {
  CancelToken? _cancel;
  StreamSubscription<SseEvent>? _subscription;
  final _groups = {'over_limit': <_Row>[], 'uncertain': <_Row>[]};
  String _group = 'over_limit';
  int _checked = 0, _skipped = 0, _folders = 0;
  _Phase _phase = _Phase.idle;
  String? _message;

  void _disconnect() {
    _cancel?.cancel();
    _cancel = null;
    unawaited(_subscription?.cancel());
    _subscription = null;
  }

  @override
  void dispose() {
    _disconnect();
    super.dispose();
  }

  void _stop() {
    _disconnect();
    setState(() => _phase = _Phase.stopped);
  }

  void _start() {
    if (_cancel != null) return;
    final api = ref.read(apiClientProvider);
    final token = CancelToken();
    setState(() {
      _cancel = token;
      _phase = _Phase.checking;
      _message = null;
      _group = 'over_limit';
      _checked = _skipped = _folders = 0;
      for (final group in _groups.values) {
        group.clear();
      }
    });

    bool active() => mounted && identical(token, _cancel);
    void finish(_Phase phase, [String? message]) {
      if (!active()) return;
      _disconnect();
      setState(() {
        _phase = phase;
        _message = message;
        if (_groups['over_limit']!.isEmpty &&
            _groups['uncertain']!.isNotEmpty) {
          _group = 'uncertain';
        }
      });
    }

    _subscription = api
        .streamSse(
          '/api/gallery/rating-audit',
          method: 'POST',
          cancelToken: token,
        )
        .listen(
          (event) {
            if (!active()) return;
            final data = event.data;
            if (event.type == 'error') {
              final message = data['message'];
              finish(
                _Phase.failed,
                data['rejected'] != true && message is String ? message : null,
              );
              return;
            }
            if (event.type != 'progress' && event.type != 'done') return;
            try {
              setState(() {
                _checked = data['checked'] as int;
                _skipped = data['skipped'] as int;
                _folders = data['folders'] as int;
                for (final row in (data['items'] as List).cast<Map>()) {
                  _groups[row['kind']]!.add((
                    path: row['path'] as String,
                    rating: row['rating'] as String,
                    source: row['source'] as String,
                  ));
                }
              });
              // The shared SSE decoder skips malformed events. Never give a
              // clean report when a batch of findings failed to arrive.
              if (_groups.entries.any((g) => g.value.length != data[g.key])) {
                finish(_Phase.interrupted);
              } else if (event.type == 'done') {
                finish(_Phase.done);
              }
            } on TypeError {
              finish(_Phase.failed);
            }
          },
          onError: (Object _) => finish(_Phase.failed),
          onDone: () => finish(_Phase.interrupted),
        );
  }

  String _status(AppStrings strings) => switch (_phase) {
    _Phase.idle => '',
    _Phase.checking => strings.taskCenterRunning,
    _Phase.stopped => strings.taskCenterStopped,
    _Phase.failed => _message ?? strings.taskFailed,
    _Phase.interrupted => strings.taskStreamInterrupted,
    _Phase.done when _folders == 0 => strings.ratingAuditText('noFolders'),
    _Phase.done when _checked == 0 => strings.ratingAuditText('noFiles'),
    _Phase.done when _groups.values.every((rows) => rows.isEmpty) =>
      strings.ratingAuditText('empty'),
    _Phase.done => strings.taskDone,
  };

  @override
  Widget build(BuildContext context) {
    ref.listen(apiClientProvider, (previous, next) {
      if (_cancel != null && !identical(previous, next)) _stop();
    });
    final strings = ref.watch(stringsProvider);
    final text = strings.ratingAuditText;
    final palette = OpenAverPalette.of(context);
    final running = _phase == _Phase.checking;
    final rows = _groups[_group]!;
    return Scaffold(
      appBar: AppBar(title: Text(text('heading'))),
      bottomNavigationBar: SafeArea(
        minimum: const EdgeInsets.all(16),
        child: FilledButton.icon(
          key: Key(running ? 'rating-audit-stop' : 'rating-audit-run'),
          icon: Icon(running ? Icons.stop_rounded : Icons.search_rounded),
          onPressed: running ? _stop : _start,
          label: Text(
            running
                ? strings.stopTask
                : text(_phase == _Phase.idle ? 'start' : 'again'),
          ),
        ),
      ),
      body: SafeArea(
        child: ListView.builder(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
          itemCount: rows.length + 1,
          itemBuilder: (context, index) {
            if (index == 0) {
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(text('scope')),
                  const SizedBox(height: 8),
                  Text(
                    text('note'),
                    style: TextStyle(color: palette.textSecondary),
                  ),
                  if (_phase != _Phase.idle) ...[
                    const SizedBox(height: 16),
                    if (running) const LinearProgressIndicator(),
                    const SizedBox(height: 8),
                    Text(
                      _status(strings),
                      style: const TextStyle(fontWeight: FontWeight.bold),
                    ),
                    Text(strings.ratingAuditCount(_checked, _skipped)),
                    if (_skipped > 0 && _folders > 0)
                      Text(
                        text('skipped'),
                        style: TextStyle(
                          color: palette.textMuted,
                          fontSize: 12,
                        ),
                      ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      children: [
                        for (final group in _groups.entries)
                          ChoiceChip(
                            key: Key('rating-audit-${group.key}'),
                            label: Text(
                              '${text(group.key)} · ${group.value.length}',
                            ),
                            selected: _group == group.key,
                            onSelected: (_) =>
                                setState(() => _group = group.key),
                          ),
                      ],
                    ),
                  ],
                  const SizedBox(height: 8),
                ],
              );
            }
            final row = rows[index - 1];
            final over = _group == 'over_limit';
            return Card(
              child: ListTile(
                leading: Icon(
                  over
                      ? Icons.warning_amber_rounded
                      : Icons.help_outline_rounded,
                  color: over ? palette.warning : palette.accent,
                ),
                title: Text(row.path),
                subtitle: Text('${row.rating} / 10  ·  ${text(row.source)}'),
              ),
            );
          },
        ),
      ),
    );
  }
}
