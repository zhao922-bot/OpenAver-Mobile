import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../../core/api_client.dart';
import '../../core/app_providers.dart';
import '../../core/l10n.dart';
import '../../core/actor_source_strings.dart';

Map<String, String> profileLabels(AppStrings s) => {
  'name_en': s.profileLatin,
  'nickname': s.profileNick,
  'birth': s.birthLabel,
  'height': s.heightLabel,
  'cup': s.cupLabel,
  'bust': s.profileBust,
  'waist': s.profileWaist,
  'hip': s.profileHip,
  'hometown': s.hometownLabel,
  'hobby': s.hobbyLabel,
  'agency': s.profileAgency,
  'debut_work': s.profileDebut,
  'blog_url': s.profileSocial,
  'official_url': s.profileWebsite,
};

const _base = '/api/actresses/cards';

class ActorEditor extends ConsumerStatefulWidget {
  const ActorEditor({super.key, required this.name, required this.onChanged});
  final String name;
  final ValueChanged<bool> onChanged;

  @override
  ConsumerState<ActorEditor> createState() => _ActorEditorState();
}

class _ActorEditorState extends ConsumerState<ActorEditor> {
  late final ApiClient _api;
  final _scroll = ScrollController();
  final _fields = <String, TextEditingController>{};
  final _baseline = <String, String>{};
  final _locked = <String>{};
  Map<String, dynamic>? _card;
  bool _busy = false;
  bool _dirty = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _api = ref.read(apiClientProvider);
    _load();
  }

  @override
  void dispose() {
    _scroll.dispose();
    for (final c in _fields.values) {
      c.dispose();
    }
    super.dispose();
  }

  bool get _current => mounted && ref.read(apiClientProvider) == _api;

  void _populate(Map<String, dynamic> data) {
    final values = Map<String, dynamic>.from(data['fields'] as Map);
    _baseline
      ..clear()
      ..['name'] = data['name'] as String
      ..['aliases'] = (data['aliases'] as List).join(', ');
    for (final key in profileLabels(ref.read(stringsProvider)).keys) {
      final text = values[key]?.toString() ?? '';
      _baseline[key] = key == 'height'
          ? text.replaceFirst(RegExp(r'cm$'), '')
          : text;
    }
    for (final e in _baseline.entries) {
      (_fields[e.key] ??= TextEditingController()).text = e.value;
    }
    _locked
      ..clear()
      ..addAll((data['locked'] as List).cast<String>());
    _card = data;
    _dirty = false;
  }

  String _message(Map<String, dynamic> data) {
    final s = ref.read(stringsProvider);
    final key = data['field']?.toString() ?? '';
    final label =
        {
          'aliases': s.aliases,
          'name': s.aliasPrimaryHint,
          ...profileLabels(s),
        }[key] ??
        key;
    return switch (data['code']) {
      'alias_conflict' => '$key · ${s.profileConflict}',
      'invalid' => '$label · ${s.profileInvalid}',
      'stale' || 'missing' || 'same' => s.profileStale,
      _ => s.saveFailed,
    };
  }

  Future<void> _load() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final data = await _api.getJson(
        '$_base/info',
        queryParameters: {'name': widget.name},
      );
      if (!_current) return;
      if (data['success'] == true) {
        _populate(data);
      } else {
        _error = _message(data);
      }
    } catch (_) {
      if (_current) _error = ref.read(stringsProvider).saveFailed;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _notice(String text) {
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(text)));
  }

  Future<bool> _confirm(String title, String text) async {
    final s = ref.read(stringsProvider);
    return await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: Text(title),
            content: Text(text),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(ctx),
                child: Text(s.cancel),
              ),
              FilledButton(
                onPressed: () => Navigator.pop(ctx, true),
                child: Text(s.confirm),
              ),
            ],
          ),
        ) ??
        false;
  }

  Future<void> _write(String op, Map<String, dynamic> payload) async {
    if (!_current || _busy) return;
    FocusScope.of(context).unfocus();
    final s = ref.read(stringsProvider);
    final refresh = ref
        .read(libraryRevisionProvider.notifier)
        .refreshOnCommit(_api);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final data = await _api.postJson('$_base/$op', data: payload);
      if (data['success'] == true) {
        refresh();
        if (!_current) return;
        widget.onChanged(op != 'edit' || data['name'] != widget.name);
        _populate(data);
        if (_scroll.hasClients) _scroll.jumpTo(0);
        _notice(s.profileSaved);
      } else if (_current) {
        _notice(_message(data));
      }
    } catch (_) {
      if (_current) _notice(s.saveFailed);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _save() async {
    final aliases = _fields['aliases']!.text
        .split(RegExp(r'[,，、;\n；]'))
        .map((n) => n.trim())
        .where((n) => n.isNotEmpty)
        .toSet();
    final name = _fields['name']!.text.trim();
    final removed = (_card!['aliases'] as List)
        .cast<String>()
        .where((n) => !aliases.contains(n) && n != name)
        .toList();
    if (removed.isNotEmpty &&
        !await _confirm(
          ref.read(stringsProvider).profileRemoveAliases,
          removed.join('、'),
        )) {
      return;
    }
    if (!_current) return;
    await _write('edit', {
      'name': _card!['name'],
      'revision': _card!['revision'],
      'primary': name,
      'aliases': aliases.toList(),
      'locked': _locked.toList(),
      'fields': {
        for (final key in profileLabels(ref.read(stringsProvider)).keys)
          if (_fields[key]!.text.trim() != _baseline[key])
            key: _fields[key]!.text.trim(),
      },
    });
  }

  Future<void> _undo() async {
    final s = ref.read(stringsProvider);
    if (_dirty) return _notice(s.profileSaveFirst);
    if (!await _confirm(s.profileUndo, s.profileUndoHint)) return;
    await _write('undo', {
      'name': _card!['name'],
      'revision': _card!['revision'],
    });
  }

  Future<void> _merge() async {
    if (_busy || !_current) return;
    final s = ref.read(stringsProvider);
    if (_dirty) return _notice(s.profileSaveFirst);
    final name = _card!['name'] as String;
    setState(() => _busy = true);
    Map<String, dynamic>? chosen;
    try {
      final resp = await _api.getJson('$_base/choices');
      if (!mounted || !_current) return;
      final reasons = <String,String>{};
      for (final pair in (resp['pairs'] as List? ?? const []).whereType<Map>()) {
        final other = pair['name'] == name ? pair['other'] :
            pair['other'] == name ? pair['name'] : null;
        if (other is String) reasons[other] = s.duplicateReason(pair['reason'] as String);
      }
      final names = (resp['names'] as List)
          .cast<String>()
          .where((n) => n != name)
          .toList();
      setState(() => _busy = false);
      final other = await showModalBottomSheet<String>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (ctx) => _ActorPicker(names: [
          ...names.where(reasons.containsKey),...names.where((n)=>!reasons.containsKey(n)),
        ], s: s, reasons:reasons),
      );
      if (other == null || !_current) return;
      setState(() => _busy = true);
      final preview = await _api.postJson(
        '$_base/preview',
        data: {'name': name, 'other': other},
      );
      if (!mounted || !_current) return;
      if (preview['success'] != true) {
        _notice(_message(preview));
        return;
      }
      setState(() => _busy = false);
      final selected = await showModalBottomSheet<String>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        builder: (ctx) => _Comparison(data: preview, s: s),
      );
      if (selected == null || !_current) return;
      chosen = {
        'name': selected,
        'other': selected == name ? other : name,
        'revision': preview['revision'],
      };
    } catch (_) {
      if (_current) _notice(s.saveFailed);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (chosen != null) await _write('merge', chosen);
  }

  Widget _input(String key, String label) {
    final s = ref.read(stringsProvider);
    final lockable = key != 'name' && key != 'aliases';
    final cm = const {'height', 'bust', 'waist', 'hip'}.contains(key);
    final locked = _locked.contains(key);
    return Padding(
      padding: const EdgeInsets.only(top: 15),
      child: TextField(
        key: ValueKey('actor-$key'),
        controller: _fields[key],
        readOnly: _busy,
        keyboardType: cm
            ? TextInputType.number
            : key.endsWith('_url')
            ? TextInputType.url
            : TextInputType.text,
        maxLines: key == 'aliases' ? 3 : 1,
        minLines: 1,
        onChanged: (_) {
          if (!_dirty) setState(() => _dirty = true);
        },
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
          floatingLabelBehavior: FloatingLabelBehavior.always,
          hintText: key == 'birth' ? 'YYYY-MM-DD' : null,
          suffixText: cm ? 'cm' : null,
          suffixIcon: !lockable
              ? null
              : IconButton(
                  key: ValueKey('lock-$key'),
                  tooltip: locked ? s.profileUnlock : s.profileLock,
                  color: locked
                      ? Theme.of(context).colorScheme.primary
                      : Theme.of(context).colorScheme.outline,
                  icon: Icon(
                    locked ? Icons.lock_rounded : Icons.lock_open_outlined,
                    size: 19,
                  ),
                  onPressed: _busy
                      ? null
                      : () => setState(() {
                          _dirty = true;
                          if (locked) {
                            _locked.remove(key);
                          } else {
                            _locked.add(key);
                          }
                        }),
                ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = ref.watch(stringsProvider);
    final undo = _card?['undo'] as String? ?? '';
    final blocked = _card?['undo_blocked'] == true;
    return PopScope(
      canPop: !_busy && !_dirty,
      onPopInvokedWithResult: (didPop, result) async {
        if (didPop || _busy || !_dirty) return;
        if (await _confirm(s.profileDiscard, _card!['name'] as String) &&
            mounted) {
          if (context.mounted) Navigator.pop(context);
        }
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(s.profileEdit),
          actions: [
            TextButton(
              key: const ValueKey('actor-save'),
              onPressed: _busy || !_dirty ? null : _save,
              child: Text(s.save),
            ),
          ],
        ),
        body: SafeArea(
          child: Column(
            children: [
              if (_busy) const LinearProgressIndicator(),
              if (_error != null)
                Expanded(
                  child: Center(
                    child: TextButton(
                      onPressed: _load,
                      child: Text('$_error · ${s.retry}'),
                    ),
                  ),
                ),
              if (_card != null)
                Expanded(
                  child: SingleChildScrollView(
                    controller: _scroll,
                    padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        OutlinedButton.icon(
                          onPressed: _busy ? null : _merge,
                          icon: const Icon(Icons.merge_rounded),
                          label: Text(s.profileMerge),
                        ),
                        if (undo.isNotEmpty)
                          ListTile(
                            contentPadding: EdgeInsets.zero,
                            leading: const Icon(Icons.undo_rounded),
                            title: Text(s.profileUndo),
                            subtitle: Text(blocked ? s.profileProtected : undo),
                            onTap: blocked || _busy ? null : _undo,
                          ),
                        const SizedBox(height: 8),
                        Text(
                          s.profileHint,
                          style: Theme.of(
                            context,
                          ).textTheme.bodySmall?.copyWith(height: 1.55),
                        ),
                        _input('name', s.aliasPrimaryHint),
                        _input('aliases', s.aliasValuesHint),
                        for (final e in profileLabels(s).entries)
                          _input(e.key, e.value),
                      ],
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class DuplicateActorsPage extends ConsumerStatefulWidget {
  const DuplicateActorsPage({super.key});

  @override
  ConsumerState<DuplicateActorsPage> createState() => _DuplicateActorsPageState();
}

class _DuplicateActorsPageState extends ConsumerState<DuplicateActorsPage> {
  late final ApiClient _api;
  List<Map> _pairs = const [];
  bool _busy = true;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    _api = ref.read(apiClientProvider);
    _load();
  }

  bool get _current => mounted && ref.read(apiClientProvider) == _api;
  Future<void> _load() async {
    setState(() { _busy = true; _failed = false; });
    try {
      final response = await _api.getJson('$_base/duplicates');
      if (!_current) return;
      _pairs = (response['pairs'] as List).whereType<Map>().toList();
    } catch (_) {
      if (_current) _failed = true;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _review(Map pair) async {
    if (!_current || _busy) return;
    final s=ref.read(stringsProvider);
    final refresh=ref.read(libraryRevisionProvider.notifier).refreshOnCommit(_api);
    final names=[pair['name'] as String,pair['other'] as String];
    setState(()=>_busy=true);
    try {
      final preview=await _api.postJson('$_base/preview',data:{'name':names.first,'other':names.last});
      if(!mounted || !_current) return;
      if(preview['success']!=true) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(s.profileStale)));
        await _load();
        return;
      }
      setState(()=>_busy=false);
      final selected = await showModalBottomSheet<String>(
        context:context,isScrollControlled:true,useSafeArea:true,
        builder:(ctx)=>_Comparison(data:preview,s:s),
      );
      if (selected==null || !_current) return;
      setState(()=>_busy=true);
      final result=await _api.postJson('$_base/merge',data:{
        'name':selected,'other':names.firstWhere((value)=>value!=selected),'revision':preview['revision'],
      });
      if (result['success']==true) refresh();
      if (!mounted || !_current) return;
      final message = result['success']==true ? s.profileSaved :
          result['code']=='alias_conflict' ? s.profileConflict : s.profileStale;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content:Text(message),persist:false,duration:const Duration(seconds:3),
        action:result['success']==true ? SnackBarAction(
          label:s.profileEdit,
          onPressed:() async {
            if(!mounted) return;
            await Navigator.of(context).push<void>(MaterialPageRoute(
              builder:(_)=>ActorEditor(name:selected,onChanged:(_){})));
            if(_current) await _load();
          },
        ) : null,
      ));
      await _load();
    } catch (_) {
      if (mounted && _current) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(s.saveFailed)));
      }
    } finally {
      if(mounted) setState(()=>_busy=false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s=ref.watch(stringsProvider);
    final theme=Theme.of(context);
    return Scaffold(
      appBar:AppBar(
        title:Text(s.reviewDuplicates),
        actions:[IconButton(tooltip:s.retry,onPressed:_busy?null:_load,icon:const Icon(Icons.refresh_rounded))],
      ),
      body:SafeArea(child:Column(children:[
        if (_busy) const LinearProgressIndicator(),
        Expanded(child:ListView.builder(
          padding:const EdgeInsets.fromLTRB(14,8,14,24),
          itemCount:_pairs.length+1,
          itemBuilder:(ctx,i) {
            if (i==0) {
              return Padding(
                padding:const EdgeInsets.fromLTRB(6,0,6,16),
                child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
                  Text(s.duplicateHint,style:theme.textTheme.bodyMedium?.copyWith(height:1.55)),
                  if (_failed || (!_busy && _pairs.isEmpty)) ...[
                    const SizedBox(height:36),
                    Text(_failed?s.loadLibraryFailed:s.noDuplicate,style:theme.textTheme.bodyMedium),
                  ],
                ]),
              );
            }
            final pair=_pairs[i-1];
            return Card(
              clipBehavior:Clip.antiAlias,
              elevation:0,
              child:ListTile(
                contentPadding:const EdgeInsets.symmetric(horizontal:16,vertical:6),
                title:Text('${pair['name']}   ↔   ${pair['other']}'),
                subtitle:Text(s.duplicateReason(pair['reason'] as String)),
                trailing:const Icon(Icons.compare_arrows_rounded),
                onTap:_busy?null:()=>_review(pair),
              ),
            );
          },
        )),
      ])),
    );
  }
}

class _ActorPicker extends StatefulWidget {
  const _ActorPicker({required this.names, required this.s, required this.reasons});
  final Map<String,String> reasons;
  final List<String> names;
  final AppStrings s;
  @override
  State<_ActorPicker> createState() => _PickerState();
}

class _PickerState extends State<_ActorPicker> {
  String query = '';
  @override
  Widget build(BuildContext context) {
    final names = widget.names
        .where((n) => n.toLowerCase().contains(query))
        .toList();
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: FractionallySizedBox(
        heightFactor: .86,
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(18, 18, 18, 8),
              child: TextField(
                onChanged: (v) =>
                    setState(() => query = v.trim().toLowerCase()),
                decoration: InputDecoration(
                  labelText: widget.s.actressNameHint,
                  prefixIcon: const Icon(Icons.search_rounded),
                  border: const OutlineInputBorder(),
                ),
              ),
            ),
            Expanded(
              child: names.isEmpty
                  ? Center(child: Text(widget.s.emptyActresses))
                  : ListView.builder(
                      itemCount: names.length,
                      itemBuilder: (ctx, i) => ListTile(
                        title: Text(names[i]),
                        subtitle: widget.reasons[names[i]] == null ? null :
                            Text(widget.reasons[names[i]]!),
                        trailing: const Icon(Icons.compare_arrows_rounded),
                        onTap: () => Navigator.pop(context, names[i]),
                      ),
                    ),
            ),
          ],
        ),
      ),
    );
  }
}

