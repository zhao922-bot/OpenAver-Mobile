import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';
import 'package:flutter_ui/features/settings/source_feedback.dart';

typedef _Json = Map<String, dynamic>;
const _channel = MethodChannel('dev.openaver.mobile/bridge');
final _strings = AppStrings('en');

class _Api extends ApiClient {
  _Api() : super(port: 8765, token: '');

  final config = <String, dynamic>{
    'search': {'proxy_url': 'first'},
    'sources': [
      {'id': 'javdb', 'enabled': true},
      {'id': 'javbus', 'enabled': true},
      {'id': 'jable', 'enabled': true},
    ],
  };
  _Json status = {'connected': false};
  final probes = <Completer<_Json>>[];
  final sent = <Map>[];
  int statusReads = 0;
  final retest = Completer<_Json>();
  final connect = Completer<_Json>();

  @override
  Future<_Json> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    switch (path) {
      case '/api/config':
        return {'data': config};
      case '/api/settings/metatube/status':
        statusReads++;
        return status;
      default:
        throw StateError(path);
    }
  }

  @override
  Future<_Json> postJson(
    String path, {
    Object? data,
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) {
    switch (path) {
      case '/api/sources/probe':
        sent.add(data as Map);
        probes.add(Completer<_Json>());
        return probes.last.future;
      case '/api/settings/metatube/test':
        return retest.future;
      case '/api/settings/metatube/connect':
        return connect.future;
      default:
        throw StateError(path);
    }
  }
}

Future<ProviderContainer> _open(
  WidgetTester tester,
  _Api api, {
  Future<Object?> Function(MethodCall)? bridge,
  double width = 420,
}) async {
  tester.view.physicalSize = Size(width, 1900);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  addTearDown(api.dio.close);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(_channel, bridge ?? (_) async => null);
  addTearDown(() => messenger.setMockMethodCallHandler(_channel, null));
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
  final section = bridge == null
      ? _strings.secSearchSources
      : _strings.secGallery;
  await _press(tester, find.widgetWithText(ChoiceChip, section));
  await tester.pumpAndSettle();
  return ProviderScope.containerOf(tester.element(find.byType(SettingsPage)));
}

Future<void> _press(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
  await tester.pump();
}

_Json _results(String state) => {
  'results': {
    'javdb': {
      'state': state,
      'status': 200,
      'ok': true,
      'last_detail_at': 1700000000.25,
      'last_image_at': 1700010000,
    },
    'javbus': {'state': 'reachable', 'status': 404, 'reachable': true},
    'jable': {'state': 'skipped', 'reason': 'mobile_verifier'},
  },
};

class _VerificationApi extends _Api {
  final checks = <Map>[];
  final completed = Completer<_Json>();
  CancelToken? transferred;
  int reads = 0;
  bool broken = false;
  String state = 'required';

