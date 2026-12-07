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

final _strings = AppStrings('en');
const _channel = MethodChannel('dev.openaver.mobile/bridge');
const _originalUrl = 'http://127.0.0.1:11434';
const _newUrl = 'http://127.0.0.1:11435';

class _ClientRevision extends Notifier<int> {
  @override
  int build() => 0;

  void advance() => state++;
}

final _revision = NotifierProvider<_ClientRevision, int>(_ClientRevision.new);

class _ModelRequest {
  _ModelRequest(this.path, this.payload);

  final String path;
  final Object? payload;
  final reply = Completer<Map<String, dynamic>>();
}

class _DiscoveryApi extends ApiClient {
  _DiscoveryApi({super.port = 8765}) : super(token: '') {
    dio.interceptors.add(
      InterceptorsWrapper(
        onRequest: (request, handler) {
          if (request.path == '/api/config' && request.method == 'PUT') {
            saves.add(request.data as Map<String, dynamic>);
          }
          handler.resolve(
            Response<dynamic>(
              requestOptions: request,
              statusCode: 200,
              data: {'success': true},
            ),
          );
        },
      ),
    );
    addTearDown(dio.close);
  }

  final requests = <_ModelRequest>[];
  final saves = <Map<String, dynamic>>[];

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async => path == '/api/config'
      ? {
          'data': {
            'translate': {
              'enabled': true,
              'provider': 'ollama',
              'ollama': {
                'url': _originalUrl,
                'api_key': 'original-key',
                'model': '',
              },
              'claude': {
                'base_url': 'https://claude.example.invalid',
                'api_key': 'claude-key',
                'model': '',
              },
            },
          },
        }
      : {};

  @override
  Future<Map<String, dynamic>> postJson(
    String path, {
    Object? data,
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) {
    final request = _ModelRequest(path, data);
    requests.add(request);
    return request.reply.future;
  }
}

Future<ProviderContainer> _openAiSettings(
  WidgetTester tester,
  List<_DiscoveryApi> clients,
) async {
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(_channel, (_) async => null);
  addTearDown(() => messenger.setMockMethodCallHandler(_channel, null));
  tester.view.physicalSize = const Size(800, 1250);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        apiClientProvider.overrideWith((ref) => clients[ref.watch(_revision)]),
        stringsProvider.overrideWithValue(_strings),
      ],
      child: const MaterialApp(home: SettingsPage()),
    ),
  );
  await tester.pumpAndSettle();
  final aiTab = find.widgetWithText(ChoiceChip, _strings.secAiServices);
  await tester.ensureVisible(aiTab);
  await tester.tap(aiTab);
  await tester.pumpAndSettle();
  return ProviderScope.containerOf(tester.element(find.byType(SettingsPage)));
}

Finder get _fetchButton =>
    find.widgetWithText(OutlinedButton, _strings.fetchModelsBtn).first;

bool _canFetch(WidgetTester tester) =>
    tester.widget<OutlinedButton>(_fetchButton).onPressed != null;

Future<void> _startFetch(WidgetTester tester) async {
  expect(_canFetch(tester), isTrue);
  await tester.ensureVisible(_fetchButton);
  await tester.tap(_fetchButton);
  await tester.pump();
  expect(_canFetch(tester), isFalse);
}

Future<void> _selectClaude(WidgetTester tester) async {
  final dropdown = find.byType(DropdownButtonFormField<String>).first;
  await tester.tap(dropdown);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 350));
  await tester.tap(find.text('Anthropic Claude').last);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 350));
}

Finder _fieldStartingWith(String prefix) => find.descendant(
  of: find.byWidgetPredicate(
    (widget) =>
        widget.key is ValueKey<String> &&
        (widget.key! as ValueKey<String>).value.startsWith(prefix),
  ),
  matching: find.byType(TextFormField),
);

Map<String, dynamic> _models(List<String> names) => {
  'success': true,
  'models': names,
};

