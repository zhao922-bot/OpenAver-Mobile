import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/models/video_item.dart';
import '../../core/native_bridge.dart';
import '../player/builtin_player_page.dart';

typedef _ResumeTarget = ({LatestPlayback entry, VideoItem video, int index});

class ContinueWatchingTile extends ConsumerStatefulWidget {
  const ContinueWatchingTile({super.key, required this.api});

  final ApiClient api;

  @override
  ConsumerState<ContinueWatchingTile> createState() =>
      _ContinueWatchingTileState();
}

class _ContinueWatchingTileState extends ConsumerState<ContinueWatchingTile> {
  late Future<_ResumeTarget?> _target = _resolve();
  bool _busy = false;

  Future<_ResumeTarget?> _resolve() async {
    final entry = await NativeBridge.instance.readLatestPlayback();
    if (!mounted || entry == null) return null;
    // Only the current library can supply the playlist. Never fall back to a
    // title match or play paths solely because they were saved locally.
    final result = await widget.api.getJson(
      '/api/showcase/video/lookup',
      queryParameters: {
        'path': entry.path, 'mobile_view': true,
        if (entry.identity.isNotEmpty) 'include_identity': true,
      },
    );
    final raw = result['video'];
    if (result['success'] != true || raw is! Map<String, dynamic>) return null;
    final video = VideoItem.fromJson(raw);
    if (entry.identity.isNotEmpty) {
      if (result['playback_identity'] != entry.identity) return null;
    } else if (entry.title.isNotEmpty && video.title.isNotEmpty &&
        entry.title != video.title && entry.title != video.originalTitle) {
      // Older installations had only path and title. Preserve the bookmark,
      // but do not show its position beside an unrelated title.
      return null;
    }
    final index = video.playbackPaths.indexOf(entry.path);
    return index < 0 ? null : (entry: entry, video: video, index: index);
  }

  String _title(_ResumeTarget target) {
    if (target.video.title.isNotEmpty) return target.video.title;
    if (target.entry.title.isNotEmpty) return target.entry.title;
    if (target.video.number.isNotEmpty) return target.video.number;
    return Uri.tryParse(target.entry.path)?.pathSegments.lastOrNull ?? '';
  }

  Future<void> _open(_ResumeTarget shown) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final fresh = await _resolve();
      if (!mounted ||
          ModalRoute.isCurrentOf(context) != true ||
          ref.read(activeTabProvider) != 0) {
        return;
      }
      if (fresh == null ||
          fresh.entry.revision != shown.entry.revision ||
          fresh.entry.path != shown.entry.path) {
        _target = Future.value(fresh);
        return;
      }
      final video = fresh.video;
      final player = BuiltInPlayerPage(
        api: widget.api,
        title: _title(fresh),
        partPaths: video.playbackPaths,
        partTokens: video.partTokens,
        initialPartIndex: fresh.index,
      );
      final route = MaterialPageRoute<void>(builder: (_) => player);
      await Navigator.of(context).push(route);
      if (mounted) _target = _resolve();
    } catch (_) {
      if (mounted) {
        _target = Future.value(null);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(ref.read(stringsProvider).loadLibraryFailed)),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _remove(LatestPlayback entry) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await NativeBridge.instance.removeLatestPlayback(entry);
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(ref.read(stringsProvider).saveFailed)),
        );
      }
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _target = _resolve();
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final strings = ref.watch(stringsProvider);
    return FutureBuilder<_ResumeTarget?>(
      future: _target,
      builder: (context, snapshot) {
        final target = snapshot.data;
        if (snapshot.connectionState != ConnectionState.done ||
            target == null) {
          return const SizedBox.shrink();
        }
        final tokens = target.video.partTokens;
        final label =
            target.index < tokens.length && tokens[target.index].isNotEmpty
            ? tokens[target.index]
            : target.entry.partLabel;
        // A filter can leave a single *real* CD visible. Keep its label but
        // never manufacture a disc number for an ordinary single file.
        final part = label.isNotEmpty
            ? label.toUpperCase()
            : target.video.isMultipart ? strings.playbackPart(target.index + 1) : '';
        String clock(Duration value) {
          final seconds = (value.inSeconds % 60).toString().padLeft(2, '0');
          final minutes = value.inMinutes;
          if (minutes < 60) return '$minutes:$seconds';
          final mm = (minutes % 60).toString().padLeft(2, '0');
          return '${value.inHours}:$mm:$seconds';
        }
        final position = target.entry.position;
        final remaining = target.entry.duration - position;
        final progress = [
          if (part.isNotEmpty) part,
          clock(position),
          if (part.isEmpty && remaining.inSeconds > 0) strings.timeLeft(clock(remaining)),
        ].join(' · ');
        final scheme = Theme.of(context).colorScheme;
        return Card(
          margin: const EdgeInsets.fromLTRB(10, 2, 10, 5),
          clipBehavior: Clip.antiAlias,
          child: ListTile(
            dense: true,
            minLeadingWidth: 40,
            horizontalTitleGap: 12,
            contentPadding: const EdgeInsets.only(left: 12, right: 4),
            leading: Container(
              width: 40,
              height: 40,
              decoration: BoxDecoration(
                color: scheme.primaryContainer,
                borderRadius: BorderRadius.circular(12),
              ),
              child: Icon(
                Icons.play_arrow_rounded,
                color: scheme.onPrimaryContainer,
                size: 26,
              ),
            ),
            title: Text(
              strings.continueWatching,
              style: TextStyle(
                color: scheme.secondary,
                fontWeight: FontWeight.w600,
                fontSize: 13,
              ),
            ),
            subtitle: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _title(target),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
                Text(
                  progress,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ],
            ),
            trailing: IconButton(
              tooltip: strings.removeContinueWatching,
              icon: const Icon(Icons.close_rounded),
              onPressed: _busy ? null : () => _remove(target.entry),
            ),
            onTap: _busy ? null : () => _open(target),
          ),
        );
      },
    );
  }
}
