import 'package:flutter/material.dart';

import '../../core/l10n.dart';
import '../../core/player_strings.dart';
import 'player_controls.dart';
import 'player_subtitles.dart';

class SubtitleButton extends StatelessWidget {
  const SubtitleButton({
    super.key,
    required this.subtitles,
    required this.strings,
  });

  final PlayerSubtitles subtitles;
  final AppStrings strings;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: subtitles,
    builder: (context, _) => subtitles.options.isEmpty
        ? const SizedBox.shrink()
        : Padding(
            padding: EdgeInsets.only(left: playerActionGap(context)),
            child: IconButton(
              tooltip: strings.subtitles,
              color: Colors.white,
              icon: Icon(
                subtitles.selected?.id == 'no'
                    ? Icons.subtitles_off_rounded
                    : Icons.subtitles_rounded,
              ),
              onPressed: () => _showOptions(context),
            ),
          ),
  );

  Future<void> _showOptions(BuildContext context) async {
    // The controls can fade out while this sheet remains on screen.
    final messenger = ScaffoldMessenger.of(context);
    final choice = await showModalBottomSheet<SubtitleOption>(
      context: context,
      useSafeArea: true,
      showDragHandle: true,
      isScrollControlled: true,
      constraints: BoxConstraints(
        maxHeight: MediaQuery.sizeOf(context).height * .78,
      ),
      backgroundColor: playerSurface,
      builder: (sheet) => Theme(
        data: playerTheme,
        child: SafeArea(
          top: false,
          child: ListenableBuilder(
            listenable: subtitles,
            builder: (context, _) => ListView(
              shrinkWrap: true,
              padding: const EdgeInsets.only(bottom: 12),
              children: [
                Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 20,
                    vertical: 4,
                  ),
                  child: Text(
                    strings.subtitles,
                    style: playerTheme.textTheme.titleLarge?.copyWith(
                      color: Colors.white,
                    ),
                  ),
                ),
                if (subtitles.options.isEmpty)
                  ListTile(title: Text(strings.noSubtitles)),
                for (final option in subtitles.options) _tile(sheet, option),
              ],
            ),
          ),
        ),
      ),
    );
    if (choice == null) return;
    final ok = await subtitles.select(choice);
    if (!ok && messenger.mounted && subtitles.options.contains(choice)) {
      messenger.showSnackBar(
        SnackBar(content: Text(strings.subtitleUnavailable)),
      );
    }
  }

  Widget _tile(BuildContext context, SubtitleOption option) {
    final active = option == subtitles.selected;
    final language = subtitleLanguageName(option.language);
    final native = option.native;
    final (title, description) = switch (option.id) {
      'no' => (strings.subtitlesOff, null),
      'auto' => (strings.autoLabel, strings.embeddedSubtitle),
      _ when native == null => (language ?? strings.defaultSubtitle, option.id),
      _ => (
        native.title?.trim().isNotEmpty == true
            ? native.title!
            : language ?? strings.embeddedSubtitle,
        '${strings.embeddedSubtitle} · ${option.id}',
      ),
    };
    return ListTile(
      selected: active,
      leading: Icon(
        option.id == 'no'
            ? Icons.subtitles_off_outlined
            : Icons.subtitles_outlined,
      ),
      title: Text(title, maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: description == null ? null : Text(description),
      trailing: active ? const Icon(Icons.check_rounded) : null,
      onTap: () => Navigator.pop(context, option),
    );
  }
}
