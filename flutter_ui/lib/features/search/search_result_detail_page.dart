import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/models/search_models.dart';
import '../../core/models/video_item.dart';
import '../../core/native_bridge.dart';
import '../player/builtin_player_page.dart';
import '../downloads/downloads.dart';
import '../shared/detail_layout.dart';
import '../shared/openaver_image.dart';
import '../showcase/sample_gallery_viewer.dart';
import '../showcase/video_detail_sheet.dart';
import 'search_cover.dart';

class SearchResultDetailPage extends ConsumerStatefulWidget {
  const SearchResultDetailPage({
    super.key,
    required this.results,
    required this.initialIndex,
    required this.localStatus,
    required this.wishlistedNumbers,
    required this.onToggleWishlist,
    required this.onSearchActor,
    this.onLocalVideoDeleted,
  });

  final List<SearchResultItem> results;
  final int initialIndex;
  final Map<String, LocalStatusInfo> localStatus;
  final Set<String> wishlistedNumbers;
  final Future<bool?> Function(SearchResultItem item) onToggleWishlist;
  final ValueChanged<String> onSearchActor;
  final void Function(String path, String? number)? onLocalVideoDeleted;

  @override
  ConsumerState<SearchResultDetailPage> createState() => _SearchResultDetailPageState();
}

class _SearchResultDetailPageState extends ConsumerState<SearchResultDetailPage> {
  late final PageController _pageController;
  late int _index;
  late Set<String> _wishlisted;
  final _translatedTitles = <SearchResultItem, String>{};
  final _translating = <SearchResultItem>{};

  @override
  void initState() {
    super.initState();
    _index = widget.initialIndex.clamp(
      0,
      widget.results.isEmpty ? 0 : widget.results.length - 1,
    );
    _pageController = PageController(initialPage: _index);
    _wishlisted = Set<String>.from(widget.wishlistedNumbers);
  }

  @override
  void dispose() {
    _pageController.dispose();
    super.dispose();
  }

  Future<void> _toggleBookmark(SearchResultItem item) async {
    final nextState = await widget.onToggleWishlist(item);
    if (nextState == null || !mounted) return;
    final key = item.number.toUpperCase();
    setState(() {
      if (nextState) {
        _wishlisted.add(key);
      } else {
        _wishlisted.remove(key);
      }
    });
  }

