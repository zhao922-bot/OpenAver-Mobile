import 'dart:collection';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/app_theme.dart';
import '../../core/l10n.dart';
import '../../core/library_maintenance_strings.dart';
import '../../core/file_edit_strings.dart';
import '../../core/metadata_labels.dart';
import '../../core/ui_choices.dart';

const metadataBackfillPath = '/api/gallery/backfill-elements';

enum MetadataField {
  cover,
  plot,
  samples,
  tags;

  String label(AppStrings strings) => switch (this) {
    cover => strings.coverLabel,
    plot => strings.plot,
    samples => strings.sampleImages,
    tags => strings.tagsLabel,
  };
}

typedef MetadataSource = ({String id, String label});

class SourceSelection extends UnmodifiableMapView<MetadataField, MetadataSource> {
  SourceSelection(
    Map<MetadataField, MetadataSource> fields,
    this.includeDetails, {
    this.reviewAllTitles = false,
    this.scopeId,
  }) : super(Map.of(fields));

  final bool includeDetails;
  final String? scopeId;
  final bool reviewAllTitles;

  Map<String, Object> get request => {
    'scope_id': ?scopeId,
    'sources': {for (final entry in entries) entry.key.name: entry.value.id},
    if (containsKey(MetadataField.plot) && includeDetails) ...{
      'include_details': true,
      if (reviewAllTitles) 'review_all_titles': true,
    },
  };
}

Future<Map<MetadataField, Map<String, String>>> loadMetadataSources(
  ApiClient api,
  AppStrings strings, {
  List<MetadataField> fields = MetadataField.values,
  void Function(Map)? onScope,
}) async {
  final response = await api.getJson('$metadataBackfillPath/sources',
      queryParameters: onScope == null ? null : {'library': true});
  if (response['scope'] case final Map scope) onScope?.call(scope);
  final sources = response['sources'];
  if (response['success'] != true || sources is! Map) {
    throw FormatException(
      response['error']?.toString() ?? strings.invalidSourceList,
    );
  }
  final options = <MetadataField, Map<String, String>>{};
  for (final field in fields) {
    final rows = sources[field.name];
    if (rows is! List) throw FormatException(strings.invalidSourceList);
    options[field] = {
      for (final row in rows)
        if (row case {'id': final String id, 'label': final String label}
            when id.trim().isNotEmpty &&
                id == id.trim() &&
                id.toLowerCase() != 'auto' &&
                label.trim().isNotEmpty)
          id: label,
    };
  }
  return options;
}

class MetadataSourceSheet extends ConsumerStatefulWidget {
  const MetadataSourceSheet({
    super.key,
    required this.api,
    required this.strings,
    this.videoLabel,
  });

  final ApiClient api;
  final AppStrings strings;
  final String? videoLabel;

  @override
  ConsumerState<MetadataSourceSheet> createState() => _MetadataSourceSheetState();
}

class _MetadataSourceSheetState extends ConsumerState<MetadataSourceSheet> {
  ChoiceGroup get _group =>
      widget.videoLabel == null ? ChoiceGroup.backfill : ChoiceGroup.rescrape;

