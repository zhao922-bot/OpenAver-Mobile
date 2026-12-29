import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';
import '../../core/native_bridge.dart';

// batchTag and batchTagPreview are retained to read existing task history.
enum TaskKind {
  scan,
  metadataBackfill,
  batchTag,
  batchTagPreview,
  similar,
  faces,
  aiTags,
}

enum TaskStatus {
  starting,
  running,
  cancelling,
  succeeded,
  failed,
  cancelled,
  stopped,
  interrupted;

  bool get isActive => switch (this) {
    starting || running || cancelling => true,
    _ => false,
  };
}

@immutable
class TaskHistoryPolicy {
  const TaskHistoryPolicy({this.limit = 20, this.hours = 0});

  static const maxLimit = 200;
  static const hourChoices = [0, 1, 6, 24, 72, 168, 720];
  final int limit;
  final int hours;

  bool get valid =>
      limit >= 1 && limit <= maxLimit && hourChoices.contains(hours);

  static TaskHistoryPolicy parse(Object? json) {
    if (json case {'limit': int limit, 'hours': int hours}) {
      final value = TaskHistoryPolicy(limit: limit, hours: hours);
      if (value.valid) return value;
    }
    return const TaskHistoryPolicy();
  }

  Map<String, int> toJson() => {'limit': limit, 'hours': hours};
}

/// Task owners retain control of live jobs. Restored jobs are history only.
class TaskCenter extends ChangeNotifier {
  @visibleForTesting
  TaskCenter.withClock(this._now) {
    _scheduleSync();
  }

  static final _byApi = Expando<TaskCenter>();

  static TaskCenter forApi(ApiClient api) =>
      _byApi[api] ??= TaskCenter.withClock(DateTime.now);

  final DateTime Function() _now;
  final _jobs = <TaskJob>[];
  final _pendingRemoval = <TaskJob>{};
  TaskHistoryPolicy _policy = const TaskHistoryPolicy();
  DateTime? _nextExpiry;
  bool _savingPolicy = false;
  File? _file;
  Future<void>? _syncing;
  bool _hydrated = false;
  bool _dirty = false;

  @visibleForTesting
  Future<void> get historySettled => _syncing ?? Future<void>.value();

  void _historyChanged() {
    _dirty = true;
    _scheduleSync();
  }

  void _scheduleSync() {
    _syncing ??= _sync();
  }

  Future<void> _sync() async {
    try {
      if (_file == null) {
        final info = await NativeBridge.instance.getBootstrapInfo();
        if (info.dataDir.isEmpty) {
          // Keep the default in-memory bound if storage is unavailable.
          if (_remove(_outsidePolicy(_policy)) > 0) actionsChanged();
          return;
        }
        _file = File('${info.dataDir}/task_history_v1.json');
      }
      final file = _file!;
      // Read before the first write. Jobs started or finished while reading
      // already occupy the front of the list and keep their live callbacks.
      if (!_hydrated) {
        _policy = await _readPolicy();
        await _restore(file);
        _hydrated = true;
        if (_trimHistory() > 0) _dirty = true;
        actionsChanged();
      }
      while (_dirty) {
        _dirty = false;
        await _replace(file, [
          for (final job in _jobs)
            if (!_pendingRemoval.contains(job)) job._toJson(),
        ]);
      }
    } on Exception catch (error) {
      // Retry on the next history change, including the read if that failed.
      _dirty = true;
      debugPrint('Task history unavailable: ${error.runtimeType}');
    } finally {
      _syncing = null;
    }
  }

