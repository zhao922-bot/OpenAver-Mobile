import 'dart:async';
import 'dart:convert';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/api_client.dart';
import '../../core/actor_source_strings.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/metadata_labels.dart';
import '../../core/file_edit_strings.dart';
import '../../core/models/video_item.dart';
import '../../core/native_bridge.dart';
import '../../core/ui_choices.dart';
import '../downloads/downloads.dart' show downloadsProvider;
import '../player/builtin_player_page.dart';
import '../scanner/metadata_source_sheet.dart';
import '../scanner/title_review.dart';
import '../shared/detail_cover.dart';
import '../shared/detail_layout.dart';
import '../shared/openaver_image.dart';
import '../shared/hidden_tags.dart';
import '../shared/frame_search.dart';
import '../shared/prompt_dialog.dart';
import '../shared/thumbnail_warmup.dart';
import 'sample_gallery_viewer.dart';
import 'library_media.dart';
import 'favorite_grade.dart';
import 'file_name_editor.dart';
import 'cast_editor.dart';

class DelayedDetailRefresh {
  DelayedDetailRefresh(this.isCurrent, this.refresh);
  final bool Function() isCurrent;
  final VoidCallback refresh;
  Timer? _timer;
  bool _started = false;

  void schedule() {
    if (_started || !isCurrent() || _timer != null) return;
    _timer = Timer(const Duration(milliseconds: 120), () {
      _timer = null;
      if (!isCurrent()) return;
      _started = true;
      refresh();
    });
  }

  void dispose() => _timer?.cancel();
}

class VideoDetailPage extends ConsumerStatefulWidget {
  const VideoDetailPage({
    super.key,
    required this.videos,
    required this.initialIndex,
    required this.onVideoUpdated,
    required this.onVideoDeleted,
    required this.onSelectActress,
    this.onSelectTag,
    this.onSelectFilterText,
    this.totalVideos,
    this.firstIndex = 0,
    this.loadPreviousVideos,
    this.loadMoreVideos,
  });

  final List<VideoItem> videos;
  final int initialIndex;
  final int? totalVideos;
  final int firstIndex;
  final Future<List<VideoItem>?> Function()? loadPreviousVideos;
  final Future<({List<VideoItem> videos, bool hasMore})?> Function()? loadMoreVideos;
  final ValueChanged<VideoItem> onVideoUpdated;
  final ValueChanged<String> onVideoDeleted;
  final ValueChanged<String> onSelectActress;
  final ValueChanged<String>? onSelectTag;
  final ValueChanged<String>? onSelectFilterText;

  @override
  ConsumerState<VideoDetailPage> createState() => _VideoDetailPageState();
}

class _VideoDetailPageState extends ConsumerState<VideoDetailPage>
    with WidgetsBindingObserver {
  late final PageController _pageController;
  late final ApiClient _api;
  late List<VideoItem> _videos;
  late int _currentIndex;
  late int _totalVideos;
  late bool _hasMoreVideos;
  bool _loadingMoreVideos = false;
  late int _firstIndex;
  bool _loadingPrevious = false;
  int? _waitingPage;
  Timer? _coverTimer;
  VoidCallback? _releaseCover;
  int _direction = 1;
  bool _lowMemory = false;
  final _translationNotices = <String, Set<String>>{};

  @override
  void initState() {
    super.initState();
    _api = ref.read(apiClientProvider);
    _videos = List<VideoItem>.from(widget.videos);
    _firstIndex = widget.firstIndex;
    _currentIndex = widget.initialIndex.clamp(
      0,
      _videos.isEmpty ? 0 : _videos.length - 1,
    );
    WidgetsBinding.instance.addObserver(this);
    _pageController = PageController(
      initialPage: _firstIndex + _currentIndex,
      onAttach: (position) => position.isScrollingNotifier.addListener(_scheduleCover),
      onDetach: (position) => position.isScrollingNotifier.removeListener(_scheduleCover),
    );
    _totalVideos = widget.totalVideos ?? _videos.length;
    _hasMoreVideos = widget.loadMoreVideos != null;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _scheduleCover();
      _prefetchVideos();
    });
  }

  @override
  void didHaveMemoryPressure() {
    _lowMemory = true;
    _stopCover();
  }

  void _stopCover() {
    _coverTimer?.cancel();
    _releaseCover?.call();
    _releaseCover = null;
  }

  // A new gesture cancels queued work. A cover already being decoded is
  // shared with the page that may now be on screen.
  void _scheduleCover() {
    _coverTimer?.cancel();
    final next = _currentIndex + _direction;
    if (_lowMemory || !_pageController.hasClients ||
        _pageController.position.isScrollingNotifier.value ||
        next < 0 || next >= _videos.length ||
        _videos[next].coverFullUrl.isEmpty) {
      return;
    }
    // Start reading native transfer state before the quiet interval.
    ref.read(downloadsProvider);
    _coverTimer = Timer(const Duration(milliseconds: 300), () {
      if (!mounted || ModalRoute.of(context)?.isCurrent != true ||
          ref.read(apiClientProvider) != _api ||
          ref.read(downloadsProvider).any((job) => job.active) ||
          next != _currentIndex + _direction || next >= _videos.length) {
        return;
      }
      _releaseCover = precacheLibraryCover(
        context, ref.read(thumbnailWarmupProvider), _videos[next].coverFullUrl,
      ) ?? _releaseCover;
    });
  }

  Future<void> _prefetchPrevious() async {
    if (_loadingPrevious || _firstIndex == 0 || widget.loadPreviousVideos == null) return;
    _loadingPrevious = true;
    try {
      final previous = await widget.loadPreviousVideos!();
      if (!mounted || _videos.isEmpty) return;
      if (previous == null || previous.isEmpty) {
        if (_waitingPage != null && _pageController.hasClients) {
          _waitingPage = null;
          _pageController.jumpToPage(_firstIndex);
        }
        return;
      }
      final seen = _videos.map((v) => v.path).toSet();
      final earlier = previous.where((v) => seen.add(v.path)).take(_firstIndex).toList();
      setState(() {
        _firstIndex -= earlier.length;
        _videos.insertAll(0, earlier);
        _currentIndex += earlier.length;
        final page = _waitingPage;
        if (page != null && page >= _firstIndex) {
          _currentIndex = page - _firstIndex;
          _waitingPage = null;
        }
      });
      _scheduleCover();
    } finally {
      _loadingPrevious = false;
    }
  }

  Future<void> _prefetchVideos() async {
    if (mounted && _currentIndex < 4 && _firstIndex > 0) unawaited(_prefetchPrevious());
    if (!mounted || !_hasMoreVideos || _loadingMoreVideos ||
        _currentIndex < _videos.length - 3) {
      return;
    }
    _loadingMoreVideos = true;
    try {
      final result = await widget.loadMoreVideos!();
      if (!mounted) return;
      if (result == null) {
        _hasMoreVideos = false;
        return;
      }
      setState(() {
        final seen = _videos.map((video) => video.path).toSet();
        _videos.addAll(result.videos.where((video) => seen.add(video.path)));
        _hasMoreVideos = result.hasMore;
      });
      _scheduleCover();
    } finally {
      _loadingMoreVideos = false;
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _stopCover();
    _pageController.dispose();
    super.dispose();
  }

  void _removeVideo(String path) {
    if (!mounted) return;
    final removedIndex = _videos.indexWhere((video) => video.path == path);
    if (removedIndex == -1) return;
    final alternatives = _videos[removedIndex].otherVersions;
    if (alternatives.isNotEmpty) {
      final next = alternatives.first.copyWith(otherVersions: alternatives.skip(1).toList());
      setState(() => _videos[removedIndex] = next);
      widget.onVideoUpdated(next);
      return;
    }
    final previousIndex = _currentIndex;
    final currentPath = _videos[previousIndex].path;
    setState(() {
      _videos.removeAt(removedIndex);
      _totalVideos--;
      if (_videos.isNotEmpty) {
        final currentIndex = _videos.indexWhere((video) => video.path == currentPath);
        _currentIndex = currentIndex == -1
            ? previousIndex.clamp(0, _videos.length - 1)
            : currentIndex;
      }
    });

    _stopCover();
    _scheduleCover();
    if (_videos.isEmpty) {
      final route = ModalRoute.of(context);
      if (route == null || !route.isActive || route.isFirst) return;
      final navigator = route.navigator!;
      if (route.isCurrent) {
        navigator.pop();
      } else {
        navigator.removeRoute(route);
      }
    } else if (_currentIndex != previousIndex && _pageController.hasClients) {
      _pageController.jumpToPage(_firstIndex + _currentIndex);
    }
  }

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    if (_videos.isEmpty) {
      return Scaffold(appBar: AppBar(), body: const SizedBox.shrink());
    }

    final current = _videos[_currentIndex];
    final notifyUpdated = widget.onVideoUpdated;
    final notifyDeleted = widget.onVideoDeleted;
    return Scaffold(
      backgroundColor: palette.canvas,
      appBar: AppBar(
        title: Text(
          current.number.isNotEmpty ? current.number : current.title,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        ),
        actions: [
          IconButton(
            tooltip: ref.watch(stringsProvider).frameTitle,
            icon: const Icon(Icons.image_search_rounded),
            onPressed: () => findByFrame(context, ref.read(apiClientProvider),
                ref.read(stringsProvider), current.playbackPaths),
          ),
          Padding(
            padding: const EdgeInsets.only(right: 12),
            child: Center(
              child: Text(
                '${_firstIndex + _currentIndex + 1} / $_totalVideos',
                style: TextStyle(color: palette.textMuted, fontSize: 12),
              ),
            ),
          ),
        ],
      ),
      body: PageView.builder(
        controller: _pageController,
        itemCount: _firstIndex + _videos.length,
        findChildIndexCallback: (key) {
          if (key is! ValueKey<String>) return null;
          final index = _videos.indexWhere((video) => video.path == key.value);
          return index == -1 ? null : _firstIndex + index;
        },
        onPageChanged: (page) {
          final index = page - _firstIndex;
          if (index < 0) {
            _waitingPage = page;
            unawaited(_prefetchPrevious());
            return;
          }
          _waitingPage = null;
          if (index >= _videos.length) return;
          final direction = (index - _currentIndex).sign;
          if (direction != 0 && direction != _direction) {
            _stopCover();
            _direction = direction;
          }
          setState(() => _currentIndex = index);
          final path = _videos[index].path;
          if (_translationNotices.containsKey(path)) {
            WidgetsBinding.instance.addPostFrameCallback((_) {
              if (!mounted || _videos.isEmpty || _videos[_currentIndex].path != path ||
                  ref.read(apiClientProvider) != _api) {
                return;
              }
              final notices = _translationNotices.remove(path);
              if (notices != null) {
                ScaffoldMessenger.of(context).showSnackBar(
                  SnackBar(content: Text(notices.join('\n'))),
                );
              }
            });
          }
          _scheduleCover();
          _prefetchVideos();
        },
        itemBuilder: (_, page) {
          final index = page - _firstIndex;
          if (index < 0) return const Center(child: CircularProgressIndicator());
          final item = _videos[index];
          return _VideoDetailBody(
            key: ValueKey(item.path),
            video: item,
            isCurrentVideo: () => mounted && _videos.isNotEmpty &&
                _videos[_currentIndex].path == item.path,
            readLatestVideo: () {
              if (!mounted || ref.read(apiClientProvider) != _api) return null;
              return _videos.where((video) => video.path == item.path).firstOrNull;
            },
            onDeferredNotice: (message) {
              (_translationNotices[item.path] ??= <String>{}).add(message);
            },
            onEdition: (edition) {
              if (!mounted || _currentIndex != index || _videos[index].path != item.path) return;
              final next = _videos[index].selectVersion(edition);
              if (next.path == item.path) return;
              setState(() => _videos[index] = next);
              notifyUpdated(next);
              _scheduleCover();
              unawaited(_rememberEdition(_api, next.path));
            },
            onUpdated: (updated) {
              if (!mounted) {
                notifyUpdated(updated);
                return;
              }
              final index = _videos.indexWhere((video) => video.path == updated.path);
              if (index == -1) return;
              final merged = _videos[index].refreshedWith(updated);
              setState(() => _videos[index] = merged);
              notifyUpdated(merged);
            },
            onDeleted: (deletedPath) {
              notifyDeleted(deletedPath);
              _removeVideo(deletedPath);
            },
            onSelectActress: (name) {
              Navigator.of(context).pop();
              widget.onSelectActress(name);
            },
            onSelectTag: (tag) {
              Navigator.of(context).pop();
              widget.onSelectTag?.call(tag);
            },
            onSelectFilterText: (term) {
              Navigator.of(context).pop();
              widget.onSelectFilterText?.call(term);
            },
          );
        },
      ),
    );
  }
}