  @override
  Future<_Json> getJson(String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async {
    if (path != '/api/cf/mobile/sessions') return super.getJson(path);
    reads++;
    if (broken) throw StateError('private debug text');
    return {
      'sites': {
        'jable': {'state': state, 'available': true, 'checked_at': 1780000000},
        'javlibrary': {'state': 'unknown', 'available': true},
        'fc-javten': {'state': 'unknown', 'available': false},
        'invalid': {'state': 'secret', 'available': true},
      },
    };
  }

  @override
  Future<_Json> postJson(String path, {
    Object? data,
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) {
    if (path != '/api/cf/mobile/verify') return super.postJson(path, data: data);
    transferred = cancelToken;
    checks.add(data as Map);
    return completed.future;
  }
}

void main() {
  testWidgets('site verification stays passive and checks just the tapped site', (tester) async {
    final api = _VerificationApi();
    final config = api.config.toString();
    await _open(tester, api);
    expect(api.reads, 0);
    await _press(tester, find.byKey(const Key('site-verification')));
    await tester.pumpAndSettle();
    expect(api.reads, 1);
    expect(api.checks, isEmpty);
    expect(find.text('Jable'), findsOneWidget);
    expect(find.text('JavLibrary'), findsOneWidget);
    expect(find.text('FC2-javten'), findsOneWidget);
    expect(find.text('Verification required'), findsOneWidget);
    expect(find.text('secret'), findsNothing);
    expect(find.byKey(const Key('verify-fc-javten')), findsNothing);
    final control = find.byKey(const Key('verify-jable'));
    await _press(tester, control);
    await tester.pump(const Duration(milliseconds: 100));
    expect(api.checks, [{'site': 'jable'}]);
    expect(tester.widget<FilledButton>(control).onPressed, isNull);
    expect(
      tester.widget<FilledButton>(find.byKey(const Key('verify-javlibrary'))).onPressed,
      isNull,
    );
    api.state = 'ready';
    api.completed.complete({'state': 'ready', 'checked_at': 1780000000});
    await tester.pumpAndSettle();
    expect(find.text('Previously available'), findsOneWidget);
    expect(find.text('Verify again'), findsOneWidget);
    expect(api.config.toString(), config);
    expect(api.sent, isEmpty);
    expect(tester.takeException(), isNull);
  });

  testWidgets('a lost verification service offers passive refresh, never a second check', (tester) async {
    final api = _VerificationApi();
    await _open(tester, api, width: 360);
    await _press(tester, find.byKey(const Key('site-verification')));
    await tester.pumpAndSettle();
    await _press(tester, find.byKey(const Key('verify-jable')));
    api.completed.completeError(StateError('private debug text'));
    await tester.pumpAndSettle();
    expect(find.textContaining('private debug'), findsNothing);
    await _press(tester, find.byKey(const Key('retry-verifications')));
    await tester.pumpAndSettle();
    expect(api.reads, 2);
    expect(api.checks, [{'site': 'jable'}]);
    expect(tester.takeException(), isNull);
  });

  testWidgets('site verification cancels an unfinished check when its sheet closes', (tester) async {
    final api = _VerificationApi();
    await _open(tester, api);
    await _press(tester, find.byKey(const Key('site-verification')));
    await tester.pumpAndSettle();
    await _press(tester, find.byKey(const Key('verify-javlibrary')));
    expect(api.checks, [{'site': 'javlibrary'}]);
    Navigator.of(tester.element(find.text('JavLibrary'))).pop();
    await tester.pumpAndSettle();
    expect(api.transferred!.isCancelled, isTrue);
    api.completed.complete({'state': 'ready'});
    await tester.pump(const Duration(seconds: 6));
    expect(find.text('Previously available'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('site verification can retry an unavailable panel and fits a narrow phone', (tester) async {
    final api = _VerificationApi()..broken = true;
    await _open(tester, api);
    await _press(tester, find.byKey(const Key('site-verification')));
    await tester.pumpAndSettle();
    expect(find.textContaining('private debug'), findsNothing);
    api.broken = false;
    await _press(tester, find.byKey(const Key('retry-verifications')));
    await tester.pumpAndSettle();
    tester.view.physicalSize = const Size(320, 680);
    await tester.pumpAndSettle();
    expect(find.text('JavLibrary'), findsOneWidget);
    expect(api.checks, isEmpty);
    expect(tester.takeException(), isNull);
  });

  test('reconnecting preserves draft priority and renumbers new providers', () {
    final result = mergeConnectedSources(
      [
        {'id': 'javbus', 'enabled': false, 'order': 0},
        {'id': 'metatube:A', 'type': 'metatube', 'order': 1},
        {'id': 'javdb', 'enabled': true, 'order': 2},
      ],
      [
        {'id': 'javdb', 'order': 0},
        {'id': 'javbus', 'enabled': true, 'order': 1, 'name': 'Updated'},
        {'id': 'metatube:B', 'type': 'metatube', 'order': 8},
      ],
    );
    expect(result.map((row) => row['id']), ['javbus', 'javdb', 'metatube:B']);
    expect(result.map((row) => row['order']), [0, 1, 2]);
    expect(result.first['enabled'], isFalse);
    expect(result.first['name'], 'Updated');
  });

  test('probe states override legacy flags and bad timestamps are omitted', () {
    for (final locale in AppStrings.supportedLocales) {
      final strings = AppStrings(locale);
      final values = SourceFeedback.parse(
        [
          {
            'id': 'a',
            'state': 'blocked',
            'ok': true,
            'status': 503,
            'last_detail_at': -1,
            'last_image_at': double.infinity,
          },
          {'source': 'b', 'state': 'skipped', 'reason': 'custom_use_verify'},
          {'source': 'c', 'state': 'skipped', 'reason': 'self_hosted'},
          {'id': 'd', 'state': 'ok'},
        ],
        ['a', 'b', 'c'],
      );
      expect(values.keys, ['a', 'b', 'c']);
      expect(
        values['a']!.summary(strings),
        '${strings.sourceBlocked} · HTTP 503',
      );
      expect(values['a']!.lastDetail, isNull);
      expect(values['a']!.lastImage, isNull);
      expect(values['b']!.summary(strings), strings.customSeparateTest);
      expect(values['c']!.summary(strings), strings.metatubeSeparateTest);
    }
  });

  testWidgets(
    'shows HTTP, manual verification, activity and test times without stale results',
    (tester) async {
      final api = _Api();
      await _open(tester, api, width: 360);
      await _press(tester, find.text(_strings.testSources));
      await tester.enterText(
        find.widgetWithText(TextFormField, 'first'),
        'second',
      );
      await tester.pump();
      await _press(tester, find.text(_strings.testSources));
      expect(api.sent.last['proxy_url'], 'second');
      api.probes.first.complete(_results('ok'));
      await tester.pump();
      expect(find.textContaining(_strings.apiVerified), findsNothing);
      expect(
        tester
            .widget<TextButton>(
              find.widgetWithText(TextButton, _strings.testSources),
            )
            .onPressed,
        isNull,
      );
      api.probes.last.complete(_results('unverified'));
      await tester.pumpAndSettle();
      expect(find.text('${_strings.siteReachable} · HTTP 404'), findsOneWidget);
      expect(
        find.text('${_strings.responseUnverified} · HTTP 200'),
        findsOneWidget,
      );
      expect(find.text(_strings.manualNotTested), findsOneWidget);
      expect(find.textContaining(_strings.lastSourceTest), findsOneWidget);
      expect(
        find.text(
          '${_strings.lastDetailParsed} · ${localUnixTime(1700000000)}',
        ),
        findsOneWidget,
      );
      expect(
        find.text('${_strings.lastImageSaved} · ${localUnixTime(1700010000)}'),
        findsOneWidget,
      );
      await _press(tester, find.text(_strings.retestSources));
      api.probes.last.complete(_results('ok'));
      await tester.pumpAndSettle();
      expect(find.text('${_strings.apiVerified} · HTTP 200'), findsOneWidget);
      await tester.enterText(
        find.widgetWithText(TextFormField, 'second'),
        'first',
      );
      await tester.pumpAndSettle();
      expect(find.textContaining(_strings.lastSourceTest), findsNothing);
      expect(find.textContaining(_strings.apiVerified), findsNothing);
      expect(find.textContaining(_strings.lastImageSaved), findsNothing);
    },
  );

  testWidgets(
    'late failures after source changes cannot overwrite a newer result',
    (tester) async {
      final api = _Api();
      await _open(tester, api);
      await _press(tester, find.text(_strings.testSources));
      await _press(tester, find.text('JABLE'));
      await _press(tester, find.text(_strings.testSources));
      expect(api.sent.last['source_ids'], ['javdb', 'javbus']);
      api.probes.last.complete(_results('ok'));
      await tester.pumpAndSettle();
      api.probes.first.completeError(StateError('stale'));
      await tester.pumpAndSettle();
      expect(find.textContaining('stale'), findsNothing);
      expect(find.text(_strings.probeFailed), findsNothing);
      expect(find.textContaining(_strings.apiVerified), findsOneWidget);
      expect(find.text(_strings.manualNotTested), findsNothing);
      await _press(tester, find.byKey(const ValueKey('src_javdb')));
      await _press(tester, find.byKey(const ValueKey('src_javbus')));
      expect(
        tester
            .widget<TextButton>(
              find.widgetWithText(TextButton, _strings.testSources),
            )
            .onPressed,
        isNull,
      );
    },
  );

  testWidgets(
    'client replacement invalidates pending tests and a rejected response can be retried',
    (tester) async {
      final api = _Api();
      final scope = await _open(tester, api);
      await _press(tester, find.text(_strings.testSources));
      final other = _Api();
      addTearDown(other.dio.close);
      scope.updateOverrides([
        apiClientProvider.overrideWithValue(other),
        stringsProvider.overrideWithValue(_strings),
      ]);
      await tester.pump();
      api.probes.single.complete(_results('ok'));
      await tester.pumpAndSettle();
      expect(find.textContaining(_strings.apiVerified), findsNothing);
      await _press(tester, find.text(_strings.testSources));
      other.probes.single.complete({'detail': 'rejected'});
      await tester.pumpAndSettle();
      expect(find.text(_strings.probeFailed), findsOneWidget);
      await _press(tester, find.text(_strings.retestSources));
      other.probes.last.complete(_results('ok'));
      await tester.pumpAndSettle();
      expect(find.textContaining(_strings.apiVerified), findsOneWidget);
      expect(find.text(_strings.probeFailed), findsNothing);
    },
  );

  testWidgets(
    'MetaTube checks distinguish retry eligibility, background work and confirmed results',
    (tester) async {
      final api = _Api();
      api.config['metatube'] = {'enabled': true, 'url': 'original'};
      api.status = {
        'connected': true,
        'providers': [
          {
            'id': 'metatube:A',
            'available': false,
            'retryable': true,
            'checked_at': 1700000000,
          },
          {'id': 'metatube:B', 'available': true},
        ],
      };
      await _open(tester, api);
      expect(find.textContaining(_strings.metatubeRetryable), findsOneWidget);
      expect(find.textContaining(localUnixTime(1700000000)!), findsOneWidget);
      expect(find.textContaining(_strings.metatubePassed), findsNothing);
      expect(find.textContaining(_strings.sourceNotTested), findsOneWidget);
      await _press(tester, find.text(_strings.metatubeRetest));
      api.retest.complete({'success': true, 'message': 'probe started'});
      await tester.pump();
      expect(find.text(_strings.metatubeTesting), findsOneWidget);
      expect(find.textContaining(_strings.metatubePassed), findsNothing);
      api.status = {'connected': true, 'probe_done': false};
      await tester.pump(const Duration(seconds: 1));
      expect(find.text(_strings.metatubeTesting), findsOneWidget);
      api.status = {
        'connected': true,
        'probe_done': true,
        'providers': [
          {'id': 'metatube:A', 'available': true, 'checked_at': 1700050000},
          {'id': 'metatube:B', 'available': false, 'checked_at': 1700050000},
        ],
      };
      await tester.pump(const Duration(seconds: 1));
      await tester.pumpAndSettle();
      expect(find.textContaining(_strings.metatubePassed), findsOneWidget);
      expect(find.textContaining(_strings.metatubeFailed), findsOneWidget);
      expect(find.text(_strings.metatubeTesting), findsNothing);
      await _press(tester, find.text(_strings.metatubeConnect));
      await tester.enterText(
        find.widgetWithText(TextFormField, 'original'),
        'new',
      );
      api.connect.complete({'success': true, 'provider_count': 13});
      await tester.pumpAndSettle();
      expect(find.text(_strings.metatubeRetest), findsNothing);
      expect(find.textContaining(_strings.metatubePassed), findsNothing);
      expect(find.text(_strings.metatubeConnectedCount(13)), findsNothing);
      expect(find.widgetWithText(TextFormField, 'new'), findsOneWidget);
    },
  );

  testWidgets(
    'effective access stays separate from saved permissions and read-only mode',
    (tester) async {
      final api = _Api();
      const states = ['direct', 'saf', 'readonly', 'outside', 'unavailable'];
      api.config['gallery'] = {
        'directories': [
          '/direct',
          for (final state in states.skip(1))
            {'path': '/$state', 'readonly': state == 'saf'},
          'relative',
        ],
      };
      final checks = <List>[];
      await _open(
        tester,
        api,
        bridge: (call) async {
          switch (call.method) {
            case 'hasStorageAccess':
              return true;
            case 'getStorageTreeInfo':
              return {'granted': true, 'description': 'SD:Movies'};
            case 'directoryAccess':
              checks.add(call.arguments['paths'] as List);
              return {for (final state in states) '/$state': state};
          }
          return null;
        },
      );
      expect(checks.single, [for (final state in states) '/$state']);
      for (final state in states) {
        expect(find.text(_strings.folderAccess(state)), findsOneWidget);
      }
      expect(find.text(_strings.folderAccess(null)), findsOneWidget);
      expect(find.text(_strings.readonlySource), findsOneWidget);
      await _press(tester, find.byIcon(Icons.delete_outline_rounded).first);
      await tester.pumpAndSettle();
      expect(checks.last, isNot(contains('/direct')));
      expect(find.text(_strings.folderAccess('direct')), findsNothing);
    },
  );

  testWidgets(
    'unlink and resume refresh access, ignoring previous checks and handling bridge failure',
    (tester) async {
      final api = _Api();
      api.config['gallery'] = {
        'directories': ['/sd'],
      };
      var linked = true;
      var calls = 0;
      final pending = Completer<Object?>();
      await _open(
        tester,
        api,
        bridge: (call) async {
          switch (call.method) {
            case 'getStorageTreeInfo':
              return {
                'granted': linked,
                'description': linked ? 'SD:Movies' : '',
              };
            case 'clearStorageTree':
              linked = false;
            case 'directoryAccess':
              calls++;
              if (calls == 1) return pending.future;
              if (calls == 2) return {'/sd': 'readonly'};
              throw PlatformException(code: 'unavailable');
          }
          return null;
        },
      );
      expect(find.text(_strings.checkingAccess), findsOneWidget);
      await _press(tester, find.byIcon(Icons.link_off_rounded));
      await tester.pumpAndSettle();
      expect(find.text(_strings.folderAccess('readonly')), findsOneWidget);
      pending.complete({'/sd': 'saf'});
      await tester.pumpAndSettle();
      expect(find.text(_strings.folderAccess('saf')), findsNothing);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pumpAndSettle();
      expect(calls, 3);
      expect(find.text(_strings.folderAccess(null)), findsOneWidget);
      expect(find.text(_strings.folderAccess('readonly')), findsNothing);
    },
  );
}
