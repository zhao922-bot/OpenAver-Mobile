import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';

class _SettingsApi extends ApiClient {
  _SettingsApi() : super(port: 8765, token: '');

  @override
  Future<Map<String, dynamic>> getJson(
    String path, {
    Map<String, dynamic>? queryParameters,
    CancelToken? cancelToken,
  }) async => path == '/api/config' ? {'data': <String, dynamic>{}} : {};
}

void main() {
  testWidgets('a saved tree with incomplete access can be unlinked', (
    tester,
  ) async {
    const channel = MethodChannel('dev.openaver.mobile/bridge');
    const tree = 'SDCARD:Movies';
    final strings = AppStrings('en');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    var saved = true;
    var unlinks = 0;
    messenger.setMockMethodCallHandler(channel, (call) async {
      switch (call.method) {
        case 'getStorageTreeInfo':
          return {
            'granted': false,
            'description': saved ? tree : '',
            'saved': saved,
          };
        case 'hasStorageAccess':
          return true;
        case 'clearStorageTree':
          unlinks++;
          saved = false;
          return null;
      }
      return null;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final client = _SettingsApi();
    addTearDown(client.dio.close);
    tester.view.physicalSize = const Size(800, 1250);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          apiClientProvider.overrideWithValue(client),
          stringsProvider.overrideWithValue(strings),
        ],
        child: const MaterialApp(home: SettingsPage()),
      ),
    );
    await tester.pumpAndSettle();
    final gallery = find.widgetWithText(ChoiceChip, strings.secGallery);
    await tester.ensureVisible(gallery);
    await tester.tap(gallery);
    await tester.pumpAndSettle();

    final unlink = find.widgetWithIcon(IconButton, Icons.link_off_rounded);
    expect(find.text(tree), findsOneWidget);
    expect(find.text(strings.notGranted), findsOneWidget);
    expect(find.text(strings.authorize), findsOneWidget);
    expect(unlink, findsOneWidget);
    await tester.ensureVisible(unlink);
    await tester.tap(unlink);
    await tester.pumpAndSettle();

    expect(unlinks, 1);
    expect(find.text(strings.safNotConfigured), findsOneWidget);
    expect(find.text(tree), findsNothing);
    expect(unlink, findsNothing);
  });
}
