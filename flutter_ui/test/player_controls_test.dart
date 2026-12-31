import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/app_theme.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/player/player_controls.dart';
import 'package:media_kit_video/media_kit_video.dart';

void main() {
  final strings = AppStrings('zh-CN');
  const purple = Color(0xffa78bfa);
  final light = buildOpenAverTheme(AppThemeMode.light, accent: purple);
  const title = '超长标题 · A long film name that should never crowd the controls';
  Widget screen(
    ThemeData theme, {
    ValueChanged<double>? speed,
    ValueChanged<int>? part,
    VoidCallback? rotate,
    VoidCallback? external,
  }) => MaterialApp(
    theme: theme,
    home: Builder(
      builder: (context) => Scaffold(
        appBar: playerAppBar(
          context,
          title: title,
          rate: 1.25,
          strings: strings,
          onSpeed: speed ?? (_) {},
          onRotate: rotate ?? () {},
          onExternal: external ?? () {},
        ),
        body: Align(
          alignment: Alignment.bottomCenter,
          child: playerParts(
            context,
            count: 3,
            tokens: const ['cd1', 'cd2', 'cd3'],
            currentPart: 0,
            onSelect: part ?? (_) {},
          ),
        ),
      ),
    ),
  );

  testWidgets('speed and rotation use white even with a colored app accent', (
    tester,
  ) async {
    for (final mode in AppThemeMode.values) {
      await tester.pumpWidget(screen(buildOpenAverTheme(mode, accent: purple)));
      await tester.pumpAndSettle();
      final icon = find.byIcon(Icons.screen_rotation_rounded);
      expect(IconTheme.of(tester.element(icon)).color, Colors.white);
      expect(
        tester.widget<Text>(find.text('1.25x')).style?.color,
        Colors.white,
      );
    }
  });

  testWidgets(
    'a narrow toolbar has separate targets and the gaps do not trigger actions',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(320, 568));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      var rotations = 0, handoffs = 0;
      double? value;
      await tester.pumpWidget(
        screen(
          light,
          speed: (x) => value = x,
          rotate: () => rotations++,
          external: () => handoffs++,
        ),
      );
      final speed = find.byType(PopupMenuButton<double>);
      Finder button(IconData glyph) => find.ancestor(
        of: find.byIcon(glyph),
        matching: find.byType(IconButton),
      );
      final rotate = button(Icons.screen_rotation_rounded);
      final external = button(Icons.open_in_new_rounded);
      final a = tester.getRect(speed),
          b = tester.getRect(rotate),
          c = tester.getRect(external);
      for (final target in [a, b, c]) {
        expect(target.width, greaterThanOrEqualTo(48));
        expect(target.height, greaterThanOrEqualTo(48));
      }
      expect(b.left - a.right, greaterThanOrEqualTo(8));
      expect(c.left - b.right, greaterThanOrEqualTo(8));
      await tester.tapAt(Offset((b.right + c.left) / 2, c.center.dy));
      await tester.pump();
      expect((rotations, handoffs), (0, 0));
      await tester.tap(rotate);
      await tester.tap(external);
      expect((rotations, handoffs), (1, 1));
      await tester.tap(speed);
      await tester.pumpAndSettle();
      expect(
        Theme.of(tester.element(find.text('1.5x'))).brightness,
        Brightness.dark,
      );
      await tester.tap(find.text('1.5x'));
      await tester.pumpAndSettle();
      expect(value, 1.5);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'seek touches cannot overlap the bottom controls in either orientation',
    (tester) async {
      await tester.pumpWidget(screen(light));
      for (final wide in [false, true]) {
        final layout = playbackControls(
          tester.element(find.byType(Scaffold)),
          landscape: wide,
          frameLabel: strings.frameTitle,
          onIdentify: () {},
          subtitles: const SizedBox(),
        );
        final occupied =
            layout.buttonBarHeight + layout.bottomButtonBarMargin.bottom;
        expect(layout.seekBarMargin.bottom - occupied, greaterThanOrEqualTo(8));
        expect(layout.seekBarContainerHeight, greaterThanOrEqualTo(40));
        expect(layout.seekBarAlignment, Alignment.center);
        expect(layout.seekBarPositionColor, Colors.white);
        expect(layout.seekBarThumbColor, Colors.white);
        expect(layout.buttonBarButtonColor, Colors.white);
        expect(
          layout.bottomButtonBar.whereType<MaterialFullscreenButton>(),
          isNotEmpty,
        );
      }
    },
  );

  testWidgets(
    'the active part and its tap action share a single labeled node',
    (tester) async {
      var current = 0;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: StatefulBuilder(
              builder: (context, setState) => playerParts(
                context,
                count: 2,
                tokens: const ['cd1', 'cd2'],
                currentPart: current,
                onSelect: (index) => setState(() => current = index),
              ),
            ),
          ),
        ),
      );
      void expectPart(String label, bool selected) {
        final part = find.bySemanticsLabel(label);
        expect(part, findsOneWidget);
        expect(
          tester.getSemantics(part),
          isSemantics(
            label: label,
            isButton: true,
            hasSelectedState: true,
            isSelected: selected,
            hasTapAction: true,
          ),
        );
      }

      expectPart('CD1', true);
      expectPart('CD2', false);
      await tester.tap(find.text('CD2'));
      await tester.pumpAndSettle();
      expectPart('CD1', false);
      expectPart('CD2', true);
    },
  );

  testWidgets(
    'part targets stay large enough and preserve single-part selection',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(320, 568));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      int? selected;
      await tester.pumpWidget(screen(light, part: (i) => selected = i));
      final one = find.bySemanticsLabel(RegExp('CD1')).first;
      final two = find.bySemanticsLabel(RegExp('CD2')).first;
      final a = tester.getRect(one), b = tester.getRect(two);
      expect(a.height, greaterThanOrEqualTo(48));
      expect(b.left - a.right, greaterThanOrEqualTo(8));
      await tester.tapAt(Offset((a.right + b.left) / 2, a.center.dy));
      expect(selected, isNull);
      await tester.tap(find.text('CD2'));
      expect(selected, 1);
      expect(tester.takeException(), isNull);
    },
  );
}
