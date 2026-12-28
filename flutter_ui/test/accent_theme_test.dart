import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/app_theme.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/native_bridge.dart';
import 'package:flutter_ui/features/settings/accent_picker.dart';
import 'package:flutter_ui/features/insights/insights_page.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

void main() {
  test('strict RGB input, bootstrap and reset', () {
    expect(parseAccent(' #06acba '), const Color(0xFF06ACBA));
    expect(parseAccent('000000'), Colors.black);
    for (final bad in [null, '', '123', '12345678', 'aabbxx', '##FFAA00', 5]) {
      expect(parseAccent(bad), isNull);
    }
    expect(accentHex(const Color(0xff000102)), '#000102');
    expect(accentHex(null), '');
    expect(
      BootstrapInfo.fromMap({'accentColor': '#19C094'}).accentColor,
      '#19C094',
    );
    expect(BootstrapInfo.fromMap({}).accentColor, isEmpty);
  });
  test('exact selected color on buttons, readable icons on any surface', () {
    for (final mode in AppThemeMode.values) {
      for (final custom in [
        Colors.black,
        Colors.white,
        const Color(0xFF017BF0),
        const Color(0xFF777777),
        const Color(0xffae43ae),
      ]) {
        final theme = buildOpenAverTheme(mode, accent: custom);
        final palette = theme.extension<OpenAverPalette>()!;
        expect(theme.colorScheme.primary.toARGB32(), custom.toARGB32());
        expect(
          contrastRatio(theme.colorScheme.onPrimary, custom),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          contrastRatio(palette.accent, palette.surface),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          theme.navigationBarTheme.iconTheme!.resolve({
            WidgetState.selected,
          })!.color,
          palette.accent,
        );
        expect(
          theme.navigationRailTheme.selectedIconTheme!.color,
          palette.accent,
        );
        expect(theme.appBarTheme.actionsIconTheme!.color, palette.accent);
        expect(theme.inputDecorationTheme.prefixIconColor, palette.accent);
        expect(
          contrastRatio(palette.overVideo, Colors.black),
          greaterThanOrEqualTo(4.5),
        );
      }
    }
  });
  test('custom color reaches surfaces, badges, actions and control states', () {
    for (final mode in AppThemeMode.values) {
      final purple = buildOpenAverTheme(mode, accent: const Color(0xffa78bfa));
      final green = buildOpenAverTheme(mode, accent: const Color(0xff30c496));
      final p = purple.extension<OpenAverPalette>()!;
      final g = green.extension<OpenAverPalette>()!;
      final slices = makerChartColors(p);
      expect(slices.first, p.accent);
      expect(slices.toSet(), hasLength(8));
      expect(slices.toSet().intersection(makerChartColors(g).toSet()), isEmpty);
      expect(p.surface, isNot(g.surface));
      expect(p.surfaceHigh, isNot(g.surfaceHigh));
      expect(p.textMuted, isNot(g.textMuted));
      expect(purple.colorScheme.tertiary, p.accent);
      expect(purple.badgeTheme.backgroundColor, purple.colorScheme.primary);
      expect(purple.badgeTheme.textColor, purple.colorScheme.onPrimary);
      expect(purple.expansionTileTheme.collapsedIconColor, p.accent);
      expect(purple.chipTheme.deleteIconColor, p.accent);
      expect(purple.iconTheme.color, p.accent);
      expect(
        purple.checkboxTheme.fillColor!.resolve({WidgetState.selected}),
        p.accent,
      );
      expect(
        purple.radioTheme.fillColor!.resolve({WidgetState.selected}),
        p.accent,
      );
      expect(purple.inputDecorationTheme.floatingLabelStyle!.color, p.accent);
      expect(purple.menuTheme.style!.backgroundColor!.resolve({}), p.surface);
      expect(purple.dialogTheme.backgroundColor, p.surface);
      expect(purple.bottomSheetTheme.backgroundColor, p.surface);
      expect(
        buildOpenAverTheme(mode).extension<OpenAverPalette>()!.surface,
        basePalette(mode).surface,
      );
    }
  });
  test('selection is visible and readable even for a black or white seed', () {
    for (final mode in AppThemeMode.values) {
      for (final seed in [
        Colors.black,
        Colors.white,
        const Color(0xffa78bfa),
        const Color(0xff0033DD),
      ]) {
        final theme = buildOpenAverTheme(mode, accent: seed);
        final p = theme.extension<OpenAverPalette>()!;
        final s = theme.colorScheme;
        expect(
          makerChartColors(p).map((color) => color.toARGB32()).toSet(),
          hasLength(8),
        );
        expect(contrastRatio(s.primaryContainer, p.surface), greaterThan(1.10));
        expect(
          contrastRatio(s.onPrimaryContainer, s.primaryContainer),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          contrastRatio(p.accent, p.surfaceHigh),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          contrastRatio(p.textMuted, p.surfaceHigh),
          greaterThanOrEqualTo(4.5),
        );
      }
    }
  });
  test(
    'changing tabs retains the theme and a custom accent survives a brightness change',
    () {
      final c = ProviderContainer();
      addTearDown(c.dispose);
      final original = c.read(appThemeProvider);
      c.read(activeTabProvider.notifier).setTab(4);
      expect(c.read(appThemeProvider), same(original));
      c.read(accentColorProvider.notifier).setAccent(const Color(0xff137DBB));
      c.read(themeModeProvider.notifier).setTheme(AppThemeMode.light);
      expect(
        c.read(appThemeProvider).colorScheme.primary,
        const Color(0xff137dbb),
      );
      c.read(accentColorProvider.notifier).setAccent(null);
      expect(
        c.read(appThemeProvider).colorScheme.primary,
        OpenAverPalette.lightPalette.accent,
      );
    },
  );
  testWidgets(
    'custom dialog rejects bad hex, cancel does not apply, presets and hex update the draft',
    (tester) async {
      final strings = AppStrings('zh-CN');
      Color? result;
      await tester.pumpWidget(
        MaterialApp(
          theme: buildOpenAverTheme(AppThemeMode.dim),
          home: Scaffold(
            body: AccentPicker(
              strings: strings,
              selected: null,
              onChanged: (c) => result = c,
            ),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('accent-1')));
      await tester.pumpAndSettle();
      final before = result;
      expect(before, isNotNull);
      await tester.tap(find.byKey(const ValueKey('accent-custom')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '#F0FFFF');
      await tester.pump();
      await tester.tap(find.text(strings.cancel));
      await tester.pumpAndSettle();
      expect(result, before);
      await tester.tap(find.byKey(const ValueKey('accent-custom')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), 'Z4');
      await tester.pump();
      expect(
        tester
            .widget<FilledButton>(
              find.widgetWithText(FilledButton, strings.apply),
            )
            .onPressed,
        isNull,
      );
      await tester.enterText(find.byType(TextField), '#23adf0');
      await tester.pump();
      final entry = tester.widget<TextField>(find.byType(TextField));
      final preview = entry.cursorColor;
      expect(preview, const Color(0xff23adf0));
      expect(entry.decoration!.focusedBorder!.borderSide.color, preview);
      expect(
        tester
            .widget<TextButton>(find.widgetWithText(TextButton, strings.cancel))
            .style!
            .foregroundColor!
            .resolve({}),
        preview,
      );
      await tester.tap(find.text(strings.apply));
      await tester.pumpAndSettle();
      expect(result, const Color(0xff23adf0));
      await tester.tap(find.byKey(const ValueKey('accent-0')));
      await tester.pumpAndSettle();
      expect(result, isNull);
    },
  );
}