  final _selected = <MetadataField, MetadataSource>{};
  final _unavailable = <MetadataField, String>{};
  bool _includeDetails = true;
  bool _reviewAllTitles = false;
  Map<MetadataField, Map<String, String>>? _options;
  String? _error;
  bool _submitted = false;
  Map _scope = const {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      _scope = const {};
      final options = await loadMetadataSources(widget.api, widget.strings,
          onScope: widget.videoLabel == null ? (value) => _scope = value : null);
      if (!mounted) return;
      final saved = ref.read(uiChoicesProvider).read(_group);
      _includeDetails = saved['excludeDetails'] != true;
      _selected.clear();
      _unavailable.clear();
      for (final field in MetadataField.values) {
        final id = saved[field.name];
        final label = options[field]?[id];
        if (id is! String || id.isEmpty || id.toLowerCase() == 'auto') continue;
        if (label == null) {
          // Keep this preference, but never submit it or substitute a provider.
          _unavailable[field] = id;
        } else {
          _selected[field] = (id: id, label: label);
        }
      }
      setState(() => _options = options);
    } catch (e) {
      if (mounted) setState(() => _error = widget.strings.requestFailed('$e'));
    }
  }

  void _confirm({bool saveOnly = false}) {
    if (_submitted || (_selected.isEmpty && !saveOnly)) return;
    _submitted = true;
    ref.read(uiChoicesProvider).save(_group, {
      if (!_includeDetails) 'excludeDetails': true,
      for (final entry in _unavailable.entries) entry.key.name: entry.value,
      for (final entry in _selected.entries) entry.key.name: entry.value.id,
    });
    if (saveOnly) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(widget.strings.saved)));
      Navigator.pop(context);
      return;
    }
    Navigator.pop(context, SourceSelection(
      _selected, _includeDetails,
      reviewAllTitles: widget.videoLabel == null && _reviewAllTitles,
      scopeId: _scope['scope_id'] as String?,
    ));
  }

  @override
  Widget build(BuildContext context) {
    final strings = widget.strings;
    final options = _options;
    final videoLabel = widget.videoLabel;
    return SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 16, 20, 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Semantics(
                    header: true,
                    child: Text(
                      videoLabel == null ? strings.metadataBackfill : strings.rescrape,
                      style: Theme.of(context).textTheme.titleLarge,
                    ),
                  ),
                ),
                if (options != null)
                  TextButton(
                    onPressed: () => _confirm(saveOnly: true),
                    child: Text(strings.saveChoicesOnly),
                  ),
                CloseButton(onPressed: () => Navigator.pop(context)),
              ],
            ),
            if (_error != null) ...[
              Semantics(liveRegion: true, child: Text(_error!)),
              TextButton(onPressed: _load, child: Text(strings.retry)),
            ] else if (options == null)
              const LinearProgressIndicator()
            else ...[
              Text(videoLabel == null
                  ? strings.metadataBackfillHint
                  : strings.rescrapeFieldsHint(videoLabel)),
              if (_scope.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(strings.scopeSummary(_scope), style: Theme.of(context).textTheme.bodySmall),
                ),
              for (final field in MetadataField.values) ...[
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  iconEnabledColor: OpenAverPalette.of(context).accent,
                  key: ValueKey(field.name),
                  decoration: InputDecoration(
                    labelText: field.label(strings),
                    helperText: _unavailable.containsKey(field) ? strings.sourceTemporarilySkipped : null,
                    helperMaxLines: 4,
                  ),
                  initialValue: _selected[field]?.id ?? '',
                  isExpanded: true,
                  items: [
                    DropdownMenuItem(value: '', child: Text(strings.skipField)),
                    for (final option in options[field]!.entries)
                      DropdownMenuItem(
                        value: option.key,
                        child: Text(option.value),
                      ),
                  ],
                  onChanged: options[field]!.isEmpty && !_unavailable.containsKey(field)
                      ? null
                      : (id) {
                          final label = options[field]![id];
                          setState(() {
                            _unavailable.remove(field);
                            if (field == MetadataField.plot) _reviewAllTitles = false;
                            if (id == null || label == null) {
                              _selected.remove(field);
                            } else {
                              _selected[field] = (id: id, label: label);
                            }
                          });
                        },
                ),
                if (field == MetadataField.plot && _selected.containsKey(field))
                  SwitchListTile(
                    key: const Key('metadata-include-details'),
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(strings.includeFilmDetails),
                    subtitle: Text('${strings.includeFilmDetailsHint} ${strings.fileEdit('reviewNote')}'),
                    value: _includeDetails,
                    onChanged: (value) => setState(() {
                      _includeDetails = value;
                      if (!value) _reviewAllTitles = false;
                    }),
                  ),
                if (field == MetadataField.plot &&
                    videoLabel == null && _includeDetails && _selected.containsKey(field))
                  CheckboxListTile(
                    key: const Key('metadata-review-all'),
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(strings.fileEdit('reviewAll')),
                    subtitle: Text(strings.fileEdit('reviewAllHint')),
                    value: _reviewAllTitles,
                    onChanged: (value) => setState(() => _reviewAllTitles = value == true),
                  ),
              ],
              if (options.values.every((list) => list.isEmpty))
                Text(strings.noMetadataSources),
              const SizedBox(height: 20),
              FilledButton(
                onPressed: _selected.isEmpty ? null : _confirm,
                child: Text(videoLabel == null
                    ? strings.runMetadataBackfill
                    : strings.replaceSelectedFields),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
