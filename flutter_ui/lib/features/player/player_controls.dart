import 'package:flutter/material.dart';
import 'package:media_kit_video/media_kit_video.dart';

import '../../core/l10n.dart';
import '../../core/player_strings.dart';

const playerSurface = Color(0xFF1C1C1C);
const _selected = Color(0xFF363636);
const _actionSize = 48.0;

// Fullscreen uses a separate navigator route, outside the page's Theme.
final playerTheme = ThemeData(
  colorScheme: const ColorScheme.dark(
    primary: Colors.white,
    onPrimary: Colors.black,
    secondary: Colors.white,
    onSecondary: Colors.black,
    surface: playerSurface,
    onSurface: Colors.white,
    onSurfaceVariant: Colors.white70,
    surfaceTint: Colors.transparent,
  ),
  scaffoldBackgroundColor: Colors.black,
  iconButtonTheme: IconButtonThemeData(
    style: IconButton.styleFrom(
      foregroundColor: Colors.white,
      disabledForegroundColor: Colors.white38,
      minimumSize: const Size.square(_actionSize),
    ),
  ),
  listTileTheme: const ListTileThemeData(
    textColor: Colors.white,
    iconColor: Colors.white,
    selectedColor: Colors.white,
    selectedTileColor: _selected,
  ),
  popupMenuTheme: const PopupMenuThemeData(
    color: playerSurface,
    surfaceTintColor: Colors.transparent,
  ),
  bottomSheetTheme: const BottomSheetThemeData(
    backgroundColor: playerSurface,
    surfaceTintColor: Colors.transparent,
    dragHandleColor: Colors.white38,
  ),
  snackBarTheme: const SnackBarThemeData(
    backgroundColor: playerSurface,
    contentTextStyle: TextStyle(color: Colors.white),
  ),
);

Widget playerVideoControls(VideoState state) => Theme(
  data: playerTheme,
  child: SafeArea(child: MaterialVideoControls(state)),
);

double playerActionGap(BuildContext context) =>
    switch (MediaQuery.sizeOf(context).width) {
      < 360 => 8,
      < 600 => 12,
      _ => 16,
    };

