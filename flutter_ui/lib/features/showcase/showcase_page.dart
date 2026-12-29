import 'dart:async';
import 'dart:math';
import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/models/actress_models.dart';
import '../../core/models/video_item.dart';
import '../../core/ui_choices.dart';
import '../shared/openaver_image.dart';
import '../shared/prompt_dialog.dart';
import '../shared/thumbnail_warmup.dart';
import 'actress_detail_page.dart';
import 'library_media.dart';
import 'favorite_grade.dart';
import 'continue_watching_tile.dart';
import 'video_detail_sheet.dart';

class ShowcasePage extends ConsumerStatefulWidget {
  const ShowcasePage({super.key});

  @override
  ConsumerState<ShowcasePage> createState() => _ShowcasePageState();
}

class _ShowcasePageState extends ConsumerState<ShowcasePage> {
  final TextEditingController _searchCtrl = TextEditingController();
  final ScrollController _gridScroll = ScrollController();

  bool _loading = true;
  bool _loadingMore = false;
  bool _filtering = false;
  String? _error;
  List<VideoItem> _videos = const [];
  List<ActressProfile> _actresses = const [];

  bool _actressMode = false;
  bool _favoritesOnly = false;
  FavoriteFilter _tier = (grade: 0, op: 'eq');

  Future<void> _chooseGradeFilter() async {
    final choice = await chooseGrade(context, ref.read(stringsProvider),
        current: _tier.grade, filterOp: _tier.op);
    if (!mounted || choice == null) return;
    setState(() {
      _favoritesOnly = true;
      _tier = choice;
      _page = 1;
    });
    _saveBrowse();
    await _loadData();
  }
  bool _listView = false;
  String _sort = 'date';
  String _order = 'desc';
  int? _randomSeed;
  int? _columnOverride; // null = responsive Auto
  int _page = 1;
  int _totalPages = 1;
  int _total = 0;
  static const int _perPage = 45;
  Timer? _reloadTimer;
  CancelToken? _loadCancel;
  Future<void>? _pendingMore;
  final _media = ValueNotifier(const LibraryReadStatus());
  String _quality = '';
  Timer? _mediaTimer;
  bool _readingMedia = false;
  bool _retryMedia = false;
  bool _refreshAfterMedia = false;
  int _columns = 1;
  double _rowExtent = 1;
  double _listHeight = 96;

  void _restoreBrowse() {
    final saved = ref.read(uiChoicesProvider).read(ChoiceGroup.browse);
    String choice(String key, List<String> allowed) {
      final value = saved[key];
      return value is String && allowed.contains(value) ? value : allowed.first;
    }

    _sort = choice('sort', const ['date', 'mdate', 'num', 'title', 'actor', 'maker', 'size', 'random']);
    _order = choice('order', const ['desc', 'asc']);
    _quality = choice('quality', const ['', 'SD', 'HD', 'FHD', '2K', '4K', '8K', 'unknown']);
    if (_sort == 'random') {
      final seed = saved['seed'];
      _randomSeed = seed is int && seed >= 0 && seed < (1 << 31) ? seed : Random().nextInt(1 << 31);
    }
    final columns = saved['columns'];
    if (columns is int && columns >= 2 && columns <= 4) _columnOverride = columns;
    _listView = saved['list'] == true;
    // Explicit navigation to a search result takes precedence over the
    // previous home category. It does not replace the saved home choices.
    if (ref.read(showcaseActressFilterProvider) != null ||
        ref.read(showcaseTagFilterProvider) != null ||
        (ref.read(showcaseSearchTextFilterProvider) ?? '').isNotEmpty) {
      _quality = '';
      return;
    }
    _actressMode = saved['actresses'] == true;
    _favoritesOnly = saved['favorites'] == true;
    final grade = saved['grade'];
    if (_favoritesOnly && grade is int && grade >= 1 && grade <= 3) {
      _tier = (grade: grade, op: choice('op', const ['eq', 'gte', 'lte']));
    }
  }

  void _saveBrowse() {
    ref.read(uiChoicesProvider).save(ChoiceGroup.browse, {
      'sort': _sort,
      'order': _order,
      'seed': ?_randomSeed,
      'quality': _quality,
      'list': _listView,
      'columns': ?_columnOverride,
      'actresses': _actressMode,
      'favorites': _favoritesOnly,
      'grade': _tier.grade,
      'op': _tier.op,
    });
  }

