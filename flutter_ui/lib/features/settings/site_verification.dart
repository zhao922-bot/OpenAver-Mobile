import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/verification_labels.dart';
import 'source_feedback.dart';

const _sites = {
  'jable': 'Jable',
  'javlibrary': 'JavLibrary',
  'fc-javten': 'FC2-javten',
};
const _running = {'checking', 'queued', 'verifying'};

class SiteVerificationTile extends ConsumerWidget {
  const SiteVerificationTile({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final strings = ref.watch(stringsProvider);
    final palette = OpenAverPalette.of(context);
    return ListTile(
      key: const Key('site-verification'),
      leading: Icon(Icons.verified_user_outlined, color: palette.accent),
      title: Text(strings.verificationTitle),
      subtitle: Text(
        _sites.values.join(' · '),
        style: TextStyle(fontSize: 13, color: palette.textSecondary),
      ),
      trailing: const Icon(Icons.chevron_right_rounded),
      onTap: () => showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        showDragHandle: true,
        builder: (_) => Consumer(
          builder: (context, ref, _) {
            final api = ref.watch(apiClientProvider);
            return _VerificationSheet(
              key: ObjectKey(api),
              api: api,
              strings: ref.watch(stringsProvider),
            );
          },
        ),
      ),
    );
  }
}

class _VerificationSheet extends StatefulWidget {
  const _VerificationSheet({
    super.key,
    required this.api,
    required this.strings,
  });
  final ApiClient api;
  final AppStrings strings;

  @override
  State<_VerificationSheet> createState() => _VerificationSheetState();
}