Future<void> _rememberEdition(ApiClient api, String path) async {
  try {
    await api.postJson('/api/showcase/media-version', data: {'path': path});
  } catch (_) {
    // Selecting and playing a local file does not depend on saving a preference.
  }
}

class _VideoDetailBody extends ConsumerStatefulWidget {
  const _VideoDetailBody({
    super.key,
    required this.video,
    required this.isCurrentVideo,
    required this.readLatestVideo,
    required this.onDeferredNotice,
    required this.onEdition,
    required this.onUpdated,
    required this.onDeleted,
    required this.onSelectActress,
    required this.onSelectTag,
    required this.onSelectFilterText,
  });

  final VideoItem video;
  final bool Function() isCurrentVideo;
  final VideoItem? Function() readLatestVideo;
  final ValueChanged<String> onDeferredNotice;
  final ValueChanged<VideoItem> onEdition;
  final ValueChanged<VideoItem> onUpdated;
  final ValueChanged<String> onDeleted;
  final ValueChanged<String> onSelectActress;
  final ValueChanged<String> onSelectTag;
  final ValueChanged<String> onSelectFilterText;

  @override
  ConsumerState<_VideoDetailBody> createState() => _VideoDetailBodyState();
}

class _VideoDetailBodyState extends ConsumerState<_VideoDetailBody>
    with AutomaticKeepAliveClientMixin {
  bool _rescraping = false;
  List<TitleCandidate> _titleCandidates = [];
  bool _pickerOpen = false;
  String? _rescrapeStatus;
  int _plotRequest = 0;

  @override
  bool get wantKeepAlive =>
      _rescraping || _refetchingPlot || _savingFavorite || _savingUserTags ||
      _translatingTitle || _translatingPlot;

  // Dedicated ScrollController per video keeps sample scrolling reset to 0.0
  // on video transitions and prevents nested gesture leaks into the outer PageView.
  late final ScrollController _samplesScroll;

  bool _plotLoading = false;
  String? _plotText;
  String? _originalPlot;
  String? _plotError;
  bool _showOriginalPlot = false;
  bool _editingPlot = false;
  bool _savingPlot = false;
  bool _refetchingPlot = false;
  bool _translatingPlot = false;
  final TextEditingController _plotCtrl = TextEditingController();

  bool _editingTitle = false;
  VideoItem? _titleEditSource;
  bool _savingTitle = false;
  bool _translatingTitle = false;
  late final TextEditingController _titleCtrl;
  final _originalCtrl = TextEditingController();

  bool _fetchingSamples = false;
  bool _savingFavorite = false;
  bool _autoTagging = false;
  bool _savingUserTags = false;

  List<Map<String, dynamic>> _similar = const [];
  bool _similarLoading = false;
  final _detailRequests = CancelToken();
  late final DelayedDetailRefresh _extra;
  CancelToken? _similarLookup;

  @override
  void initState() {
    super.initState();
    _samplesScroll = ScrollController();
    _titleCtrl = TextEditingController(text: widget.video.title);
    // Metadata below the fold must not fight the cover and the page transition.
    _extra = DelayedDetailRefresh(() => mounted && widget.isCurrentVideo(), () {
      unawaited(_loadPlot());
      unawaited(_loadSimilar());
    })..schedule();
  }

  @override
  void didUpdateWidget(covariant _VideoDetailBody oldWidget) {
    super.didUpdateWidget(oldWidget);
    _extra.schedule();
    if (!_editingTitle && widget.video.title != oldWidget.video.title) {
      _titleCtrl.text = widget.video.title;
    }
  }

  @override
  void dispose() {
    _extra.dispose();
    _detailRequests.cancel();
    _similarLookup?.cancel();
    _samplesScroll.dispose();
    _plotCtrl.dispose();
    _titleCtrl.dispose();
    _originalCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadPlot() async {
    final request = ++_plotRequest;
    final api = ref.read(apiClientProvider);
    setState(() {
      _plotLoading = true;
      _plotError = null;
    });
    try {
      final resp = await api.getJson(
        '/api/showcase/video/plot',
        cancelToken: _detailRequests,
        queryParameters: {'file_path': widget.video.path},
      );
      if (!mounted || request != _plotRequest) return;
      if (resp['success'] == true) {
        setState(() {
          _plotText = (resp['plot'] as String?) ?? '';
          _originalPlot = (resp['original_plot'] as String?) ?? '';
          _plotCtrl.text = _plotText ?? '';
          _plotLoading = false;
        });
      } else {
        setState(() {
          _plotText = '';
          _plotError = (resp['message'] ?? resp['error'] ?? '').toString();
          _plotLoading = false;
        });
      }
    } catch (e) {
      if (_detailRequests.isCancelled) return;
      debugPrint('loadPlot error: ${e.runtimeType}');
      if (!mounted || request != _plotRequest) return;
      setState(() {
        _plotError = e.toString();
        _plotLoading = false;
      });
    }
  }

  Future<void> _loadSimilar() async {
    if (widget.video.number.isEmpty) return;
    final api = ref.read(apiClientProvider);
    setState(() => _similarLoading = true);
    try {
      final resp = await api.getJson(
        '/api/similar-covers/by-number/${Uri.encodeComponent(widget.video.number)}',
        queryParameters: {'limit': 12},
        cancelToken: _detailRequests,
      );
      if (!mounted) return;
      final list = (resp['results'] as List?) ?? const [];
      setState(() {
        _similar = list
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _similarLoading = false;
      });
    } catch (e) {
      if (_detailRequests.isCancelled) return;
      debugPrint('loadSimilar error: ${e.runtimeType}');
      if (!mounted) return;
      setState(() => _similarLoading = false);
    }
  }

  Future<void> _openSimilarVideo(Map<String, dynamic> sim) async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final path = (sim['path'] ?? '').toString();
    final number = (sim['number'] ?? '').toString().trim();
    final title = (sim['title'] ?? '').toString().trim();
    if (path.isEmpty && number.isEmpty && title.isEmpty) {
      _showToast(strings.videoNotInLibrary);
      return;
    }
    _similarLookup?.cancel();
    final cancel = CancelToken();
    _similarLookup = cancel;

    bool ownsLookup() => mounted && _similarLookup == cancel &&
        widget.isCurrentVideo() && ModalRoute.of(context)?.isCurrent == true;

    try {
      final resp = await api.dio.get<Map<String, dynamic>>(
        '/api/showcase/video/lookup',
        queryParameters: {
          'mobile_view': true,
          if (path.isNotEmpty) 'path': path,
          if (number.isNotEmpty) 'number': number,
          if (title.isNotEmpty) 'title': title,
        },
        cancelToken: cancel,
      );
      if (!mounted || !ownsLookup()) return;
      if (resp.statusCode == 404) {
        _showToast(strings.videoNotInLibrary);
        return;
      }
      final video = resp.data?['video'];
      if (resp.data?['success'] != true || video is! Map<String, dynamic>) {
        _showToast(strings.loadLibraryFailed);
        return;
      }
      final item = VideoItem.fromJson(video);
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => VideoDetailPage(
            videos: [item],
            initialIndex: 0,
            onVideoUpdated: widget.onUpdated,
            onVideoDeleted: widget.onDeleted,
            onSelectActress: widget.onSelectActress,
            onSelectTag: widget.onSelectTag,
            onSelectFilterText: widget.onSelectFilterText,
          ),
        ),
      );
    } catch (e) {
      if (!ownsLookup()) return;
      debugPrint('openSimilarVideo error: $e');
      _showToast(strings.requestFailed('$e'));
    } finally {
      if (_similarLookup == cancel) _similarLookup = null;
    }
  }

  Future<void> _toggleFavorite({bool editGrade = false}) async {
    final readLatest = widget.readLatestVideo;
    final video = readLatest();
    if (_savingFavorite || video == null) return;
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final nextGrade = await chooseVideoGrade(context, strings, video, editGrade: editGrade);
    if (nextGrade == null || !mounted || ref.read(apiClientProvider) != api ||
        !widget.isCurrentVideo() || readLatest()?.userRating != video.userRating) {
      return;
    }
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    final notifyUpdated = widget.onUpdated;
    final notifyDeleted = widget.onDeleted;
    final path = video.path;
    setState(() => _savingFavorite = true);
    updateKeepAlive();

    bool showFeedback() =>
        mounted && ref.read(apiClientProvider) == api &&
        widget.isCurrentVideo() && ModalRoute.of(context)?.isCurrent == true;

    try {
      final result = await saveVideoGrade(api, path, nextGrade);
      if (result.ok) {
        final latest = readLatest();
        if (latest == null) {
          refresh();
        } else {
          notifyUpdated(withVideoGrade(latest, nextGrade));
        }
        return;
      }
      if (result.missing && readLatest() != null) {
        final response = await api.dio.get<Map<String, dynamic>>(
          '/api/showcase/video',
          queryParameters: {'path': path, 'mobile_view': true},
        );
        final latest = readLatest();
        if (latest == null) return;
        if (response.statusCode == 404) {
          if (showFeedback()) _showToast(strings.videoNotInLibrary);
          notifyDeleted(path);
          return;
        }
        final row = response.data?['video'];
        if (response.data?['success'] == true && row is Map<String, dynamic> && row['path'] == path) {
          notifyUpdated(latest.copyWith(userRating: VideoItem.fromJson(row).userRating));
        }
      }
      if (showFeedback()) _showToast(result.error ?? strings.saveFailed);
    } catch (e) {
      debugPrint('toggleFavorite error: $e');
      if (showFeedback()) _showToast(strings.requestFailed('$e'));
    } finally {
      if (mounted) {
        setState(() => _savingFavorite = false);
        updateKeepAlive();
      }
    }
  }

  Future<void> _savePlot({String? customPlot, bool allowEmpty = true}) async {
    final strings = ref.read(stringsProvider);
    final text = (customPlot ?? _plotCtrl.text).trim();
    if (text.isEmpty) return;
    final api = ref.read(apiClientProvider);
    setState(() => _savingPlot = true);
    try {
      final resp = await api.postJson('/api/showcase/video/plot', data: {
        'file_path': widget.video.path,
        'plot': text,
        'allow_empty_existing': allowEmpty,
      });
      if (!mounted) return;
      if (resp['success'] == true) {
        setState(() {
          _plotText = (resp['plot'] as String?) ?? text;
          _originalPlot = (resp['original_plot'] as String?) ?? (_originalPlot ?? '');
          _plotError = null;
          _editingPlot = false;
          _showOriginalPlot = false;
        });
      } else {
        _showToast((resp['message'] ?? resp['error'] ?? strings.saveFailed).toString());
      }
    } catch (e) {
      debugPrint('savePlot error: $e');
      _showToast(strings.requestFailed('$e'));
    } finally {
      if (mounted) setState(() => _savingPlot = false);
    }
  }

  Future<void> _refetchPlot() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final video = widget.video;
    final notifyUpdated = widget.onUpdated;
    final settings = ref.read(uiChoicesProvider).read(ChoiceGroup.rescrape);
    setState(() => _refetchingPlot = true);
    updateKeepAlive();
    try {
      final resp = await api.postJson('/api/showcase/video/plot/refetch', data: {
        'file_path': video.path,
        'source': 'auto',
        'include_details': settings['excludeDetails'] != true,
      });
      if (mounted && ref.read(apiClientProvider) == api && widget.video.path == video.path) {
        _receiveTitleCandidates(resp['title_candidates'], video.path);
      }
      if (resp['success'] == true || (resp['details_filled'] as List?)?.isNotEmpty == true) {
        await _refreshRescrapedVideo(
          api: api, strings: strings, video: video, fields: const {}, notifyUpdated: notifyUpdated,
        );
      }
      if (!mounted || ref.read(apiClientProvider) != api || widget.video.path != video.path) return;
      if (resp['success'] == true) {
        final fetched = (resp['plot'] as String?) ?? '';
        setState(() {
          _plotText = fetched;
          _originalPlot = resp['original_plot'] as String? ?? '';
          _plotCtrl.text = fetched;
          _plotError = null;
          _showOriginalPlot = false;
          _editingPlot = false;
        });
        final sourceLabel = (resp['source_label'] ?? resp['source'] ?? '').toString();
        _showToast(strings.refetchPlotSuccess(sourceLabel));
      } else {
        _showToast((resp['message'] ?? resp['error'] ?? strings.refetchPlotEmpty).toString());
      }
    } catch (e) {
      debugPrint('refetchPlot error: $e');
      _showToast(strings.requestFailed('$e'));
    } finally {
      if (mounted) {
        setState(() => _refetchingPlot = false);
        updateKeepAlive();
      }
    }
  }

  void _translationNotice(String message) {
    if (!mounted || widget.readLatestVideo() == null) return;
    final number = widget.video.number.trim();
    final id = number.isEmpty ? widget.video.filename : number;
    final notice = id.isEmpty ? message : '$id · $message';
    if (widget.isCurrentVideo()) {
      _showToast(notice);
    } else {
      widget.onDeferredNotice(notice);
    }
  }

  Future<void> _translate({required bool isPlot}) async {
    final video = widget.readLatestVideo();
    if (video == null) return;
    if (isPlot
        ? _translatingPlot || _savingPlot || _editingPlot || _refetchingPlot
        : _translatingTitle || _savingTitle || _editingTitle) {
      return;
    }
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final displayed = isPlot ? (_plotText ?? '').trim() : video.title;
    final original = isPlot ? (_originalPlot ?? '') : video.originalTitle;
    // The view toggle only changes what is shown. Translate the saved source
    // and guard both stored values against concurrent edits when saving.
    final useOriginal = isPlot
        ? original.trim().isNotEmpty
        : video.hasDistinctOriginalTitle;
    final source = useOriginal ? original : displayed;
    if (source.trim().isEmpty) return;

    void busy(bool value) {
      setState(() {
        if (isPlot) {
          _translatingPlot = value;
        } else {
          _translatingTitle = value;
        }
      });
      // Only the original page owns the two-step translate + save operation.
      updateKeepAlive();
    }

    busy(true);
    try {
      final resp = await api.postJson('/api/translate', data: {
        'kind': isPlot ? 'plot' : 'title',
        'text': source,
        'mode': 'translate',
        'actors': video.actresses,
        'number': video.number,
        'force': true,
      });
      if (!mounted || ref.read(apiClientProvider) != api) return;
      final current = widget.readLatestVideo();
      if (current == null || current.path != video.path) return;
      final translated = (resp['result'] as String?)?.trim() ?? '';
      if (resp['skipped'] == true) {
        _translationNotice(strings.alreadyTargetLanguage);
        return;
      }
      if (resp['success'] != true || translated.isEmpty) {
        _translationNotice((resp['message'] ?? resp['error'] ?? strings.translateFailed).toString());
        return;
      }
      if (isPlot
          ? _plotText?.trim() != displayed || (_originalPlot ?? '') != original
          : current.title != displayed || current.originalTitle != original) {
        _translationNotice(strings.translationSourceChanged);
        return;
      }
      if (!isPlot) {
        if (translated == displayed.trim()) {
          if (widget.isCurrentVideo()) _showToast(strings.titleTranslationUnchanged);
          return;
        }
        await _saveTitle(translated, expected: video);
        return;
      }
      final saved = await api.postJson('/api/showcase/video/plot', data: {
        'file_path': video.path,
        'plot': translated,
        'original_plot': source,
        'expected_plot': displayed,
        'expected_original_plot': original,
      });
      if (!mounted || ref.read(apiClientProvider) != api ||
          widget.readLatestVideo()?.path != video.path) {
        return;
      }
      if (saved['success'] != true) {
        _translationNotice((saved['message'] ?? saved['error'] ?? strings.saveFailed).toString());
        return;
      }
      setState(() {
        ++_plotRequest;
        _plotLoading = false;
        _plotError = null;
        _plotText = (saved['plot'] as String?) ?? translated;
        _originalPlot = (saved['original_plot'] as String?) ?? source;
        _plotCtrl.text = _plotText!;
        _showOriginalPlot = false;
      });
    } catch (e) {
      debugPrint('translation error: ${e.runtimeType}');
      _translationNotice(strings.requestFailed('${e.runtimeType}'));
    } finally {
      if (mounted) busy(false);
    }
  }

  Future<void> _editCast() async {
    final path = widget.video.path;
    await Navigator.of(context).push<void>(MaterialPageRoute(
      builder: (_) => CastEditor(
        path: path,
        onCastChanged: (names) {
          if (!mounted || !widget.isCurrentVideo()) return;
          final current = widget.readLatestVideo();
          if (current == null || current.path != path) return;
          widget.onUpdated(current.copyWith(actresses: names));
        },
      ),
    ));
  }

  Future<void> _editFilename() async {
    if (!mounted || !widget.isCurrentVideo()) return;
    final video = widget.video;
    final result = await showModalBottomSheet<String>(
      context: context,
      builder: (_) => FileNameEditor(video: video),
      enableDrag: false,
      isDismissible: false,
      useSafeArea: true,
      isScrollControlled: true,
    );
    if (result == null || !mounted) return;
    _showToast(ref.read(stringsProvider).fileEdit(result));
    // Every path in this edition may have moved. Close the stale pager.
    if (widget.isCurrentVideo() && ModalRoute.isCurrentOf(context) == true &&
        Navigator.of(context).canPop()) {
      Navigator.of(context).pop();
    }
  }

  Future<void> _saveTitle(String newTitle, {String? original, VideoItem? expected}) async {
    final strings = ref.read(stringsProvider);
    final trimmed = newTitle.trim();
    if (trimmed.isEmpty || _savingTitle) return;
    final api = ref.read(apiClientProvider);
    final path = expected?.path ?? widget.video.path;
    final notice = original != null ? _showToast : _translationNotice;
    setState(() => _savingTitle = true);
    try {
      final resp = await api.postJson('/api/showcase/video/title', data: {
        'file_path': path,
        'title': trimmed,
        if (original != null) 'original_title': original.trim(),
        if (expected != null) ...{
          'expected_title': expected.title,
          'expected_original_title': expected.originalTitle,
        },
      });
      if (!mounted || widget.video.path != path || ref.read(apiClientProvider) != api) return;
      if (resp['success'] == true) {
        final latest = widget.readLatestVideo();
        if (latest == null || latest.path != path) return;
        final updated = latest.copyWith(
          title: (resp['title'] as String?) ?? trimmed,
          originalTitle: (resp['original_title'] as String?) ?? original?.trim() ?? latest.originalTitle,
          needsTranslate: resp['needs_translate'] == true,
          canTranslate: resp['can_translate'] == true,
          hasNfo: true,
        );
        ref.read(batchTitleReviewsProvider.notifier).discardPaths([path]);
        widget.onUpdated(updated);
        setState(() {
          _titleCtrl.text = updated.title;
          _titleCandidates.clear();
          _editingTitle = false;
        });
      } else {
        notice((resp['message'] ?? resp['error'] ?? strings.saveFailed).toString());
      }
    } catch (e) {
      debugPrint('saveTitle error: ${e.runtimeType}');
      if (mounted && ref.read(apiClientProvider) == api) {
        notice(strings.requestFailed('${e.runtimeType}'));
      }
    } finally {
      if (mounted) setState(() => _savingTitle = false);
    }
  }

  Future<void> _fetchSamples() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    setState(() => _fetchingSamples = true);
    try {
      final resp = await api.postJson('/api/scraper/fetch-samples', data: {
        'file_path': widget.video.path,
        'number': widget.video.number,
      });
      if (!mounted) return;
      if (resp['success'] == true) {
        final fresh = await api.getJson(
          '/api/showcase/video',
          queryParameters: {'path': widget.video.path, 'mobile_view': true},
        );
        if (!mounted || ref.read(apiClientProvider) != api) return;
        if (fresh['success'] == true && fresh['video'] is Map && fresh['video']['path'] == widget.video.path) {
          widget.onUpdated(VideoItem.fromJson(Map<String, dynamic>.from(fresh['video'])));
        }
        _showToast(strings.samplesFetched);
      } else {
        _showToast((resp['error'] ?? strings.saveFailed).toString());
      }
    } catch (e) {
      debugPrint('fetchSamples error: $e');
      _showToast(strings.requestFailed('$e'));
    } finally {
      if (mounted) setState(() => _fetchingSamples = false);
    }
  }

  Future<void> _openFocalEditor() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final savedFocal = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (_) => _FocalCropSheet(
        api: api,
        strings: strings,
        video: widget.video,
      ),
    );
    if (savedFocal != null && savedFocal.isNotEmpty && mounted) {
      widget.onUpdated(widget.video.copyWith(autoFocal: savedFocal, cropMode: 'manual'));
      _showToast(strings.focalSavedMsg);
    }
  }

  Future<void> _autoTagVideo() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    setState(() => _autoTagging = true);
    try {
      final resp = await api.postJson('/api/ai/tags/videos', data: {
        'file_path': widget.video.path,
      });
      if (!mounted) return;
      if (resp['success'] == true) {
        final fresh = await api.getJson(
          '/api/showcase/video',
          queryParameters: {'path': widget.video.path, 'mobile_view': true},
        );
        if (!mounted || ref.read(apiClientProvider) != api) return;
        if (fresh['success'] == true && fresh['video'] is Map && fresh['video']['path'] == widget.video.path) {
          widget.onUpdated(VideoItem.fromJson(Map<String, dynamic>.from(fresh['video'])));
        }
        final added = (resp['added'] as List?)?.map((e) => e.toString()).where((e) => e.isNotEmpty).toList() ?? const [];
        _showToast(added.isNotEmpty ? '${strings.saved}: ${added.join(', ')}' : strings.saved);
      } else {
        _showToast((resp['detail'] ?? resp['reason'] ?? resp['error'] ?? strings.saveFailed).toString());
      }
    } catch (e) {
      debugPrint('autoTagVideo error: $e');
      _showToast(strings.requestFailed('$e'));
    } finally {
      if (mounted) setState(() => _autoTagging = false);
    }
  }

  Future<void> _hideTag(String tag) async {
    final s = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(tag, maxLines: 3, overflow: TextOverflow.ellipsis),
        content: Text(s.tagMaskAbout),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: Text(s.cancel)),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: Text(s.hideTag)),
        ],
      ),
    );
    if (confirm != true || !mounted || ref.read(apiClientProvider) != api) return;
    try {
      await ref.read(tagMaskProvider.notifier).update(api, add: [tag]);
    } catch (_) {
      if (mounted) _showToast(s.saveFailed);
    }
  }

  Future<void> _addUserTag() async {
    final strings = ref.read(stringsProvider);
    final path = widget.video.path;
    final api = ref.read(apiClientProvider);
    final tag = await showPromptTextDialog(
      context: context,
      title: strings.addUserTagTitle,
      hintText: strings.tagNameHint,
      cancelLabel: strings.cancel,
      confirmLabel: strings.confirm,
    );
    if (!mounted || !widget.isCurrentVideo() || widget.video.path != path ||
        ref.read(apiClientProvider) != api || tag == null || tag.trim().isEmpty) {
      return;
    }
    await _changeUserTags(add: [tag.trim()]);
  }

  Future<void> _changeUserTags({List<String> add = const [], List<String> remove = const []}) async {
    final readLatest = widget.readLatestVideo;
    final video = readLatest();
    if (_savingUserTags || video == null) return;
    setState(() => _savingUserTags = true);
    updateKeepAlive();
    final path = video.path;
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final notifyUpdated = widget.onUpdated;
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    try {
      final resp = await api.postJson('/api/user-tags', data: {
        'file_path': path,
        'add': add,
        'remove': remove,
      });
      final committed = resp['success'] == true && resp['user_tags'] is List;
      final latest = readLatest();
      if (latest == null) {
        if (committed) refresh();
        return;
      }
      final showFeedback = mounted && widget.isCurrentVideo();
      if (committed) {
        notifyUpdated(
          latest.copyWith(
            userTags: (resp['user_tags'] as List).map((e) => e.toString()).toList(),
          ),
        );
        if (showFeedback) {
          final declared = (resp['nfo_number'] ?? '').toString();
          final mismatch = declared.isNotEmpty && video.number.isNotEmpty
              ? ' (${video.number} / $declared)'
              : '';
          _showToast(switch (resp['nfo_error']) {
            'shared_nfo' => strings.tagsSharedNfo,
            'nfo_number_conflict' => strings.tagsNfoConflict + mismatch,
            _ when resp['readonly_no_output'] == true => strings.tagsSavedReadOnlyNfo,
            _ when resp['nfo_write_blocked'] == true => strings.tagsSavedNfoWriteBlocked,
            _ when resp['nfo_updated'] == true => strings.tagsSavedToNfo,
            _ => strings.tagsSavedLocal,
          });
        }
      } else if (showFeedback) {
        _showToast(resp['code'] == 'tag_hidden' ? strings.tagAlreadyHidden :
            (resp['error'] ?? resp['detail'] ?? strings.saveFailed).toString());
      }
    } catch (e) {
      if (mounted && ref.read(apiClientProvider) == api && widget.isCurrentVideo()) {
        _showToast(strings.requestFailed('$e'));
      }
    } finally {
      if (mounted) {
        setState(() => _savingUserTags = false);
        updateKeepAlive();
      }
    }
  }

  Future<void> _openRescrapeDialog() async {
    if (_rescraping || _pickerOpen) return;
    final api = ref.read(apiClientProvider);
    final strings = ref.read(stringsProvider);
    final video = widget.video;
    final notifyUpdated = widget.onUpdated;
    _pickerOpen = true;
    SourceSelection? selected;
    try {
      selected = await showModalBottomSheet<SourceSelection>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (_) => MetadataSourceSheet(
          api: api,
          strings: strings,
          videoLabel: video.number.isNotEmpty
              ? video.number
              : video.title.isNotEmpty ? video.title : video.path,
        ),
      );
    } finally {
      _pickerOpen = false;
    }
    if (selected == null || selected.isEmpty || !mounted ||
        !widget.isCurrentVideo() || ref.read(apiClientProvider) != api) {
      return;
    }
    final sources = selected;
    setState(() {
      _rescraping = true;
      _rescrapeStatus = strings.requesting;
    });
    updateKeepAlive();
    final changed = <MetadataField>{};
    final failures = <String>{};
    String? summaryText;
    bool finished = false;
    bool streamError = false;
    void recordFailure(Map item) {
      final reason = item['error']?.toString();
      if (reason == null || reason.isEmpty) return;
      final field = MetadataField.values.asNameMap()[item['element']];
      final source = sources[field]?.label ?? item['source'];
      failures.add([
        if (field != null) field.label(strings),
        if (source is String && source.isNotEmpty && !reason.contains(source)) source,
        reason,
      ].join(' · '));
    }
    try {
      await for (final event in api.streamSse(
        '/api/gallery/rescrape-elements',
        method: 'POST',
        data: {'file_path': video.path, ...sources.request},
      )) {
        if (finished || streamError) continue;
        final data = event.data;
        if (data['file_path'] != null && data['file_path'] != video.path) continue;
        final field = MetadataField.values.asNameMap()[data['element']];
        if (event.type == 'result-item') {
          if (field != null && sources.containsKey(field) &&
              (data['success'] == true || data['partial'] == true)) {
            changed.add(field);
          }
          recordFailure(data);
        } else if (event.type == 'progress' && mounted && ref.read(apiClientProvider) == api) {
          final current = data['current'];
          final total = data['total'];
          final label = field == null
              ? [
                  data['message'] ?? data['number'],
                  if (current is num && total is num) '$current/$total',
                ].whereType<String>().join(' · ')
              : '${field.label(strings)} · ${sources[field]?.label ?? ''}';
          if (label.isNotEmpty) setState(() => _rescrapeStatus = label);
        } else if (event.type == 'error') {
          streamError = true;
          failures.add((data['error'] ?? data['message'] ?? strings.taskStreamInterrupted).toString());
          if (data['rejected'] == true) finished = true;
        } else if (event.type == 'done' && data['summary'] is Map) {
          final summary = data['summary'] as Map;
          final counts = summary['fields_filled'];
          if (counts is Map) {
            for (final field in sources.keys) {
              final count = counts[field.name];
              if (count is num && count > 0) changed.add(field);
            }
          }
          if (summary['failed_items'] case final List items) {
            for (final item in items.whereType<Map>()) {
              recordFailure(item);
            }
          }
          summaryText = strings.rescrapeSummary(changed.length,
              (summary['failed'] as num?)?.toInt() ?? failures.length,
              (summary['skipped'] as num?)?.toInt() ?? 0);
          if (summary.containsKey('title_candidates') && mounted &&
              api == ref.read(apiClientProvider) && widget.video.path == video.path) {
            _receiveTitleCandidates(summary['title_candidates'], video.path);
          }
          final details = summary['details_count'];
          if (details is int && details > 0) {
            changed.add(MetadataField.plot);
            summaryText = '$summaryText\n${strings.detailsFilled(details)}';
          }
          if (data['cancelled'] == true) failures.add(strings.taskCancelled);
          finished = true;
        }
      }
      if (!finished && !streamError) failures.add(strings.taskStreamInterrupted);
    } catch (e) {
      failures.add(strings.requestFailed('$e'));
    }
    // Confirmed writes stay attached to the original path even if its page closes.
    // A lost stream may have committed a field before its result reached us.
    if (changed.isNotEmpty || !finished) {
      try {
        await _refreshRescrapedVideo(
          api: api,
          strings: strings,
          video: video,
          fields: finished ? changed : sources.keys.toSet(),
          notifyUpdated: notifyUpdated,
        );
      } catch (e) {
        failures.add(strings.requestFailed('$e'));
      }
    }
    if (!mounted) return;
    setState(() {
      _rescraping = false;
      _rescrapeStatus = [?summaryText, ...failures].join('\n');
    });
    updateKeepAlive();
  }

  void _receiveTitleCandidates(Object? raw, String path) {
    final items = TitleCandidate.read(raw);
    if (items.isNotEmpty) {
      ref.read(batchTitleReviewsProvider.notifier).discardPaths([path]);
    }
    setState(() => _titleCandidates = items);
  }

  Future<void> _titlesSaved(Set<String> keys) async {
    if (!mounted) return;
    ref.read(batchTitleReviewsProvider.notifier).discardPaths([widget.video.path]);
    setState(() => _titleCandidates.removeWhere((item) => keys.contains(item.key)));
    final strings = ref.read(stringsProvider);
    try {
      await _refreshRescrapedVideo(
        api: ref.read(apiClientProvider),
        strings: strings,
        video: widget.video,
        fields: const {},
        notifyUpdated: widget.onUpdated,
      );
    } catch (_) {
      if (mounted) _showToast(strings.loadLibraryFailed);
    }
  }

  Future<void> _refreshRescrapedVideo({
    required ApiClient api,
    required AppStrings strings,
    required VideoItem video,
    required Set<MetadataField> fields,
    required ValueChanged<VideoItem> notifyUpdated,
  }) async {
    final response = await api.getJson(
      '/api/showcase/video',
      queryParameters: {'path': video.path, 'mobile_view': true},
    );
    final row = response['video'];
    if (response['success'] != true || row is! Map<String, dynamic> || row['path'] != video.path) {
      throw StateError((response['error'] ?? strings.loadLibraryFailed).toString());
    }
    final updated = VideoItem.fromJson(row);
    final images = <String>{
      if (fields.contains(MetadataField.cover)) ...[
        video.coverUrl, video.coverFullUrl, updated.coverUrl, updated.coverFullUrl,
      ],
      if (fields.contains(MetadataField.samples)) ...[
        ...video.sampleImages, ...updated.sampleImages,
      ],
    };
    await Future.wait(images.map((url) => OpenAverNetworkImage.evictUrl(api, url)));
    if (mounted && ref.read(apiClientProvider) != api) return;
    notifyUpdated(updated);
    if (mounted && fields.contains(MetadataField.plot)) await _loadPlot();
  }

  Future<void> _confirmDelete() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    final path = widget.video.path;
    final playlist = [...widget.video.playbackPaths];
    final filenames = playlist.map((p) {
      final segments = Uri.tryParse(p)?.pathSegments;
      return segments == null || segments.isEmpty ? p.split('/').last : segments.last;
    }).join('\n');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(strings.removeFromDb),
        scrollable: true,
        content: Text(widget.video.otherVersions.isEmpty && !widget.video.isMultipart
            ? strings.removeFromDbConfirm
            : '${strings.removeEdition}\n\n$filenames'),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: Text(strings.cancel)),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: Theme.of(ctx).colorScheme.error,
              foregroundColor: Theme.of(ctx).colorScheme.onError,
            ),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(strings.confirmRemove),
          ),
        ],
      ),
    );
    if (!mounted || !widget.isCurrentVideo() || ok != true ||
        widget.readLatestVideo() == null || ref.read(apiClientProvider) != api) {
      return;
    }
    final notifyDeleted = widget.onDeleted;
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    try {
      final resp = await api.deleteJson('/api/showcase/video', queryParameters: {
        'path': path, 'expected': jsonEncode(playlist),
      });
      if (resp['error'] == 'edition_changed') {
        if (mounted && ref.read(apiClientProvider) == api) _showToast(strings.editionChanged);
        refresh();
        return;
      }
      final isOk = resp['success'] == true ||
          (resp['success'] != false && resp['deleted'] is num && resp['deleted'] > 0);
      if (isOk) {
        if (mounted ? ref.read(apiClientProvider) == api : refresh()) notifyDeleted(path);
      } else if (mounted && ref.read(apiClientProvider) == api) {
        _showToast((resp['error'] ?? resp['detail'] ?? strings.taskFailed).toString());
      }
    } catch (e) {
      debugPrint('deleteVideo error: $e');
      if (mounted && ref.read(apiClientProvider) == api) _showToast(strings.requestFailed('$e'));
    }
  }

  void _openBuiltInPlayer(ApiClient api, {int partIndex = 0}) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => BuiltInPlayerPage(
          api: api,
          title: widget.video.title,
          partPaths: widget.video.playbackPaths,
          partTokens: widget.video.partTokens,
          initialPartIndex: partIndex,
        ),
      ),
    );
  }

  void _openExternalPlayer() {
    String? partsJson;
    if (widget.video.isMultipart) {
      final list = <Map<String, String>>[];
      for (var i = 0; i < widget.video.partPaths.length; i++) {
        final label = i < widget.video.partTokens.length ? widget.video.partTokens[i] : 'Part ${i + 1}';
        list.add({'path': widget.video.partPaths[i], 'label': label});
      }
      partsJson = jsonEncode(list);
    }
    NativeBridge.instance.openExternalPlayer(
      path: widget.video.playbackPaths.first,
      partsJson: partsJson,
    );
  }

  void _showToast(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(message), duration: const Duration(seconds: 2)),
    );
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final api = ref.watch(apiClientProvider);
    final strings = ref.watch(stringsProvider);
    final mask = ref.watch(tagMaskProvider);
    bool visible(String tag) => !mask.contains(tag.trim().toLowerCase());
    final palette = OpenAverPalette.of(context);
    final v = widget.video;
    final canEdit = widget.readLatestVideo() != null;
    final hasPlot = (_plotText ?? '').trim().isNotEmpty;
    final displayedPlot = _showOriginalPlot && (_originalPlot ?? '').isNotEmpty
        ? _originalPlot!
        : (_plotText ?? '');

    Widget tool(String label, IconData icon, VoidCallback? action,
        {bool busy = false, bool destructive = false, Key? key}) {
      final tint = action == null ? palette.textMuted
          : destructive ? palette.danger : palette.accent;
      return ActionChip(
        key: key,
        onPressed: action,
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 10),
        labelPadding: EdgeInsets.zero,
        label: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            if (busy)
              const SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2))
            else
              Icon(icon, size: 18, color: tint),
            const SizedBox(width: 7),
            Flexible(child: Text(label, textAlign: TextAlign.center,
              style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500,
                color: action == null ? palette.textMuted : palette.textPrimary),
            )),
          ],
        ),
      );
    }

    final mediaPane = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        GestureDetector(
          onTap: v.coverFullUrl.isEmpty
              ? null
              : () {
                  final gallery = [v.coverFullUrl, ...v.sampleImages];
                  Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => SampleGalleryViewer(
                        api: api,
                        imageUrls: gallery,
                        initialIndex: 0,
                        title: v.title,
                      ),
                    ),
                  );
                },
          child: ClipRRect(
            borderRadius: BorderRadius.circular(14),
            child: AspectRatio(
              aspectRatio: 16 / 10,
              child: Stack(
                fit: StackFit.expand,
                children: [
                  DetailCover(
                    api: api,
                    url: v.coverFullUrl.isNotEmpty ? v.coverFullUrl : v.coverUrl,
                    alignment: v.focalAlignment,
                    decodeWidth: detailCoverWidth(context, splitOnWide: true),
                    previews: libraryCoverPreviews(context, v.coverUrl),
                  ),
                  Positioned(
                    right: 10,
                    top: 10,
                    child: IconButton.filled(
                      style: IconButton.styleFrom(
                        backgroundColor: Colors.black87,
                        foregroundColor: palette.overVideo,
                      ),
                      icon: Icon(v.isFavorite ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                        color: v.isFavorite ? gradeColor(v.userRating) : null,
                        semanticLabel: v.isFavorite ? gradeName(strings, v.userRating) : strings.gradeChoose),
                      onPressed: canEdit && !_savingFavorite ? _toggleFavorite : null,
                      onLongPress: canEdit && !_savingFavorite && v.isFavorite
                          ? () => _toggleFavorite(editGrade: true) : null,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
        if (v.otherVersions.isNotEmpty) ...[
          const SizedBox(height: 10),
          EditionPicker(item: v, strings: strings, onSelected:
              canEdit && !_rescraping && !_savingFavorite && !_savingUserTags && !_editingTitle
              ? widget.onEdition : null),
        ],
        const SizedBox(height: 12),
        DetailActions(
          children: [
            FilledButton.icon(
              onPressed: () => _openBuiltInPlayer(api),
              icon: const Icon(Icons.play_arrow_rounded, size: 21),
              label: Text(strings.builtinPlayer, textAlign: TextAlign.center),
            ),
            OutlinedButton.icon(
              onPressed: _openExternalPlayer,
              icon: const Icon(Icons.open_in_new_rounded, size: 18),
              label: Text(strings.externalPlayer, textAlign: TextAlign.center),
            ),
          ],
        ),
        if (v.isMultipart) ...[
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: List.generate(v.partPaths.length, (idx) {
              final token = idx < v.partTokens.length && v.partTokens[idx].isNotEmpty
                  ? v.partTokens[idx].toUpperCase()
                  : 'CD${idx + 1}';
              return ActionChip(
                avatar: const Icon(Icons.play_circle_outline_rounded, size: 16),
                label: Text(token),
                onPressed: () => _openBuiltInPlayer(api, partIndex: idx),
              );
            }),
          ),
        ],
      ],
    );

    final detailsPane = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_editingTitle)
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                key: const Key('video-main-title'),
                controller: _titleCtrl,
                enabled: !_savingTitle,
                maxLines: 6,
                minLines: 1,
                decoration: InputDecoration(labelText: strings.fileEdit('display')),
              ),
              const SizedBox(height: 14),
              TextField(
                key: const Key('video-original-title'),
                controller: _originalCtrl,
                enabled: !_savingTitle,
                maxLines: 6,
                minLines: 1,
                decoration: InputDecoration(
                  labelText: strings.fileEdit('original'),
                  suffixIcon: IconButton(
                    tooltip: strings.clear,
                    onPressed: _savingTitle ? null : _originalCtrl.clear,
                    icon: const Icon(Icons.clear_rounded),
                  ),
                ),
              ),
              const SizedBox(height: 6),
              Text(strings.fileEdit('titleInfo'), style: TextStyle(fontSize: 12, color: palette.textMuted)),
              const SizedBox(height: 8),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  TextButton(
                    onPressed: _savingTitle ? null : () => setState(() => _editingTitle = false),
                    child: Text(strings.cancel),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    key: const Key('save-video-titles'),
                    onPressed: _savingTitle ? null : () => _saveTitle(
                      _titleCtrl.text,
                      original: _originalCtrl.text,
                      expected: _titleEditSource,
                    ),
                    child: Text(_savingTitle ? strings.saving : strings.save),
                  ),
                ],
              ),
            ],
          )
        else
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                v.title.isNotEmpty ? v.title : v.number,
                style: TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                  color: palette.textPrimary,
                  height: 1.35,
                ),
              ),
              if (v.hasDistinctOriginalTitle) ...[
                const SizedBox(height: 4),
                Text(
                  '${strings.fileEdit('originalLabel')} · ${v.originalTitle}',
                  style: TextStyle(fontSize: 12, height: 1.45, color: palette.textMuted),
                ),
              ],
            ],
          ),
        const SizedBox(height: 10),
        if (!_editingTitle) ...[
          DetailActions(
            children: [
              tool(strings.editTitleLabel, Icons.edit_outlined, _savingTitle || _rescraping || _translatingTitle ? null : () {
                _titleEditSource = v;
                _titleCtrl.text = v.title;
                _originalCtrl.text = v.originalTitle;
                setState(() => _editingTitle = true);
              }, key: const Key('edit-video-title')),
              tool(strings.fileEdit('rename'), Icons.drive_file_rename_outline_rounded,
                  canEdit && !_rescraping && !_savingTitle && !_savingUserTags &&
                      !_translatingTitle && !_savingPlot && !_savingFavorite && !_fetchingSamples &&
                      !_autoTagging && !_refetchingPlot && !_translatingPlot ? _editFilename : null,
                  key: const Key('edit-video-filename')),
              if (v.canTranslate || v.hasDistinctOriginalTitle)
                tool(v.hasDistinctOriginalTitle ? strings.retranslateTitleAi : strings.translateAi,
                    Icons.translate_rounded,
                    _translatingTitle || !canEdit || _savingTitle ? null : () => _translate(isPlot: false),
                    busy: _translatingTitle),
            ],
          ),
          const SizedBox(height: 4),
        ],
        DetailActions(
          children: [
            tool(strings.rescrape, Icons.auto_fix_high_rounded,
                _rescraping || _refetchingPlot ? null : _openRescrapeDialog, busy: _rescraping),
            tool(strings.detectFocal, Icons.crop_rounded, _openFocalEditor),
            tool(strings.aiAutoTag, Icons.auto_awesome_outlined,
                _autoTagging ? null : _autoTagVideo, busy: _autoTagging),
            tool(strings.removeFromDb, Icons.delete_outline_rounded,
                canEdit ? _confirmDelete : null, destructive: true),
          ],
        ),
        if (_rescrapeStatus != null)
          Semantics(liveRegion: true, child: Text(_rescrapeStatus!)),
        if (_titleCandidates.isNotEmpty)
          TitleReviewButton(
            items: _titleCandidates,
            enabled: !_rescraping && !_refetchingPlot && !_editingTitle && !_savingTitle,
            onSaved: _titlesSaved,
          ),
        const SizedBox(height: 14),

        DetailMetadata(
          entries: [
            if (v.number.isNotEmpty) DetailEntry(strings.numberLabel, v.number),
            if (v.media.known) DetailEntry(strings.mediaInfo, v.media.description),
            if (v.media.firstAudio.isNotEmpty)
              DetailEntry(strings.audioLabel(v.media.audioTracks), v.media.firstAudio),
            if (v.media.clock.isNotEmpty) DetailEntry(strings.actualLength, v.media.clock),
            if (v.releaseDate.isNotEmpty) DetailEntry(strings.releaseLabel, v.releaseDate),
            if (v.duration != null) DetailEntry(strings.durationLabel, '${v.duration} min'),
            if (v.maker.isNotEmpty)
              DetailEntry(
                strings.makerLabel,
                v.maker,
                onTap: () => widget.onSelectFilterText(v.maker),
              ),
            if (v.director.isNotEmpty)
              DetailEntry(
                strings.directorLabel,
                v.director,
                onTap: () => widget.onSelectFilterText(v.director),
              ),
            if (v.series.isNotEmpty)
              DetailEntry(
                strings.seriesLabel,
                v.series,
                onTap: () => widget.onSelectFilterText(v.series),
              ),
            if (v.label.isNotEmpty)
              DetailEntry(
                strings.labelLabel,
                v.label,
                onTap: () => widget.onSelectFilterText(v.label),
              ),
            if (v.formattedSize.isNotEmpty) DetailEntry(strings.sizeLabel, v.formattedSize),
            if (v.partTokens.isNotEmpty) DetailEntry(strings.partsLabel, v.partTokens.join(', ')),
          ],
        ),

        const SizedBox(height: 14),
        DetailHeader(
          title:strings.actresses,
          actions:[
            TextButton.icon(
              key:const Key('edit-cast'),
              icon:const Icon(Icons.edit_outlined,size:16),
              label:Text(strings.editCast),
              onPressed:canEdit && !_rescraping && !_savingTitle && !_savingUserTags ? _editCast : null,
            ),
          ],
        ),
        if (v.actresses.isNotEmpty) ...[
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: v.actresses
                .map(
                  (name) => ActionChip(
                    avatar: CircleAvatar(
                      backgroundColor: Theme.of(context).colorScheme.primaryContainer,
                      child: Icon(Icons.person_rounded, size: 14, color: Theme.of(context).colorScheme.onPrimaryContainer),
                    ),
                    label: Text(name),
                    onPressed: () => widget.onSelectActress(name),
                  ),
                )
                .toList(),
          ),
        ],

        const SizedBox(height: 14),
        DetailHeader(
          title: strings.tagsLabel,
          actions: [
            TextButton.icon(
              onPressed: canEdit && !_savingUserTags ? _addUserTag : null,
              icon: const Icon(Icons.add_rounded, size: 16),
              label: Text(strings.addTag),
            ),
          ],
        ),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            ...v.userTags.where(visible).map(
              (ut) => GestureDetector(onLongPress: () => _hideTag(ut), child: InputChip(
                label: Text(ut),
                backgroundColor: Theme.of(context).colorScheme.primaryContainer,
                labelStyle: TextStyle(color: Theme.of(context).colorScheme.onPrimaryContainer),
                deleteIconColor: Theme.of(context).colorScheme.onPrimaryContainer,
                onPressed: () => widget.onSelectTag(ut),
                onDeleted: canEdit && !_savingUserTags ? () => _changeUserTags(remove: [ut]) : null,
              )),
            ),
            ...v.tags.where(visible).map(
              (t) => GestureDetector(onLongPress: () => _hideTag(t), child: ActionChip(
                label: Text(t),
                onPressed: () => widget.onSelectTag(t),
              )),
            ),
          ],
        ),

        const SizedBox(height: 16),
        Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: palette.surface,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: palette.stroke),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              DetailHeader(
                title: strings.plot,
                actions: [
                  if ((_originalPlot ?? '').isNotEmpty && _originalPlot != _plotText)
                    TextButton(
                      onPressed: () => setState(() => _showOriginalPlot = !_showOriginalPlot),
                      child: Text(_showOriginalPlot ? strings.showTranslated : strings.showOriginal),
                    ),
                  TextButton.icon(
                    onPressed: _refetchingPlot || _rescraping || _savingPlot || _translatingPlot || _editingPlot
                        ? null : _refetchPlot,
                    icon: _refetchingPlot
                        ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.refresh_rounded, size: 16),
                    label: Text(strings.refetchPlot),
                  ),
                ],
              ),
              if (_plotLoading)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 12),
                  child: Center(child: CircularProgressIndicator(strokeWidth: 2)),
                )
              else if (_editingPlot)
                Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    TextField(
                      controller: _plotCtrl,
                      maxLines: 6,
                      minLines: 3,
                      decoration: InputDecoration(hintText: strings.plotInputHint),
                    ),
                    const SizedBox(height: 8),
                    Row(
                      mainAxisAlignment: MainAxisAlignment.end,
                      children: [
                        TextButton(
                          onPressed: _savingPlot ? null : () => setState(() => _editingPlot = false),
                          child: Text(strings.cancel),
                        ),
                        const SizedBox(width: 8),
                        FilledButton(
                          onPressed: _savingPlot ? null : () => _savePlot(),
                          child: Text(_savingPlot ? strings.saving : strings.save),
                        ),
                      ],
                    ),
                  ],
                )
              else if (hasPlot)
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    SelectableText(
                      displayedPlot,
                      style: TextStyle(color: palette.textSecondary, height: 1.55, fontSize: 13.5),
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      children: [
                        ActionChip(
                          avatar: const Icon(Icons.edit_outlined, size: 15),
                          label: Text(strings.edit),
                          onPressed: _translatingPlot ? null : () {
                            _plotCtrl.text = _plotText ?? '';
                            setState(() => _editingPlot = true);
                          },
                        ),
                        ActionChip(
                          avatar: _translatingPlot
                              ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                              : const Icon(Icons.translate_rounded, size: 15),
                          label: Text(strings.translateAi),
                          onPressed: _translatingPlot || !canEdit || _savingPlot || _refetchingPlot
                              ? null : () => _translate(isPlot: true),
                        ),
                      ],
                    ),
                  ],
                )
              else
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      (_plotError != null && _plotError!.isNotEmpty) ? _plotError! : strings.emptyPlot,
                      style: TextStyle(color: palette.textMuted, fontSize: 13),
                    ),
                    const SizedBox(height: 8),
                    ActionChip(
                      avatar: const Icon(Icons.edit_outlined, size: 15),
                      label: Text(strings.addPlotManually),
                      onPressed: () {
                        _plotCtrl.text = '';
                        setState(() => _editingPlot = true);
                      },
                    ),
                  ],
                ),
            ],
          ),
        ),

        const SizedBox(height: 16),
        DetailHeader(
          title: '${strings.sampleImages} (${v.sampleImages.length})',
          actions: [
            TextButton.icon(
              onPressed: _fetchingSamples ? null : _fetchSamples,
              icon: _fetchingSamples
                  ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.collections_outlined, size: 16),
              label: Text(strings.fetchSamples),
            ),
          ],
        ),
        if (v.sampleImages.isNotEmpty) ...[
          const SizedBox(height: 8),
          SizedBox(
            height: 120,
            child: ListView.separated(
              controller: _samplesScroll,
              scrollDirection: Axis.horizontal,
              physics: const ClampingScrollPhysics(),
              itemCount: v.sampleImages.length,
              separatorBuilder: (_, _) => const SizedBox(width: 8),
              itemBuilder: (_, idx) {
                return GestureDetector(
                  onTap: () {
                    Navigator.of(context).push(
                      MaterialPageRoute<void>(
                        builder: (_) => SampleGalleryViewer(
                          api: api,
                          imageUrls: v.sampleImages,
                          initialIndex: idx,
                          title: v.title,
                        ),
                      ),
                    );
                  },
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(10),
                    child: AspectRatio(
                      aspectRatio: 16 / 10,
                      child: OpenAverNetworkImage(
                        api: api,
                        url: v.sampleImages[idx],
                        targetDecodeWidth: 420,
                      ),
                    ),
                  ),
                );
              },
            ),
          ),
        ],

        if (_similarLoading || _similar.isNotEmpty) ...[
          const SizedBox(height: 16),
          Text(strings.similarVideos, style: TextStyle(fontWeight: FontWeight.w700, color: palette.textPrimary)),
          const SizedBox(height: 8),
          if (_similarLoading)
            const LinearProgressIndicator(minHeight: 2)
          else
            SizedBox(
              height: 170,
              child: ListView.separated(
                scrollDirection: Axis.horizontal,
                itemCount: _similar.length,
                separatorBuilder: (_, _) => const SizedBox(width: 10),
                itemBuilder: (_, idx) {
                  final sim = _similar[idx];
                  final cover = ((sim['cover_url'] ?? sim['cover_full_url']) ?? '').toString();
                  final num = (sim['number'] ?? '').toString();
                  final title = (sim['title'] ?? '').toString();
                  return SizedBox(
                    width: 112,
                    child: InkWell(
                      borderRadius: BorderRadius.circular(10),
                      onTap: () => _openSimilarVideo(sim),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(
                            child: ClipRRect(
                              borderRadius: BorderRadius.circular(10),
                              child: SizedBox(
                                width: double.infinity,
                                child: OpenAverNetworkImage(
                                  api: api,
                                  url: cover,
                                  targetDecodeWidth: 280,
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            num.isNotEmpty ? num : title,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w600,
                              color: palette.textPrimary,
                            ),
                          ),
                        ],
                      ),
                    ),
                  );
                },
              ),
            ),
        ],
      ],
    );

    return LayoutBuilder(
      builder: (_, constraints) {
        final wide = constraints.maxWidth >= 720;
        if (wide) {
          return Padding(
            padding: const EdgeInsets.all(16),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SizedBox(
                  width: 360,
                  child: SingleChildScrollView(child: mediaPane),
                ),
                const SizedBox(width: 20),
                Expanded(
                  child: SingleChildScrollView(child: detailsPane),
                ),
              ],
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
          children: [
            mediaPane,
            const SizedBox(height: 14),
            detailsPane,
          ],
        );
      },
    );
  }
}

