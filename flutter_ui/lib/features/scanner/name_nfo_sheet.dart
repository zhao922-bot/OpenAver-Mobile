part of 'name_check_page.dart';

class _NfoRepair {
  _NfoRepair(Map row)
    : id = row['key'] as String,
      number = row['number'] as String,
      title = row['title'] as String,
      target = row['target'] as String,
      previous = row['previous'] as String? ?? '',
      provider = row['provider'] as String? ?? '',
      source = row['source'] as String,
      cached = row['cached'] == true,
      action = switch (row['kind']) {
        'fill' => 'nfoFill',
        'create' => 'nfoCreate',
        'copy' => 'nfoCopy',
        _ => throw const FormatException('Unknown NFO operation'),
      };

  final String id, number, title, target, previous, provider, source, action;
  final bool cached;

  String attribution(AppStrings s) {
    if (provider.isNotEmpty) {
      return cached ? "$provider · ${s.nameText('cachedTitle')}" : provider;
    }
    return s.nameText(source == 'manual' ? 'manualSource' : source);
  }
}

class _NfoRepairSheet extends StatefulWidget {
  const _NfoRepairSheet(this.strings, this.repairs);
  final AppStrings strings;
  final List<_NfoRepair> repairs;

  @override
  State<_NfoRepairSheet> createState() => _NfoRepairSheetState();
}

class _NfoRepairSheetState extends State<_NfoRepairSheet> {
  static const limit = 500;
  final _checked = <String>{};

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final c = OpenAverPalette.of(context);
    final rows = widget.repairs;
    final full = _checked.length >= limit;
    final all = _checked.length == rows.length || full;
    return FractionallySizedBox(
      heightFactor: .88,
      child: SafeArea(
        top: false,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 12, 8, 4),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      s.nameText('nfoReview'),
                      style: TextStyle(
                        fontSize: 19,
                        color: c.textPrimary,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  IconButton(
                    icon: const Icon(Icons.close_rounded),
                    tooltip: s.cancel,
                    onPressed: () => Navigator.pop(context),
                  ),
                ],
              ),
            ),
            Expanded(
              child: ListView.builder(
                padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
                itemCount: rows.length + 1,
                itemBuilder: (_, index) {
                  if (index == 0) {
                    return Padding(
                      padding: const EdgeInsets.fromLTRB(4, 0, 4, 12),
                      child: Text(
                        s.nameText('nfoNote') +
                            (rows.length > limit
                                ? "\n${s.nameText('nfoLimit')}"
                                : ''),
                        style: TextStyle(
                          color: c.textSecondary,
                          fontSize: 13,
                          height: 1.48,
                        ),
                      ),
                    );
                  }
                  final item = rows[index - 1];
                  final selected = _checked.contains(item.id);
                  return Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: CheckboxListTile(
                      key: Key('nfo-${item.id}'),
                      value: selected,
                      onChanged: full && !selected
                          ? null
                          : (enabled) => setState(() {
                              if (enabled == true) {
                                _checked.add(item.id);
                              } else {
                                _checked.remove(item.id);
                              }
                            }),
                      tileColor: selected
                          ? c.accent.withValues(alpha: .08)
                          : c.surfaceHigh,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(14),
                        side: BorderSide(color: selected ? c.accent : c.stroke),
                      ),
                      contentPadding: const EdgeInsets.fromLTRB(14, 6, 8, 8),
                      title: Wrap(
                        spacing: 8,
                        runSpacing: 4,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          Text(
                            item.number,
                            style: TextStyle(
                              color: c.textPrimary,
                              fontSize: 15,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                          Text(
                            s.nameText(item.action),
                            style: TextStyle(
                              color: c.accent,
                              fontSize: 13,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ],
                      ),
                      subtitle: DefaultTextStyle(
                        style: Theme.of(context).textTheme.bodyMedium!,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            const SizedBox(height: 6),
                            Text(
                              item.title,
                              style: TextStyle(
                                color: c.textPrimary,
                                fontSize: 14,
                                height: 1.4,
                              ),
                            ),
                            const SizedBox(height: 3),
                            Text(
                              item.attribution(s),
                              style: TextStyle(
                                color: c.textSecondary,
                                fontSize: 12,
                              ),
                            ),
                            const SizedBox(height: 6),
                            if (item.previous.isNotEmpty)
                              Text(
                                '${item.previous} →',
                                style: TextStyle(
                                  color: c.textMuted,
                                  fontSize: 12,
                                ),
                              ),
                            Text(
                              item.target,
                              style: TextStyle(
                                color: c.textSecondary,
                                fontSize: 12,
                                height: 1.4,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
            Divider(height: 1, color: c.stroke),
            Padding(
              padding: const EdgeInsets.fromLTRB(10, 8, 14, 12),
              child: Row(
                children: [
                  TextButton.icon(
                    key: const Key('nfo-repair-all'),
                    onPressed: () => setState(() {
                      _checked.clear();
                      if (!all) {
                        _checked.addAll(rows.take(limit).map((e) => e.id));
                      }
                    }),
                    icon: Icon(
                      all
                          ? Icons.check_box_rounded
                          : Icons.check_box_outline_blank_rounded,
                    ),
                    label: Text(s.nameText('nfoAll')),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: FilledButton(
                      key: const Key('write-nfo'),
                      onPressed: _checked.isEmpty
                          ? null
                          : () => Navigator.pop(context, _checked.toList()),
                      child: Text(
                        "${s.nameText('writeNfo')} (${_checked.length})",
                        textAlign: TextAlign.center,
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
