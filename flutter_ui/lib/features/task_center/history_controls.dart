import 'dart:async';

import 'package:flutter/material.dart';

import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/task_history_labels.dart';
import 'task_center.dart';

Future<void> confirmHistoryRemoval(
  BuildContext context,
  TaskCenter center,
  AppStrings strings,
  Iterable<TaskJob> selection,
) async {
  // The list can change while the prompt is open.
  final targets = selection
      .where((job) => !job.isActive)
      .toList(growable: false);
  if (targets.isEmpty) return;
  final messenger = ScaffoldMessenger.of(context);
  final confirmed = await showDialog<bool>(
    context: context,
    builder: (dialog) => AlertDialog(
      scrollable: true,
      title: Text(strings.historyConfirm(targets.length)),
      content: Text(strings.historyConsequences),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(dialog, false),
          child: Text(strings.cancel),
        ),
        FilledButton(
          key: const Key('task-history-confirm'),
          style: FilledButton.styleFrom(
            backgroundColor: Theme.of(dialog).colorScheme.error,
            foregroundColor: Theme.of(dialog).colorScheme.onError,
          ),
          onPressed: () => Navigator.pop(dialog, true),
          child: Text(strings.delete),
        ),
      ],
    ),
  );
  if (confirmed != true) return;
  try {
    await center.removeRecent(targets);
  } on Exception {
    if (messenger.mounted) {
      messenger.showSnackBar(SnackBar(content: Text(strings.historyError)));
    }
  }
}

class TaskHistoryButton extends StatefulWidget {
  const TaskHistoryButton({
    super.key,
    required this.center,
    required this.strings,
  });

  final TaskCenter center;
  final AppStrings strings;

  @override
  State<TaskHistoryButton> createState() => _TaskHistoryButtonState();
}