  Future<void> _restore(File file) async {
    Object? records;
    try {
      records = jsonDecode(await file.readAsString());
    } on PathNotFoundException {
      return;
    } on FormatException {
      return;
    }
    if (records is! List) return;
    final interrupted = <TaskJob>[];
    final finished = <TaskJob>[];
    for (final record in records) {
      final job = TaskJob._fromJson(this, record);
      if (job == null) continue;
      if (job.isActive) {
        job._status = TaskStatus.interrupted;
        job._observedEnd = _now();
        interrupted.add(job);
      } else {
        // Older interrupted records have no reliable finish time. Start
        // their retention period when first observed and persist it once.
        if (job.finishedAt == null && job._observedEnd == null) {
          job._observedEnd = _now();
          _dirty = true;
        }
        finished.add(job);
      }
    }
    _jobs.addAll(interrupted);
    _jobs.addAll(finished);
    if (interrupted.isNotEmpty) _dirty = true;
  }

  List<TaskJob> get jobs => List.unmodifiable(_jobs);

  TaskJob begin(
    TaskKind kind, {
    TaskStatus status = TaskStatus.running,
    String? subject,
  }) {
    final job = TaskJob._(this, kind, status, subject, _now());
    _jobs.insert(0, job);
    if (!job.isActive) job._finishedAt = job.startedAt;
    _trimOnActivity();
    _historyChanged();
    actionsChanged();
    return job;
  }

  void actionsChanged() => notifyListeners();

  void _finish(TaskJob job) {
    _jobs.remove(job);
    _jobs.insert(0, job);
    _trimOnActivity();
    _historyChanged();
    actionsChanged();
  }

  TaskHistoryPolicy get policy => _policy;
  List<TaskJob> get recent =>
      _jobs.where((job) => !job.isActive).toList(growable: false);
  DateTime? get nextExpiry => _nextExpiry;
  Duration? get timeUntilExpiry => _nextExpiry?.difference(_now());

  Future<void> ensureHistoryReady() async {
    if (!_hydrated) {
      _scheduleSync();
      await _syncing;
    }
    if (!_hydrated) throw const FileSystemException('Task history unavailable');
  }

  File get _policyFile =>
      File('${_file!.parent.path}/task_history_policy_v1.json');

  Future<TaskHistoryPolicy> _readPolicy() async {
    try {
      return TaskHistoryPolicy.parse(
        jsonDecode(await _policyFile.readAsString()),
      );
    } on PathNotFoundException {
      return const TaskHistoryPolicy();
    } on FormatException {
      return const TaskHistoryPolicy();
    }
  }

  static Future<void> _replace(File file, Object value) async {
    final temp = File('${file.path}.tmp');
    await temp.writeAsString(jsonEncode(value), flush: true);
    await temp.rename(file.path);
  }

  Future<int> savePolicy(TaskHistoryPolicy next) async {
    if (!next.valid) throw ArgumentError.value(next);
    if (_savingPolicy) throw StateError('Saving task history settings');
    _savingPolicy = true;
    try {
      await ensureHistoryReady();
      // Never discard rows using a new limit before the setting is durable.
      await _replace(_policyFile, next.toJson());
      _policy = next;
      final count = _trimHistory();
      if (count > 0) _historyChanged();
      actionsChanged();
      await _checkSaved();
      return count;
    } finally {
      _savingPolicy = false;
    }
  }

  Future<void> _checkSaved() async {
    if (_dirty) _scheduleSync();
    await _syncing;
    if (_dirty) throw const FileSystemException('Task history write failed');
  }

  Future<int> removeRecent(Iterable<TaskJob> selection) async {
    // Snapshot before the first await. A running task may finish while a
    // confirmation dialog or a disk write is pending.
    final targets = selection.where((job) => !job.isActive).toSet();
    if (targets.isEmpty) return 0;
    await ensureHistoryReady();
    // Keep entries and callbacks available until the same serialized history
    // writer used by live jobs has committed the removal.
    targets.retainAll(_jobs);
    targets.removeAll(_pendingRemoval);
    if (targets.isEmpty) return 0;
    _pendingRemoval.addAll(targets);
    try {
      _historyChanged();
      await _checkSaved();
      final removed = _remove(targets);
      if (removed > 0) actionsChanged();
      return removed;
    } finally {
      _pendingRemoval.removeAll(targets);
    }
  }

