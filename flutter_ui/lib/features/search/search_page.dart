import 'dart:async';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/models/search_models.dart';
import '../../core/native_bridge.dart';
import '../downloads/downloads.dart';
import '../player/builtin_player_page.dart';
import '../shared/prompt_dialog.dart';
import 'search_cover.dart';
import 'search_result_detail_page.dart';

class SearchPage extends ConsumerStatefulWidget {
  const SearchPage({super.key, this.initialNumber});
  final String? initialNumber;

  @override
  ConsumerState<SearchPage> createState() => SearchPageState();
}

class SearchPageState extends ConsumerState<SearchPage> {
  final TextEditingController _queryCtrl = TextEditingController();
  CancelToken? _searchCancel;

  bool _searching = false;
  bool _loadingMore = false;
  bool _hasMore = false;
  int _makerPageOffset = 0;
  String? _nextCursor;
  String? _activeQuery;
  String? _activeMakerKey;
  String? _activeMakerName;
  bool _inResultsMode = false;
  String _activeSearchLabel = '';
  String? _searchError;
  final _batchMissing = <String>[];
  final _batchFailures = <String, String>{};
  String _searchMode = '';
  final Map<String, String> _sourceStatuses = {};
  List<SearchResultItem> _results = const [];
  final _localStatus = ValueNotifier<Map<String, LocalStatusInfo>>(const {});
  final _localStatusRequests = <String, Object>{};
  Set<String> _wishlisted = const {};
  List<Map<String, dynamic>> _makerCapsules = const [];
  bool _recentActressesAvailable = false;
  String _recentActressesKey = '';
  List<FavoriteFileItem> _favoriteFiles = const [];
  bool _loadingFavorites = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (widget.initialNumber != null) {
        _startSearch(overrideQuery: widget.initialNumber);
      }
      _loadMakerCapsules();
      _loadRecentActressesAvailability();
      _loadFavoriteFiles();
      _refreshWishlistMembership();
    });
  }

  @override
  void dispose() {
    _cancelSearch();
    _localStatus.dispose();
    _queryCtrl.dispose();
    super.dispose();
  }

  void _cancelSearch() {
    final cancel = _searchCancel;
    _searchCancel = null;
    _localStatusRequests.clear();
    cancel?.cancel();
  }

  bool _ownsSearch(CancelToken cancel) => mounted && _searchCancel == cancel;

  bool clearSearchResults() {
    if (!_inResultsMode) return false;
    _returnToHome();
    return true;
  }

  void _returnToHome() {
    _cancelSearch();
    _queryCtrl.clear();
    setState(() {
      _searching = false;
      _loadingMore = false;
      _hasMore = false;
      _makerPageOffset = 0;
      _nextCursor = null;
      _activeQuery = null;
      _activeMakerKey = null;
      _activeMakerName = null;
      _inResultsMode = false;
      _activeSearchLabel = '';
      _searchError = null;
      _batchMissing.clear();
      _batchFailures.clear();
      _searchMode = '';
      _sourceStatuses.clear();
      _results = const [];
      _localStatus.value = const {};
    });
  }

  CancelToken _beginSearch({
    required String label,
    required String mode,
    String? query,
    String? makerKey,
    String? makerName,
  }) {
    _cancelSearch();
    final cancel = CancelToken();
    _searchCancel = cancel;
    setState(() {
      _searching = true;
      _loadingMore = false;
      _hasMore = false;
      _makerPageOffset = 0;
      _nextCursor = null;
      _activeQuery = query;
      _activeMakerKey = makerKey;
      _activeMakerName = makerName;
      _inResultsMode = true;
      _activeSearchLabel = label;
      _searchError = null;
      _batchMissing.clear();
      _batchFailures.clear();
      _searchMode = mode;
      _sourceStatuses.clear();
      _results = const [];
      _localStatus.value = const {};
    });
    return cancel;
  }

  Future<void> _loadMakerCapsules() async {
    try {
      final resp = await ref.read(apiClientProvider).getJson('/api/search/maker-capsules');
      if (!mounted) return;
      if (resp['maker_search_enabled'] == false) {
        setState(() => _makerCapsules = const []);
        return;
      }
      final hidden = ((resp['hidden_keys'] as List?) ?? const [])
          .map((e) => e.toString().trim().toLowerCase())
          .where((e) => e.isNotEmpty)
          .toSet();
      final list = (resp['makers'] as List?) ?? const [];
      setState(() {
        _makerCapsules = list
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .where((m) {
              final name = (m['maker'] ?? '').toString().trim().toLowerCase();
              final key = (m['key'] ?? '').toString().trim().toLowerCase();
              return name.isNotEmpty && !hidden.contains(name) && !hidden.contains(key);
            })
            .take(16)
            .toList();
      });
    } catch (e) {
      debugPrint('loadMakerCapsules error: $e');
    }
  }

  Future<void> _loadRecentActressesAvailability() async {
    try {
      final resp = await ref.read(apiClientProvider).getJson('/api/search/recent-actresses');
      if (!mounted) return;
      setState(() {
        _recentActressesAvailable = resp['available'] == true;
        _recentActressesKey = (resp['key'] ?? '').toString();
      });
    } catch (e) {
      debugPrint('loadRecentActressesAvailability error: $e');
    }
  }

  Future<void> _loadFavoriteFiles() async {
    setState(() => _loadingFavorites = true);
    try {
      final resp = await ref.read(apiClientProvider).getJson('/api/search/favorite-files');
      if (!mounted) return;
      final list = (resp['files'] as List?) ?? (resp['data'] as List?) ?? const [];
      setState(() {
        _favoriteFiles = list
            .map<FavoriteFileItem?>((e) {
              if (e is Map) {
                return FavoriteFileItem.fromJson(Map<String, dynamic>.from(e));
              }
              if (e is String && e.trim().isNotEmpty) {
                return FavoriteFileItem.fromPath(e);
              }
              return null;
            })
            .whereType<FavoriteFileItem>()
            .toList();
        _loadingFavorites = false;
      });
    } catch (e) {
      debugPrint('loadFavoriteFiles error: $e');
      if (mounted) {
        setState(() => _loadingFavorites = false);
      }
    }
  }

  Future<void> _refreshWishlistMembership() async {
    try {
      final list = await ref.read(apiClientProvider).getJsonList('/api/wishlist');
      if (!mounted) return;
      setState(() {
        _wishlisted = list
            .whereType<Map>()
            .map((e) => (e['number'] ?? '').toString().toUpperCase())
            .where((n) => n.isNotEmpty)
            .toSet();
      });
    } catch (e) {
      debugPrint('refreshWishlistMembership error: $e');
    }
  }

  Future<void> _startSearch({String? overrideQuery, String? makerKey, String? makerName}) async {
    final q = (overrideQuery ?? _queryCtrl.text).trim();
    if (makerKey == null && isDirectLink(q)) {
      _queryCtrl.clear();
      await openDownload(context, url: q);
      return;
    }
    if (makerKey == null && containsDirectLink(q)) {
      _toast(ref.read(stringsProvider).dl('singleLink'));
      return;
    }
    if (makerKey == null && q.length < 2) return;
    if (overrideQuery != null) {
      _queryCtrl.text = overrideQuery;
    } else if (makerName != null && makerName.isNotEmpty) {
      _queryCtrl.text = makerName;
    }
    final cancel = _beginSearch(
      label: makerName ?? q,
      mode: makerKey == null ? '' : 'maker',
      query: makerKey == null ? q : null,
      makerKey: makerKey,
      makerName: makerName,
    );

    final api = ref.read(apiClientProvider);
    final strings = ref.read(stringsProvider);
    try {
      await for (final event in api.streamSse(
        '/api/search/stream',
        queryParameters: {
          'maker_key': ?makerKey,
          'maker': ?makerName,
          if (makerKey == null) 'q': q,
          'limit': 24,
        },
        cancelToken: cancel,
      )) {
        if (!_ownsSearch(cancel)) break;
        switch (event.type) {
          case 'mode':
            setState(() => _searchMode = (event.data['mode'] ?? '').toString());
            break;
          case 'status':
            final src = (event.data['source'] ?? '').toString();
            final st = (event.data['status'] ?? '').toString();
            if (src.isNotEmpty) {
              setState(() => _sourceStatuses[src] = st);
            }
            break;
          case 'result':
            final rawList = (event.data['data'] as List?) ?? const [];
            final parsed = rawList
                .whereType<Map>()
                .map((e) => SearchResultItem.fromJson(Map<String, dynamic>.from(e)))
                .toList();
            final cursor = (event.data['cursor'] as String?)?.trim();
            setState(() {
              _results = parsed;
              _hasMore = event.data['has_more'] == true;
              _nextCursor = (cursor != null && cursor.isNotEmpty) ? cursor : null;
              if (makerKey != null) {
                _makerPageOffset = 30;
              }
            });
            unawaited(_checkLocalStatus(parsed.map((item) => item.number), cancel, api));
            break;
          case 'error':
            setState(() {
              _searchError = (event.data['message'] ?? strings.taskFailed).toString();
            });
            break;
        }
      }
    } catch (e) {
      if (!_ownsSearch(cancel)) return;
      debugPrint('stream search error: $e');
      setState(() => _searchError = e.toString());
    } finally {
      if (_ownsSearch(cancel)) setState(() => _searching = false);
    }
  }

  Future<void> _loadMoreResults() async {
    final cancel = _searchCancel;
    if (cancel == null || _searching || _loadingMore || !_hasMore) return;
    setState(() => _loadingMore = true);
    final api = ref.read(apiClientProvider);
    final strings = ref.read(stringsProvider);
    try {
      await for (final event in api.streamSse(
        '/api/search/stream',
        queryParameters: {
          'maker_key': ?_activeMakerKey,
          'maker': ?_activeMakerName,
          if (_activeMakerKey == null) 'q': _activeQuery,
          'limit': 24,
          'offset': _activeMakerKey != null ? _makerPageOffset : _results.length,
          if (_nextCursor != null && _nextCursor!.isNotEmpty) 'cursor': _nextCursor,
        },
        cancelToken: cancel,
      )) {
        if (!_ownsSearch(cancel)) break;
        if (event.type == 'result') {
          final rawList = (event.data['data'] as List?) ?? const [];
          final parsed = rawList
              .whereType<Map>()
              .map((e) => SearchResultItem.fromJson(Map<String, dynamic>.from(e)))
              .toList();
          final seen = _results.map((e) => e.number.toUpperCase()).toSet();
          final appended = parsed.where((e) => seen.add(e.number.toUpperCase())).toList();
          final cursor = (event.data['cursor'] as String?)?.trim();
          setState(() {
            _results = [..._results, ...appended];
            _hasMore = event.data['has_more'] == true && appended.isNotEmpty;
            _nextCursor = (cursor != null && cursor.isNotEmpty) ? cursor : null;
            if (_activeMakerKey != null && appended.isNotEmpty) {
              _makerPageOffset += 30;
            }
          });
          unawaited(_checkLocalStatus(appended.map((item) => item.number), cancel, api));
        } else if (event.type == 'error') {
          _toast((event.data['message'] ?? strings.taskFailed).toString());
        }
      }
    } catch (e) {
      if (!_ownsSearch(cancel)) return;
      debugPrint('loadMoreResults error: $e');
      _toast(strings.requestFailed('$e'));
    } finally {
      if (_ownsSearch(cancel)) setState(() => _loadingMore = false);
    }
  }

  bool get _hasBatchReport => _batchMissing.isNotEmpty || _batchFailures.isNotEmpty;

  Widget _batchSummary() {
    final strings = ref.watch(stringsProvider);
    final label = Text(
      strings.batchSearchSummary(_results.length, _batchMissing.length, _batchFailures.length),
      style: const TextStyle(fontSize: 13),
    );
    if (_results.isEmpty) return label;
    return TextButton(
      onPressed: _showBatchReport,
      child: Row(
        children: [
          Flexible(child: label),
          const Icon(Icons.expand_more_rounded, size: 18),
        ],
      ),
    );
  }

  Widget _batchReport({bool sheet = false}) {
    final strings = ref.read(stringsProvider);
    final grouped = <String, List<String>>{};
    for (final entry in _batchFailures.entries) {
      grouped.putIfAbsent(entry.value, () => []).add(entry.key);
    }
    final text = Theme.of(context).textTheme;
    final palette = OpenAverPalette.of(context);
    final numbers = text.bodyLarge?.copyWith(fontWeight: FontWeight.w600);
    Widget heading(IconData icon, String label, Color color) => Row(
          children: [
            Icon(icon, size: 19, color: color),
            const SizedBox(width: 8),
            Flexible(child: Text(label, style: text.titleMedium)),
          ],
        );
    return ListView(
      shrinkWrap: sheet,
      padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
      children: [
        if (sheet) Text(strings.batchSearch, style: text.titleLarge),
        if (grouped.isNotEmpty) ...[
          const SizedBox(height: 16),
          heading(Icons.error_outline_rounded, strings.batchFailed, palette.warning),
          for (final group in grouped.entries) ...[
            const SizedBox(height: 12),
            SelectableText(group.value.join(' · '), style: numbers),
            const SizedBox(height: 4),
            Text(group.key, style: text.bodyMedium?.copyWith(color: palette.textSecondary, height: 1.5)),
          ],
        ],
        if (_batchMissing.isNotEmpty) ...[
          if (grouped.isNotEmpty) Divider(height: 32, color: palette.stroke)
          else const SizedBox(height: 16),
          heading(Icons.search_off_rounded, strings.batchNoMatch, palette.textMuted),
          const SizedBox(height: 12),
          SelectableText(_batchMissing.join(' · '), style: numbers),
        ],
      ],
    );
  }

  Future<void> _showBatchReport() {
    final report = _batchReport(sheet: true);
    return showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      useSafeArea: true,
      isScrollControlled: true,
      builder: (context) => SafeArea(
        top: false,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * .65),
          child: report,
        ),
      ),
    );
  }

  Future<void> _openBatchSearchDialog() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final submitted = await showPromptTextDialog(
      context: context,
      title: strings.batchSearch,
      hintText: strings.batchSearchHint,
      minLines: 3,
      maxLines: 6,
      cancelLabel: strings.cancel,
      confirmLabel: strings.startBatchSearch,
    );
    if (!mounted || ref.read(apiClientProvider) != api || submitted == null || submitted.trim().isEmpty) return;

    if (containsDirectLink(submitted)) {
      _toast(strings.dl('singleLink'));
      return;
    }
    // Keep spaces inside a complete ID, but never join across separate lines.
    // The middle dot is also used by the selectable failure report.
    final tokens = RegExp(
      r'(?:FC2[ \t　_-]*(?:PPV[ \t　_-]*)?|[a-zＡ-Ｚａ-ｚ]+[ \t　]+)[0-9０-９]{3,}(?=$|[\s,;，；、·])'
      r'|[^\s,;，；、·]+',
      caseSensitive: false,
    );
    final numbers = tokens.allMatches(submitted).map((match) => match[0]!).toList();
    if (numbers.isEmpty) return;

    final cancel = _beginSearch(
      label: strings.batchSearch,
      mode: 'batch',
    );

    try {
      final resp = await api.postJson(
        '/api/batch-search',
        data: {'numbers': numbers, 'include_covers': true},
        cancelToken: cancel,
      );
      if (!_ownsSearch(cancel) || ref.read(apiClientProvider) != api) return;
      final rawResults = resp['results'];
      if (resp['success'] == false || rawResults is! Map) {
        setState(() => _searchError = (resp['error'] ?? resp['detail'] ?? strings.taskFailed).toString());
        return;
      }
      final items = <SearchResultItem>[];
      final found = <String>{};
      final missing = <String>[];
      final failures = <String, String>{};
      rawResults.forEach((number, val) {
        if (val is Map && val['found'] == true) {
          final item = SearchResultItem.fromJson(Map<String, dynamic>.from(val));
          if (found.add(item.number.trim().toUpperCase())) items.add(item);
        } else if (val is Map && val['found'] == false && val['error'] == null) {
          missing.add(number.toString());
        } else {
          final reason = val is Map ? val['error']?.toString().trim() : null;
          failures[number.toString()] = reason == null || reason.isEmpty ? strings.taskFailed : reason;
        }
      });
      setState(() {
        _results = items;
        _batchMissing.addAll(missing);
        _batchFailures.addAll(failures);
      });
      unawaited(_checkLocalStatus(items.map((item) => item.number), cancel, api));
    } catch (e) {
      if (!_ownsSearch(cancel)) return;
      debugPrint('batchSearch error: $e');
      setState(() => _searchError = e.toString());
    } finally {
      if (_ownsSearch(cancel)) setState(() => _searching = false);
    }
  }

  Future<void> _checkLocalStatus(
    Iterable<String> numbers,
    CancelToken? cancel,
    ApiClient api,
  ) async {
    bool ownsLookup() => mounted && (cancel == null || _ownsSearch(cancel)) &&
        ref.read(apiClientProvider) == api;
    final keys = numbers.map((n) => n.trim().toUpperCase()).where((n) => n.isNotEmpty).toSet();
    if (keys.isEmpty) return;
    final request = Object();
    for (final key in keys) {
      _localStatusRequests[key] = request;
    }
    try {
      final resp = await api.getJson(
        '/api/search/local-status',
        queryParameters: {'numbers': keys.join(',')},
        cancelToken: cancel,
      );
      if (!ownsLookup()) return;
      final parsed = <String, LocalStatusInfo>{};
      resp.forEach((number, raw) {
        final key = number.toUpperCase();
        if (_localStatusRequests[key] == request && raw is Map && raw['exists'] is bool) {
          parsed[key] = LocalStatusInfo.fromJson(Map<String, dynamic>.from(raw));
        }
      });
      if (parsed.isNotEmpty) {
        setState(() => _localStatus.value = {..._localStatus.value, ...parsed});
      }
    } catch (e) {
      if (ownsLookup()) debugPrint('checkLocalStatus error: $e');
    } finally {
      _localStatusRequests.removeWhere((_, owner) => owner == request);
    }
  }

  void _refreshLocalStatusAfterDelete(String path, String? number, ApiClient api) {
    if (!mounted || !_inResultsMode || ref.read(apiClientProvider) != api) return;
    final statuses = {..._localStatus.value};
    final affected = <String>{};
    for (final entry in _localStatus.value.entries) {
      final updated = entry.value.withoutEditionContaining(path);
      if (identical(updated, entry.value)) continue;
      statuses[entry.key] = updated;
      affected.add(entry.key);
    }
    final key = number?.trim().toUpperCase();
    if (key != null && key.isNotEmpty &&
        _results.any((item) => item.number.trim().toUpperCase() == key)) {
      affected.add(key);
    }
    if (affected.isEmpty) return;
    setState(() => _localStatus.value = statuses);
    unawaited(_checkLocalStatus(affected, null, api));
  }

  Future<void> _pickAndImageSearch() async {
    final strings = ref.read(stringsProvider);
    final picked = await NativeBridge.instance.pickFile(
      mimeTypes: const ['image/jpeg', 'image/png', 'image/webp'],
    );
    if (!mounted || picked == null || picked.path.isEmpty) return;
    final api = ref.read(apiClientProvider);

    var loadingDialogOpen = true;
    void closeLoadingDialog() {
      if (loadingDialogOpen && mounted) {
        loadingDialogOpen = false;
        Navigator.of(context).pop();
      }
    }
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => AlertDialog(
        content: Row(
          children: [
            const CircularProgressIndicator(),
            const SizedBox(width: 16),
            Text(strings.imageSearching),
          ],
        ),
      ),
    );

    try {
      final lower = picked.name.toLowerCase();
      final mime = (picked.mimeType ?? '').trim().toLowerCase();
      final mediaType = (mime == 'image/jpeg' || mime == 'image/png' || mime == 'image/webp')
          ? DioMediaType.parse(mime)
          : lower.endsWith('.png')
              ? DioMediaType('image', 'png')
              : lower.endsWith('.webp')
                  ? DioMediaType('image', 'webp')
                  : DioMediaType('image', 'jpeg');
      final form = FormData.fromMap({
        'file': await MultipartFile.fromFile(
          picked.path,
          filename: picked.name,
          contentType: mediaType,
        ),
      });
      final resp = await api.dio.post<dynamic>('/api/image-search', data: form);
      closeLoadingDialog();
      final body = resp.data is Map ? Map<String, dynamic>.from(resp.data as Map) : const <String, dynamic>{};
      if (body['success'] != true) {
        _toast((body['message'] ?? body['error'] ?? strings.taskFailed).toString());
        return;
      }
      final candidates = ((body['candidates'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      if (!mounted) return;
      if (candidates.isEmpty) {
        _toast(strings.imageSearchNoMatch);
        return;
      }
      await showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (ctx) => ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(ctx).height * 0.72),
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                ListTile(
                  title: Text(strings.imageSearchCandidates, style: const TextStyle(fontWeight: FontWeight.w700)),
                ),
                ...candidates.map((c) {
                  final candidateNumber = (c['number'] ?? c['code'] ?? '').toString();
                  final sim = (c['similarity'] as num?)?.toDouble() ?? 0.0;
                  final inLib = c['in_library'] == true;
                  return ListTile(
                    title: Text(candidateNumber, style: const TextStyle(fontWeight: FontWeight.w700)),
                    subtitle: Text(strings.matchConfidence(sim.toStringAsFixed(1), inLib)),
                    trailing: const Icon(Icons.search_rounded),
                    onTap: () {
                      Navigator.of(ctx).pop();
                      _startSearch(overrideQuery: candidateNumber);
                    },
                  );
                }),
              ],
            ),
          ),
        ),
      );
    } catch (e) {
      debugPrint('imageSearch error: $e');
      closeLoadingDialog();
      String msg = strings.requestFailed('$e');
      if (e is DioException && e.response?.data is Map) {
        final errBody = e.response!.data as Map;
        final serverMsg = (errBody['message'] ?? errBody['error'] ?? '').toString();
        if (serverMsg.isNotEmpty) msg = serverMsg;
      }
      _toast(msg);
    }
  }

  Future<bool?> _toggleWishlist(SearchResultItem item) async {
    final strings = ref.read(stringsProvider);
    final key = item.number.toUpperCase();
    final api = ref.read(apiClientProvider);
    try {
      if (_wishlisted.contains(key)) {
        final resp = await api.deleteJson('/api/wishlist/${Uri.encodeComponent(item.number)}');
        if (resp['success'] == true) {
          if (mounted) setState(() => _wishlisted = {..._wishlisted}..remove(key));
          return false;
        }
        return null;
      } else {
        final resp = await api.postJson('/api/wishlist', data: {
          'number': item.number,
          'title': item.title,
          'actors': item.actors,
          'tags': item.tags,
          'maker': item.maker,
          'director': item.director,
          'series': item.series,
          'label': item.label,
          'duration': item.duration,
          'date': item.date,
          'sample_images': item.sampleImages,
          'source': item.source,
          'url': item.url,
        });
        if (!mounted) return null;
        if (resp['success'] == true) {
          setState(() => _wishlisted = {..._wishlisted, key});
          return true;
        } else if (resp['already_owned'] == true) {
          _toast(strings.alreadyOwnedHint);
          return null;
        }
        return null;
      }
    } catch (e) {
      debugPrint('toggleWishlist error: $e');
      _toast(strings.requestFailed('$e'));
      return null;
    }
  }

  Future<void> _openWishlistSheet() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    try {
      final list = await api.getJsonList('/api/wishlist');
      if (!mounted) return;
      final items = list.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
      await showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (ctx) => StatefulBuilder(
          builder: (sheetCtx, setSheetState) => DraggableScrollableSheet(
            expand: false,
            initialChildSize: 0.72,
            builder: (_, scrollCtrl) => Column(
              children: [
                ListTile(
                  title: Text(strings.wishlistCount(items.length), style: const TextStyle(fontWeight: FontWeight.w700)),
                  trailing: IconButton(
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(sheetCtx).pop(),
                  ),
                ),
                const Divider(height: 1),
                Expanded(
                  child: items.isEmpty
                      ? Center(child: Text(strings.emptyWishlist))
                      : ListView.builder(
                          controller: scrollCtrl,
                          itemCount: items.length,
                          itemBuilder: (_, idx) {
                            final w = items[idx];
                            final num = (w['number'] ?? '').toString();
                            final title = (w['title'] ?? '').toString().trim();
                            return ListTile(
                              title: Text(num, style: const TextStyle(fontWeight: FontWeight.w700)),
                              subtitle: title.isEmpty || title == num
                                  ? null
                                  : Text(title, maxLines: 2, overflow: TextOverflow.ellipsis),
                              trailing: IconButton(
                                icon: const Icon(Icons.delete_outline_rounded),
                                onPressed: () async {
                                  try {
                                    final resp = await api.deleteJson(
                                      '/api/wishlist/${Uri.encodeComponent(num)}',
                                    );
                                    if (!sheetCtx.mounted) return;
                                    if (resp['success'] == true) {
                                      setSheetState(() {
                                        items.removeWhere((e) => (e['number'] ?? '').toString() == num);
                                      });
                                      _refreshWishlistMembership();
                                    } else {
                                      _toast((resp['error'] ?? resp['detail'] ?? strings.taskFailed).toString());
                                    }
                                  } catch (e) {
                                    if (mounted) _toast(strings.requestFailed('$e'));
                                  }
                                },
                              ),
                              onTap: () {
                                Navigator.of(sheetCtx).pop();
                                _startSearch(overrideQuery: num);
                              },
                            );
                          },
                        ),
                ),
              ],
            ),
          ),
        ),
      );
    } catch (e) {
      debugPrint('openWishlistSheet error: $e');
      _toast(strings.requestFailed('$e'));
    }
  }

  Future<void> _scrapeFavoriteFile(FavoriteFileItem file) async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final number = await showPromptTextDialog(
      context: context,
      title: strings.scrapeOrganizeTitle,
      subtitle: file.name,
      initialValue: file.number,
      labelText: strings.detectedNumberField,
      cancelLabel: strings.cancel,
      confirmLabel: strings.startOrganize,
    );
    if (!mounted || ref.read(apiClientProvider) != api || number == null || number.trim().isEmpty) return;
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    _toast('${strings.startOrganize}: ${number.trim()}…');
    try {
      final resp = await api.postJson('/api/scrape-single', data: {
        'file_path': file.path,
        'number': number.trim(),
      });
      if (resp['success'] == true) refresh();
      if (!mounted || ref.read(apiClientProvider) != api) return;
      if (resp['success'] == true) {
        _toast(strings.organizeCompleted);
        await _loadFavoriteFiles();
      } else {
        _toast((resp['error'] ?? resp['detail'] ?? strings.taskFailed).toString());
      }
    } catch (e) {
      if (mounted && ref.read(apiClientProvider) == api) _toast(strings.requestFailed('$e'));
    }
  }

  void _openResultDetail(int index) {
    final api = ref.read(apiClientProvider);
    final results = _results;
    final wishlisted = _wishlisted;
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ValueListenableBuilder(
          valueListenable: _localStatus,
          builder: (_, localStatus, _) => SearchResultDetailPage(
            results: results,
            initialIndex: index,
            localStatus: localStatus,
            wishlistedNumbers: wishlisted,
            onToggleWishlist: _toggleWishlist,
            onSearchActor: (actor) => _startSearch(overrideQuery: actor),
            onLocalVideoDeleted: (path, number) => _refreshLocalStatusAfterDelete(path, number, api),
          ),
        ),
      ),
    );
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  @override
  Widget build(BuildContext context) {
    final api = ref.watch(apiClientProvider);
    ref.listen(apiClientProvider, (_, _) {
      if (_inResultsMode) _returnToHome();
    });
    final strings = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    ref.listen(downloadsProvider.select((items) =>
        items.where((e) => e.state == 'done').length), (before, after) {
      if (after > (before ?? 0) && _inResultsMode && _results.isNotEmpty) {
        unawaited(_checkLocalStatus(_results.map((r) => r.number), null, api));
      }
    });
    final toolbarStyle = searchToolbarStyle(context);
    final compact = MediaQuery.viewInsetsOf(context).bottom > 0;
    Widget tool(String label, IconData icon, VoidCallback action, {String? tooltip, int count = 0}) {
      return Expanded(
        child: Tooltip(
          message: tooltip ?? label,
          child: TextButton(
            style: TextButton.styleFrom(
              padding: const EdgeInsets.symmetric(vertical: 7, horizontal: 2),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
            ),
            onPressed: action,
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Badge(isLabelVisible: count > 0, label: Text('$count'),
                child: Icon(icon, color: palette.accent, size: 22)),
              if (!compact) ...[
                const SizedBox(height: 4),
                Text(label, textAlign: TextAlign.center, maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(color: palette.textPrimary, fontSize: 12, height: 1.35)),
              ],
            ]),
          ),
        ),
      );
    }

    return Scaffold(
      body: SafeArea(
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 4),
              child: Row(
                children: [
                  Expanded(
                    // Only the field changes while typing. Cached results, badges
                    // and images do not rebuild on every cursor movement.
                    child: ValueListenableBuilder<TextEditingValue>(
                      valueListenable: _queryCtrl,
                      builder: (context, value, _) {
                        final direct = isDirectLink(value.text);
                        return TextField(
                          controller: _queryCtrl,
                          autocorrect: false,
                          enableSuggestions: false,
                          textInputAction: direct ? TextInputAction.go : TextInputAction.search,
                          decoration: InputDecoration(
                            hintText: strings.dl('search'),
                            prefixIcon: Icon(direct ? Icons.link_rounded : Icons.search_rounded, size: 20),
                            suffixIcon: _searching
                                ? IconButton(
                                    icon: const Icon(Icons.stop_circle_outlined),
                                    onPressed: () {
                                      _cancelSearch();
                                      setState(() => _searching = false);
                                    },
                                  )
                                : (value.text.isEmpty && !_inResultsMode)
                                    ? null
                                    : IconButton(
                                        icon: const Icon(Icons.clear_rounded, size: 18),
                                        onPressed: _returnToHome,
                                      ),
                          ),
                          onSubmitted: (_) => _startSearch(),
                        );
                      },
                    ),
                  ),
                  const SizedBox(width: 8),
                  IconButton.filledTonal(
                    style: toolbarStyle,
                    tooltip: strings.dl('title'),
                    onPressed: () => showDownloads(context),
                    icon: const _QueueIcon(),
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 0, 12, 6),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  tool(strings.dl('direct'), Icons.download_rounded, () {
                    final text = _queryCtrl.text.trim();
                    if (isDirectLink(text)) {
                      _queryCtrl.clear();
                      openDownload(context, url: text);
                    } else {
                      openDownload(context);
                    }
                  }),
                  tool(strings.batchSearch, Icons.playlist_play_rounded, _openBatchSearchDialog),
                  tool(strings.imageSearch, Icons.image_search_rounded, _pickAndImageSearch),
                  tool(strings.dl('wishlist'),
                      Icons.bookmark_border_rounded, _openWishlistSheet,
                      tooltip: strings.wishlistCount(_wishlisted.length), count: _wishlisted.length),
                ],
              ),
            ),
            if (_inResultsMode)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 2),
                child: Row(
                  children: [
                    if (MediaQuery.sizeOf(context).width < 420)
                      IconButton(
                        tooltip: strings.backToSearchHome,
                        onPressed: _returnToHome,
                        icon: const Icon(Icons.home_outlined),
                      )
                    else
                      Flexible(
                        child: ActionChip(
                          avatar: const Icon(Icons.home_outlined, size: 16),
                          label: Text(strings.backToSearchHome, overflow: TextOverflow.ellipsis),
                          onPressed: _returnToHome,
                        ),
                      ),
                    const SizedBox(width: 8),
                    if (_hasBatchReport)
                      Expanded(
                        flex: 2,
                        child: _batchSummary(),
                      )
                    else if (_activeSearchLabel.isNotEmpty)
                      Expanded(
                        child: Text(
                          '$_activeSearchLabel (${_results.length})',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontSize: 12, color: palette.textMuted),
                        ),
                      ),
                  ],
                ),
              ),

            if (_sourceStatuses.isNotEmpty)
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                child: Row(
                  children: [
                    if (_searchMode.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: Chip(label: Text(_searchMode.toUpperCase())),
                      ),
                    ..._sourceStatuses.entries.map(
                      (e) => Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: Chip(label: Text('${e.key}: ${e.value}')),
                      ),
                    ),
                  ],
                ),
              ),

            if (_searching) const LinearProgressIndicator(minHeight: 2),

            if (_searchError != null)
              Padding(
                padding: const EdgeInsets.all(12),
                child: Text(_searchError!, style: TextStyle(color: palette.danger)),
              ),

            if (_results.isEmpty && _hasBatchReport)
              Expanded(child: _batchReport())
            else Expanded(
              child: _inResultsMode
                  ? (_results.isEmpty && !_searching && _searchError == null
                      ? Center(
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(strings.emptySearchResults, style: TextStyle(color: palette.textMuted)),
                              const SizedBox(height: 12),
                              OutlinedButton.icon(
                                onPressed: _returnToHome,
                                icon: const Icon(Icons.arrow_back_rounded),
                                label: Text(strings.backToSearchHome),
                              ),
                            ],
                          ),
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.fromLTRB(12, 8, 12, 24),
                          itemCount: _results.length + (_hasMore && !_searching ? 1 : 0),
                          separatorBuilder: (_, _) => const SizedBox(height: 10),
                          itemBuilder: (_, index) {
                            if (index >= _results.length) {
                              return Center(
                                child: Padding(
                                  padding: const EdgeInsets.symmetric(vertical: 8),
                                  child: OutlinedButton.icon(
                                    onPressed: _loadingMore ? null : _loadMoreResults,
                                    icon: _loadingMore
                                        ? const SizedBox(
                                            width: 14,
                                            height: 14,
                                            child: CircularProgressIndicator(strokeWidth: 2),
                                          )
                                        : const Icon(Icons.expand_more_rounded),
                                    label: Text(_loadingMore ? strings.loading : strings.loadMoreResults),
                                  ),
                                ),
                              );
                            }
                            final r = _results[index];
                            final local = _localStatus.value[r.number.trim().toUpperCase()];
                            final saved = _wishlisted.contains(r.number.toUpperCase());

                            return InkWell(
                              borderRadius: BorderRadius.circular(12),
                              onTap: () => _openResultDetail(index),
                              child: Container(
                                padding: const EdgeInsets.all(10),
                                decoration: BoxDecoration(
                                  color: palette.surface,
                                  borderRadius: BorderRadius.circular(12),
                                  border: Border.all(color: palette.stroke),
                                ),
                                child: Row(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    ClipRRect(
                                      borderRadius: BorderRadius.circular(8),
                                      child: SizedBox(
                                        width: 108,
                                        height: 76,
                                        child: SearchCover(api: api, item: r),
                                      ),
                                    ),
                                    const SizedBox(width: 10),
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment: CrossAxisAlignment.start,
                                        children: [
                                          Row(
                                            children: [
                                              Text(
                                                r.number,
                                                style: TextStyle(
                                                  fontWeight: FontWeight.w700,
                                                  color: palette.accent,
                                                ),
                                              ),
                                              const SizedBox(width: 6),
                                              if (r.source.isNotEmpty)
                                                Text(
                                                  r.source,
                                                  style: TextStyle(fontSize: 11, color: palette.textMuted),
                                                ),
                                              const Spacer(),
                                              if (local?.exists == true)
                                                Container(
                                                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                                  decoration: BoxDecoration(
                                                    color: Theme.of(context).colorScheme.primaryContainer,
                                                    borderRadius: BorderRadius.circular(6),
                                                  ),
                                                  child: Text(
                                                    strings.inLibraryBadge,
                                                    style: TextStyle(
                                                      fontSize: 10,
                                                      color: Theme.of(context).colorScheme.onPrimaryContainer,
                                                      fontWeight: FontWeight.w600,
                                                    ),
                                                  ),
                                                ),
                                            ],
                                          ),
                                          const SizedBox(height: 4),
                                          Text(
                                            r.title,
                                            maxLines: 2,
                                            overflow: TextOverflow.ellipsis,
                                            style: TextStyle(fontSize: 13, color: palette.textPrimary),
                                          ),
                                          const SizedBox(height: 4),
                                          if (r.actors.isNotEmpty)
                                            Text(
                                              r.actors.join(', '),
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: TextStyle(fontSize: 11.5, color: palette.textMuted),
                                            ),
                                          const SizedBox(height: 6),
                                          Wrap(
                                            crossAxisAlignment: WrapCrossAlignment.center,
                                            children: [
                                              if (local?.exists != true)
                                                IconButton(
                                                  tooltip: strings.dl('direct'),
                                                  onPressed: () => openDownload(context, item: r),
                                                  icon: Icon(Icons.download_rounded, color: palette.accent, size: 20),
                                                ),
                                              if (local?.exists == true)
                                                TextButton.icon(
                                                  onPressed: () {
                                                    Navigator.of(context).push(
                                                      MaterialPageRoute<void>(
                                                        builder: (_) => BuiltInPlayerPage(
                                                          api: api,
                                                          title: r.title,
                                                          partPaths: local!.partPaths,
                                                          partTokens: local.partTokens,
                                                        ),
                                                      ),
                                                    );
                                                  },
                                                  icon: const Icon(Icons.play_arrow_rounded, size: 16),
                                                  label: Text(strings.playLabel),
                                                )
                                              else
                                                TextButton.icon(
                                                  onPressed: () => _toggleWishlist(r),
                                                  icon: Icon(
                                                    saved ? Icons.bookmark_rounded : Icons.bookmark_add_outlined,
                                                    size: 16,
                                                  ),
                                                  label: Text(saved ? strings.wishlisted : strings.addWishlist),
                                                ),
                                            ],
                                          ),
                                        ],
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            );
                          },
                        ))
                  : ListView(
                      padding: const EdgeInsets.fromLTRB(12, 8, 12, 24),
                      children: [
                        const DownloadShortcut(showEmpty: false),
                        if (_recentActressesAvailable || _makerCapsules.isNotEmpty) ...[
                          Text(strings.makerCapsulesTitle, style: TextStyle(fontWeight: FontWeight.w700, color: palette.textPrimary)),
                          const SizedBox(height: 8),
                          Wrap(
                            spacing: 8,
                            runSpacing: 6,
                            children: [
                              if (_recentActressesAvailable && _recentActressesKey.isNotEmpty)
                                ActionChip(
                                  avatar: Icon(Icons.favorite_rounded, size: 15, color: palette.accent),
                                  label: Text(strings.recentActressesLabel),
                                  onPressed: () => _startSearch(
                                    makerKey: _recentActressesKey,
                                    makerName: strings.recentActressesLabel,
                                  ),
                                ),
                              ..._makerCapsules.map((m) {
                                final name = (m['maker'] ?? '').toString();
                                final total = (m['total'] ?? 0).toString();
                                return ActionChip(
                                  label: Text('$name ($total)'),
                                  onPressed: () => _startSearch(makerKey: name, makerName: name),
                                );
                              }),
                            ],
                          ),
                          const SizedBox(height: 18),
                        ],
                        Row(
                          children: [
                            Text(
                              strings.favoriteFilesTitle(_favoriteFiles.length),
                              style: TextStyle(fontWeight: FontWeight.w700, color: palette.textPrimary),
                            ),
                            const Spacer(),
                            IconButton(
                              onPressed: _loadingFavorites ? null : _loadFavoriteFiles,
                              icon: const Icon(Icons.refresh_rounded, size: 18),
                            ),
                          ],
                        ),
                        if (_loadingFavorites)
                          const LinearProgressIndicator(minHeight: 2)
                        else if (_favoriteFiles.isEmpty)
                          Padding(
                            padding: const EdgeInsets.symmetric(vertical: 20),
                            child: Text(strings.noFavoriteFiles, style: TextStyle(color: palette.textMuted, fontSize: 12.5)),
                          )
                        else
                          ..._favoriteFiles.map(
                            (f) => Card(
                              margin: const EdgeInsets.only(bottom: 8),
                              child: ListTile(
                                title: Text(f.name, maxLines: 1, overflow: TextOverflow.ellipsis),
                                subtitle: Text(
                                  f.number.isNotEmpty ? strings.guessedNumber(f.number) : f.path,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                ),
                                trailing: FilledButton.tonal(
                                  onPressed: () => _scrapeFavoriteFile(f),
                                  child: Text(strings.organizeBtn),
                                ),
                                onTap: f.number.isEmpty ? null : () => _startSearch(overrideQuery: f.number),
                              ),
                            ),
                          ),
                      ],
                    ),
            ),
          ],
        ),
      ),
    );
  }
}

class _QueueIcon extends ConsumerWidget {
  const _QueueIcon();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final count = ref.watch(downloadsProvider.select((items) => items.where((item) => item.active).length));
    return Badge(isLabelVisible: count > 0, label: Text('$count'),
      child: const Icon(Icons.downloading_rounded));
  }
}
