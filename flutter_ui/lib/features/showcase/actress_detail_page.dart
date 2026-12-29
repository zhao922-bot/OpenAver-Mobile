import 'dart:async';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/actor_source_strings.dart';
import '../../core/l10n.dart';
import '../../core/models/actress_models.dart';
import '../../core/native_bridge.dart';
import '../../core/ui_choices.dart';
import '../shared/prompt_dialog.dart';
import '../shared/openaver_image.dart';
import 'actor_editor.dart';
import 'favorite_grade.dart';

class ActressDetailPage extends ConsumerStatefulWidget {
  const ActressDetailPage({
    super.key,
    required this.actresses,
    required this.initialIndex,
    required this.onActressUpdated,
    required this.onViewVideos,
  });

  final List<ActressProfile> actresses;
  final int initialIndex;
  final ValueChanged<ActressProfile> onActressUpdated;
  final ValueChanged<String> onViewVideos;

  @override
  ConsumerState<ActressDetailPage> createState() => _ActressDetailPageState();
}

class _ActressDetailPageState extends ConsumerState<ActressDetailPage> {
  late final PageController _pageController;
  late List<ActressProfile> _actresses;
  late int _currentIndex;
  int _editRevision = 0;

  Future<void> _edit(ActressProfile actor) async {
    var changed = false;
    var regrouped = false;
    await Navigator.of(context).push<void>(MaterialPageRoute(builder: (_) => ActorEditor(
      name: actor.name,
      onChanged: (merge) {
        changed = true;
        regrouped = regrouped || merge;
      },
    )));
    if (!mounted || !changed) return;
    if (regrouped) {
      Navigator.of(context).pop();
    } else {
      setState(() => _editRevision++);
    }
  }

  @override
  void initState() {
    super.initState();
    _actresses = List<ActressProfile>.from(widget.actresses);
    _currentIndex = widget.initialIndex.clamp(
      0,
      _actresses.isEmpty ? 0 : _actresses.length - 1,
    );
    _pageController = PageController(initialPage: _currentIndex);
  }

  @override
  void dispose() {
    _pageController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    final strings = ref.watch(stringsProvider);

    if (_actresses.isEmpty) {
      return Scaffold(
        appBar: AppBar(title: Text(strings.actressDetail)),
        body: const SizedBox.shrink(),
      );
    }

    final current = _actresses[_currentIndex];
    return Scaffold(
      backgroundColor: palette.canvas,
      appBar: AppBar(
        title: Text(current.name, maxLines: 1, overflow: TextOverflow.ellipsis),
        actions: [
          IconButton(tooltip: strings.profileEdit, onPressed: () => _edit(current),
              icon: const Icon(Icons.edit_outlined)),
          Padding(
            padding: const EdgeInsets.only(right: 12),
            child: Center(
              child: Text(
                '${_currentIndex + 1} / ${_actresses.length}',
                style: TextStyle(color: palette.textMuted, fontSize: 12),
              ),
            ),
          ),
        ],
      ),
      body: PageView.builder(
        controller: _pageController,
        itemCount: _actresses.length,
        onPageChanged: (idx) => setState(() => _currentIndex = idx),
        itemBuilder: (_, idx) {
          final item = _actresses[idx];
          return _ActressDetailBody(
            key: ValueKey((item.name, _editRevision)),
            initialProfile: item,
            active: idx == _currentIndex,
            onUpdated: (updated) {
              setState(() => _actresses[idx] = updated);
              widget.onActressUpdated(updated);
            },
            onViewVideos: (name) {
              Navigator.of(context).pop();
              widget.onViewVideos(name);
            },
          );
        },
      ),
    );
  }
}

class _ActressDetailBody extends ConsumerStatefulWidget {
  const _ActressDetailBody({
    super.key,
    required this.initialProfile,
    required this.active,
    required this.onUpdated,
    required this.onViewVideos,
  });

  final ActressProfile initialProfile;
  final bool active;
  final ValueChanged<ActressProfile> onUpdated;
  final ValueChanged<String> onViewVideos;

  @override
  ConsumerState<_ActressDetailBody> createState() => _ActressDetailBodyState();
}

class _ActressDetailBodyState extends ConsumerState<_ActressDetailBody> {
  late ActressProfile _profile;
  bool _loadingDetail = false;
  bool _togglingFavorite = false;
  bool _lookupFailed = false;
  List<String> _lookupIssues = const [];
  CancelToken? _detailCancel;

