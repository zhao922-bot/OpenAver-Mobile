import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/app_providers.dart';
import 'package:flutter_ui/core/l10n.dart';
import 'package:flutter_ui/features/downloads/downloads.dart';

const channel = MethodChannel('dev.openaver.mobile/bridge');
Map job(String id, int order, [String state = 'done']) => {
  'id': id,
  'order': order,
  'name': id,
  'root': '/Movies',
  'state': state,
  'error': '',
  'received': 1,
  'total': 4,
  'speed': 0,
  'ext': '.mp4',
};

void main() {
  testWidgets(
    'merge progress, paginate, complete and remove without replaying old completions',
    (tester) async {
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final requests = <Map>[];
      final replies = <Map>[
        {
          'items': [job('newest', 3, 'running'), job('old', 2)],
          'reset': true,
          'history_before': 2,
        },
        {
          'items': [job('newest', 3, 'running'), job('oldest', 1)],
          'history_before': 0,
        },
        {
          'items': [job('newest', 3)],
          'completed': ['newest'],
        },
        {
          'items': [],
          'removed': ['old'],
        },
        {
          'items': [job('oldest', 1)],
          'reset': true,
          'history_before': 0,
        },
      ];
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method != 'videoDownloads') return null;
        requests.add(jsonDecode(call.arguments['request'] as String) as Map);
        return jsonEncode({
          'revision': 'queue:${requests.length}',
          ...replies.removeAt(0),
        });
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      final scope = ProviderContainer(
        overrides: [stringsProvider.overrideWithValue(AppStrings('en'))],
      );
      addTearDown(scope.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: scope,
          child: const MaterialApp(home: DownloadsPage()),
        ),
      );
      await tester.pump(const Duration(milliseconds: 40));
      final downloads = scope.read(downloadsProvider.notifier);
      List<String> ids() => [
        for (final row in scope.read(downloadsProvider)) row.id,
      ];
      expect(requests.single['compact'], true);
      expect(ids(), ['newest', 'old']);
      final older = find.byKey(const ValueKey('download-history-more'));
      await tester.ensureVisible(older);
      await tester.tap(older);
      await tester.pump(const Duration(milliseconds: 30));
      expect(requests.last['before'], 2);
      expect(requests.last['revision'], 'queue:1');
      expect(ids(), ['newest', 'old', 'oldest']);
      expect(scope.read(libraryRevisionProvider), 0);
      await downloads.send('list');
      expect(ids(), ['newest', 'old', 'oldest']);
      expect(scope.read(libraryRevisionProvider), 1);
      await downloads.send('remove', {'id': 'old'});
      expect(ids(), ['newest', 'oldest']);
      await downloads.send('list');
      expect(ids(), ['oldest']);
      expect(scope.read(libraryRevisionProvider), 1);
    },
  );
}