  @override
  void initState() {
    super.initState();
    _restoreBrowse();
    _gridScroll.addListener(_onScroll);
    final initialText = ref.read(showcaseSearchTextFilterProvider);
    if (initialText != null && initialText.isNotEmpty) {
      _searchCtrl.text = initialText;
      _actressMode = false;
      Future.microtask(() {
        if (mounted) ref.read(showcaseSearchTextFilterProvider.notifier).setText(null);
      });
    }
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadData());
  }

  @override
  void dispose() {
    _mediaTimer?.cancel();
    _media.dispose();
    _reloadTimer?.cancel();
    _cancelLoad();
    _searchCtrl.dispose();
    _gridScroll.removeListener(_onScroll);
    _gridScroll.dispose();
    super.dispose();
  }

  void _cancelLoad() {
    final cancel = _loadCancel;
    _loadCancel = null;
    _pendingMore = null;
    cancel?.cancel();
  }

  bool _ownsLoad(CancelToken cancel) => mounted && _loadCancel == cancel;

  void _resetLoadingState() {
    _loading = true;
    _filtering = false;
    _loadingMore = false;
    _error = null;
    _page = 1;
    _totalPages = 1;
    _total = 0;
  }

  void _scheduleLoad(Duration delay) {
    _reloadTimer?.cancel();
    _cancelLoad();
    // Keep rendered covers alive across keystrokes. Block taps and pagination
    // on stale results, but leave the search field and filters interactive.
    final keepGrid = delay > Duration.zero && !_actressMode && !_loading &&
        _error == null && _videos.isNotEmpty;
    if (keepGrid) {
      if (!_filtering) {
        setState(() {
          _filtering = true;
          _loadingMore = false;
        });
      }
    } else {
      setState(_resetLoadingState);
    }
    _reloadTimer = Timer(delay, () => _loadData(keepGrid: keepGrid));
  }

  void _onFilterChanged(String? previous, String? next) {
    _actressMode = false;
    // Clearing both filters is a single user action.
    _scheduleLoad(Duration.zero);
  }

  void _onScroll() {
    if (_actressMode || _loading || _filtering || _loadingMore || _page >= _totalPages) return;
    if (!_gridScroll.hasClients) return;
    final pos = _gridScroll.position;
    if (pos.pixels >= pos.maxScrollExtent - 320) {
      _loadMore();
    }
  }

  void _scheduleMedia([int ms = 2200]) {
    _mediaTimer?.cancel();
    if (_media.value.pending == 0 && !_retryMedia && !_refreshAfterMedia) return;
    _mediaTimer = Timer(Duration(milliseconds: ms), _updateMedia);
  }

  Future<void> _updateMedia() async {
    if (!mounted || _readingMedia) return;
    final paused = ref.read(thumbnailWarmupProvider).held ||
        (_gridScroll.hasClients && _gridScroll.position.isScrollingNotifier.value);
    if (_refreshAfterMedia && (_loading || _filtering || _actressMode || _loadingMore ||
        paused || ModalRoute.of(context)?.isCurrent == false)) {
      _scheduleMedia();
      return;
    }
    if (_refreshAfterMedia && !_retryMedia) {
      _refreshAfterMedia = false;
      await _refreshLibrary();
      return;
    }
    _readingMedia = true;
    final api = ref.read(apiClientProvider);
    final retry = _retryMedia;
    _retryMedia = false;
    try {
      final result = await api.postJson('/api/showcase/media-status',
          data: {'active': !paused, 'retry': retry});
      if (!mounted || ref.read(apiClientProvider) != api || result['pending'] is! num) return;
      final state = LibraryReadStatus.fromJson(result);
      _media.value = state;
      if (state.pending == 0) _refreshAfterMedia = true;
    } catch (_) {
      if (mounted && retry) _toast(ref.read(stringsProvider).loadLibraryFailed);
    } finally {
      _readingMedia = false;
      if (mounted) _scheduleMedia(_refreshAfterMedia ? 150 : 2200);
    }
  }

  Future<void> _chooseQuality(AppStrings strings) async {
    final next = await showMediaOptions(context, strings, _quality, _media, () {
      _retryMedia = true;
      _scheduleMedia(0);
    });
    if (!mounted || next == null || next == _quality) return;
    setState(() => _quality = next);
    _saveBrowse();
    await _loadData();
  }

  Future<Map<String, dynamic>> _fetchVideoPage(int page, CancelToken cancel,
      {String? anchor}) {
    final query = _searchCtrl.text.trim();
    final actress = ref.read(showcaseActressFilterProvider);
    final tag = ref.read(showcaseTagFilterProvider);
    return ref.read(apiClientProvider).getJson(
      '/api/showcase/videos',
      queryParameters: {
        'paged': true,
        'mobile_view': true,
        if (_quality.isNotEmpty) 'quality': _quality,
        'anchor_path': ?anchor,
        'page': page,
        'per_page': _perPage,
        'sort': _sort,
        'order': _order,
        if (query.isNotEmpty) 'q': query,
        if (actress != null && actress.isNotEmpty) 'actress': actress,
        if (tag != null && tag.isNotEmpty) 'tag': tag,
        if (_favoritesOnly) 'favorites_only': true,
        if (_favoritesOnly && _tier.grade > 0) ...{
          'favorite_tier': gradeKeys[_tier.grade],
          'favorite_op': _tier.op,
        },
        if (_sort == 'random') 'random_seed': _randomSeed,
      },
      cancelToken: cancel,
    );
  }

  Future<void> _refreshLibrary() => _loadData(restore: true);

  Future<void> _loadData({bool keepGrid = false, bool restore = false}) async {
    if (!mounted) return;
    restore = restore && !_actressMode && !_loading && !_filtering &&
        _error == null && _videos.isNotEmpty && _gridScroll.hasClients;
    final pixels = restore ? _gridScroll.offset : 0.0;
    final stride = _rowExtent;
    final columns = _columns;
    final row = (max(0.0, pixels - 6) / stride).floor();
    final oldIndex = _videos.isEmpty ? 0 : min(row * columns, _videos.length - 1);
    final anchor = pixels > 6 ? _videos[oldIndex] : null;
    final offset = pixels - row * stride;
    _reloadTimer?.cancel();
    _reloadTimer = null;
    _cancelLoad();
    final cancel = CancelToken();
    _loadCancel = cancel;
    if (!keepGrid && !restore) setState(_resetLoadingState);
    if (restore) _loadingMore = false;

    if (_actressMode) {
      await _loadActresses(cancel);
      return;
    }
    final strings = ref.read(stringsProvider);

    try {
      final resp = await _fetchVideoPage(1, cancel, anchor: anchor?.path);
      if (!_ownsLoad(cancel)) return;
      if (resp['success'] != true) {
        setState(() {
          _resetLoadingState();
          _loading = false;
          _error = (resp['error'] ?? strings.loadLibraryFailed).toString();
        });
        return;
      }
      final parsed = VideosPageResponse.fromJson(resp);
      final before = _videos;
      final fresh = parsed.videos;
      var page = parsed.page;
      if (anchor != null) {
        final hint = (resp['anchor_index'] as num?)?.toInt() ?? -1;
        final target = min(parsed.total - 1, (hint < 0 ? oldIndex : hint) + _perPage ~/ 2);
        // Keep the visible page and its prefix so scrolling back stays seamless.
        while (fresh.length <= target && page < parsed.totalPages) {
          final next = await _fetchVideoPage(page + 1, cancel);
          if (!_ownsLoad(cancel)) return;
          final part = VideosPageResponse.fromJson(next);
          if (next['success'] != true || part.page <= page || part.videos.isEmpty) break;
          fresh.addAll(_newCards(fresh, part.videos));
          page = part.page;
        }
      }
      if (resp['media_status'] is Map) {
        _media.value = LibraryReadStatus.fromJson(resp['media_status']);
        _scheduleMedia(500);
      }
      if (keepGrid && _gridScroll.hasClients) _gridScroll.jumpTo(0);
      setState(() {
        _filtering = false;
        _videos = fresh;
        _total = parsed.total;
        _page = page;
        _totalPages = parsed.totalPages;
        _loading = false;
      });
      if (anchor != null && fresh.isNotEmpty) {
        final index = restoreCardIndex(before, oldIndex, fresh);
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!_ownsLoad(cancel) || !_gridScroll.hasClients) return;
          final pos = _gridScroll.position;
          if (pos.isScrollingNotifier.value) return;
          final target = (index ~/ _columns) * _rowExtent + offset;
          _gridScroll.jumpTo(target.clamp(0.0, pos.maxScrollExtent));
        });
      }
    } catch (e) {
      if (!_ownsLoad(cancel)) return;
      debugPrint('Showcase _loadData error: $e');
      if (restore) {
        _toast(strings.loadLibraryFailed);
        return;
      }
      setState(() {
        _resetLoadingState();
        _loading = false;
        _error = e.toString();
      });
    }
  }

  Future<void> _loadMore() {
    final pending = _pendingMore;
    if (pending != null) return pending;
    final cancel = _loadCancel;
    if (cancel == null || _loading || _filtering || _actressMode || _page >= _totalPages) {
      return Future.value();
    }
    return _pendingMore = _requestMore(_page + 1, cancel);
  }

  List<VideoItem> _newCards(List<VideoItem> current, List<VideoItem> page) {
    // A background read can change a card's leading version between pages.
    final seen = <String>{};
    bool unique(VideoItem item) {
      if (seen.contains(item.path)) return false;
      for (final version in [item, ...item.otherVersions]) {
        seen.add(version.path);
        seen.addAll(version.partPaths);
      }
      return true;
    }
    for (final item in current) {
      unique(item);
    }
    return page.where(unique).toList();
  }

  Future<void> _requestMore(int page, CancelToken cancel) async {
    setState(() => _loadingMore = true);
    try {
      final resp = await _fetchVideoPage(page, cancel);
      if (!_ownsLoad(cancel)) return;
      if (resp['success'] == true) {
        final parsed = VideosPageResponse.fromJson(resp);
        final appended = _newCards(_videos, parsed.videos);
        setState(() {
          _videos = [..._videos, ...appended];
          _page = parsed.page;
          _totalPages = parsed.totalPages;
          _total = parsed.total;
        });
      }
    } catch (e) {
      if (!_ownsLoad(cancel)) return;
      debugPrint('Showcase _loadMore error: $e');
      _toast(ref.read(stringsProvider).requestFailed('$e'));
    } finally {
      if (_ownsLoad(cancel)) {
        _pendingMore = null;
        setState(() => _loadingMore = false);
      }
    }
  }

  Future<void> _loadActresses(CancelToken cancel) async {
    final api = ref.read(apiClientProvider);
    try {
      final libFuture = api.getJson('/api/actresses/library', cancelToken: cancel);
      final favFuture = api.getJson('/api/actresses', cancelToken: cancel).catchError((Object e) {
        if (_ownsLoad(cancel)) debugPrint('fetch /api/actresses error: $e');
        return <String, dynamic>{};
      });
      final libResp = await libFuture;
      final favResp = await favFuture;
      if (!_ownsLoad(cancel)) return;

      final favByName = <String, ActressProfile>{};
      final favList = (favResp['actresses'] as List?) ?? const [];
      for (final raw in favList.whereType<Map>()) {
        final p = ActressProfile.fromJson(Map<String, dynamic>.from(raw)).copyWith(isFavorite: true);
        if (p.name.isNotEmpty) {
          favByName[p.name] = p;
        }
      }

      final libList = (libResp['actresses'] as List?) ?? const [];
      final merged = <ActressProfile>[];
      final seenNames = <String>{};
      for (final raw in libList.whereType<Map>()) {
        final g = LibraryActressGroup.fromJson(Map<String, dynamic>.from(raw));
        final rich = favByName[g.primaryName];
        seenNames.add(g.primaryName);
        if (rich != null) {
          merged.add(rich.copyWith(
            videoCount: g.videoCount,
            aliases: g.aliases.isNotEmpty ? g.aliases : rich.aliases,
            photoUrl: g.photoUrl.isNotEmpty ? g.photoUrl : rich.photoUrl,
            isFavorite: true,
          ));
        } else {
          merged.add(ActressProfile(
            name: g.primaryName,
            aliases: g.aliases,
            birth: '',
            age: null,
            height: '',
            cup: '',
            bust: '',
            waist: '',
            hip: '',
            hometown: '',
            hobby: '',
            photoUrl: g.photoUrl,
            photoSource: '',
            autoFocal: '',
            cropMode: 'auto',
            isFavorite: g.isFavorite,
            videoCount: g.videoCount,
          ));
        }
      }

      // Include favorited actresses that currently have 0 library videos too
      for (final fav in favByName.values) {
        if (!seenNames.contains(fav.name)) {
          merged.add(fav);
        }
      }

      final query = _searchCtrl.text.trim().toLowerCase();
      final filtered = merged.where((a) => _matchesActress(a, query)).toList()
        ..sort(_compareActresses);
      setState(() {
        _actresses = filtered;
        _total = filtered.length;
        _loading = false;
      });
    } catch (e) {
      if (!_ownsLoad(cancel)) return;
      debugPrint('Showcase _loadActresses error: $e');
      setState(() {
        _loading = false;
        _error = e.toString();
      });
    }
  }

  Future<void> _toggleActressFavoriteInline(ActressProfile actress) async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    try {
      if (actress.isFavorite) {
        final ok = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: Text(strings.unfavoriteActress),
            content: Text(strings.confirmUnfavoriteActress),
            actions: [
              TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: Text(strings.cancel)),
              FilledButton(onPressed: () => Navigator.of(ctx).pop(true), child: Text(strings.confirm)),
            ],
          ),
        );
        if (ok != true) return;
        final resp = await api.deleteJson(
          '/api/actresses/${Uri.encodeComponent(actress.name)}',
          queryParameters: const {'keep_profile': true},
        );
        if (!mounted) return;
        if (resp['success'] == true) {
          _updateActressItem(actress.copyWith(isFavorite: false, grade: 0));
          _toast(strings.actressRemoved);
        }
      } else {
        final resp = await api.dio.post<dynamic>(
          '/api/actresses/favorite',
          data: {'name': actress.name},
        );
        final body = resp.data is Map
            ? Map<String, dynamic>.from(resp.data as Map)
            : const <String, dynamic>{};
        if (!mounted) return;
        if ((resp.statusCode == 200 || resp.statusCode == 409) && body['actress'] is Map) {
          final updated = ActressProfile.fromJson(
            Map<String, dynamic>.from(body['actress'] as Map),
            fallbackVideoCount: actress.videoCount,
          ).copyWith(isFavorite: true);
          _updateActressItem(updated);
          _toast(resp.statusCode == 409 ? strings.actressAlreadyExists : strings.actressAdded);
        } else if (body['success'] == true) {
          _updateActressItem(actress.copyWith(isFavorite: true));
          _toast(strings.actressAdded);
        } else {
          _toast((body['message'] ?? body['error'] ?? strings.saveFailed).toString());
        }
      }
    } catch (e) {
      debugPrint('toggleActressFavoriteInline error: $e');
      _toast(strings.requestFailed('$e'));
    }
  }

  Future<void> _showAddActressDialog() async {
    final strings = ref.read(stringsProvider);
    final name = await showPromptTextDialog(
      context: context,
      title: strings.addFavoriteActress,
      hintText: strings.actressNameHint,
      cancelLabel: strings.cancel,
      confirmLabel: strings.add,
    );
    if (!mounted || name == null || name.trim().isEmpty) return;
    final api = ref.read(apiClientProvider);
    try {
      final resp = await api.dio.post<dynamic>(
        '/api/actresses/favorite',
        data: {'name': name.trim()},
      );
      final body = resp.data is Map
          ? Map<String, dynamic>.from(resp.data as Map)
          : const <String, dynamic>{};
      if (!mounted) return;
      if (resp.statusCode == 200 || resp.statusCode == 409) {
        _toast(resp.statusCode == 409 ? strings.actressAlreadyExists : strings.actressAdded);
        if (_actressMode) _loadData();
      } else {
        _toast((body['message'] ?? body['error'] ?? strings.saveFailed).toString());
      }
    } catch (e) {
      debugPrint('addActress error: $e');
      _toast(strings.requestFailed('$e'));
    }
  }

  bool _matchesActress(ActressProfile a, String query) {
    if (!a.isFavorite && (_favoritesOnly || a.videoCount == 0)) return false;
    if (_favoritesOnly && _tier.grade != 0) {
      final matchesGrade = switch (_tier.op) {
        'gte' => a.grade <= _tier.grade,
        'lte' => a.grade >= _tier.grade,
        _ => a.grade == _tier.grade,
      };
      if (!matchesGrade) return false;
    }
    return query.isEmpty ||
        a.name.toLowerCase().contains(query) ||
        a.aliases.any((al) => al.toLowerCase().contains(query));
  }

  static int _compareActresses(ActressProfile a, ActressProfile b) {
    if (a.isFavorite != b.isFavorite) return a.isFavorite ? -1 : 1;
    if (a.isFavorite) {
      final grade = a.grade.compareTo(b.grade);
      if (grade != 0) return grade;
    }
    final count = b.videoCount.compareTo(a.videoCount);
    if (count != 0) return count;
    final name = a.name.toLowerCase().compareTo(b.name.toLowerCase());
    return name != 0 ? name : a.name.compareTo(b.name);
  }

  void _updateActressItem(ActressProfile updated) {
    if (!mounted || !_actressMode) return;
    final index = _actresses.indexWhere((a) => a.name == updated.name);
    // Keep the library's alias-merged work count when a detail response
    // carries a count for only one spelling of the name.
    final item = index < 0 ? updated : updated.copyWith(videoCount: _actresses[index].videoCount);
    final visible = _matchesActress(item, _searchCtrl.text.trim().toLowerCase());
    if (!visible && index < 0) return;
    final copy = List<ActressProfile>.from(_actresses);
    if (index >= 0) copy.removeAt(index);
    if (visible) {
      final next = copy.indexWhere((other) => _compareActresses(item, other) < 0);
      copy.insert(next < 0 ? copy.length : next, item);
    }
    setState(() {
      _actresses = copy;
      _total = copy.length;
    });
  }

  void _openActressDetail(int index) {
    final snapshot = _actresses;
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ActressDetailPage(
          actresses: snapshot,
          initialIndex: index,
          onActressUpdated: _updateActressItem,
          onViewVideos: _showActressVideos,
        ),
      ),
    );
  }

  void _showActressVideos(String name) {
    if (ref.read(showcaseActressFilterProvider) == name) {
      if (_actressMode) {
        setState(() => _actressMode = false);
        _loadData();
      }
      return;
    }
    ref.read(showcaseActressFilterProvider.notifier).setActress(name);
  }

  Future<void> _openDetail(int index) async {
    final cancel = _loadCancel;
    final videos = _videos;
    final total = _total;
    final hasMore = _page < _totalPages;
    var browseChanged = false;
    var userTagsChanged = false;
    var detailClosed = false;
    final api = ref.read(apiClientProvider);
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => VideoDetailPage(
          videos: videos,
          initialIndex: index,
          totalVideos: total,
          loadMoreVideos: cancel == null || !hasMore
              ? null
              : () async {
                  if (browseChanged || !_ownsLoad(cancel)) return null;
                  await _loadMore();
                  if (browseChanged || !_ownsLoad(cancel)) return null;
                  return (videos: _videos, hasMore: _page < _totalPages);
                },
          onVideoUpdated: (updated) {
            if (!mounted || ref.read(apiClientProvider) != api) return;
            final idx = _videos.indexWhere((v) => v.containsPath(updated.path));
            final previous = idx == -1 ? null : _videos[idx];
            if (previous == null || (previous.path == updated.path &&
                !listEquals(previous.userTags, updated.userTags))) {
              if (detailClosed) {
                refresh();
                return;
              }
              userTagsChanged = true;
            }
            if (cancel != null && !_ownsLoad(cancel)) return;
            if ((_quality.isNotEmpty && previous?.path != updated.path) ||
                _searchCtrl.text.trim().isNotEmpty ||
                ref.read(showcaseTagFilterProvider) != null ||
                (_favoritesOnly && previous?.userRating != updated.userRating) ||
                (_sort == 'title' && previous?.title != updated.title)) {
              browseChanged = true;
            }
            if (idx != -1) {
              setState(() {
                final copy = List<VideoItem>.from(_videos);
                copy[idx] = updated;
                _videos = copy;
              });
            }
          },
          onVideoDeleted: (deletedPath) {
            if (!mounted || (cancel != null && !_ownsLoad(cancel))) return;
            browseChanged = true;
            if (_videos.any((v) => v.path == deletedPath)) {
              setState(() {
                _videos = _videos.where((v) => v.path != deletedPath).toList();
                _total = (_total - 1).clamp(0, _total);
              });
            }
          },
          onSelectActress: _showActressVideos,
          onSelectTag: (tag) {
            ref.read(showcaseTagFilterProvider.notifier).setTag(tag);
          },
          onSelectFilterText: (term) {
            _searchCtrl.text = term;
            setState(() => _actressMode = false);
            _loadData();
          },
        ),
      ),
    );
    detailClosed = true;
    if (userTagsChanged) {
      refresh();
    } else if (browseChanged && mounted && (cancel == null || _ownsLoad(cancel))) {
      _refreshLibrary();
    }
  }

  void _showSortSheet(AppStrings strings) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) {
        final sorts = [
          ('date', strings.sortDate),
          ('mdate', strings.sortAdded),
          ('num', strings.sortNumber),
          ('title', strings.sortTitle),
          ('actor', strings.sortActor),
          ('maker', strings.sortMaker),
          ('size', strings.sortSize),
          ('random', strings.sortRandom),
        ];
        final maxSheetHeight = MediaQuery.sizeOf(ctx).height * 0.85;
        return ConstrainedBox(
          constraints: BoxConstraints(maxHeight: maxSheetHeight),
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(16, 16, 16, 16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        strings.sortAndDisplay,
                        style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                      ),
                    ),
                    const SizedBox(width: 12),
                    SegmentedButton<String>(
                      segments: [
                        ButtonSegment(value: 'desc', label: Text(strings.sortDesc)),
                        ButtonSegment(value: 'asc', label: Text(strings.sortAsc)),
                      ],
                      selected: {_order},
                      onSelectionChanged: (values) {
                        setState(() {
                          _order = values.first;
                          _page = 1;
                        });
                        _saveBrowse();
                        Navigator.of(ctx).pop();
                        _loadData();
                      },
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: sorts.map((s) {
                    return ChoiceChip(
                      label: Text(s.$2),
                      selected: _sort == s.$1,
                      onSelected: (_) {
                        setState(() {
                          _sort = s.$1;
                          _randomSeed = _sort == 'random' ? Random().nextInt(1 << 31) : null;
                          _page = 1;
                        });
                        _saveBrowse();
                        Navigator.of(ctx).pop();
                        _loadData();
                      },
                    );
                  }).toList(),
                ),
                const SizedBox(height: 16),
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        strings.viewMode,
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                    ),
                    const SizedBox(width: 12),
                    SegmentedButton<bool>(
                      segments: [
                        ButtonSegment(value: false, label: Text(strings.viewGrid)),
                        ButtonSegment(value: true, label: Text(strings.viewList)),
                      ],
                      selected: {_listView},
                      onSelectionChanged: (values) {
                        setState(() => _listView = values.first);
                        _saveBrowse();
                        Navigator.of(ctx).pop();
                      },
                    ),
                  ],
                ),
                if (!_listView) ...[
                  const SizedBox(height: 16),
                  Text(
                    strings.columnsPerRow,
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    width: double.infinity,
                    child: SegmentedButton<int?>(
                      showSelectedIcon: false,
                      segments: [
                        ButtonSegment(value: null, label: Text(strings.autoLabel)),
                        ButtonSegment(value: 2, label: Text(strings.columnsCount(2))),
                        ButtonSegment(value: 3, label: Text(strings.columnsCount(3))),
                        ButtonSegment(value: 4, label: Text(strings.columnsCount(4))),
                      ],
                      selected: {_columnOverride},
                      onSelectionChanged: (values) {
                        setState(() => _columnOverride = values.first);
                        _saveBrowse();
                        Navigator.of(ctx).pop();
                      },
                    ),
                  ),
                ],
              ],
            ),
          ),
        );
      },
    );
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  @override
  Widget build(BuildContext context) {
    final api = ref.watch(apiClientProvider);
    final strings = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    final toolbarStyle = searchToolbarStyle(context);
    final actressFilter = ref.watch(showcaseActressFilterProvider);
    final tagFilter = ref.watch(showcaseTagFilterProvider);

    ref.listen<String?>(showcaseActressFilterProvider, _onFilterChanged);
    ref.listen<String?>(showcaseTagFilterProvider, _onFilterChanged);
    ref.listen<String?>(showcaseSearchTextFilterProvider, (prev, next) {
      if (next != null && next.isNotEmpty && next != prev) {
        _searchCtrl.text = next;
        _actressMode = false;
        Future.microtask(() {
          if (mounted) ref.read(showcaseSearchTextFilterProvider.notifier).setText(null);
        });
        _scheduleLoad(Duration.zero);
      }
    });
    ref.listen(libraryRevisionProvider, (_, _) => _refreshLibrary());

    return Scaffold(
      body: SafeArea(
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
              child: Row(
                children: [
                  Expanded(
                    child: ValueListenableBuilder(
                      valueListenable: _searchCtrl,
                      builder: (context, value, _) => TextField(
                        controller: _searchCtrl,
                        decoration: InputDecoration(
                          hintText: strings.searchLibraryHint,
                          prefixIcon: const Icon(Icons.search_rounded, size: 20),
                          suffixIcon: value.text.isEmpty
                              ? null
                              : IconButton(
                                  icon: const Icon(Icons.clear_rounded, size: 18),
                                  onPressed: () {
                                    _searchCtrl.clear();
                                    _loadData();
                                  },
                                ),
                        ),
                        onChanged: (_) => _scheduleLoad(const Duration(milliseconds: 280)),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  if (!_actressMode)
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: ValueListenableBuilder<LibraryReadStatus>(
                        valueListenable: _media,
                        builder: (_, status, _) => IconButton.filledTonal(
                          style: toolbarStyle,
                          tooltip: strings.qualityFilter,
                          onPressed: () => _chooseQuality(strings),
                          icon: Stack(alignment: Alignment.center, children: [
                            if (_quality.isEmpty)
                              const Icon(Icons.hd_outlined)
                            else
                              Text(_quality == 'unknown' ? '?' : _quality, style:
                                TextStyle(fontSize: 11, fontWeight: FontWeight.w800, color: palette.accent)),
                            if (status.pending > 0 && status.total > 0)
                              Positioned(bottom: 0, left: 1, right: 1,
                                child: LinearProgressIndicator(minHeight: 2,
                                  value: (status.total - status.pending) / status.total)),
                          ]),
                        ),
                      ),
                    )
                  else
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: IconButton.filledTonal(
                        style: toolbarStyle,
                        tooltip: strings.addFavoriteActress,
                        onPressed: _showAddActressDialog,
                        icon: const Icon(Icons.person_add_alt_1_rounded),
                      ),
                    ),
                  IconButton.filledTonal(
                    style: toolbarStyle,
                    tooltip: strings.sortAndDisplay,
                    onPressed: () => _showSortSheet(strings),
                    icon: const Icon(Icons.tune_rounded),
                  ),
                ],
              ),
            ),

            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
              child: Row(
                children: [
                  FilterChip(
                    showCheckmark: false,
                    avatar: const Icon(Icons.grid_view_rounded, size: 16),
                    label: Text('${strings.allVideos} ($_total)'),
                    selected: !_actressMode && !_favoritesOnly && _quality.isEmpty && actressFilter == null && tagFilter == null,
                    onSelected: (_) {
                      final hasFilters = ref.read(showcaseActressFilterProvider) != null ||
                          ref.read(showcaseTagFilterProvider) != null;
                      setState(() {
                        _actressMode = false;
                        _favoritesOnly = false;
                        _tier = (grade: 0, op: 'eq');
                        _quality = '';
                      });
                      _saveBrowse();
                      ref.read(showcaseActressFilterProvider.notifier).setActress(null);
                      ref.read(showcaseTagFilterProvider.notifier).setTag(null);
                      if (!hasFilters) _loadData();
                    },
                  ),
                  const SizedBox(width: 8),
                  FilterChip(
                    showCheckmark: false,
                    avatar: Icon(
                      _favoritesOnly ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                      size: 16,
                    ),
                    label: Text(gradeLabel(strings, _tier)),
                    deleteIcon: const Icon(Icons.expand_more_rounded, size: 18),
                    deleteButtonTooltipMessage: strings.gradeFilter,
                    onDeleted: _chooseGradeFilter,
                    selected: _favoritesOnly,
                    onSelected: (v) {
                      setState(() {
                        _favoritesOnly = v;
                        _tier = (grade: 0, op: 'eq');
                        _page = 1;
                      });
                      _saveBrowse();
                      _loadData();
                    },
                  ),
                  const SizedBox(width: 8),
                  FilterChip(
                    showCheckmark: false,
                    avatar: const Icon(Icons.people_alt_outlined, size: 16),
                    label: Text(strings.actresses),
                    selected: _actressMode,
                    onSelected: (v) {
                      setState(() => _actressMode = v);
                      _saveBrowse();
                      _loadData();
                    },
                  ),
                  if (actressFilter != null && actressFilter.isNotEmpty) ...[
                    const SizedBox(width: 8),
                    InputChip(
                      label: Text(actressFilter),
                      selected: true,
                      onDeleted: () {
                        ref.read(showcaseActressFilterProvider.notifier).setActress(null);
                      },
                    ),
                  ],
                  if (tagFilter != null && tagFilter.isNotEmpty) ...[
                    const SizedBox(width: 8),
                    InputChip(
                      avatar: const Icon(Icons.label_outline_rounded, size: 15),
                      label: Text(tagFilter),
                      selected: true,
                      onDeleted: () {
                        ref.read(showcaseTagFilterProvider.notifier).setTag(null);
                      },
                    ),
                  ],
                ],
              ),
            ),

            if (!_loading && !_filtering && !_actressMode && !_favoritesOnly && _quality.isEmpty &&
                actressFilter == null && tagFilter == null &&
                _searchCtrl.text.trim().isEmpty)
              Consumer(builder: (context, ref, _) {
                if (ref.watch(activeTabProvider) != 0 || ModalRoute.isCurrentOf(context) != true) {
                  return const SizedBox.shrink();
                }
                return ContinueWatchingTile(key: ValueKey((api, _loadCancel)), api: api);
              }),
            Expanded(
              child: LayoutBuilder(
                builder: (_, constraints) {
                  final columns = _columnOverride ?? defaultGridColumns(constraints.maxWidth);
                  _columns = _listView ? 1 : columns;
                  _listHeight = max(96.0, MediaQuery.textScalerOf(context).scale(44) + 52);
                  _rowExtent = _listView ? _listHeight + 8 :
                      max(1.0, (constraints.maxWidth - 20 - (columns - 1) * 8) /
                          columns / (columns >= 4 ? 0.68 : 0.72) + 8);
                  final itemWidthPx = libraryThumbnailWidth(
                    constraints.maxWidth,
                    MediaQuery.devicePixelRatioOf(context),
                    columns: columns,
                  );
                  return Stack(
                    fit: StackFit.expand,
                    children: [
                      AbsorbPointer(
                        absorbing: _filtering,
                        child: RefreshIndicator(
                          onRefresh: _refreshLibrary,
                          child: _loading
                              ? const Center(child: CircularProgressIndicator())
                              : _error != null
                                  ? ListView(
                                      children: [
                                        Padding(
                                          padding: const EdgeInsets.all(32),
                                          child: Column(
                                            children: [
                                              Text(_error!, style: TextStyle(color: palette.danger)),
                                              const SizedBox(height: 12),
                                              FilledButton(onPressed: _loadData, child: Text(strings.retry)),
                                            ],
                                          ),
                                        ),
                                      ],
                                    )
                                  : (_actressMode
                                      ? _buildActressGrid(api, palette, strings, columns, itemWidthPx)
                                      : _buildVideoView(api, palette, strings, columns, itemWidthPx)),
                        ),
                      ),
                      if (_filtering)
                        const Align(
                          alignment: Alignment.topCenter,
                          child: LinearProgressIndicator(minHeight: 2),
                        ),
                    ],
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildVideoView(
    ApiClient api,
    OpenAverPalette palette,
    AppStrings strings,
    int columns,
    int decodeWidth,
  ) {
    if (_videos.isEmpty) {
      return ListView(
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 72, horizontal: 24),
            child: Column(
              children: [
                Icon(Icons.video_library_outlined, size: 48, color: palette.accent),
                const SizedBox(height: 12),
                Text(strings.emptyVideos, style: TextStyle(color: palette.textMuted)),
              ],
            ),
          ),
        ],
      );
    }

    if (_listView) {
      return ListView.separated(
        controller: _gridScroll,
        padding: const EdgeInsets.fromLTRB(12, 6, 12, 24),
        itemCount: _videos.length + (_loadingMore || _page < _totalPages ? 1 : 0),
        separatorBuilder: (_, _) => const SizedBox(height: 8),
        itemBuilder: (_, index) {
          if (index >= _videos.length) {
            return Padding(
              padding: const EdgeInsets.symmetric(vertical: 16),
              child: Center(
                child: _loadingMore
                    ? const CircularProgressIndicator(strokeWidth: 2)
                    : Text(strings.loadingMore, style: TextStyle(color: palette.textMuted, fontSize: 12)),
              ),
            );
          }
          final v = _videos[index];
          return SizedBox(
            height: _listHeight,
            child: Card(
            child: ListTile(
              contentPadding: const EdgeInsets.all(8),
              leading: ClipRRect(
                borderRadius: BorderRadius.circular(8),
                child: SizedBox(
                  width: 96,
                  height: 64,
                  child: OpenAverNetworkImage(
                    api: api,
                    url: v.coverUrl,
                    alignment: v.focalAlignment,
                    targetDecodeWidth: 260,
                    errorIcon: Icons.movie_outlined,
                  ),
                ),
              ),
              title: Text(
                v.title.isNotEmpty ? v.title : v.number,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
              ),
              subtitle: Text(
                [
                  if (v.number.isNotEmpty) v.number,
                  if (v.media.known) v.media.tier,
                  if (v.otherVersions.isNotEmpty) '${v.otherVersions.length + 1}×',
                  if (v.actresses.isNotEmpty) v.actresses.take(2).join(', '),
                  if (v.releaseDate.isNotEmpty) v.releaseDate,
                ].join(' · '),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 11.5, color: palette.textMuted),
              ),
              trailing: v.isFavorite
                  ? Icon(Icons.favorite_rounded, color: gradeColor(v.userRating, light: Theme.of(context).brightness == Brightness.light), size: 18, semanticLabel: gradeName(strings, v.userRating))
                  : null,
              onTap: () => _openDetail(index),
            ),
            ),
          );
        },
      );
    }

    return CustomScrollView(
      controller: _gridScroll,
      slivers: [
        SliverPadding(
          padding: const EdgeInsets.fromLTRB(10, 6, 10, 10),
          sliver: SliverGrid(
            gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: columns,
              mainAxisSpacing: 8,
              crossAxisSpacing: 8,
              childAspectRatio: columns >= 4 ? 0.68 : 0.72,
            ),
            delegate: SliverChildBuilderDelegate(
              (_, index) {
                final v = _videos[index];
                return GestureDetector(
                  onTap: () => _openDetail(index),
                  // Use one rounded rectangle for the whole tile. Avoid a
                  // general ClipPath and border painter on every scroll frame.
                  child: ClipRRect(
                    borderRadius: const BorderRadius.all(Radius.circular(10)),
                    clipBehavior: Clip.hardEdge,
                    child: ColoredBox(
                      color: palette.surface,
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Expanded(
                            child: Stack(
                              fit: StackFit.expand,
                              children: [
                                OpenAverNetworkImage(
                                  api: api,
                                  url: v.coverUrl,
                                  alignment: v.focalAlignment,
                                  targetDecodeWidth: decodeWidth,
                                  errorIcon: Icons.movie_outlined,
                                ),
                                if (v.isFavorite)
                                  Positioned(
                                    top: 5,
                                    right: 5,
                                    child: Container(
                                      padding: const EdgeInsets.all(3),
                                      decoration: const BoxDecoration(
                                        color: Colors.black87,
                                        shape: BoxShape.circle,
                                      ),
                                      child: Icon(Icons.favorite_rounded, size: 15, color: gradeColor(v.userRating), semanticLabel: gradeName(strings, v.userRating)),
                                    ),
                                  ),
                                if (v.media.known || v.otherVersions.isNotEmpty)
                                  Positioned(
                                    top: 5, left: 5,
                                    child: DecoratedBox(
                                      decoration: BoxDecoration(color: Colors.black87,
                                          borderRadius: BorderRadius.circular(5)),
                                      child: Padding(
                                        padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
                                        child: Text([
                                          if (v.media.known) v.media.tier,
                                          if (v.otherVersions.isNotEmpty) '${v.otherVersions.length+1}×',
                                        ].join(' · '), style: const TextStyle(
                                            fontSize: 10, color: Colors.white, fontWeight: FontWeight.w700)),
                                      ),
                                    ),
                                  ),
                                if (v.isMultipart)
                                  Positioned(
                                    left: 5,
                                    bottom: 5,
                                    child: Container(
                                      padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 2),
                                      decoration: BoxDecoration(
                                        color: Colors.black87,
                                        borderRadius: BorderRadius.circular(5),
                                      ),
                                      child: Text(
                                        '${v.partPaths.length}P',
                                        style: const TextStyle(color: Colors.white, fontSize: 10, fontWeight: FontWeight.w700),
                                      ),
                                    ),
                                  ),
                              ],
                            ),
                          ),
                          Padding(
                            padding: const EdgeInsets.fromLTRB(6, 5, 6, 6),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                if (v.number.isNotEmpty)
                                  Text(
                                    v.number,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.w700,
                                      color: palette.accent,
                                    ),
                                  ),
                                Text(
                                  v.title.isNotEmpty ? v.title : v.number,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(fontSize: 11, color: palette.textPrimary),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                );
              },
              childCount: _videos.length,
            ),
          ),
        ),
        SliverToBoxAdapter(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 4, 12, 24),
            child: Center(
              child: _loadingMore
                  ? const Padding(
                      padding: EdgeInsets.all(8),
                      child: SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2)),
                    )
                  : (_page < _totalPages
                      ? OutlinedButton(onPressed: _loadMore, child: Text(strings.loadingMore))
                      : Text(
                          '${_videos.length} / $_total · ${strings.allLoaded}',
                          style: TextStyle(color: palette.textMuted, fontSize: 11.5),
                        )),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildActressGrid(
    ApiClient api,
    OpenAverPalette palette,
    AppStrings strings,
    int columns,
    int decodeWidth,
  ) {
    if (_actresses.isEmpty) {
      return ListView(
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 72, horizontal: 24),
            child: Center(
              child: Text(strings.emptyActresses, style: TextStyle(color: palette.textMuted)),
            ),
          ),
        ],
      );
    }

    return GridView.builder(
      padding: const EdgeInsets.fromLTRB(10, 6, 10, 20),
      gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
        crossAxisCount: columns,
        mainAxisSpacing: 8,
        crossAxisSpacing: 8,
        childAspectRatio: 0.78,
      ),
      itemCount: _actresses.length,
      itemBuilder: (_, index) {
        final a = _actresses[index];
        final photoUrl = a.photoUrl.isNotEmpty
            ? a.photoUrl
            : '/api/actresses/photo/${Uri.encodeComponent(a.name)}';
        return GestureDetector(
          onTap: () => _openActressDetail(index),
          child: Container(
            decoration: BoxDecoration(
              color: palette.surface,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: palette.stroke),
            ),
            clipBehavior: Clip.antiAlias,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Expanded(
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      OpenAverNetworkImage(
                        api: api,
                        url: photoUrl,
                        alignment: a.focalAlignment,
                        targetDecodeWidth: decodeWidth,
                        errorIcon: Icons.person_rounded,
                      ),
                      Positioned(
                        top: 4,
                        right: 4,
                        child: GestureDetector(
                          onTap: () => _toggleActressFavoriteInline(a),
                          child: Container(
                            padding: const EdgeInsets.all(4),
                            decoration: const BoxDecoration(
                              color: Colors.black87,
                              shape: BoxShape.circle,
                            ),
                            child: Icon(
                              a.isFavorite ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                              size: 15,
                              color: a.isFavorite ? gradeColor(a.grade) : palette.overVideo,
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.all(6),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        a.name,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: palette.textPrimary),
                      ),
                      Text(
                        strings.videosUnit(a.videoCount),
                        style: TextStyle(fontSize: 10.5, color: palette.textMuted),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}
