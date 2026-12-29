import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/core/models/actress_models.dart';
import 'package:flutter_ui/features/showcase/actress_display.dart';

ActressProfile actor(
  String name,
  int grade,
  int works, [
  Map<String, Object> fields = const {},
]) => ActressProfile.fromJson({
  'name': name,
  'is_favorite': grade > 0,
  'grade': grade,
  'video_count': works,
  ...fields,
});

void main() {
  testWidgets(
    'phone keeps all three measurements on one row and aligns the next column',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final s = AppStrings('zh-CN');
      for (final width in [320.0, 360.0, 412.0]) {
        tester.view.physicalSize = Size(width, 800);
        await tester.pumpWidget(
          MaterialApp(
            home: ActressDisplayPage(
              initial: const ActressDisplay(),
              strings: s,
              favoritesOnly: false,
            ),
          ),
        );
        await tester.pumpAndSettle();
        Offset point(String text) => tester.getCenter(find.text(text));
        expect(point(s.profileBust).dy, closeTo(point(s.profileHip).dy, 1));
        expect(point(s.profileWaist).dx, closeTo(point(s.heightLabel).dx, 1));
        expect(point(s.profileHip).dx, closeTo(point(s.cupLabel).dx, 1));
      }
    },
  );

  final rows = [
    actor('Other', 0, 90, {'age': 18, 'height': '194cm'}),
    actor('Bronze', 3, 81, {'age': 18, 'height': '188cm'}),
    actor('Silver', 2, 72, {'age': 18, 'height': '180cm'}),
    actor('No data', 1, 5, {
      'height': '?',
      'age': 0,
      'cup': 'unknown',
      'waist': 0,
    }),
    actor('A', 1, 3, {
      'age': 30,
      'height': '172 cm',
      'cup': 'G',
      'bust': '100cm',
      'waist': 57,
      'hip': 84,
      'latest_added_at': '2023-01-02T01:02:03',
    }),
    actor('B', 1, 2, {
      'age': 25,
      'height': 165,
      'cup': 'cカップ',
      'bust': 89,
      'waist': '61',
      'hip': 102,
      'latest_added_at': '2024-02-01T02:03:04',
    }),
  ];
  List<String> names(ActressDisplay order, [List<ActressProfile>? data]) =>
      order.sorted(data ?? rows).map((a) => a.name).toList();

  test('grade always wins in both directions including stable shuffle', () {
    for (final key in ActressSort.values) {
      for (final desc in [false, true]) {
        final display = ActressDisplay(sort: key, descending: desc, seed: 7);
        expect(names(display).skip(3), ['Silver', 'Bronze', 'Other']);
      }
    }
    expect(names(const ActressDisplay()).take(3), ['No data', 'A', 'B']);
  });

  test(
    'metrics are numeric, have independent directions and missing stays last',
    () {
      for (final key in [
        ActressSort.age,
        ActressSort.height,
        ActressSort.cup,
        ActressSort.bust,
        ActressSort.waist,
        ActressSort.hip,
        ActressSort.latest,
      ]) {
        final firstA = [
          ActressSort.age,
          ActressSort.height,
          ActressSort.cup,
          ActressSort.bust,
        ].contains(key);
        for (final desc in [false, true]) {
          final ordered = names(ActressDisplay(sort: key, descending: desc));
          expect(
            ordered.take(3),
            firstA == desc ? ['A', 'B', 'No data'] : ['B', 'A', 'No data'],
            reason: '$key $desc',
          );
        }
      }
      expect(
        names(
          const ActressDisplay(
            sort: ActressSort.alphabetical,
            descending: false,
          ),
        ).take(3),
        ['A', 'B', 'No data'],
      );
      final same = [
        actor('B', 0, 1, {'age': 23}),
        actor('A', 0, 1, {'age': 23}),
        actor('C', 0, 2, {'age': 23}),
      ];
      expect(names(const ActressDisplay(sort: ActressSort.age), same), [
        'C',
        'A',
        'B',
      ]);
    },
  );

  test(
    'shuffle survives reload and filtering and preferences reject invalid values',
    () {
      final many = [for (int i = 0; i < 120; i++) actor('P$i', 2, 1)];
      const shuffled = ActressDisplay(
        sort: ActressSort.random,
        seed: 73,
        columns: 4,
      );
      final sequence = names(shuffled, many);
      final restored = ActressDisplay.restore(shuffled.encode());
      expect(restored.columns, 4);
      expect(names(restored, many.reversed.toList()), sequence);
      expect(
        names(restored, many.skip(1).toList()),
        sequence.where((n) => n != 'P0'),
      );
      expect(names(restored.reshuffled(), many), isNot(sequence));
      final safe = ActressDisplay.restore({
        'sort': 'nonsense',
        'columns': 99,
        'seed': -2,
        'list': 'yes',
      });
      expect(safe.sort, ActressSort.works);
      expect(safe.columns, isNull);
      expect(safe.listView, isFalse);
      expect(safe.seed, greaterThanOrEqualTo(0));
    },
  );
}
