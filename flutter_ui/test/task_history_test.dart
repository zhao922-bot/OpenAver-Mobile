import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/features/task_center/task_center.dart';

void main() {
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  const channel = MethodChannel('dev.openaver.mobile/bridge');
  late Directory directory;
  Completer<void>? bootstrapGate;
  TaskCenter restart() => TaskCenter.forApi(ApiClient(port: 8765, token: ''));
  Future<File> savedFile() async => (await directory.list().single) as File;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('openaver_task_history_');
    bootstrapGate = null;
    messenger.setMockMethodCallHandler(channel, (call) async {
      expect(call.method, 'getBootstrapInfo');
      await bootstrapGate?.future;
      return {'dataDir': directory.path};
    });
  });

  tearDown(() async {
    messenger.setMockMethodCallHandler(channel, null);
    await directory.delete(recursive: true);
  });

  test(
    'a failed manual clear keeps the entry and its retry available',
    () async {
      final center = restart();
      final failed = center.begin(TaskKind.scan)
        ..setRetry(() async {})
        ..report(status: TaskStatus.failed);
      await center.historySettled;
      final blocked = await Directory(
        '${directory.path}/task_history_v1.json.tmp',
      ).create();
      await expectLater(
        center.removeRecent(center.recent),
        throwsA(isA<FileSystemException>()),
      );
      expect(center.recent, [failed]);
      expect(failed.canRetry, isTrue);
      await blocked.delete();
      expect(await center.removeRecent(center.recent), 1);
      expect(failed.canRetry, isFalse);
      expect(center.recent, isEmpty);
      final after = restart();
      await after.historySettled;
      expect(after.recent, isEmpty);
    },
  );

  test(
    'missing storage keeps the default in-memory bound and can recover',
    () async {
      messenger.setMockMethodCallHandler(
        channel,
        (call) async => {'dataDir': ''},
      );
      final center = restart();
      await center.historySettled;
      final live = center.begin(TaskKind.faces);
      for (var i = 0; i < 34; i++) {
        center.begin(TaskKind.scan).report(status: TaskStatus.succeeded);
      }
      await center.historySettled;
      expect(center.recent, hasLength(20));
      await expectLater(
        center.savePolicy(const TaskHistoryPolicy(limit: 4)),
        throwsA(isA<FileSystemException>()),
      );
      expect(center.policy.limit, 20);
      messenger.setMockMethodCallHandler(
        channel,
        (call) async => {'dataDir': directory.path},
      );
      expect(await center.savePolicy(const TaskHistoryPolicy(limit: 4)), 16);
      expect(center.jobs, contains(live));
      expect(center.recent, hasLength(4));
      expect(live.isActive, isTrue);
    },
  );

  test(
    'a burst before loading the policy never drops below the saved cap',
    () async {
      final saved = restart();
      await saved.savePolicy(const TaskHistoryPolicy(limit: 180));
      bootstrapGate = Completer<void>();
      final current = restart();
      for (var i = 0; i < 215; i++) {
        current
            .begin(TaskKind.scan, subject: '$i')
            .report(status: TaskStatus.succeeded);
      }
      bootstrapGate!.complete();
      await current.historySettled;
      expect(current.recent, hasLength(180));
      expect(current.recent.last.subject, '35');
    },
  );

  test('a failed settings write cannot trim the current history', () async {
    final center = restart();
    for (var i = 0; i < 5; i++) {
      center.begin(TaskKind.scan).report(status: TaskStatus.succeeded);
    }
    await center.historySettled;
    final blocked = await Directory(
      '${directory.path}/task_history_policy_v1.json.tmp',
    ).create();
    const rule = TaskHistoryPolicy(limit: 1, hours: 6);
    await expectLater(
      center.savePolicy(rule),
      throwsA(isA<FileSystemException>()),
    );
    expect(center.policy.limit, 20);
    expect(center.policy.hours, 0);
    expect(center.recent, hasLength(5));
    expect(
      (jsonDecode(
            await File('${directory.path}/task_history_v1.json').readAsString(),
          )
          as List),
      hasLength(5),
    );
    await blocked.delete();
    expect(await center.savePolicy(rule), 4);
  });

  test(
    'manual removal targets a confirmed snapshot, not live or newly finished tasks',
    () async {
      final center = restart();
      final done = center.begin(TaskKind.scan)
        ..report(status: TaskStatus.succeeded);
      final failed = center.begin(TaskKind.faces)
        ..setRetry(() async => fail('clear must never run a task'))
        ..report(status: TaskStatus.failed, message: 'expired subject');
      var cancels = 0;
      final active = center.begin(TaskKind.similar)
        ..setCancel(() async {
          cancels++;
        });
      final stopping = center.begin(
        TaskKind.aiTags,
        status: TaskStatus.cancelling,
      );
      final starting = center.begin(TaskKind.scan, status: TaskStatus.starting);
      await center.historySettled;
      final confirmed = center.recent;
      final later = center.begin(TaskKind.scan)
        ..report(status: TaskStatus.succeeded);
      expect(
        await center.removeRecent([failed, active, stopping, starting]),
        1,
      );
      expect(failed.canRetry, isFalse);
      expect(await center.removeRecent(confirmed), 1);
      expect(await center.removeRecent([done]), 0);
      expect(center.jobs, [later, starting, stopping, active]);
      expect(active.canCancel, isTrue);
      expect(cancels, 0);
      await active.cancel();
      expect(cancels, 1);
      final content = await (await savedFile()).readAsString();
      expect(content, isNot(contains('expired subject')));
      expect((jsonDecode(content) as List).length, 4);
      starting.report(status: TaskStatus.cancelled);
      stopping.report(status: TaskStatus.cancelled);
      active.report(status: TaskStatus.succeeded);
      expect(await center.removeRecent(center.recent), 4);
      final fresh = restart();
      await fresh.historySettled;
      expect(fresh.jobs, isEmpty);
    },
  );

  test(
    'six hours starts at completion, survives restart and includes the exact boundary',
    () async {
      var now = DateTime.utc(2026, 1, 3);
      final center = TaskCenter.withClock(() => now);
      await center.savePolicy(const TaskHistoryPolicy(limit: 42, hours: 6));
      final long = center.begin(TaskKind.scan);
      now = now.add(const Duration(days: 3));
      long.report(status: TaskStatus.failed, message: 'old error');
      now = now.add(const Duration(hours: 6));
      now = now.subtract(const Duration(seconds: 1));
      final fresh = center.begin(TaskKind.metadataBackfill)
        ..report(status: TaskStatus.succeeded);
      await center.historySettled;
      expect(center.recent, [fresh, long]);
      expect(center.nextExpiry, now.add(const Duration(seconds: 1)));
      final restored = TaskCenter.withClock(() => now);
      await restored.historySettled;
      expect(restored.policy.limit, 42);
      expect(restored.policy.hours, 6);
      expect(restored.jobs.length, 2);
      final active = restored.begin(TaskKind.faces);
      now = now.add(const Duration(seconds: 1));
      expect(restored.pruneExpired(), 1);
      expect(restored.jobs, hasLength(2));
      expect(restored.jobs.first, active);
      expect(restored.jobs.last.kind, fresh.kind);
      await restored.historySettled;
      now = now.add(const Duration(days: 2));
      final again = TaskCenter.withClock(() => now);
      await again.historySettled;
      expect(again.jobs.single.status, TaskStatus.interrupted);
      expect(again.jobs.single.finishedAt, isNull);
      expect(again.nextExpiry, now.add(const Duration(hours: 6)));
      now = now.add(const Duration(hours: 6));
      final after = TaskCenter.withClock(() => now);
      await after.historySettled;
      expect(after.jobs, isEmpty);
    },
  );

  test(
    'adjustable limit and expiry skip all active states and survive clearing and restart',
    () async {
      var now = DateTime.utc(2026, 1, 3);
      final center = TaskCenter.withClock(() => now);
      await center.historySettled;
      expect(center.policy.limit, 20);
      expect(center.policy.hours, 0);
      await center.savePolicy(const TaskHistoryPolicy(limit: 51));
      for (var i = 0; i < 65; i++) {
        center
            .begin(TaskKind.scan, subject: '$i')
            .report(status: TaskStatus.succeeded);
      }
      await center.historySettled;
      expect(center.recent, hasLength(51));
      final again = TaskCenter.withClock(() => now);
      await again.historySettled;
      expect(again.recent, hasLength(51));
      final live = [
        for (final st in TaskStatus.values.where((s) => s.isActive))
          again.begin(TaskKind.faces, status: st),
      ];
      now = now.add(const Duration(hours: 7));
      for (var i = 0; i < 3; i++) {
        again
            .begin(TaskKind.scan, subject: 'new-$i')
            .report(status: TaskStatus.succeeded);
      }
      const next = TaskHistoryPolicy(limit: 2, hours: 6);
      expect(again.removalCount(next), 49);
      expect(again.recent, hasLength(51));
      expect(await again.savePolicy(next), 49);
      expect(again.recent.map((item) => item.subject), ['new-2', 'new-1']);
      expect(again.jobs.where((job) => job.isActive), live.reversed);
      await again.savePolicy(const TaskHistoryPolicy(limit: 2));
      now = now.add(const Duration(days: 90));
      expect(again.nextExpiry, isNull);
      expect(again.pruneExpired(), 0);
      for (final job in live) {
        job.report(status: TaskStatus.stopped);
      }
      await again.removeRecent(again.recent);
      final empty = TaskCenter.withClock(() => now);
      await empty.historySettled;
      expect(empty.jobs, isEmpty);
      expect(empty.policy.limit, 2);
      expect(empty.policy.hours, 0);
    },
  );

  test('corrupt or invalid policy cannot erase history', () async {
    final center = restart();
    center.begin(TaskKind.scan).report(status: TaskStatus.succeeded);
    await center.historySettled;
    for (final limit in [0, -1, 201]) {
      await expectLater(
        center.savePolicy(TaskHistoryPolicy(limit: limit)),
        throwsArgumentError,
      );
    }
    await expectLater(
      center.savePolicy(const TaskHistoryPolicy(hours: -1)),
      throwsArgumentError,
    );
    final settings = File('${directory.path}/task_history_policy_v1.json');
    for (final invalid in [
      '{broken',
      '{"limit":-9,"hours":6}',
      '{"limit":1,"hours":-5}',
      '[]',
    ]) {
      await settings.writeAsString(invalid);
      final next = restart();
      await next.historySettled;
      expect(next.policy.limit, 20);
      expect(next.policy.hours, 0);
      expect(next.recent, hasLength(1));
    }
  });

  test(
    'restart retains terminal outcomes, details, and original timestamps',
    () async {
      final center = restart();
      final statuses = TaskStatus.values.where((status) => !status.isActive);
      for (final status in statuses) {
        center.begin(TaskKind.batchTag, subject: 'javbus')
          ..setRetry(() async {})
          ..report(warningExample: 'source warning')
          ..report(
            status: status,
            current: 9,
            total: 10,
            message: 'detail',
            reason: 'model_changed',
            failureCount: 12,
            failureExamples: List.generate(12, (i) => 'item $i'),
          );
      }
      await center.historySettled;
      final recovered = restart();
      await recovered.historySettled;
      expect(
        recovered.jobs.map((job) => job.status),
        statuses.toList().reversed,
      );
      for (final (i, job) in recovered.jobs.indexed) {
        expect(job.kind, TaskKind.batchTag);
        expect(job.subject, 'javbus');
        expect(job.startedAt, center.jobs[i].startedAt);
        expect(job.finishedAt, center.jobs[i].finishedAt);
        expect(job.finishedAt, isNotNull);
        expect((job.current, job.total), (9, 10));
        expect((job.message, job.reason), ('detail', 'model_changed'));
        expect(job.failureCount, 12);
        expect(job.failureExamples, List.generate(5, (i) => 'item $i'));
        expect(job.warningCount, 1);
        expect(job.warningExamples, ['source warning']);
        expect(job.canRetry || job.canCancel, isFalse);
      }
    },
  );

  test(
    'hydration merges live activity and recovers all previous active states once',
    () async {
      final old = restart();
      for (final status in TaskStatus.values.where(
        (status) => status.isActive,
      )) {
        old.begin(TaskKind.scan, subject: status.name, status: status)
          ..setCancel(() async {})
          ..report(current: 2, total: 5, failureExample: 'unreadable');
      }
      await old.historySettled;

      bootstrapGate = Completer<void>();
      final center = restart();
      final live = center.begin(TaskKind.faces)..setCancel(() async {});
      final done = center.begin(TaskKind.similar)
        ..report(status: TaskStatus.succeeded);
      expect(center.jobs, [done, live]);
      bootstrapGate!.complete();
      await center.historySettled;
      expect(center.jobs.take(2), [done, live]);
      expect(live.canCancel, isTrue);
      final interrupted = center.jobs.skip(2).toList();
      expect(interrupted.map((job) => job.subject), [
        'cancelling',
        'running',
        'starting',
      ]);
      for (final (i, job) in interrupted.indexed) {
        expect(job.status, TaskStatus.interrupted);
        expect(job.startedAt, old.jobs[i].startedAt);
        expect(job.finishedAt, isNull);
        expect(job.failureExamples, ['unreadable']);
        expect(job.canCancel || job.canRetry, isFalse);
      }
      final file = await savedFile();
      final records = jsonDecode(await file.readAsString()) as List;
      expect(
        records.skip(2).map((row) => row['status']),
        everyElement('interrupted'),
      );
      final again = restart();
      await again.historySettled;
      expect(again.jobs, hasLength(5));
      expect(
        again.jobs.where((job) => job.status == TaskStatus.interrupted),
        hasLength(4),
      );
    },
  );

  test('progress and action availability do not write history', () async {
    final center = restart();
    final live = center.begin(TaskKind.scan);
    await center.historySettled;
    final file = await savedFile();
    final content = await file.readAsString();
    await file.setLastModified(DateTime(2001));
    final timestamp = await file.lastModified();
    for (var i = 0; i < 5; i++) {
      live.report(
        status: TaskStatus.running,
        current: i,
        total: 10,
        message: 'file $i',
        failureCount: 0,
      );
      live.setCancel(() async {});
      await center.historySettled;
    }
    expect(await file.readAsString(), content);
    expect(await file.lastModified(), timestamp);
    live.report(status: TaskStatus.failed, message: 'read failed');
    await center.historySettled;
    final next = restart();
    await next.historySettled;
    expect(next.jobs.single.current, 4);
    expect(next.jobs.single.message, 'read failed');
  });

  test(
    'bounds apply after merging and recovering without evicting live tasks',
    () async {
      final center = restart();
      center.begin(TaskKind.aiTags, subject: 'previously active');
      for (var i = 0; i < 25; i++) {
        center
            .begin(TaskKind.scan, subject: '$i')
            .report(status: TaskStatus.succeeded);
      }
      await center.historySettled;
      expect(center.jobs, hasLength(21));
      final recovered = restart();
      final live = recovered.begin(TaskKind.batchTagPreview);
      await recovered.historySettled;
      expect(recovered.jobs, hasLength(21));
      expect(recovered.jobs.first, live);
      expect(recovered.jobs[1].subject, 'previously active');
      expect(recovered.jobs[1].status, TaskStatus.interrupted);
      expect(recovered.jobs.last.subject, '6');
    },
  );

  test(
    'bad records do not hide valid siblings or prevent later writes',
    () async {
      final first = restart();
      first.begin(TaskKind.scan).report(status: TaskStatus.failed);
      await first.historySettled;
      final file = await savedFile();
      final good =
          (jsonDecode(await file.readAsString()) as List).single as Map;
      await file.writeAsString(
        jsonEncode([
          null,
          {...good, 'status': 'new'},
          {...good, 'startedAt': false},
          {...good, 'kind': 'unknown'},
          good,
        ]),
      );
      final recovered = restart();
      await recovered.historySettled;
      expect(recovered.jobs.single.status, TaskStatus.failed);
      await file.writeAsString('{broken');
      final clean = restart();
      clean.begin(TaskKind.faces).report(status: TaskStatus.stopped);
      await clean.historySettled;
      final again = restart();
      await again.historySettled;
      expect(again.jobs.single.status, TaskStatus.stopped);
    },
  );
}