class _FocalCropSheet extends StatefulWidget {
  const _FocalCropSheet({
    required this.api,
    required this.strings,
    required this.video,
  });

  final ApiClient api;
  final AppStrings strings;
  final VideoItem video;

  @override
  State<_FocalCropSheet> createState() => _FocalCropSheetState();
}

class _FocalCropSheetState extends State<_FocalCropSheet> {
  static const double _cropRatio = 0.71;

  late double _x;
  late double _y;
  String? _expectedCoverPath;
  bool _detecting = false;
  bool _saving = false;
  String? _statusText;
  bool _statusIsError = false;

  @override
  void initState() {
    super.initState();
    _initInitialFocal();
    _runFaceDetect(silentIfEmpty: true);
  }

  void _initInitialFocal() {
    final v = widget.video;
    if (v.cropMode != 'default' && v.autoFocal.isNotEmpty) {
      final parts = v.autoFocal.split(',');
      if (parts.length == 2) {
        final px = double.tryParse(parts[0].trim());
        final py = double.tryParse(parts[1].trim());
        if (px != null && py != null) {
          _x = px.clamp(0.0, 1.0);
          _y = py.clamp(0.0, 1.0);
          return;
        }
      }
    }
    _x = 1.0;
    _y = 0.5;
  }

  Future<void> _runFaceDetect({required bool silentIfEmpty}) async {
    setState(() {
      _detecting = true;
      if (!silentIfEmpty) {
        _statusText = null;
        _statusIsError = false;
      }
    });
    try {
      final resp = await widget.api.postJson(
        '/api/showcase/video/detect-focal',
        data: {'path': widget.video.path},
      );
      if (!mounted) return;
      final coverPath = resp['cover_path'] as String?;
      if (coverPath != null) {
        _expectedCoverPath = coverPath;
      }
      final focal = (resp['auto_focal'] as String?) ?? '';
      final reason = (resp['reason'] as String?) ?? '';
      if (resp['success'] == true && focal.isNotEmpty) {
        final parts = focal.split(',');
        if (parts.length == 2) {
          final px = double.tryParse(parts[0].trim());
          final py = double.tryParse(parts[1].trim());
          if (px != null && py != null) {
            final shouldApply = !silentIfEmpty || widget.video.autoFocal.isEmpty;
            setState(() {
              if (shouldApply) {
                _x = px.clamp(0.0, 1.0);
                _y = py.clamp(0.0, 1.0);
              }
              if (!silentIfEmpty) {
                _statusText = widget.strings.focalUpdated;
                _statusIsError = false;
              }
            });
            return;
          }
        }
      }
      if (!silentIfEmpty) {
        String msg = widget.strings.focalNoFace;
        if (reason == 'device_disabled' || reason == 'too_slow_auto_disabled') {
          msg = widget.strings.focalDisabledHint;
        } else if (reason == 'still_detecting') {
          msg = widget.strings.focalStillDetectingHint;
        }
        setState(() {
          _statusText = msg;
          _statusIsError = false;
        });
      }
    } catch (e) {
      debugPrint('focal detect error: $e');
      if (mounted && !silentIfEmpty) {
        setState(() {
          _statusText = widget.strings.requestFailed('$e');
          _statusIsError = true;
        });
      }
    } finally {
      if (mounted) setState(() => _detecting = false);
    }
  }

