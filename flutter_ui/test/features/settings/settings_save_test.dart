import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/app_theme.dart';
import 'package:flutter_ui/features/settings/settings_page.dart';

final _strings = AppStrings('en');
const _channel = MethodChannel('dev.openaver.mobile/bridge');

class _SettingsApi extends ApiClient {
  _SettingsApi() : super(port: 8765, token: '') {
    dio.interceptors.add(
      InterceptorsWrapper(
        onRequest: (options, handler) async {
          final Map<String, dynamic> response;
          if (options.path == '/api/config' && options.method == 'PUT') {
            final reply = Completer<Map<String, dynamic>>();
            saves.add((options, reply));
            response = await reply.future;
          } else if (options.path == '/api/config') {
            response = {
              'data': {
                'scraper': {'folder_format': '{actor}'},
                'gallery': {
                  'directories': ['/direct', '/saf', '/gone'],
                },
                'general': {
                  'theme': 'light',
                  'locale': 'en',
                  'accent_color': '',
                },
              },
            };
          } else {
            response = {};
          }
          handler.resolve(
            Response(requestOptions: options, statusCode: 200, data: response),
          );
        },
      ),
    );
  }

  final saves = <(RequestOptions, Completer<Map<String, dynamic>>)>[];

  Object? savedFolderFormat(int index) =>
      (saves[index].$1.data as Map)['scraper']['folder_format'];
}

Future<Finder> _openScraperSettings(
  WidgetTester tester,
  _SettingsApi api,
) async {
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(_channel, (_) async => null);
  addTearDown(() => messenger.setMockMethodCallHandler(_channel, null));
  addTearDown(api.dio.close);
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
  final scraperTab = find.widgetWithText(ChoiceChip, _strings.secScraper);
  await tester.ensureVisible(scraperTab);
  await tester.tap(scraperTab);
  await tester.pumpAndSettle();
  return find.widgetWithText(TextFormField, '{actor}');
}

