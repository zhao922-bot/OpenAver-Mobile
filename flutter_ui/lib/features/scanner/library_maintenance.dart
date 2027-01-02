import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';
import '../../core/native_bridge.dart';

/// Only a successful native export to a user-accessible file authorizes reset.
Future<String?> backupAndResetIndex(
  ApiClient api,
  bool Function() current,
) async {
  final temp = await NativeBridge.instance.createExportDirectory();
  final file = File('${temp.path}/backup.zip');
  var stage = 'export';
  try {
    final response = await api.dio.download(
      '/api/gallery/cache/reset-backup',
      file.path,
    );
    final token = response.headers.value('x-openaver-reset');
    final length = int.tryParse(response.headers.value('content-length') ?? '');
    stage = 'validate';
    if (response.statusCode != 200 ||
        response.headers
                .value('content-type')
                ?.split(';')
                .first
                .trim()
                .toLowerCase() !=
            'application/zip' ||
        token == null ||
        token.isEmpty ||
        length == null ||
        length <= 0 ||
        length != await file.length() ||
        !current()) {
      if (kDebugMode) {
        debugPrint('IndexBackup rejected HTTP ${response.statusCode} '
            'receipt=${token?.isNotEmpty == true} length=${length != null} '
            'sizeMatch=${length == await file.length()} current=${current()}');
      }
      return null;
    }
    stage = 'save';
    final saved = await NativeBridge.instance.saveTempFileToDownloads(
      tempPath: file.path,
      filename:
          'openaver-before-reset-${DateTime.now().millisecondsSinceEpoch}.zip',
      mimeType: 'application/zip',
      verifyCopy: true,
    );
    if (saved == null || saved.trim().isEmpty || !current()) {
      if (kDebugMode) debugPrint('IndexBackup save not confirmed');
      return null;
    }
    stage = 'commit';
    final result = await api.postJson(
      '/api/gallery/cache/reset',
      data: {'receipt': token},
    );
    return result['success'] == true ? saved : null;
  } catch (error) {
    if (kDebugMode) {
      final status = error is DioException ? error.response?.statusCode : null;
      debugPrint('IndexBackup failed at $stage ${error.runtimeType} HTTP $status');
    }
    rethrow;
  } finally {
    try {
      if (await file.exists()) await file.delete();
      await temp.delete();
    } on FileSystemException {
      // A stale temp file must not obscure the server's committed result.
    }
  }
}