  @override
  void initState() {
    super.initState();
    _profile = widget.initialProfile;
    if (widget.active) _fetchDetailIfNeeded();
  }

  @override
  void didUpdateWidget(_ActressDetailBody oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.active == widget.active) return;
    if (widget.active) {
      _fetchDetailIfNeeded();
    } else {
      _cancelDetail();
    }
  }

  void _cancelDetail() {
    _detailCancel?.cancel();
    _detailCancel = null;
    _loadingDetail = false;
  }

  @override
  void dispose() {
    _cancelDetail();
    super.dispose();
  }

  Future<void> _fetchDetailIfNeeded({bool retry = false}) async {
    if (_togglingFavorite || !widget.active) return;
    _cancelDetail();
    final token = _detailCancel = CancelToken();
    final api = ref.read(apiClientProvider);
    final path = '/api/actresses/${Uri.encodeComponent(_profile.name)}';
    bool current() => mounted && widget.active && _detailCancel == token &&
        ref.read(apiClientProvider) == api;
    void apply(Map<String, dynamic> response) {
      final raw = response['actress'];
      if (raw is! Map || raw['name'] != _profile.name) return;
      final detail = ActressProfile.fromJson(
        Map<String, dynamic>.from(raw),
        fallbackVideoCount: _profile.videoCount,
      );
      final favorite = response['is_favorite'] ?? raw['is_favorite'] ?? _profile.isFavorite;
      final merged = detail.copyWith(
        isFavorite: favorite == true,
        photoUrl: detail.photoUrl.isEmpty ? _profile.photoUrl : detail.photoUrl,
      );
      setState(() => _profile = merged);
      widget.onUpdated(merged);
    }

    setState(() {
      _loadingDetail = true;
      _lookupFailed = false;
      _lookupIssues = const [];
    });
    try {
      if (!retry) {
        final local = await api.getJson(path, cancelToken: token);
        if (!current()) return;
        apply(local);
        if (local['lookup_needed'] != true || _profile.isFavorite) {
          _lookupFailed = local['no_text'] == true;
          return;
        }
      }
      final result = await api.postJson(
        '$path/profile-lookup',
        queryParameters: retry ? const {'refresh': true} : null,
        cancelToken: token,
      );
      if (!current()) return;
      apply(result);
      if (result['lookup_needed'] == true || result['no_text'] == true || result['actress'] is! Map) {
        _lookupFailed = true;
        _lookupIssues = ref.read(stringsProvider).actorSourceIssues(result['source_issues']);
      }
    } catch (_) {
      if (current()) _lookupFailed = true;
    } finally {
      if (current()) {
        setState(() {
          _detailCancel = null;
          _loadingDetail = false;
        });
      }
    }
  }

  Future<bool> _favoriteActress() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    _cancelDetail();
    setState(() => _togglingFavorite = true);
    try {
      final resp = await api.dio.post<dynamic>(
        '/api/actresses/favorite',
        data: {'name': _profile.name},
      );
      final body = resp.data is Map
          ? Map<String, dynamic>.from(resp.data as Map)
          : const <String, dynamic>{};
      if (!mounted) return false;

      if ((resp.statusCode == 200 || resp.statusCode == 409) &&
          body['actress'] is Map) {
        final updated = ActressProfile.fromJson(
          Map<String, dynamic>.from(body['actress'] as Map),
          fallbackVideoCount: _profile.videoCount,
        ).copyWith(isFavorite: true);
        setState(() => _profile = updated);
        widget.onUpdated(updated);
        _toast(resp.statusCode == 409 ? strings.actressAlreadyExists : strings.actressAdded);
        return true;
      }

      if (body['success'] == true) {
        final updated = _profile.copyWith(isFavorite: true);
        setState(() => _profile = updated);
        widget.onUpdated(updated);
        _toast(strings.actressAdded);
        return true;
      }
      final issues = strings.actorSourceIssues(body['source_issues']);
      _toast(issues.isNotEmpty ? issues.join('  ') :
          (body['message'] ?? body['error'] ?? strings.saveFailed).toString());
      return false;
    } catch (e) {
      debugPrint('favorite actress error: $e');
      _toast(strings.requestFailed('$e'));
      return false;
    } finally {
      if (mounted) setState(() => _togglingFavorite = false);
    }
  }

  Future<void> _chooseGrade() async {
    if (_togglingFavorite || !_profile.isFavorite) return;
    final api = ref.read(apiClientProvider);
    final s = ref.read(stringsProvider);
    final next = await chooseGrade(context, s, current: _profile.grade);
    if (next == null || !mounted || api != ref.read(apiClientProvider) ||
        _togglingFavorite || next.grade == _profile.grade) {
      return;
    }
    if (next.grade == 0) return _toggleFavorite();
    final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
    _cancelDetail();
    setState(() => _togglingFavorite = true);
    try {
      final result = await api.postJson('/api/actresses/cards/grade',
          data: {'name': _profile.name, 'tier': gradeKeys[next.grade]});
      if (result['success'] != true) throw StateError('Grade not saved');
      if (!refresh() || !mounted) return;
      final value = _profile.copyWith(grade: next.grade);
      setState(() => _profile = value);
      widget.onUpdated(value);
    } catch (_) {
      if (mounted) _toast(s.saveFailed);
    } finally {
      if (mounted) setState(() => _togglingFavorite = false);
    }
  }

  Future<void> _toggleFavorite() async {
    final strings = ref.read(stringsProvider);
    if (!_profile.isFavorite) {
      await _favoriteActress();
      return;
    }
    final confirm = await showDialog<bool>(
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
    if (!mounted || confirm != true) return;

    _cancelDetail();
    setState(() => _togglingFavorite = true);
    try {
      final resp = await ref.read(apiClientProvider).deleteJson(
        '/api/actresses/${Uri.encodeComponent(_profile.name)}',
        queryParameters: const {'keep_profile': true},
      );
      if (!mounted) return;
      if (resp['success'] == true) {
        final updated = _profile.copyWith(isFavorite: false, grade: 0);
        setState(() => _profile = updated);
        widget.onUpdated(updated);
        _toast(strings.actressRemoved);
      } else {
        _toast((resp['error'] ?? strings.saveFailed).toString());
      }
    } catch (e) {
      debugPrint('unfavorite actress error: $e');
      _toast(strings.requestFailed('$e'));
    } finally {
      if (mounted) setState(() => _togglingFavorite = false);
    }
  }

  Future<void> _openPhotoPicker() async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);

    final profile = _profile;
    final result = await showModalBottomSheet<ActressProfile>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (_) => _ActressPhotoPickerSheet(
        api: api,
        strings: strings,
        profile: profile,
        ownsProfile: () => mounted && ref.read(apiClientProvider) == api && _profile.name == profile.name,
      ),
    );

    if (result != null && mounted && ref.read(apiClientProvider) == api) {
      await OpenAverNetworkImage.evictUrl(api, profile.photoUrl);
      await OpenAverNetworkImage.evictUrl(api, result.photoUrl);
      final oldCanonical = '/api/actresses/photo/${Uri.encodeComponent(profile.name)}';
      await OpenAverNetworkImage.evictUrl(api, oldCanonical);
      if (result.name != profile.name) {
        final newCanonical = '/api/actresses/photo/${Uri.encodeComponent(result.name)}';
        await OpenAverNetworkImage.evictUrl(api, newCanonical);
      }
      if (!mounted || ref.read(apiClientProvider) != api || _profile.name != profile.name) return;
      _cancelDetail();
      setState(() => _profile = _profile.copyWith(
        photoUrl: result.photoUrl,
        photoSource: result.photoSource,
        autoFocal: result.autoFocal,
        cropMode: result.cropMode,
      ));
      widget.onUpdated(_profile);
    }
  }

  void _toast(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(msg), duration: const Duration(seconds: 2)),
    );
  }

  @override
  Widget build(BuildContext context) {
    final api = ref.watch(apiClientProvider);
    final strings = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    final photoUrl = _profile.photoUrl.isNotEmpty
        ? _profile.photoUrl
        : '/api/actresses/photo/${Uri.encodeComponent(_profile.name)}';

    final portraitCard = ClipRRect(
      borderRadius: BorderRadius.circular(14),
      child: AspectRatio(
        aspectRatio: 0.75,
        child: Stack(
          fit: StackFit.expand,
          children: [
            OpenAverNetworkImage(
              api: api,
              url: photoUrl,
              alignment: _profile.focalAlignment,
              errorIcon: Icons.person_rounded,
            ),
            Positioned(
              right: 10,
              top: 10,
              child: IconButton.filled(
                style: IconButton.styleFrom(
                  backgroundColor: Colors.black87,
                  foregroundColor: palette.overVideo,
                ),
                icon: _togglingFavorite
                    ? SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(strokeWidth: 2, color: palette.overVideo),
                      )
                    : Icon(_profile.isFavorite ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                        color: _profile.isFavorite ? gradeColor(_profile.grade) : null,
                        semanticLabel: _profile.isFavorite ? gradeName(strings, _profile.grade) : strings.favoriteActress),
                onPressed: _togglingFavorite ? null : _toggleFavorite,
                onLongPress: _profile.isFavorite && !_togglingFavorite ? _chooseGrade : null,
              ),
            ),
            if (_profile.photoSource.isNotEmpty)
              Positioned(
                left: 10,
                bottom: 10,
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(
                    color: Color(0xA6000000),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    strings.photoSourceLabel(_profile.photoSource),
                    style: const TextStyle(color: Colors.white, fontSize: 11),
                  ),
                ),
              ),
          ],
        ),
      ),
    );

    final infoColumn = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                _profile.name,
                style: TextStyle(
                  fontSize: 22,
                  fontWeight: FontWeight.w800,
                  color: palette.textPrimary,
                ),
              ),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: palette.surface,
                borderRadius: BorderRadius.circular(999),
                border: Border.all(color: palette.stroke),
              ),
              child: Text(
                strings.videosUnit(_profile.videoCount),
                style: TextStyle(
                  fontWeight: FontWeight.w600,
                  color: palette.accent,
                  fontSize: 12.5,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        FilledButton.icon(
          onPressed: () => widget.onViewVideos(_profile.name),
          icon: const Icon(Icons.video_library_outlined),
          label: Text('${strings.viewActressVideos} (${_profile.videoCount})'),
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            Expanded(
              child: OutlinedButton.icon(
                onPressed: _togglingFavorite ? null : _openPhotoPicker,
                icon: const Icon(Icons.photo_library_outlined, size: 18),
                label: Text(strings.changeCoverPhoto),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: FilledButton.tonalIcon(
                onPressed: _togglingFavorite ? null : _toggleFavorite,
                icon: Icon(
                  _profile.isFavorite ? Icons.favorite_rounded : Icons.favorite_border_rounded,
                  size: 18,
                  color: palette.accent,
                ),
                label: Text(_profile.isFavorite ? strings.unfavoriteActress : strings.favoriteActress),
              ),
            ),
          ],
        ),
        if (_loadingDetail)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 12),
            child: LinearProgressIndicator(minHeight: 2),
          ),
        const SizedBox(height: 12),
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
              if (!_profile.isFavorite) ...[
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        _loadingDetail ? strings.loadingProfile :
                            _lookupFailed ? strings.profileUnavailable : strings.actressDetail,
                        style: TextStyle(color: palette.textSecondary, fontSize: 13),
                      ),
                    ),
                    if (!_loadingDetail)
                      TextButton.icon(
                        key: const Key('lookup-actress-profile'),
                        onPressed: _togglingFavorite ? null : () => _fetchDetailIfNeeded(retry: true),
                        icon: const Icon(Icons.refresh_rounded, size: 17),
                        label: Text(_lookupFailed ? strings.retry : strings.lookupProfile),
                      ),
                  ],
                ),
                if (_lookupIssues.isNotEmpty)
                  Text(_lookupIssues.join('  '), style: TextStyle(color: palette.textMuted, fontSize: 12)),
                const SizedBox(height: 8),
              ],
              Wrap(
                spacing: 14,
                runSpacing: 8,
                children: [
                  for (final info in _profile.additional.entries)
                    _ActressInfoRow(label: profileLabels(strings)[info.key]!, value: info.value),
                  if (_profile.birth.isNotEmpty)
                    _ActressInfoRow(
                      label: strings.birthLabel,
                      value: _profile.age != null
                          ? '${_profile.birth} (${_profile.age})'
                          : _profile.birth,
                    ),
                  if (_profile.height.isNotEmpty)
                    _ActressInfoRow(label: strings.heightLabel, value: '${_profile.height.replaceFirst(RegExp(r"\s*cm$", caseSensitive: false), "")} cm'),
                  if (_profile.cup.isNotEmpty)
                    _ActressInfoRow(label: strings.cupLabel, value: _profile.cup),
                  if (_profile.measurementsText.isNotEmpty)
                    _ActressInfoRow(label: strings.measurementsLabel, value: _profile.measurementsText),
                  if (_profile.hometown.isNotEmpty)
                    _ActressInfoRow(label: strings.hometownLabel, value: _profile.hometown),
                  if (_profile.hobby.isNotEmpty)
                    _ActressInfoRow(label: strings.hobbyLabel, value: _profile.hobby),
                ],
              ),
              if (_profile.aliases.isNotEmpty) ...[
                const SizedBox(height: 12),
                Text(strings.aliases, style: TextStyle(fontSize: 12, color: palette.textMuted)),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: _profile.aliases.map((a) => Chip(label: Text(a))).toList(),
                ),
              ],
            ],
          ),
        ),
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
                  width: 300,
                  child: SingleChildScrollView(child: portraitCard),
                ),
                const SizedBox(width: 20),
                Expanded(
                  child: SingleChildScrollView(child: infoColumn),
                ),
              ],
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
          children: [
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 380),
              child: Center(child: portraitCard),
            ),
            const SizedBox(height: 14),
            infoColumn,
          ],
        );
      },
    );
  }
}