  Future<void> _saveFocal() async {
    setState(() {
      _saving = true;
      _statusText = null;
      _statusIsError = false;
    });
    try {
      final focalStr = '${_x.toStringAsFixed(4)},${_y.toStringAsFixed(4)}';
      final resp = await widget.api.postJson(
        '/api/showcase/video/save-focal',
        data: {
          'path': widget.video.path,
          'focal': focalStr,
          'expected_cover_path': _expectedCoverPath ?? '',
        },
      );
      if (!mounted) return;
      if (resp['success'] == true) {
        Navigator.of(context).pop((resp['auto_focal'] as String?) ?? focalStr);
      } else {
        setState(() {
          _saving = false;
          _statusText = (resp['error'] ?? widget.strings.saveFailed).toString();
          _statusIsError = true;
        });
      }
    } catch (e) {
      debugPrint('focal save error: $e');
      if (mounted) {
        setState(() {
          _saving = false;
          _statusText = widget.strings.requestFailed('$e');
          _statusIsError = true;
        });
      }
    }
  }

  void _updateFromLocalPosition(Offset pos, Size boxSize) {
    if (boxSize.width <= 0 || boxSize.height <= 0) return;
    setState(() {
      _x = (pos.dx / boxSize.width).clamp(0.0, 1.0);
      _y = (pos.dy / boxSize.height).clamp(0.0, 1.0);
    });
  }

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    final coverUrl = widget.video.coverFullUrl.isNotEmpty
        ? widget.video.coverFullUrl
        : widget.video.coverUrl;