void main() {
  testWidgets(
    'granted storage, direct and SAF access follow live color changes',
    (tester) async {
      final api = _SettingsApi();
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(
        _channel,
        (call) async => switch (call.method) {
          'hasStorageAccess' => true,
          'getStorageTreeInfo' => {
            'granted': true,
            'saved': true,
            'description': 'external',
          },
          'directoryAccess' => {
            '/direct': 'direct',
            '/saf': 'saf',
            '/gone': 'unavailable',
          },
          _ => null,
        },
      );
      addTearDown(() => messenger.setMockMethodCallHandler(_channel, null));
      addTearDown(api.dio.close);
      await tester.binding.setSurfaceSize(const Size(420, 1540));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiClientProvider.overrideWithValue(api),
            stringsProvider.overrideWithValue(_strings),
          ],
          child: Consumer(
            builder: (context, ref, _) => MaterialApp(
              theme: ref.watch(appThemeProvider),
              home: const SettingsPage(),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final gallery = find.widgetWithText(ChoiceChip, _strings.secGallery);
      await tester.ensureVisible(gallery);
      await tester.tap(gallery);
      await tester.pumpAndSettle();
      final ctx = tester.element(find.byType(SettingsPage));
      final container = ProviderScope.containerOf(ctx);
      for (final color in [
        const Color(0xffa78bfa),
        const Color(0xff38b8e0),
        Colors.black,
      ]) {
        container.read(accentColorProvider.notifier).setAccent(color);
        await tester.pumpAndSettle();
        final palette = OpenAverPalette.of(ctx);
        expect(
          palette.accent,
          buildOpenAverTheme(
            AppThemeMode.dim,
            accent: color,
          ).extension<OpenAverPalette>()!.accent,
        );
        expect(
          tester.widget<Icon>(find.byIcon(Icons.verified_user_outlined)).color,
          palette.accent,
        );
        for (final status in ['direct', 'saf', 'unavailable']) {
          expect(
            tester
                .widget<Text>(find.text(_strings.folderAccess(status)))
                .style!
                .color,
            status == 'unavailable' ? palette.danger : palette.accent,
          );
        }
        final granted = tester.widgetList<Text>(find.text(_strings.granted));
        expect(granted, isNotEmpty);
        expect(
          granted.map((e) => e.style?.color),
          everyElement(palette.accent),
        );
      }
      expect(api.saves, isEmpty);
    },
  );

  testWidgets(
    'discard restores the native appearance even with a legacy light web theme',
    (tester) async {
      final api = _SettingsApi();
      await _openScraperSettings(tester, api);
      final tabs = find.widgetWithText(ChoiceChip, _strings.secAppearance);
      await tester.ensureVisible(tabs);
      await tester.tap(tabs);
      await tester.pumpAndSettle();
      final container = ProviderScope.containerOf(
        tester.element(find.byType(SettingsPage)),
      );
      expect(container.read(themeModeProvider), AppThemeMode.dim);
      for (final name in ['简体', '繁體', '日本語', 'EN', '한국어']) {
        expect(find.text(name), findsOneWidget);
      }
      final choice = find.byKey(const ValueKey('accent-2'));
      await tester.ensureVisible(choice);
      await tester.tap(choice);
      await tester.pumpAndSettle();
      expect(container.read(accentColorProvider), const Color(0xff30c496));
      await tester.tap(find.text(_strings.themeLight));
      await tester.pumpAndSettle();
      expect(container.read(themeModeProvider), AppThemeMode.light);
      await tester.tap(find.text(_strings.discardChanges));
      await tester.pumpAndSettle();
      expect(container.read(accentColorProvider), isNull);
      expect(container.read(themeModeProvider), AppThemeMode.dim);
      expect(api.saves, isEmpty);
    },
  );

  testWidgets('a save owns its snapshot while the next edit stays dirty', (
    tester,
  ) async {
    final api = _SettingsApi();
    final initialField = await _openScraperSettings(tester, api);
    final save = find.widgetWithText(FilledButton, _strings.saveSettings);

    await tester.enterText(initialField, '{maker}');
    await tester.pump();
    await tester.tap(save);
    await tester.pumpAndSettle();
    expect(api.savedFolderFormat(0), '{maker}');
    expect(
      tester
          .widget<FilledButton>(
            find.widgetWithText(FilledButton, _strings.saving),
          )
          .onPressed,
      isNull,
    );

    await tester.enterText(
      find.widgetWithText(TextFormField, '{maker}'),
      '{year}',
    );
    await tester.pump();
    expect(api.savedFolderFormat(0), '{maker}');
    api.saves.single.$2.complete({'success': true});
    await tester.pumpAndSettle();

    expect(find.widgetWithText(TextFormField, '{year}'), findsOneWidget);
    expect(find.text(_strings.unsavedChanges), findsOneWidget);
    await tester.tap(save);
    await tester.pumpAndSettle();
    expect(api.savedFolderFormat(1), '{year}');
    api.saves[1].$2.complete({'success': true});
    await tester.pumpAndSettle();
    expect(find.text(_strings.unsavedChanges), findsNothing);
  });

  testWidgets('a failed save preserves the latest draft for retry', (
    tester,
  ) async {
    final api = _SettingsApi();
    final initialField = await _openScraperSettings(tester, api);
    final save = find.widgetWithText(FilledButton, _strings.saveSettings);

    await tester.enterText(initialField, '{maker}');
    await tester.pump();
    await tester.tap(save);
    await tester.pumpAndSettle();
    await tester.enterText(
      find.widgetWithText(TextFormField, '{maker}'),
      '{title}',
    );
    await tester.pump();
    api.saves.single.$2.complete({'success': false, 'error': 'Save rejected'});
    await tester.pumpAndSettle();

    expect(find.text('Save rejected'), findsOneWidget);
    expect(find.widgetWithText(TextFormField, '{title}'), findsOneWidget);
    expect(find.text(_strings.unsavedChanges), findsOneWidget);
    ScaffoldMessenger.of(
      tester.element(find.byType(SettingsPage)),
    ).hideCurrentSnackBar();
    await tester.pumpAndSettle();
    await tester.tap(save);
    await tester.pumpAndSettle();
    expect(api.savedFolderFormat(1), '{title}');
    api.saves[1].$2.complete({'success': true});
    await tester.pumpAndSettle();
    expect(find.text(_strings.unsavedChanges), findsNothing);
  });
}
