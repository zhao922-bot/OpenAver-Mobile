import 'package:flutter/material.dart';

import '../../core/app_theme.dart';

/// Aligned rows allow long values to wrap beneath their own first line.
class DetailEntry {
  const DetailEntry(this.label, this.value, {this.onTap});
  final String label;
  final String value;
  final VoidCallback? onTap;
}

class DetailMetadata extends StatelessWidget {
  const DetailMetadata({super.key, required this.entries});
  final List<DetailEntry> entries;

  @override
  Widget build(BuildContext context) {
    if (entries.isEmpty) return const SizedBox.shrink();
    final palette = OpenAverPalette.of(context);
    return DecoratedBox(
      decoration: BoxDecoration(
        color: palette.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: palette.stroke),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
        child: LayoutBuilder(
          builder: (context, constraints) {
            final labelWidth =
                (MediaQuery.textScalerOf(context).scale(13) * 5.4).clamp(
                  0.0,
                  constraints.maxWidth * .32,
                );
            const type = TextStyle(fontSize: 13, height: 1.5);
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final entry in entries)
                  InkWell(
                    onTap: entry.onTap,
                    borderRadius: BorderRadius.circular(8),
                    child: Padding(
                      padding: EdgeInsets.symmetric(
                        vertical: entry.onTap == null ? 5 : 9,
                      ),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          SizedBox(
                            width: labelWidth,
                            child: Text(
                              entry.label,
                              style: type.copyWith(
                                color: palette.textSecondary,
                              ),
                            ),
                          ),
                          const SizedBox(width: 12),
                          Expanded(
                            child: Text(
                              entry.value,
                              style: type.copyWith(
                                fontWeight: FontWeight.w500,
                                color: entry.onTap == null
                                    ? palette.textPrimary
                                    : palette.accent,
                              ),
                            ),
                          ),
                          if (entry.onTap != null)
                            Padding(
                              padding: const EdgeInsetsDirectional.only(
                                start: 6,
                              ),
                              child: Icon(
                                Icons.chevron_right_rounded,
                                size: 19,
                                color: palette.textMuted,
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
              ],
            );
          },
        ),
      ),
    );
  }
}

/// Use the same columns and vertical centers for local and search details.
class DetailActions extends StatelessWidget {
  const DetailActions({super.key, required this.children});
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final scale = MediaQuery.textScalerOf(context).scale(14) / 14;
    return LayoutBuilder(
      builder: (context, constraints) {
        const gap = 10.0;
        final width = constraints.maxWidth;
        final paired = width >= 316 * scale.clamp(1.0, 2.5);
        return Wrap(
          spacing: gap,
          runSpacing: 4,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            for (var i = 0; i < children.length; i++)
              SizedBox(
                width: paired && !(i.isEven && i == children.length - 1)
                    ? (width - gap) / 2
                    : width,
                child: children[i],
              ),
          ],
        );
      },
    );
  }
}

class DetailHeader extends StatelessWidget {
  const DetailHeader({super.key, required this.title, required this.actions});
  final String title;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) {
    final palette = OpenAverPalette.of(context);
    return Row(
      children: [
        Expanded(
          flex: 2,
          child: Text(
            title,
            style: TextStyle(
              fontWeight: FontWeight.w700,
              color: palette.textPrimary,
              height: 1.4,
            ),
          ),
        ),
        const SizedBox(width: 8),
        Flexible(
          flex: 3,
          child: Align(
            alignment: AlignmentDirectional.centerEnd,
            child: Wrap(
              alignment: WrapAlignment.end,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: actions,
            ),
          ),
        ),
      ],
    );
  }
}