    return Padding(
      padding: EdgeInsets.fromLTRB(
        16,
        14,
        16,
        MediaQuery.of(context).viewInsets.bottom + 16,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  widget.strings.focalCropTitle,
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                ),
              ),
              IconButton(
                icon: const Icon(Icons.close_rounded),
                onPressed: () => Navigator.of(context).pop(),
              ),
            ],
          ),
          Text(
            widget.strings.focalDragHint,
            style: TextStyle(fontSize: 12, color: palette.textMuted),
          ),
          const SizedBox(height: 10),
          AspectRatio(
            aspectRatio: 1.48,
            child: ClipRRect(
              borderRadius: BorderRadius.circular(10),
              child: LayoutBuilder(
                builder: (_, constraints) {
                  final boxW = constraints.maxWidth;
                  final boxH = constraints.maxHeight;
                  final winW = (boxH * _cropRatio).clamp(24.0, boxW);
                  final left = ((boxW - winW) * _x).clamp(0.0, boxW - winW);

                  return GestureDetector(
                    onTapDown: (d) => _updateFromLocalPosition(d.localPosition, Size(boxW, boxH)),
                    onPanUpdate: (d) => _updateFromLocalPosition(d.localPosition, Size(boxW, boxH)),
                    child: Stack(
                      fit: StackFit.expand,
                      children: [
                        OpenAverNetworkImage(
                          api: widget.api,
                          url: coverUrl,
                          fit: BoxFit.cover,
                          errorIcon: Icons.movie_outlined,
                        ),
                        // Dim regions outside the 0.71 portrait crop window
                        if (left > 0)
                          Positioned(
                            left: 0,
                            top: 0,
                            bottom: 0,
                            width: left,
                            child: const ColoredBox(color: Color(0x88000000)),
                          ),
                        if (left + winW < boxW)
                          Positioned(
                            left: left + winW,
                            top: 0,
                            bottom: 0,
                            right: 0,
                            child: const ColoredBox(color: Color(0x88000000)),
                          ),
                        Positioned(
                          left: left,
                          top: 0,
                          bottom: 0,
                          width: winW,
                          child: Container(
                            decoration: BoxDecoration(
                              border: Border.all(color: palette.accent, width: 2),
                            ),
                          ),
                        ),
                      ],
                    ),
                  );
                },
              ),
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Text(
                'X: ${(_x * 100).round()}%',
                style: TextStyle(fontSize: 12, color: palette.textSecondary),
              ),
              Expanded(
                child: Slider(
                  value: _x,
                  min: 0.0,
                  max: 1.0,
                  onChanged: (v) => setState(() => _x = v),
                ),
              ),
            ],
          ),
          if (_statusText != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Text(
                _statusText!,
                style: TextStyle(
                  fontSize: 12,
                  color: _statusIsError ? palette.danger : palette.textSecondary,
                ),
              ),
            ),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            alignment: WrapAlignment.spaceBetween,
            children: [
              OutlinedButton.icon(
                onPressed: (_detecting || _saving) ? null : () => _runFaceDetect(silentIfEmpty: false),
                icon: _detecting
                    ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                    : const Icon(Icons.face_retouching_natural_outlined, size: 17),
                label: Text(widget.strings.focalDetectLocalBtn),
              ),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  TextButton(
                    onPressed: (_detecting || _saving)
                        ? null
                        : () => setState(() {
                              _x = 1.0;
                              _y = 0.5;
                            }),
                    child: Text(widget.strings.focalResetBtn),
                  ),
                  const SizedBox(width: 6),
                  FilledButton(
                    onPressed: (_detecting || _saving) ? null : _saveFocal,
                    child: Text(_saving ? widget.strings.saving : widget.strings.focalSaveBtn),
                  ),
                ],
              ),
            ],
          ),
        ],
      ),
    );
  }
}