AppBar playerAppBar(
  BuildContext context, {
  required String title,
  required AppStrings strings,
  required double rate,
  required ValueChanged<double> onSpeed,
  required VoidCallback onRotate,
  required VoidCallback? onExternal,
}) {
  final gap = SizedBox(width: playerActionGap(context));
  return AppBar(
    backgroundColor: Colors.black,
    surfaceTintColor: Colors.transparent,
    foregroundColor: Colors.white,
    iconTheme: const IconThemeData(color: Colors.white),
    actionsIconTheme: const IconThemeData(color: Colors.white),
    centerTitle: false,
    titleSpacing: 6,
    title: Text(
      title.isEmpty ? 'OpenAver Player' : title,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: const TextStyle(fontSize: 15, color: Colors.white),
    ),
    actions: [
      Theme(
        data: playerTheme,
        child: PopupMenuButton<double>(
          tooltip: strings.playbackSpeed,
          initialValue: rate,
          onSelected: onSpeed,
          position: PopupMenuPosition.under,
          itemBuilder: (_) => [
            for (final value in const [0.75, 1.0, 1.25, 1.5, 2.0])
              PopupMenuItem(
                value: value,
                child: Row(
                  children: [
                    SizedBox(
                      width: 64,
                      child: Text(
                        '${value}x',
                        style: const TextStyle(color: Colors.white),
                      ),
                    ),
                    if (value == rate)
                      const Icon(
                        Icons.check_rounded,
                        color: Colors.white,
                        size: 20,
                      ),
                  ],
                ),
              ),
          ],
          child: SizedBox.square(
            dimension: _actionSize,
            child: Center(
              child: FittedBox(
                fit: BoxFit.scaleDown,
                child: Text(
                  '${rate}x',
                  style: const TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.w600,
                    fontSize: 14,
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
      gap,
      IconButton(
        tooltip: strings.rotatePlayer,
        color: Colors.white,
        icon: const Icon(Icons.screen_rotation_rounded),
        onPressed: onRotate,
      ),
      gap,
      IconButton(
        color: Colors.white,
        disabledColor: Colors.white38,
        tooltip: strings.externalPlayer,
        icon: const Icon(Icons.open_in_new_rounded),
        onPressed: onExternal,
      ),
      const SizedBox(width: 8),
    ],
  );
}

MaterialVideoControlsThemeData playbackControls(
  BuildContext context, {
  required bool landscape,
  required String frameLabel,
  required VoidCallback onIdentify,
  required Widget subtitles,
}) {
  const seekTarget = 44.0;
  const rowGap = 8.0;
  final gap = playerActionGap(context);
  return MaterialVideoControlsThemeData(
    seekBarColor: Colors.white24,
    seekBarPositionColor: Colors.white,
    seekBarThumbColor: Colors.white,
    seekBarBufferColor: Colors.white54,
    seekBarHeight: 3,
    buttonBarHeight: _actionSize,
    buttonBarButtonColor: Colors.white,
    shiftSubtitlesOnControlsVisibilityChange: true,
    bottomButtonBar: [
      const Expanded(
        child: Align(
          alignment: Alignment.centerLeft,
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: MaterialPositionIndicator(
              style: TextStyle(
                color: Colors.white,
                fontSize: 13,
                fontWeight: FontWeight.w500,
                fontFeatures: [FontFeature.tabularFigures()],
              ),
            ),
          ),
        ),
      ),
      const SizedBox(width: 8),
      IconButton(
        tooltip: frameLabel,
        onPressed: onIdentify,
        color: Colors.white,
        icon: const Icon(Icons.image_search_rounded),
      ),
      // The subtitle action collapses when there are no tracks.
      subtitles,
      SizedBox(width: gap),
      const MaterialFullscreenButton(iconColor: Colors.white),
    ],
    displaySeekBar: true,
    volumeGesture: true,
    brightnessGesture: true,
    seekGesture: true,
    seekOnDoubleTap: true,
    speedUpOnLongPress: true,
    padding: EdgeInsets.only(bottom: landscape ? 8 : 20),
    // media_kit stacks these two hit regions. Reserve both for subtitles
    // as well, since its subtitle offset only measures the button bar.
    bottomButtonBarMargin: const EdgeInsets.only(
      top: seekTarget + rowGap,
      left: 16,
      right: 12,
    ),
    seekBarMargin: const EdgeInsets.only(
      left: 20,
      right: 20,
      bottom: _actionSize + rowGap,
    ),
    seekBarContainerHeight: seekTarget,
    // Keep both sides of the visible track inside the drag target.
    seekBarAlignment: Alignment.center,
  );
}

Widget playerParts(
  BuildContext context, {
  required int count,
  required List<String> tokens,
  required int currentPart,
  required ValueChanged<int> onSelect,
}) {
  return SizedBox(
    height: 64,
    child: ListView.separated(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      scrollDirection: Axis.horizontal,
      itemCount: count,
      separatorBuilder: (_, _) => SizedBox(width: playerActionGap(context)),
      itemBuilder: (_, index) {
        final active = index == currentPart;
        final label = index < tokens.length && tokens[index].isNotEmpty
            ? tokens[index].toUpperCase()
            : 'Part ${index + 1}';
        return OutlinedButton(
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(72, _actionSize),
            padding: const EdgeInsets.symmetric(horizontal: 16),
            foregroundColor: Colors.white,
            backgroundColor: active ? _selected : Colors.transparent,
            side: BorderSide(color: active ? Colors.white : Colors.white38),
          ),
          onPressed: () {
            if (!active) onSelect(index);
          },
          // Merge selection into the button's semantics node, alongside its label.
          child: Semantics(
            selected: active,
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (active) ...[
                  const Icon(
                    Icons.check_rounded,
                    color: Colors.white,
                    size: 18,
                  ),
                  const SizedBox(width: 6),
                ],
                Text(label, style: const TextStyle(color: Colors.white)),
              ],
            ),
          ),
        );
      },
    ),
  );
}
