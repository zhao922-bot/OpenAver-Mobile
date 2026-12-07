import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/scanner/scanner_page.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';

final _strings = AppStrings('en');
const _bridgeChannel = MethodChannel('dev.openaver.mobile/bridge');

class _MockAdapter implements HttpClientAdapter {
  _MockAdapter(this.handler);

  final FutureOr<({int status, String contentType, String body})> Function(
    RequestOptions options,
  ) handler;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final res = await handler(options);
    return ResponseBody.fromString(
      res.body,
      res.status,
      headers: {
        Headers.contentTypeHeader: [res.contentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

({int status, String contentType, String body}) _jsonRes(
  Object body, {
  int status = 200,
}) => (
  status: status,
  contentType: 'application/json',
  body: jsonEncode(body),
);

void main() {
  testWidgets('R2-H19(4): SettingsPage _exportDatabase rejects non-200 response and cleans up temp file', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1200, 1800);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final saveCalls = <MethodCall>[];
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(_bridgeChannel, (call) async {
      if (call.method == 'saveToDownloads' ||
          call.method == 'saveTempFileToDownloads') {
        saveCalls.add(call);
      }
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(_bridgeChannel, null));

    var exportRequested = false;
    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        if (opts.path == '/api/database/export') {
          exportRequested = true;
          return _jsonRes({'detail': 'database busy'}, status: 409);
        }
        if (opts.path == '/api/config') {
          return _jsonRes({
            'data': {
              'sources': [],
              'metatube': {'enabled': false},
            },
          });
        }
        return _jsonRes({});
      }),
    );
    addTearDown(api.dio.close);

    final sandboxTemp = Directory.systemTemp.createTempSync('openaver_r2_export_');
    addTearDown(() {
      if (sandboxTemp.existsSync()) sandboxTemp.deleteSync(recursive: true);
    });

    await IOOverrides.runZoned(
      () async {
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              apiClientProvider.overrideWithValue(api),
              stringsProvider.overrideWithValue(_strings),
            ],
            child: const MaterialApp(home: SettingsPage()),
          ),
        );
        await tester.pumpAndSettle();

        final systemTab = find.widgetWithText(ChoiceChip, _strings.secBackupAbout);
        await tester.ensureVisible(systemTab);
        await tester.tap(systemTab);
        await tester.pumpAndSettle();

        final exportTile = find.text(_strings.exportDbTitle);
        await tester.ensureVisible(exportTile);
        await tester.pumpAndSettle();
        await tester.tap(exportTile);
        for (var i = 0; i < 60; i++) {
          await tester.pump(const Duration(milliseconds: 5));
          await tester.runAsync(
            () => Future<void>.delayed(const Duration(milliseconds: 10)),
          );
          await tester.pump(const Duration(milliseconds: 5));
          if (exportRequested && i >= 15 && sandboxTemp.listSync().isEmpty) {
            break;
          }
        }
        // Settle initial "Loading…" enter animation (starts 4s dismiss timer),
        // advance past 4s so it exits, then settle to display queued error SnackBar.
        await tester.pumpAndSettle();
        await tester.pump(const Duration(seconds: 5));
        await tester.pumpAndSettle();
      },
      getSystemTempDirectory: () => sandboxTemp,
    );

    expect(saveCalls, isEmpty);
    expect(sandboxTemp.listSync(), isEmpty);
    expect(find.textContaining('database busy'), findsOneWidget);
  });

  testWidgets('R2-H19(5): ScannerPage _openRenameSheet renders conflicts, blocks execute, and hides clean state', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1200, 1800);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final api = ApiClient(
      port: 8765,
      token: 't',
      httpClientAdapter: _MockAdapter((opts) {
        return switch (opts.path) {
          '/api/gallery/stats' => _jsonRes({'total': 2}),
          '/api/gallery/missing-check' => _jsonRes({'success': true, 'data': {}}),
          '/api/gallery/rename-preview' => _jsonRes({
            'success': true,
            'data': {
              'plan_id': 'r2-plan-1',
              'items': [
                {
                  'status': 'conflict',
                  'old_name': 'CONFLICT-01.mp4',
                  'new_name': 'DUP-01.mp4',
                  'reason': 'target already exists',
                },
                {
                  'status': 'ready',
                  'old_name': 'READY-01.mp4',
                  'new_name': 'READY-01-RENAMED.mp4',
                },
              ],
              'summary': {'ready': 1, 'conflicts': 1, 'skipped': 0},
            },
          }),
          _ => _jsonRes({}),
        };
      }),
    );
    addTearDown(api.dio.close);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(api),
          stringsProvider.overrideWithValue(_strings),
        ],
        child: const MaterialApp(home: Scaffold(body: ScannerPage())),
      ),
    );
    await tester.pumpAndSettle();

    final maintenanceTile = find.text(_strings.advancedMaintenance);
    await tester.ensureVisible(maintenanceTile);
    await tester.tap(maintenanceTile);
    await tester.pumpAndSettle();

    final renameTile = find.text(_strings.renameNormalize);
    await tester.ensureVisible(renameTile);
    await tester.pumpAndSettle();
    await tester.tap(renameTile);
    await tester.pumpAndSettle();

    expect(find.textContaining('CONFLICT-01.mp4'), findsOneWidget);
    expect(find.textContaining('READY-01.mp4'), findsOneWidget);
    expect(find.text(_strings.renameConflictsBlocked(1)), findsOneWidget);
    expect(find.text(_strings.renameAllClean), findsNothing);

    final executeBtn = tester.widget<FilledButton>(
      find.widgetWithText(FilledButton, _strings.renameExecute),
    );
    expect(executeBtn.onPressed, isNull);
  });
}
