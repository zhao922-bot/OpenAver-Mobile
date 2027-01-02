import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/features/scanner/library_maintenance.dart';

class _ResetServer implements HttpClientAdapter {
  _ResetServer(this.mode);

  final String mode;
  final actions = <String>[];
  final data = [80, 75, 3, 4, 1, 2, 3];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    actions.add(options.method);
    if (options.method == 'POST') {
      expect(options.path, '/api/gallery/cache/reset');
      expect(options.data, {'receipt': 'single-use'});
      return ResponseBody.fromString(
        '{"success":true}',
        200,
        headers: {
          Headers.contentTypeHeader: ['application/json'],
        },
      );
    }
    expect(options.path, '/api/gallery/cache/reset-backup');
    return ResponseBody.fromBytes(
      data,
      200,
      headers: {
        Headers.contentTypeHeader: [
          mode == 'html' ? 'text/html' : 'application/zip',
        ],
        Headers.contentLengthHeader: [
          mode == 'short' ? '85' : data.length.toString(),
        ],
        if (mode != 'no receipt') 'x-openaver-reset': ['single-use'],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('dev.openaver.mobile/bridge');
  for (final mode in [
    'ok',
    'failed export',
    'stale',
    'short',
    'html',
    'no receipt',
  ]) {
    test(
      'database reset waits for a verified external backup ($mode)',
      () async {
        final server = _ResetServer(mode);
        final api = ApiClient(
          port: 8765,
          token: 'local',
          httpClientAdapter: server,
        );
        addTearDown(api.dio.close);
        final messenger =
            TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
        var current = true;
        var requestVerification = false;
        final cache = await Directory.systemTemp.createTemp('oa-fake-native-cache-');
        addTearDown(() => cache.delete(recursive: true));
        File? temporary;
        messenger.setMockMethodCallHandler(channel, (call) async {
          if (call.method == 'getExportCacheDirectory') return cache.path;
          expect(call.method, 'saveTempFileToDownloads');
          server.actions.add('SAVE');
          final args = call.arguments as Map;
          temporary = File(args['tempPath'] as String);
          requestVerification = args['verifyCopy'] == true;
          expect(await temporary!.readAsBytes(), server.data);
          if (mode == 'stale') current = false;
          return mode == 'failed export' ? null : 'Download/OpenAver/saved.zip';
        });
        addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
        final path = await backupAndResetIndex(api, () => current);
        expect(path, mode == 'ok' ? 'Download/OpenAver/saved.zip' : null);
        final shouldSave = ['ok', 'failed export', 'stale'].contains(mode);
        expect(server.actions, [
          'GET',
          if (shouldSave) 'SAVE',
          if (mode == 'ok') 'POST',
        ]);
        expect(requestVerification, shouldSave);
        if (shouldSave) expect(temporary!.parent.parent.path, cache.path);
        expect(cache.listSync(), isEmpty);
        if (temporary != null) expect(temporary!.parent.existsSync(), isFalse);
      },
    );
  }
}