  int removalCount(TaskHistoryPolicy next) => _outsidePolicy(next).length;

  int pruneExpired() {
    if (!_hydrated || _policy.hours == 0) return 0;
    final count = _trimHistory();
    if (count > 0) {
      _historyChanged();
      actionsChanged();
    }
    return count;
  }

  Set<TaskJob> _outsidePolicy(TaskHistoryPolicy rule) {
    final cutoff = rule.hours > 0
        ? _now().subtract(Duration(hours: rule.hours))
        : null;
    var retained = 0;
    final remove = <TaskJob>{};
    for (final job in _jobs) {
      if (job.isActive) continue;
      if ((cutoff != null && !job._historyTime.isAfter(cutoff)) ||
          ++retained > rule.limit) {
        remove.add(job);
      }
    }
    return remove;
  }

  void _trimOnActivity() {
    if (_hydrated) {
      _trimHistory();
    } else if (_jobs.length > TaskHistoryPolicy.maxLimit) {
      // Until the settings have loaded, allow any valid saved limit.
      const pending = TaskHistoryPolicy(limit: TaskHistoryPolicy.maxLimit);
      _remove(_outsidePolicy(pending));
    }
  }

  int _trimHistory() => _remove(_outsidePolicy(_policy));

  int _remove(Set<TaskJob> targets) {
    final before = _jobs.length;
    _nextExpiry = null;
    _jobs.removeWhere((job) {
      if (job.isActive) return false;
      if (targets.contains(job)) {
        job._releaseRetry();
        return true;
      }
      if (_policy.hours > 0) {
        final expiry = job._historyTime.add(Duration(hours: _policy.hours));
        if (_nextExpiry == null || expiry.isBefore(_nextExpiry!)) {
          _nextExpiry = expiry;
        }
      }
      return false;
    });
    return before - _jobs.length;
  }
}

class TaskJob {
  TaskJob._(
    this._center,
    this.kind,
    this._status,
    this.subject,
    this.startedAt,
  );

  final TaskCenter _center;
  final TaskKind kind;
  final String? subject;
  final DateTime startedAt;
  DateTime? _finishedAt;
  DateTime? _observedEnd;
  DateTime get _historyTime => _finishedAt ?? _observedEnd ?? startedAt;
  TaskStatus _status;
  int? _current;
  int? _total;
  String? _message;
  String? _reason;
  int _failureCount = 0;
  final _failureExamples = <String>[];
  int _warningCount = 0;
  final _warningExamples = <String>[];
  AsyncCallback? _cancel;
  AsyncCallback? _retry;
  bool Function()? _cancelAvailable;
  bool Function()? _retryAvailable;

  Map<String, Object?> _toJson() => {
    'kind': kind.name,
    'status': status.name,
    'startedAt': startedAt.toUtc().toIso8601String(),
    'finishedAt': ?finishedAt?.toUtc().toIso8601String(),
    'observedEnd': ?_observedEnd?.toUtc().toIso8601String(),
    'subject': ?subject,
    'current': ?current,
    'total': ?total,
    'message': ?message,
    'reason': ?reason,
    'failureCount': failureCount,
    'failureExamples': _failureExamples,
    'warningCount': warningCount,
    'warningExamples': _warningExamples,
  };