class _VerificationSheetState extends State<_VerificationSheet> {
  final _cancel = CancelToken();
  Timer? _watch;
  int _revision = 0;
  Map<String, Map>? _sitesState;
  String? _checking;
  bool _error = false;
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _watch?.cancel();
    _cancel.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    final revision = ++_revision;
    _watch?.cancel();
    setState(() => _loading = true);
    try {
      final reply = await widget.api.getJson(
        '/api/cf/mobile/sessions',
        cancelToken: _cancel,
      );
      if (!mounted || revision != _revision) return;
      final rows = reply['sites'];
      if (rows is! Map || !_sites.keys.any((id) => rows[id] is Map)) {
        throw const FormatException('Site status missing');
      }
      final snapshot = {
        for (final id in _sites.keys)
          id: rows[id] is Map ? rows[id] as Map : const <String, dynamic>{},
      };
      setState(() {
        _sitesState = snapshot;
        _error = false;
      });
      if (snapshot.values.any((item) => _running.contains(item['state']))) {
        _watch = Timer(const Duration(seconds: 2), _load);
      }
    } catch (_) {
      if (mounted && revision == _revision) setState(() => _error = true);
    } finally {
      if (mounted && revision == _revision) setState(() => _loading = false);
    }
  }

  Future<void> _verify(String site) async {
    if (_checking != null || _sitesState?[site]?['available'] != true) return;
    _watch?.cancel();
    ++_revision;
    setState(() {
      _checking = site;
      _loading = false;
    });
    try {
      final reply = await widget.api.postJson(
        '/api/cf/mobile/verify',
        data: {'site': site},
        cancelToken: _cancel,
      );
      if (!mounted) return;
      if (reply['state'] is! String) throw const FormatException('No result');
      setState(() => _sitesState![site] = {...?_sitesState![site], ...reply});
    } catch (_) {
      // The shell may have disconnected. Retry only the passive snapshot.
      if (mounted) setState(() => _error = true);
    } finally {
      if (mounted) setState(() => _checking = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    final strings = widget.strings;
    final palette = OpenAverPalette.of(context);
    final busy =
        _checking != null ||
        (_sitesState?.values.any((item) => _running.contains(item['state'])) ??
            false);
    return SafeArea(
      top: false,
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(context).height * .83,
        ),
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      strings.verificationTitle,
                      style: Theme.of(context).textTheme.titleLarge,
                    ),
                  ),
                  IconButton(
                    tooltip: strings.refresh,
                    onPressed: _loading || busy ? null : _load,
                    icon: const Icon(Icons.refresh_rounded),
                  ),
                  IconButton(
                    tooltip: strings.close,
                    onPressed: () => Navigator.pop(context),
                    icon: const Icon(Icons.close_rounded),
                  ),
                ],
              ),
              Text(
                strings.verificationHint,
                style: TextStyle(height: 1.5, color: palette.textSecondary),
              ),
              const SizedBox(height: 18),
              if (_error) ...[
                Text(
                  strings.probeFailed,
                  style: TextStyle(color: palette.warning),
                ),
                TextButton.icon(
                  key: const Key('retry-verifications'),
                  onPressed: _loading ? null : _load,
                  icon: const Icon(Icons.refresh_rounded),
                  label: Text(strings.retry),
                ),
              ] else if (_sitesState == null)
                const Center(child: CircularProgressIndicator())
              else
                DecoratedBox(
                  decoration: BoxDecoration(
                    color: palette.surfaceHigh,
                    border: Border.all(color: palette.stroke),
                    borderRadius: BorderRadius.circular(18),
                  ),
                  child: Column(
                    children: [
                      for (final entry in _sites.entries) ...[
                        if (entry.key != _sites.keys.first)
                          Divider(
                            height: 1,
                            indent: 16,
                            endIndent: 16,
                            color: palette.stroke,
                          ),
                        _row(entry.key, entry.value, palette, busy),
                      ],
                    ],
                  ),
                ),
              const SizedBox(height: 16),
              Text(
                strings.verificationNote,
                style: TextStyle(
                  fontSize: 13,
                  height: 1.55,
                  color: palette.textMuted,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _row(String id, String name, OpenAverPalette palette, bool busy) {
    final strings = widget.strings;
    final info = _sitesState![id]!;
    final enabled = info['available'] == true;
    final state = !enabled
        ? 'offline'
        : _checking == id
        ? 'checking'
        : info['state']?.toString() ?? 'unknown';
    final active = _running.contains(state);
    final stamp = active ? null : localUnixTime(info['checked_at']);
    final (icon, color) = switch (state) {
      'ready' => (Icons.check_circle_outline_rounded, palette.accent),
      'required' => (Icons.lock_outline_rounded, palette.warning),
      'unknown' ||
      'offline' ||
      'closed' => (Icons.info_outline_rounded, palette.textMuted),
      _ => (Icons.error_outline_rounded, palette.warning),
    };
    final details = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          name,
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 5),
        Row(
          children: [
            if (active)
              const SizedBox.square(
                dimension: 15,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            else
              Icon(icon, size: 16, color: color),
            const SizedBox(width: 5),
            Flexible(
              child: Text(
                strings.verificationState(state),
                style: TextStyle(fontSize: 13, color: palette.textSecondary),
              ),
            ),
          ],
        ),
        if (stamp != null) ...[
          const SizedBox(height: 3),
          Text(stamp, style: TextStyle(fontSize: 12, color: palette.textMuted)),
        ],
      ],
    );
    final action = enabled
        ? FilledButton.tonal(
            key: Key('verify-$id'),
            onPressed: busy ? null : () => _verify(id),
            style: FilledButton.styleFrom(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            ),
            child: Text(
              info['state'] == 'ready' || info['state'] == 'required'
                  ? strings.verifyAgain
                  : strings.checkVerification,
              textAlign: TextAlign.center,
            ),
          )
        : null;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 15),
      child: LayoutBuilder(
        builder: (context, constraints) {
          if (action == null) return details;
          if (constraints.maxWidth < 278 ||
              MediaQuery.textScalerOf(context).scale(14) > 17) {
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [details, const SizedBox(height: 10), action],
            );
          }
          return Row(
            children: [
              Expanded(flex: 3, child: details),
              const SizedBox(width: 8),
              Expanded(flex: 2, child: action),
            ],
          );
        },
      ),
    );
  }
}