void main() {
  testWidgets(
    'R3-M7 drops the old provider result and persists only the current selection',
    (tester) async {
      final api = _DiscoveryApi();
      await _openAiSettings(tester, [api]);
      await _startFetch(tester);
      expect(api.requests.single.path, '/api/ollama/models');
      await _selectClaude(tester);
      await _startFetch(tester);
      final claude = api.requests[1];
      expect(claude.path, '/api/claude/models');
      expect(claude.payload, {
        'base_url': 'https://claude.example.invalid',
        'api_key': 'claude-key',
      });

      api.requests.first.reply.complete(_models(['obsolete-model']));
      await tester.pump();
      expect(find.text('obsolete-model'), findsNothing);
      expect(_canFetch(tester), isFalse);
      claude.reply.complete(_models(['claude-default', 'claude-selected']));
      await tester.pumpAndSettle();
      final choice = find.widgetWithText(ChoiceChip, 'claude-selected');
      await tester.ensureVisible(choice);
      await tester.tap(choice);
      await tester.pump();
      await tester.tap(
        find.widgetWithText(FilledButton, _strings.saveSettings),
      );
      await tester.pumpAndSettle();
      final translate = api.saves.single['translate'] as Map;
      expect(translate['provider'], 'claude');
      expect(translate['claude']['model'], 'claude-selected');
      expect(translate['ollama']['model'], isEmpty);
    },
  );

  testWidgets('R3-M7 invalidates discovery on endpoint and credential edits', (
    tester,
  ) async {
    final api = _DiscoveryApi();
    await _openAiSettings(tester, [api]);
    await _startFetch(tester);
    final original = api.requests.single;
    expect(original.payload, {'url': _originalUrl, 'api_key': 'original-key'});

    final url = _fieldStartingWith('tr_url_');
    await tester.enterText(url, _newUrl);
    await tester.pump();
    await _startFetch(tester);
    final changedUrl = api.requests[1];
    expect(changedUrl.payload, {'url': _newUrl, 'api_key': 'original-key'});
    original.reply.complete({
      'success': false,
      'error': 'Obsolete endpoint failure',
    });
    await tester.pump();
    expect(find.text('Obsolete endpoint failure'), findsNothing);
    expect(_canFetch(tester), isFalse);

    await tester.enterText(_fieldStartingWith('tr_key_'), 'new-key');
    await tester.pump();
    await _startFetch(tester);
    final changedKey = api.requests[2];
    expect(changedKey.payload, {'url': _newUrl, 'api_key': 'new-key'});
    changedUrl.reply.completeError(StateError('Obsolete network failure'));
    await tester.pump();
    expect(find.textContaining('Obsolete network failure'), findsNothing);
    expect(_canFetch(tester), isFalse);
    changedKey.reply.complete(_models(['current-model']));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(ChoiceChip, 'current-model'), findsOneWidget);

    await tester.enterText(url, _originalUrl);
    await tester.pumpAndSettle();
    expect(find.widgetWithText(ChoiceChip, 'current-model'), findsNothing);
    expect(find.text(_strings.modelsLoadedCount(1)), findsNothing);
    expect(_canFetch(tester), isTrue);
  });

  testWidgets('R3-M7 drops discovery from a replaced app client', (
    tester,
  ) async {
    final first = _DiscoveryApi();
    final second = _DiscoveryApi(port: 8766);
    final container = await _openAiSettings(tester, [first, second]);
    await _startFetch(tester);
    container.read(_revision.notifier).advance();
    await tester.pump();
    await _startFetch(tester);
    first.requests.single.reply.complete(_models(['old-client-model']));
    await tester.pump();
    expect(find.text('old-client-model'), findsNothing);
    expect(_canFetch(tester), isFalse);
    second.requests.single.reply.complete(_models(['new-client-model']));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(ChoiceChip, 'new-client-model'), findsOneWidget);
    expect(_canFetch(tester), isTrue);
  });
}
