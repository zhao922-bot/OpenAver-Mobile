import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/task_center/history_controls.dart';
import 'package:flutter_ui/features/task_center/task_center.dart';
import 'package:flutter_ui/features/task_center/task_center_page.dart';

// Disk persistence has its own tests. Keep fake Flutter time deterministic here.
class _MemoryFile extends Fake implements File {
  _MemoryFile(this.path, this.data);
  @override
  final String path;
  final Map<String, String> data;
  @override
  Directory get parent => Directory('history');
  @override
  Future<String> readAsString({Encoding encoding = utf8}) async =>
      data[path] ?? 'null';
  @override
  Future<File> writeAsString(
    String contents, {
    FileMode mode = FileMode.write,
    Encoding encoding = utf8,
    bool flush = false,
  }) async {
    data[path] = contents;
    return this;
  }

  @override
  Future<File> rename(String newPath) async {
    data[newPath] = data.remove(path)!;
    return _MemoryFile(newPath, data);
  }
}

void main() {
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  const channel = MethodChannel('dev.openaver.mobile/bridge');
  const manage = Key('task-history-manage');
  const clear = Key('task-history-clear');
  const remove = Key('task-history-remove');
  const confirm = Key('task-history-confirm');
  const limit = Key('task-history-limit');
  const save = Key('task-history-save');
  late ApiClient api;
  late TaskCenter center;
  late Map<String, String> data;

  setUp(() {
    api = ApiClient(port: 8765, token: '');
    data = {};
    messenger.setMockMethodCallHandler(
      channel,
      (call) async =>
          call.method == 'getBootstrapInfo' ? {'dataDir': 'history'} : null,
    );
  });
  tearDown(() {
    messenger.setMockMethodCallHandler(channel, null);
    api.dio.close();
  });

  Future<void> withHistory(Future<void> Function() run) =>
      IOOverrides.runZoned(() async {
        center = TaskCenter.forApi(api);
        await center.historySettled;
        await run();
        await center.historySettled;
      }, createFile: (path) => _MemoryFile(path, data));

  Widget page({
    String locale = 'zh-CN',
    double scale = 1,
    bool enabled = true,
  }) => ProviderScope(
    overrides: [
      apiClientProvider.overrideWithValue(api),
      stringsProvider.overrideWithValue(AppStrings(locale)),
    ],
    child: MaterialApp(
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(textScaler: TextScaler.linear(scale)),
        child: child!,
      ),
      home: TickerMode(enabled: enabled, child: const TaskCenterPage()),
    ),
  );

  Future<void> tap(WidgetTester tester, Key key) async {
    final target = find.byKey(key).first;
    await tester.ensureVisible(target);
    await tester.pumpAndSettle();
    await tester.tap(target);
    await tester.pumpAndSettle();
  }

  testWidgets(
    'recent counter excludes active jobs and reflects saved limits',
    (tester) => withHistory(() async {
      final job = center.begin(TaskKind.faces)..report(current: 1, total: 2);
      center.begin(TaskKind.scan).report(status: TaskStatus.succeeded);
      await tester.pumpWidget(page());
      await tester.pumpAndSettle();
      expect(find.text('1 / 20'), findsOneWidget);
      job.report(status: TaskStatus.succeeded);
      await tester.pumpAndSettle();
      expect(find.text('2 / 20'), findsOneWidget);
      await center.savePolicy(const TaskHistoryPolicy(limit: 1));
      await tester.pumpAndSettle();
      expect(find.text('1 / 1'), findsOneWidget);
      await center.removeRecent(center.recent);
      await tester.pumpAndSettle();
      expect(find.text('1 / 1'), findsNothing);
    }),
  );

  testWidgets(
    'a new completion keeps an existing card and its expanded details',
    (tester) => withHistory(() async {
      final job = center.begin(TaskKind.faces)
        ..report(status: TaskStatus.failed, failureExample: 'in task details');
      await tester.pumpWidget(page());
      await tester.pumpAndSettle();
      final row = find.byKey(ObjectKey(job));
      final original = tester.state(row);
      await tester.tap(find.byType(ExpansionTile));
      await tester.pumpAndSettle();
      expect(find.text('in task details'), findsOneWidget);
      center.begin(TaskKind.scan).report(status: TaskStatus.succeeded);
      await tester.pumpAndSettle();
      expect(tester.state(row), same(original));
      expect(find.text('in task details'), findsOneWidget);
      for (var i = 0; i < 9; i++) {
        center.begin(TaskKind.scan).report(status: TaskStatus.succeeded);
      }
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(
        row,
        250,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.pumpAndSettle();
      expect(find.text('in task details'), findsOneWidget);
    }),
  );

  testWidgets(
    'visible tab uses the next expiry, catches up after background and cancels when turned off',
    (tester) => withHistory(() async {
      final timed = TaskCenter.withClock(tester.binding.clock.now);
      const six = Duration(hours: 6);
      await timed.savePolicy(const TaskHistoryPolicy(hours: 6));
      Widget screen({bool visible = true}) => MaterialApp(
        home: Scaffold(
          body: TickerMode(
            enabled: visible,
            child: TaskHistoryButton(
              center: timed,
              strings: AppStrings('zh-CN'),
            ),
          ),
        ),
      );
      final live = timed.begin(TaskKind.faces);
      timed.begin(TaskKind.similar).report(status: TaskStatus.failed);
      await tester.pumpWidget(screen());
      await tester.pump(const Duration(hours: 1));
      final later = timed.begin(TaskKind.aiTags)
        ..report(status: TaskStatus.stopped);
      await tester.pump(const Duration(hours: 5) - const Duration(seconds: 1));
      expect(timed.recent, hasLength(2));
      await tester.pump(const Duration(seconds: 1));
      expect(timed.recent, [later]);
      await tester.pumpWidget(screen(visible: false));
      await tester.pump(six);
      expect(timed.recent, [later]);
      await tester.pumpWidget(screen());
      await tester.pump(Duration.zero);
      expect(timed.recent, isEmpty);
      timed.begin(TaskKind.scan).report(status: TaskStatus.succeeded);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await tester.pump(six);
      expect(timed.recent, hasLength(1));
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump(Duration.zero);
      expect(timed.jobs, [live]);
      live.report(status: TaskStatus.cancelled);
      await timed.savePolicy(const TaskHistoryPolicy());
      await tester.pump(six);
      expect(timed.jobs, [live]);
      await timed.historySettled;
      await tester.pumpWidget(const SizedBox());
    }),
  );

  testWidgets(
    'adjust the cap and select 6 hours, preview trimming and persist both',
    (tester) => withHistory(() async {
      for (var i = 0; i < 3; i++) {
        center
            .begin(TaskKind.scan, subject: 'sample $i')
            .report(status: TaskStatus.succeeded);
      }
      await tester.pumpWidget(page());
      await tap(tester, manage);
      expect(find.text('6 小时'), findsOneWidget);
      expect(
        tester.widget<TextField>(find.byKey(limit)).controller!.text,
        '20',
      );
      for (final bad in [
        '',
        '0',
        '201',
        '-1',
        '1.5',
        '2x',
        '99999999999999999999',
      ]) {
        await tester.enterText(find.byKey(limit), bad);
        await tester.pump();
        expect(tester.widget<FilledButton>(find.byKey(save)).onPressed, isNull);
      }
      await tester.enterText(find.byKey(limit), '2');
      await tap(tester, const Key('retention-6'));
      expect(find.text('保存并清理 1 条'), findsOneWidget);
      expect(center.recent, hasLength(3));
      await tap(tester, save);
      expect(center.policy.limit, 2);
      expect(center.policy.hours, 6);
      expect(center.recent.map((e) => e.subject), ['sample 2', 'sample 1']);
      await tap(tester, manage);
      expect(tester.widget<TextField>(find.byKey(limit)).controller!.text, '2');
      expect(
        tester
            .widget<ChoiceChip>(find.byKey(const Key('retention-6')))
            .selected,
        isTrue,
      );
      await tester.enterText(find.byKey(limit), '1');
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      expect(center.recent, hasLength(2));
      expect(center.policy.limit, 2);
      await tester.pumpWidget(const SizedBox());
    }),
  );

  testWidgets(
    'single removal and clear take effect only on confirmation, never clear a late completion',
    (tester) => withHistory(() async {
      final live = center.begin(TaskKind.faces)..report(current: 1, total: 2);
      final last = center.begin(TaskKind.scan)
        ..report(status: TaskStatus.succeeded);
      final failed = center.begin(TaskKind.similar)
        ..report(status: TaskStatus.failed);
      await tester.pumpWidget(page());
      await tester.pumpAndSettle();
      expect(find.byKey(remove), findsNWidgets(2));
      await tap(tester, remove);
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      expect(center.recent, [failed, last]);
      await tap(tester, remove);
      await tap(tester, confirm);
      expect(center.recent, [last]);
      await tap(tester, clear);
      live.report(status: TaskStatus.succeeded);
      await tester.pump();
      await tap(tester, confirm);
      expect(center.jobs, [live]);
      await tap(tester, clear);
      await tap(tester, confirm);
      expect(center.jobs, isEmpty);
      expect(find.byKey(clear), findsNothing);
      await tap(tester, manage);
      expect(find.byKey(limit), findsOneWidget);
    }),
  );

  testWidgets(
    'a large history builds cards lazily',
    (tester) => withHistory(() async {
      await center.savePolicy(const TaskHistoryPolicy(limit: 200));
      for (var i = 0; i < 200; i++) {
        center
            .begin(TaskKind.scan, subject: 'test-$i')
            .report(status: TaskStatus.succeeded);
      }
      await tester.pumpWidget(page());
      await tester.pumpAndSettle();
      expect(center.recent, hasLength(200));
      expect(
        find.byKey(remove, skipOffstage: false).evaluate().length,
        inInclusiveRange(1, 16),
      );
      expect(find.textContaining('test-199'), findsOneWidget);
      expect(find.textContaining('test-50'), findsNothing);
    }),
  );

  testWidgets(
    'compact layout keeps all cleanup choices usable in every locale',
    (tester) => withHistory(() async {
      await tester.binding.setSurfaceSize(const Size(320, 568));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      center
          .begin(TaskKind.metadataBackfill)
          .report(status: TaskStatus.succeeded);
      for (final locale in AppStrings.supportedLocales) {
        await tester.pumpWidget(page(locale: locale, scale: 1.4));
        await tester.pumpAndSettle();
        await tap(tester, manage);
        for (final hours in TaskHistoryPolicy.hourChoices) {
          expect(find.byKey(Key('retention-$hours')), findsOneWidget);
        }
        await tap(tester, const Key('retention-6'));
        await tap(tester, save);
        expect(tester.takeException(), isNull, reason: locale);
        await tap(tester, clear);
        await tester.tap(find.text(AppStrings(locale).cancel));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull, reason: locale);
      }
      await tester.pumpWidget(const SizedBox());
    }),
  );
}