class _ActressInfoRow extends StatelessWidget {
  const _ActressInfoRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    return RichText(
      text: TextSpan(
        style: TextStyle(fontSize: 12.5, color: palette.textSecondary),
        children: [
          TextSpan(text: '$label: ', style: TextStyle(color: palette.textMuted)),
          TextSpan(
            text: value,
            style: TextStyle(color: palette.textPrimary, fontWeight: FontWeight.w500),
          ),
        ],
      ),
    );
  }
}

class _ActressPhotoPickerSheet extends ConsumerStatefulWidget {
  const _ActressPhotoPickerSheet({
    required this.api,
    required this.strings,
    required this.profile,
    required this.ownsProfile,
  });

  final ApiClient api;
  final AppStrings strings;
  final ActressProfile profile;
  final bool Function() ownsProfile;

  @override
  ConsumerState<_ActressPhotoPickerSheet> createState() => _ActressPhotoPickerSheetState();
}

class _PhotoList {
  final candidates = <PhotoCandidate>[];
  final ids = <String>{};
  final urls = <String>{};
  List<String> issues = const [];
  int attempt = 0;
  bool finished = false;
  bool more = true;
  String? article;
}

class _ActressPhotoPickerSheetState extends ConsumerState<_ActressPhotoPickerSheet> {
  static const _albums = ['mixed', 'life', 'events', 'official', 'local'];
  final _lists = <String, _PhotoList>{};
  late String _album;
  _PhotoList get _list => _lists.putIfAbsent(_album, _PhotoList.new);
  CancelToken? _cancel;
  bool _loading = true;
  bool _applying = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final saved = ref.read(uiChoicesProvider).source(ChoiceGroup.photos);
    _album = _albums.contains(saved) ? saved! : 'mixed';
    _fetchCandidates();
  }

  @override
  void dispose() {
    _cancel?.cancel();
    super.dispose();
  }

  void _switchAlbum(String album) {
    if (_applying || album == _album) return;
    _cancel?.cancel();
    setState(() {
      _album = album;
      _loading = false;
      _error = null;
    });
    ref.read(uiChoicesProvider).setSource(ChoiceGroup.photos, album);
    if (!_list.finished) _fetchCandidates();
  }

  Future<void> _fetchCandidates({bool nextBatch = false}) async {
    _cancel?.cancel();
    final cancel = _cancel = CancelToken();
    final list = _list;
    bool ownsBatch() => mounted && widget.ownsProfile() && _cancel == cancel && !cancel.isCancelled;
    if (nextBatch && _album == 'mixed') list.attempt++;
    final previous = list.candidates.length;
    setState(() {
      _loading = true;
      _error = null;
      list.finished = false;
      list.issues = const [];
    });

    try {
      await for (final event in widget.api.streamSse(
        '/api/actresses/${Uri.encodeComponent(widget.profile.name)}/photo-candidates',
        queryParameters: {
          'album': _album,
          if (list.article != null) 'article': list.article,
          if (list.attempt > 0) 'attempt': list.attempt,
          if (list.ids.isNotEmpty) 'exclude': list.ids.take(500).join(','),
        },
        cancelToken: cancel,
      )) {
        if (!ownsBatch()) break;
        if (event.type == 'error' || event.data['error'] != null) {
          setState(() {
            _loading = false;
            _error = (event.data['message'] ?? event.data['error'] ?? widget.strings.taskFailed).toString();
          });
          return;
        }
        if (event.data['source_issues'] is Map) {
          list.issues = widget.strings.actorSourceIssues(event.data['source_issues']);
        }
        if (event.data['has_more'] is bool) list.more = event.data['has_more'] as bool;
        if (event.data.containsKey('full_url')) {
          final cand = PhotoCandidate.fromJson(event.data);
          if (cand.fullUrl.isEmpty || list.urls.contains(cand.fullUrl) ||
              (cand.id.isNotEmpty && !list.ids.add(cand.id))) {
            continue;
          }
          list.urls.add(cand.fullUrl);
          setState(() => list.candidates.add(cand));
        }
      }
      if (!ownsBatch()) return;
      list.finished = true;
      if (_album == 'local') list.more = list.candidates.length - previous >= 12;
      if (list.ids.length >= 500) list.more = false;
    } catch (e) {
      if (ownsBatch()) setState(() => _error = e.toString());
    } finally {
      if (ownsBatch()) setState(() => _loading = false);
    }
  }

  Future<void> _enterArticle() async {
    final s = widget.strings;
    final link = await showPromptTextDialog(
      context: context,
      title: s.articleLink,
      subtitle: s.articleHint,
      hintText: 'https://fempass.today/article/…',
      cancelLabel: s.cancel,
      confirmLabel: s.confirm,
    );
    if (!mounted || link == null || _album != 'life') return;
    final uri = Uri.tryParse(link.trim());
    final id = uri == null || uri.scheme != 'https' || uri.authority != 'fempass.today'
        ? null : RegExp(r'^/article/([0-9]{1,9})/?$').firstMatch(uri.path)?.group(1);
    if (id == null) {
      setState(() => _error = s.articleLink);
      return;
    }
    _list.article = id;
    await _fetchCandidates();
  }

  String _imageUrl(PhotoCandidate photo, {bool preview = false}) {
    final url = preview ? photo.fullUrl : photo.thumbUrl;
    return photo.source == 'local_crop' ? url : '/api/proxy-image?url=${Uri.encodeQueryComponent(url)}';
  }

  Future<void> _preview(PhotoCandidate photo) async {
    final s = widget.strings;
    final sourcePage = Uri.tryParse(photo.pageUrl);
    final approved = sourcePage?.scheme == 'https' && const {
      'commons.wikimedia.org', 'fempass.today', 'www.t-powers.co.jp', 'capsule.bz', 'www.cmore.jp'
    }.contains(sourcePage?.authority);
    final use = await showDialog<bool>(
      context: context,
      builder: (ctx) => Dialog(
        clipBehavior: Clip.antiAlias,
        insetPadding: const EdgeInsets.all(16),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              title: Text(s.photoSourceLabel(photo.source)),
              trailing: const CloseButton(),
            ),
            Flexible(
              child: InteractiveViewer(
                maxScale: 4,
                child: OpenAverNetworkImage(
                  api: widget.api, url: _imageUrl(photo, preview: true),
                  fit: BoxFit.contain, targetDecodeWidth: 1200,
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.all(12),
              child: Row(
                children: [
                  if (approved)
                    IconButton(
                      tooltip: s.openOriginalUrl,
                      icon: const Icon(Icons.open_in_new_rounded),
                      onPressed: () => NativeBridge.instance.openExternalUrl(photo.pageUrl),
                    ),
                  const Spacer(),
                  FilledButton(
                    onPressed: () => Navigator.pop(ctx, true),
                    child: Text(s.usePhoto),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
    if (mounted && use == true) await _selectCandidate(photo);
  }

  Future<void> _selectCandidate(PhotoCandidate cand) async {
    if (_applying || !widget.ownsProfile()) return;
    setState(() => _applying = true);
    try {
      final resp = await widget.api.postJson(
        '/api/actresses/${Uri.encodeComponent(widget.profile.name)}/photo',
        data: {
          'source': cand.source,
          'url': cand.fullUrl,
          'video_path': cand.videoPath,
          'crop_spec': 'v1',
        },
      );
      if (!mounted || !widget.ownsProfile() || ModalRoute.of(context)?.isCurrent != true) return;
      if (resp['photo_url'] is String && (resp['photo_url'] as String).isNotEmpty) {
        final updated = widget.profile.copyWith(
          photoUrl: resp['photo_url'].toString(),
          photoSource: (resp['photo_source'] as String?) ?? cand.source,
          autoFocal: (resp['auto_focal'] as String?) ?? '',
          cropMode: (resp['crop_mode'] as String?) ?? 'auto',
        );
        Navigator.of(context).pop(updated);
      } else {
        setState(() {
          _applying = false;
          _error = (resp['error'] ?? resp['detail'] ?? widget.strings.saveFailed).toString();
        });
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _applying = false;
        _error = e.toString();
      });
    }
  }

  static DioMediaType _imageMediaType(String filename, String? mimeType) {
    final normalized = (mimeType ?? '').trim().toLowerCase();
    if (normalized == 'image/jpeg' ||
        normalized == 'image/png' ||
        normalized == 'image/webp' ||
        normalized == 'image/gif') {
      return DioMediaType.parse(normalized);
    }
    final lower = filename.toLowerCase();
    if (lower.endsWith('.png')) return DioMediaType('image', 'png');
    if (lower.endsWith('.webp')) return DioMediaType('image', 'webp');
    if (lower.endsWith('.gif')) return DioMediaType('image', 'gif');
    return DioMediaType('image', 'jpeg');
  }

  Future<void> _uploadLocal() async {
    if (_applying || !widget.ownsProfile()) return;
    setState(() {
      _applying = true;
      _error = null;
    });
    try {
      final picked = await NativeBridge.instance.pickFile(
        mimeTypes: const ['image/jpeg', 'image/png', 'image/webp'],
      );
      if (!mounted || !widget.ownsProfile() || ModalRoute.of(context)?.isCurrent != true || picked == null || picked.path.isEmpty) return;
      final form = FormData.fromMap({
        'file': await MultipartFile.fromFile(
          picked.path,
          filename: picked.name,
          contentType: _imageMediaType(picked.name, picked.mimeType),
        ),
      });
      if (!mounted || !widget.ownsProfile() || ModalRoute.of(context)?.isCurrent != true) return;
      final resp = await widget.api.dio.post<dynamic>(
        '/api/actresses/${Uri.encodeComponent(widget.profile.name)}/photo/upload',
        data: form,
      );
      final body = resp.data is Map
          ? Map<String, dynamic>.from(resp.data as Map)
          : const <String, dynamic>{};
      if (!mounted || !widget.ownsProfile() || ModalRoute.of(context)?.isCurrent != true) return;
      if (resp.statusCode == 200 && body['photo_url'] is String && (body['photo_url'] as String).isNotEmpty) {
        final updated = widget.profile.copyWith(
          photoUrl: body['photo_url'].toString(),
          photoSource: (body['photo_source'] as String?) ?? 'upload',
          autoFocal: (body['auto_focal'] as String?) ?? '',
          cropMode: (body['crop_mode'] as String?) ?? 'auto',
        );
        Navigator.of(context).pop(updated);
      } else {
        setState(() => _error = (body['error'] ?? body['detail'] ?? widget.strings.saveFailed).toString());
      }
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _applying = false);
    }
  }

  Widget _card(PhotoCandidate photo) {
    final strings = widget.strings;
    final palette = OpenAverPalette.of(context);
    return GestureDetector(
      key: ValueKey('photo-${photo.id.isEmpty ? photo.fullUrl : photo.id}'),
      onTap: _applying ? null : () => _selectCandidate(photo),
      onLongPress: _applying ? null : () => _preview(photo),
      child: Container(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: palette.stroke),
        ),
        clipBehavior: Clip.antiAlias,
        child: Stack(
          fit: StackFit.expand,
          children: [
            OpenAverNetworkImage(
              api: widget.api,
              url: _imageUrl(photo),
              fit: BoxFit.cover,
              alignment: const Alignment(0, -.45),
              targetDecodeWidth: 400,
            ),
            Positioned(
              top: 0, right: 0,
              child: IconButton(
                tooltip: strings.previewPhoto,
                style: IconButton.styleFrom(
                  foregroundColor: Colors.white,
                  backgroundColor: Colors.black54,
                  minimumSize: const Size.square(32),
                ),
                onPressed: _applying ? null : () => _preview(photo),
                icon: const Icon(Icons.zoom_in_rounded, size: 18),
              ),
            ),
            Positioned(
              left: 0, right: 0, bottom: 0,
              child: DecoratedBox(
                decoration: const BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topCenter, end: Alignment.bottomCenter,
                    colors: [Colors.transparent, Colors.black87],
                  ),
                ),
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(8, 16, 8, 6),
                  child: Text(
                    strings.photoSourceLabel(photo.source),
                    maxLines: 1, overflow: TextOverflow.ellipsis,
                    style: const TextStyle(color: Colors.white, fontSize: 11),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    final s = widget.strings;
    final list = _list;
    final count = list.candidates.length;
    final retry = _error != null || (count == 0 && list.issues.isNotEmpty);
    final height = MediaQuery.sizeOf(context).height;
    return SizedBox(
      height: height * (height < 520 ? .96 : .83),
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 6, 4, 0),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    s.photoCandidatesTitle,
                    maxLines: 1, overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                  ),
                ),
                if (count > 0)
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 6),
                    child: Text('$count', style: TextStyle(color: palette.accent, fontWeight: FontWeight.w600)),
                  ),
                if (retry || list.more)
                  TextButton.icon(
                    onPressed: (_loading || _applying) ? null : () => _fetchCandidates(nextBatch: !retry),
                    icon: Icon(retry ? Icons.refresh_rounded : Icons.add_rounded, size: 18),
                    label: Text(retry ? s.retry : s.nextPhotoBatch),
                  ),
                IconButton(
                  tooltip: s.close,
                  icon: const Icon(Icons.close_rounded),
                  onPressed: () => Navigator.of(context).pop(),
                ),
              ],
            ),
          ),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 12),
            child: Row(
              children: [
                for (final album in _albums)
                  Padding(
                    padding: const EdgeInsets.only(right: 6),
                    child: ChoiceChip(
                      key: Key('album-$album'),
                      showCheckmark: false,
                      selected: album == _album,
                      label: Text(s.albumTitle(album)),
                      onSelected: _applying ? null : (_) => _switchAlbum(album),
                    ),
                  ),
              ],
            ),
          ),
          SizedBox(
            height: 2,
            child: _loading || _applying ? const LinearProgressIndicator() : null,
          ),
          if (list.issues.isNotEmpty || _error != null)
            ConstrainedBox(
              constraints: BoxConstraints(maxHeight: height * .11),
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 4),
                child: Text(
                  _error ?? list.issues.join('   '),
                  style: TextStyle(fontSize: 12, color: _error != null ? palette.danger : palette.textMuted),
                ),
              ),
            ),
          Expanded(
            child: count == 0 && !_loading && _error == null && list.issues.isEmpty
                ? Center(
                    child: SingleChildScrollView(
                      padding: const EdgeInsets.all(18),
                      child: Text(
                        s.photoCandidatesEmpty,
                        textAlign: TextAlign.center,
                        style: TextStyle(color: palette.textMuted),
                      ),
                    ),
                  )
                : GridView.builder(
                    key: PageStorageKey('actor-photos-$_album'),
                    padding: const EdgeInsets.all(12),
                    gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(
                      maxCrossAxisExtent: 154,
                      mainAxisSpacing: 8,
                      crossAxisSpacing: 8,
                      childAspectRatio: .75,
                    ),
                    itemCount: count,
                    itemBuilder: (_, index) => _card(list.candidates[index]),
                  ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(12, 4, 12, 8),
              child: Row(
                children: [
                  if (_album == 'life') ...[
                    IconButton.filledTonal(
                      tooltip: s.articleLink,
                      onPressed: _applying ? null : _enterArticle,
                      icon: const Icon(Icons.add_link_rounded),
                    ),
                    const SizedBox(width: 8),
                  ],
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: _applying ? null : _uploadLocal,
                      icon: const Icon(Icons.upload_rounded),
                      label: Text(s.uploadLocalPhoto),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