class _TaskHistoryButtonState extends State<TaskHistoryButton>
    with WidgetsBindingObserver {
  Timer? _timer;
  DateTime? _deadline;
  bool _visible = false;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.center.addListener(_schedule);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _visible = TickerMode.valuesOf(context).enabled;
    _schedule();
  }

  @override
  void didUpdateWidget(TaskHistoryButton oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.center != widget.center) {
      oldWidget.center.removeListener(_schedule);
      widget.center.addListener(_schedule);
      _schedule();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _schedule();

  // One deadline while this tab is visible. No polling or background service.
  void _schedule() {
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    final foreground =
        lifecycle == null || lifecycle == AppLifecycleState.resumed;
    final next = _visible && foreground ? widget.center.nextExpiry : null;
    if (next == _deadline) return;
    _timer?.cancel();
    _deadline = next;
    if (next == null) return;
    _timer = Timer(widget.center.timeUntilExpiry!, () {
      _deadline = null;
      widget.center.pruneExpired();
      _schedule();
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    widget.center.removeListener(_schedule);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  Future<void> _manage() async {
    if (_busy) return;
    _busy = true;
    final center = widget.center;
    try {
      await center.ensureHistoryReady();
      if (!mounted || center != widget.center) return;
      await showModalBottomSheet<void>(
        context: context,
        useSafeArea: true,
        showDragHandle: true,
        isScrollControlled: true,
        builder: (_) =>
            _HistorySettings(center: center, strings: widget.strings),
      );
    } on Exception {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(widget.strings.historyError)));
      }
    } finally {
      _busy = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    final label = widget.strings.historyManage;
    const key = Key('task-history-manage');
    const icon = Icon(Icons.manage_history_rounded);
    if (MediaQuery.sizeOf(context).width < 350 ||
        MediaQuery.textScalerOf(context).scale(14) > 17) {
      return IconButton(
        key: key,
        onPressed: _manage,
        tooltip: label,
        icon: icon,
      );
    }
    return Padding(
      padding: const EdgeInsetsDirectional.only(end: 8),
      child: TextButton.icon(
        key: key,
        onPressed: _manage,
        icon: icon,
        label: Text(label),
      ),
    );
  }
}

class _HistorySettings extends StatefulWidget {
  const _HistorySettings({required this.center, required this.strings});
  final TaskCenter center;
  final AppStrings strings;

  @override
  State<_HistorySettings> createState() => _HistorySettingsState();
}

class _HistorySettingsState extends State<_HistorySettings> {
  late final _limit = TextEditingController(
    text: widget.center.policy.limit.toString(),
  );
  late int _hours = widget.center.policy.hours;
  bool _saving = false;
  bool _failed = false;

  @override
  void dispose() {
    _limit.dispose();
    super.dispose();
  }

  Future<void> _save(TaskHistoryPolicy rule) async {
    if (_saving || !rule.valid) return;
    setState(() {
      _saving = true;
      _failed = false;
    });
    try {
      await widget.center.savePolicy(rule);
      if (mounted) Navigator.pop(context);
    } on Exception {
      if (mounted) {
        setState(() {
          _saving = false;
          _failed = true;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final palette = OpenAverPalette.of(context);
    final style = Theme.of(context).textTheme;
    final rule = TaskHistoryPolicy(
      // Reject the whole value. Stripping characters from pasted input can
      // turn an invalid value such as -1 into a destructive limit of 1.
      limit: RegExp(r'^[0-9]{1,3}$').hasMatch(_limit.text)
          ? int.parse(_limit.text)
          : 0,
      hours: _hours,
    );
    final range = s.historyRange(TaskHistoryPolicy.maxLimit);
    return PopScope(
      canPop: !_saving,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: EdgeInsets.only(
            bottom: MediaQuery.viewInsetsOf(context).bottom,
          ),
          child: SingleChildScrollView(
            keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
            padding: const EdgeInsets.fromLTRB(24, 0, 24, 20),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(s.historyManage, style: style.titleLarge),
                const SizedBox(height: 20),
                TextField(
                  key: const Key('task-history-limit'),
                  controller: _limit,
                  enabled: !_saving,
                  keyboardType: TextInputType.number,
                  decoration: InputDecoration(
                    labelText: s.historyMax,
                    helperText: range,
                    helperMaxLines: 2,
                    errorText: rule.valid ? null : range,
                    errorMaxLines: 2,
                    border: const OutlineInputBorder(),
                  ),
                  onChanged: (_) => setState(() {}),
                ),
                const SizedBox(height: 20),
                Text(s.historyExpiry, style: style.titleMedium),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 4,
                  children: [
                    for (final hours in TaskHistoryPolicy.hourChoices)
                      ChoiceChip(
                        key: Key('retention-$hours'),
                        selected: _hours == hours,
                        label: Text(s.historyDuration(hours)),
                        onSelected: _saving
                            ? null
                            : (_) {
                                FocusScope.of(context).unfocus();
                                setState(() => _hours = hours);
                              },
                      ),
                  ],
                ),
                const SizedBox(height: 12),
                Text(
                  s.historyExplanation,
                  style: style.bodyMedium?.copyWith(
                    color: palette.textSecondary,
                  ),
                ),
                if (_failed) ...[
                  const SizedBox(height: 12),
                  Semantics(
                    liveRegion: true,
                    child: Text(
                      s.historyError,
                      style: TextStyle(color: palette.danger),
                    ),
                  ),
                ],
                const SizedBox(height: 20),
                ListenableBuilder(
                  listenable: widget.center,
                  builder: (context, _) {
                    final count = rule.valid
                        ? widget.center.removalCount(rule)
                        : 0;
                    return OverflowBar(
                      alignment: MainAxisAlignment.end,
                      overflowAlignment: OverflowBarAlignment.end,
                      spacing: 12,
                      overflowSpacing: 8,
                      children: [
                        TextButton(
                          onPressed: _saving
                              ? null
                              : () => Navigator.pop(context),
                          child: Text(s.cancel),
                        ),
                        FilledButton(
                          key: const Key('task-history-save'),
                          onPressed: rule.valid && !_saving
                              ? () => _save(rule)
                              : null,
                          child: Text(
                            s.historySave(count),
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ],
                    );
                  },
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