  Future<void> _translateTitle(SearchResultItem item) async {
    final strings = ref.read(stringsProvider);
    final api = ref.read(apiClientProvider);
    if (_translating.contains(item)) return;
    setState(() => _translating.add(item));
    void notice(String message) {
      if (!mounted || ref.read(apiClientProvider) != api) return;
      final id = item.number.trim();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(id.isEmpty ? message : '$id · $message')),
      );
    }

    try {
      final resp = await api.postJson('/api/translate', data: {
        'kind': 'title',
        'text': item.title,
        'mode': 'translate',
        'actors': item.actors,
        'number': item.number,
        'force': true,
      });
      if (!mounted || ref.read(apiClientProvider) != api) return;
      final res = (resp['result'] as String?)?.trim() ?? '';
      if (resp['skipped'] == true) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(strings.alreadyTargetLanguage)),
        );
      } else if (resp['success'] == true && res.isNotEmpty) {
        setState(() => _translatedTitles[item] = res);
      } else {
        notice((resp['message'] ?? resp['error'] ?? strings.translateFailed).toString());
      }
    } catch (e) {
      debugPrint('search detail translation error: ${e.runtimeType}');
      notice(strings.requestFailed('${e.runtimeType}'));
    } finally {
      if (mounted) setState(() => _translating.remove(item));
    }
  }

  Future<void> _openInLibrary(ApiClient api, String number, LocalStatusInfo local) async {
    final strings = ref.read(stringsProvider);
    bool ownsLookup() => ref.read(apiClientProvider) == api &&
        ModalRoute.of(context)?.isCurrent == true &&
        widget.results[_index].number.trim().toUpperCase() == number &&
        widget.localStatus[number]?.primaryPath == local.primaryPath;
    try {
      final resp = await api.getJson(
        '/api/showcase/video',
        queryParameters: {'path': local.primaryPath, 'mobile_view': true},
      );
      if (!mounted || !ownsLookup()) return;
      if (resp['success'] == true && resp['video'] is Map) {
        final video = VideoItem.fromJson(Map<String, dynamic>.from(resp['video'] as Map));
        final refresh = ref.read(libraryRevisionProvider.notifier).refreshOnCommit(api);
        final notifyDeleted = widget.onLocalVideoDeleted;
        await Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => VideoDetailPage(
              videos: [video],
              initialIndex: 0,
              onVideoUpdated: (_) => refresh(),
              onVideoDeleted: (deletedPath) {
                if (!refresh()) return;
                notifyDeleted?.call(deletedPath, deletedPath == video.path ? number : null);
              },
              onSelectActress: (name) {
                Navigator.of(context).pop();
                widget.onSearchActor(name);
              },
              onSelectTag: (tag) {
                ref.read(showcaseActressFilterProvider.notifier).setActress(null);
                ref.read(showcaseSearchTextFilterProvider.notifier).setText(null);
                ref.read(showcaseTagFilterProvider.notifier).setTag(tag);
                ref.read(activeTabProvider.notifier).setTab(0);
                if (mounted) Navigator.of(context).pop();
              },
              onSelectFilterText: (term) {
                ref.read(showcaseActressFilterProvider.notifier).setActress(null);
                ref.read(showcaseTagFilterProvider.notifier).setTag(null);
                ref.read(showcaseSearchTextFilterProvider.notifier).setText(term);
                ref.read(activeTabProvider.notifier).setTab(0);
                if (mounted) Navigator.of(context).pop();
              },
            ),
          ),
        );
      } else {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(strings.videoNotInLibrary)),
        );
      }
    } catch (e) {
      debugPrint('openInLibrary error: $e');
      if (mounted && ownsLookup()) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(strings.requestFailed('$e'))),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final api = ref.watch(apiClientProvider);
    final strings = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);

    if (widget.results.isEmpty) {
      return Scaffold(appBar: AppBar(), body: const SizedBox.shrink());
    }

    return Scaffold(
      backgroundColor: palette.canvas,
      appBar: AppBar(
        title: Text(
          strings.searchResultDetailTitle(_index + 1, widget.results.length),
          style: const TextStyle(fontSize: 16),
        ),
      ),
      body: PageView.builder(
        controller: _pageController,
        itemCount: widget.results.length,
        onPageChanged: (idx) => setState(() => _index = idx),
        itemBuilder: (_, idx) {
          final item = widget.results[idx];
          final number = item.number.trim().toUpperCase();
          final local = widget.localStatus[number];
          final saved = _wishlisted.contains(item.number.toUpperCase());
          final translated = _translatedTitles[item] ?? item.translatedTitle;
          final translating = _translating.contains(item);
          final coverUrl = proxySearchImage(item.cover);
          final sampleProxies = item.sampleImages.map(proxySearchImage).where((u) => u.isNotEmpty).toList();
          final gallery = [if (coverUrl.isNotEmpty) coverUrl, ...sampleProxies];

          return ListView(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
            children: [
              GestureDetector(
                onTap: gallery.isEmpty
                    ? null
                    : () => Navigator.of(context).push(
                          MaterialPageRoute<void>(
                            builder: (_) => SampleGalleryViewer(
                              api: api,
                              imageUrls: gallery,
                              initialIndex: 0,
                              title: item.title,
                            ),
                          ),
                        ),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(14),
                  child: AspectRatio(
                    aspectRatio: 16 / 10,
                    child: SearchCover(api: api, item: item, detail: true),
                  ),
                ),
              ),
              const SizedBox(height: 14),
              Wrap(
                spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  if (item.number.isNotEmpty)
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                      decoration: BoxDecoration(
                        color: Theme.of(context).colorScheme.primaryContainer,
                        borderRadius: BorderRadius.circular(6),
                      ),
                      child: Text(
                        item.number,
                        style: TextStyle(fontWeight: FontWeight.w700, color: Theme.of(context).colorScheme.onPrimaryContainer),
                      ),
                    ),
                  if (item.source.isNotEmpty) Chip(label: Text(item.source)),
                  if (local?.exists == true)
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                      decoration: BoxDecoration(
                        color: Theme.of(context).colorScheme.primaryContainer,
                        borderRadius: BorderRadius.circular(6),
                      ),
                      child: Text(
                        strings.inLibraryBadge,
                        style: TextStyle(color: Theme.of(context).colorScheme.onPrimaryContainer, fontSize: 12, fontWeight: FontWeight.w600),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 10),
              SelectableText(
                translated.isNotEmpty ? translated : item.title,
                style: TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                  color: palette.textPrimary,
                  height: 1.35,
                ),
              ),
              if (translated.isNotEmpty && translated != item.title) ...[
                const SizedBox(height: 4),
                Text(item.title, style: TextStyle(fontSize: 12.5, color: palette.textMuted)),
              ],
              const SizedBox(height: 10),
              DetailActions(
                children: [
                  if (local?.exists == true) ...[
                    FilledButton.icon(
                      onPressed: () {
                        Navigator.of(context).push(
                          MaterialPageRoute<void>(
                            builder: (_) => BuiltInPlayerPage(
                              api: api,
                              title: item.title,
                              partPaths: local!.partPaths,
                              partTokens: local.partTokens,
                            ),
                          ),
                        );
                      },
                      icon: const Icon(Icons.play_arrow_rounded),
                      label: Text(strings.builtinPlayer),
                    ),
                    OutlinedButton.icon(
                      onPressed: () {
                        String? partsJson;
                        if (local!.partPaths.length > 1) {
                          partsJson = jsonEncode([
                            for (var i = 0; i < local.partPaths.length; i++)
                              {
                                'path': local.partPaths[i],
                                'label': i < local.partTokens.length ? local.partTokens[i] : 'Part ${i + 1}',
                              },
                          ]);
                        }
                        NativeBridge.instance.openExternalPlayer(
                          path: local.primaryPath,
                          partsJson: partsJson,
                        );
                      },
                      icon: const Icon(Icons.open_in_new_rounded, size: 18),
                      label: Text(strings.externalPlayer),
                    ),
                    FilledButton.tonalIcon(
                      onPressed: () => _openInLibrary(api, number, local!),
                      icon: const Icon(Icons.library_books_outlined, size: 18),
                      label: Text(strings.viewInLibrary),
                    ),
                  ] else ...[
                    FilledButton.icon(
                      onPressed: () => openDownload(context, item: item),
                      icon: const Icon(Icons.download_rounded, size: 20),
                      label: Text(strings.dl('direct'), textAlign: TextAlign.center),
                    ),
                    OutlinedButton.icon(
                      onPressed: () => _toggleBookmark(item),
                      icon: Icon(saved ? Icons.bookmark_rounded : Icons.bookmark_add_outlined),
                      label: Text(saved ? strings.wishlisted : strings.addWishlist),
                    ),
                  ],
                  OutlinedButton.icon(
                    icon: translating
                        ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.translate_rounded, size: 16),
                    label: Text(strings.translateAi),
                    onPressed: translating ? null : () => _translateTitle(item),
                  ),
                  if (item.url.isNotEmpty)
                    OutlinedButton.icon(
                      icon: const Icon(Icons.public_rounded, size: 16),
                      label: Text(strings.openOriginalUrl),
                      onPressed: () => NativeBridge.instance.openExternalUrl(item.url),
                    ),
                ],
              ),
              const SizedBox(height: 14),
              DetailMetadata(
                entries: [
                  if (item.date.isNotEmpty) DetailEntry(strings.releaseLabel, item.date),
                  if (item.duration != null) DetailEntry(strings.durationLabel, '${item.duration} min'),
                  if (item.maker.isNotEmpty) DetailEntry(strings.makerLabel, item.maker),
                  if (item.director.isNotEmpty) DetailEntry(strings.directorLabel, item.director),
                  if (item.series.isNotEmpty) DetailEntry(strings.seriesLabel, item.series),
                  if (item.label.isNotEmpty) DetailEntry(strings.labelLabel, item.label),
                ],
              ),
              if (item.actors.isNotEmpty) ...[
                const SizedBox(height: 14),
                Text(strings.actresses, style: TextStyle(fontWeight: FontWeight.w700, color: palette.textPrimary)),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: item.actors
                      .map(
                        (actor) => ActionChip(
                          avatar: const Icon(Icons.person_rounded, size: 15),
                          label: Text(actor),
                          onPressed: () {
                            Navigator.of(context).pop();
                            widget.onSearchActor(actor);
                          },
                        ),
                      )
                      .toList(),
                ),
              ],
              if (item.tags.isNotEmpty) ...[
                const SizedBox(height: 14),
                Text(strings.tagsLabel, style: TextStyle(fontWeight: FontWeight.w700, color: palette.textPrimary)),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: item.tags.map((t) => Chip(label: Text(t))).toList(),
                ),
              ],
              if (sampleProxies.isNotEmpty) ...[
                const SizedBox(height: 16),
                Text(
                  '${strings.sampleImages} (${sampleProxies.length})',
                  style: TextStyle(fontWeight: FontWeight.w700, color: palette.textPrimary),
                ),
                const SizedBox(height: 8),
                SizedBox(
                  height: 120,
                  child: ListView.separated(
                    scrollDirection: Axis.horizontal,
                    itemCount: sampleProxies.length,
                    separatorBuilder: (_, _) => const SizedBox(width: 8),
                    itemBuilder: (_, sIdx) {
                      return GestureDetector(
                        onTap: () => Navigator.of(context).push(
                          MaterialPageRoute<void>(
                            builder: (_) => SampleGalleryViewer(
                              api: api,
                              imageUrls: sampleProxies,
                              initialIndex: sIdx,
                              title: item.title,
                            ),
                          ),
                        ),
                        child: ClipRRect(
                          borderRadius: BorderRadius.circular(10),
                          child: AspectRatio(
                            aspectRatio: 16 / 10,
                            child: OpenAverNetworkImage(
                              api: api,
                              url: sampleProxies[sIdx],
                              targetDecodeWidth: 420,
                            ),
                          ),
                        ),
                      );
                    },
                  ),
                ),
              ],
            ],
          );
        },
      ),
    );
  }
}