class _Comparison extends StatefulWidget {
  const _Comparison({required this.data, required this.s});
  final Map<String, dynamic> data;
  final AppStrings s;

  @override
  State<_Comparison> createState() => _ComparisonState();
}

class _ComparisonState extends State<_Comparison> {
  String? selected;

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final sides = [widget.data['keep'] as Map, widget.data['other'] as Map];
    String value(Map side, String key) => switch (key) {
      'aliases' => (side['aliases'] as List).join('、'),
      'count' => s.videosUnit(side['count'] as int),
      _ => side['fields'][key]?.toString() ?? '',
    };
    final t = Theme.of(context);
    return FractionallySizedBox(
      heightFactor: .9,
      child: SafeArea(
        top: false,
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(18, 18, 18, 6),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      s.profileCompare,
                      style: t.textTheme.titleLarge,
                    ),
                  ),
                  IconButton(
                    onPressed: () => Navigator.pop(context),
                    icon: const Icon(Icons.close),
                  ),
                ],
              ),
            ),
            Expanded(
              child: ListView(
                padding: const EdgeInsets.symmetric(horizontal: 18),
                children: [
                  Text(
                    s.profileMergeHint,
                    style: t.textTheme.bodySmall?.copyWith(height: 1.5),
                  ),
                  const SizedBox(height: 14),
                  Text(s.profileKeep, style: t.textTheme.labelLarge),
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      for (final side in sides)
                        Expanded(
                          child: Padding(
                            padding: const EdgeInsets.only(right: 4),
                            child: ChoiceChip(
                              label: Text(
                                side['name'] as String,
                                maxLines: 3,
                                overflow: TextOverflow.ellipsis,
                              ),
                              selected: side['name'] == selected,
                              onSelected: (_) => setState(
                                () => selected = side['name'] as String,
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                  for (final field in {
                    'count': s.profileAffected,
                    'aliases': s.aliases,
                    ...profileLabels(s),
                  }.entries)
                    if (sides.any(
                      (side) =>
                          value(side, field.key).isNotEmpty ||
                          (side['locked'] as List).contains(field.key),
                    )) ...[
                      const Divider(height: 20),
                      Text(
                        field.value,
                        style: t.textTheme.labelSmall?.copyWith(
                          color: t.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      const SizedBox(height: 5),
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          for (final side in sides)
                            Expanded(
                              child: Padding(
                                padding: const EdgeInsets.only(right: 6),
                                child: Row(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    if ((side['locked'] as List).contains(
                                      field.key,
                                    ))
                                      const Icon(
                                        Icons.lock_outline_rounded,
                                        size: 16,
                                      ),
                                    Expanded(
                                      child: Text(
                                        value(side, field.key).isEmpty
                                            ? '—'
                                            : value(side, field.key),
                                        style: TextStyle(
                                          fontWeight: side['name'] == selected
                                              ? FontWeight.w600
                                              : null,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                        ],
                      ),
                    ],
                  const SizedBox(height: 16),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(18, 10, 18, 14),
              child: SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: selected==null?null:() => Navigator.pop(context, selected),
                  child: Text(
                    '${s.profileApply} · ${s.videosUnit(widget.data["affected"] as int)}',
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