  static TaskJob? _fromJson(TaskCenter center, Object? record) {
    if (record is! Map<String, dynamic>) return null;
    T? field<T>(String key) => record[key] is T ? record[key] as T : null;
    DateTime? time(String key) =>
        DateTime.tryParse(field<String>(key) ?? '')?.toLocal();
    Iterable<String> examples(String key) => (field<List>(key) ?? const [])
        .whereType<String>()
        .where((s) => s.isNotEmpty)
        .take(5);
    final kind = TaskKind.values.asNameMap()[record['kind']];
    final status = TaskStatus.values.asNameMap()[record['status']];
    final startedAt = time('startedAt');
    if (kind == null || status == null || startedAt == null) return null;
    return TaskJob._(center, kind, status, field<String>('subject'), startedAt)
      .._finishedAt = time('finishedAt')
      .._observedEnd = time('observedEnd')
      .._current = field<int>('current')
      .._total = field<int>('total')
      .._message = field<String>('message')
      .._reason = field<String>('reason')
      .._failureExamples.addAll(examples('failureExamples'))
      .._failureCount = field<int>('failureCount') ?? 0
      .._warningExamples.addAll(examples('warningExamples'))
      .._warningCount = field<int>('warningCount') ?? 0;
  }

  DateTime? get finishedAt => _finishedAt;
  TaskStatus get status => _status;
  bool get isActive => status.isActive;
  int? get current => _current;
  int? get total => _total;
  String? get message => _message;
  String? get reason => _reason;
  int get failureCount => _failureCount;
  List<String> get failureExamples => List.unmodifiable(_failureExamples);
  int get warningCount => _warningCount;
  List<String> get warningExamples => List.unmodifiable(_warningExamples);
  double? get progress {
    if (current == null || total == null || total! <= 0) return null;
    return (current! / total!).clamp(0.0, 1.0);
  }

  bool get canCancel =>
      isActive && _cancel != null && (_cancelAvailable?.call() ?? true);
  bool get canRetry =>
      !isActive &&
      (status != TaskStatus.succeeded || failureCount > 0) &&
      _retry != null &&
      (_retryAvailable?.call() ?? true);

  void setCancel(AsyncCallback action, {bool Function()? available}) {
    _cancel = action;
    _cancelAvailable = available;
    _center.actionsChanged();
  }

  void setRetry(AsyncCallback action, {bool Function()? available}) {
    _retry = action;
    _retryAvailable = available;
    _center.actionsChanged();
  }

  void _releaseRetry() {
    _retry = null;
    _retryAvailable = null;
  }

  Future<void> cancel() async {
    if (canCancel) await _cancel!();
  }

  Future<void> retry() async {
    if (canRetry) await _retry!();
  }

  void report({
    TaskStatus? status,
    int? current,
    int? total,
    String? message,
    String? reason,
    int? failureCount,
    String? failureExample,
    Iterable<String>? failureExamples,
    String? warningExample,
  }) {
    if (!isActive) return;
    final previousStatus = _status;
    final previousFailures = _failureCount;
    final previousReason = _reason;
    _status = status ?? _status;
    _current = current ?? _current;
    _total = total ?? _total;
    _message = message ?? _message;
    _reason = reason ?? _reason;
    if (failureExample != null && failureExample.isNotEmpty) {
      if (failureCount == null) _failureCount++;
      if (_failureExamples.length < 5) _failureExamples.add(failureExample);
    }
    if (failureExamples != null) {
      _failureExamples
        ..clear()
        ..addAll(failureExamples.where((text) => text.isNotEmpty).take(5));
    }
    if (failureCount != null && failureCount >= 0) _failureCount = failureCount;
    if (warningExample != null && warningExample.isNotEmpty) {
      _warningCount++;
      if (_warningExamples.length < 5) _warningExamples.add(warningExample);
    }
    if (isActive) {
      if (_status != previousStatus ||
          _failureCount != previousFailures ||
          _reason != previousReason ||
          failureExamples != null ||
          failureExample?.isNotEmpty == true ||
          warningExample?.isNotEmpty == true) {
        _center._historyChanged();
      }
      _center.actionsChanged();
    } else {
      _finishedAt = _center._now();
      if (_status == TaskStatus.succeeded && _failureCount == 0) {
        _releaseRetry();
      }
      _cancel = null;
      _cancelAvailable = null;
      _center._finish(this);
    }
  }
}
