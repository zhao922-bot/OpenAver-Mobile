import 'package:flutter/material.dart';

Color? parseAccent(Object? input) {
  if (input is! String) return null;
  final text = input.trim();
  if (!RegExp(r'^#?[0-9a-fA-F]{6}$').hasMatch(text)) return null;
  return Color(0xff000000 | int.parse(text.replaceFirst('#', ''), radix: 16));
}

String accentHex(Color? color) => color == null
    ? ''
    : "#${color.toARGB32().toRadixString(16).padLeft(8, '0').substring(2).toUpperCase()}";

double contrastRatio(Color a, Color b) {
  final x = a.computeLuminance();
  final y = b.computeLuminance();
  return x > y ? (x + .05) / (y + .05) : (y + .05) / (x + .05);
}

Color inkOn(Color background) =>
    background.computeLuminance() > .179 ? Colors.black : Colors.white;

/// Preserve the chosen fill exactly. Only shift the foreground tone when
/// text/icons would otherwise disappear against their actual background.
Color readableAccent(Color seed, Color background, {double minimum = 4.5}) {
  if (contrastRatio(seed, background) >= minimum) return seed;
  final target = inkOn(background);
  var lo = 0.0;
  var hi = 1.0;
  for (var n = 0; n < 10; n++) {
    final mid = (lo + hi) / 2;
    if (contrastRatio(Color.lerp(seed, target, mid)!, background) >= minimum) {
      hi = mid;
    } else {
      lo = mid;
    }
  }
  return Color.lerp(seed, target, hi)!;
}

enum AppThemeMode {
  light('light'),
  dim('dim'),
  dark('dark');

  const AppThemeMode(this.id);
  final String id;

  static AppThemeMode fromString(String? raw) {
    return switch (raw) {
      'light' => AppThemeMode.light,
      'dark' => AppThemeMode.dark,
      _ => AppThemeMode.dim,
    };
  }
}

@immutable
class OpenAverPalette extends ThemeExtension<OpenAverPalette> {
  const OpenAverPalette({
    required this.canvas,
    required this.surface,
    required this.surfaceHigh,
    required this.stroke,
    required this.textPrimary,
    required this.textSecondary,
    required this.textMuted,
    required this.accent,
    required this.warning,
    required this.danger,
    required this.brightness,
  });

  final Color canvas;
  final Color surface;
  final Color surfaceHigh;
  final Color stroke;
  final Color textPrimary;
  final Color textSecondary;
  final Color textMuted;
  final Color accent;
  Color get overVideo => readableAccent(accent, Colors.black);
  final Color warning;
  final Color danger;
  final Brightness brightness;

  static const OpenAverPalette dimPalette = OpenAverPalette(
    canvas: Color(0xFF111317),
    surface: Color(0xFF1A1D24),
    surfaceHigh: Color(0xFF232832),
    stroke: Color(0x1FFFFFFF),
    textPrimary: Color(0xFFF3F4F6),
    textSecondary: Color(0xFFB4BCC9),
    textMuted: Color(0xFF8892A2),
    accent: Color(0xFFFF8A4C),
    warning: Color(0xFFFF9F0A),
    danger: Color(0xFFFF453A),
    brightness: Brightness.dark,
  );

  static const OpenAverPalette darkPalette = OpenAverPalette(
    canvas: Color(0xFF090B0E),
    surface: Color(0xFF12151B),
    surfaceHigh: Color(0xFF1C212B),
    stroke: Color(0x1CFFFFFF),
    textPrimary: Color(0xFFF3F4F6),
    textSecondary: Color(0xFFB4BCC9),
    textMuted: Color(0xFF818B9C),
    accent: Color(0xFFFF8A4C),
    warning: Color(0xFFFF9F0A),
    danger: Color(0xFFFF453A),
    brightness: Brightness.dark,
  );

  static const OpenAverPalette lightPalette = OpenAverPalette(
    canvas: Color(0xFFF5F6F8),
    surface: Color(0xFFFFFFFF),
    surfaceHigh: Color(0xFFECEFF3),
    stroke: Color(0x1F181B20),
    textPrimary: Color(0xFF181B20),
    textSecondary: Color(0xFF4D5562),
    textMuted: Color(0xFF747D8C),
    accent: Color(0xFFD14E12),
    warning: Color(0xFFD97706),
    danger: Color(0xFFDC2626),
    brightness: Brightness.light,
  );

  static OpenAverPalette of(BuildContext context) {
    return Theme.of(context).extension<OpenAverPalette>() ?? dimPalette;
  }

  @override
  OpenAverPalette copyWith({
    Color? canvas,
    Color? surface,
    Color? surfaceHigh,
    Color? stroke,
    Color? textPrimary,
    Color? textSecondary,
    Color? textMuted,
    Color? accent,
    Color? warning,
    Color? danger,
    Brightness? brightness,
  }) {
    return OpenAverPalette(
      canvas: canvas ?? this.canvas,
      surface: surface ?? this.surface,
      surfaceHigh: surfaceHigh ?? this.surfaceHigh,
      stroke: stroke ?? this.stroke,
      textPrimary: textPrimary ?? this.textPrimary,
      textSecondary: textSecondary ?? this.textSecondary,
      textMuted: textMuted ?? this.textMuted,
      accent: accent ?? this.accent,
      warning: warning ?? this.warning,
      danger: danger ?? this.danger,
      brightness: brightness ?? this.brightness,
    );
  }

  @override
  OpenAverPalette lerp(ThemeExtension<OpenAverPalette>? other, double t) {
    if (other is! OpenAverPalette) return this;
    return OpenAverPalette(
      canvas: Color.lerp(canvas, other.canvas, t)!,
      surface: Color.lerp(surface, other.surface, t)!,
      surfaceHigh: Color.lerp(surfaceHigh, other.surfaceHigh, t)!,
      stroke: Color.lerp(stroke, other.stroke, t)!,
      textPrimary: Color.lerp(textPrimary, other.textPrimary, t)!,
      textSecondary: Color.lerp(textSecondary, other.textSecondary, t)!,
      textMuted: Color.lerp(textMuted, other.textMuted, t)!,
      accent: Color.lerp(accent, other.accent, t)!,
      warning: Color.lerp(warning, other.warning, t)!,
      danger: Color.lerp(danger, other.danger, t)!,
      brightness: t < 0.5 ? brightness : other.brightness,
    );
  }
}

OpenAverPalette basePalette(AppThemeMode mode) => switch (mode) {
  AppThemeMode.light => OpenAverPalette.lightPalette,
  AppThemeMode.dark => OpenAverPalette.darkPalette,
  AppThemeMode.dim => OpenAverPalette.dimPalette,
};

// Keep the original neutral surfaces when no color override is set. With a
// custom color, tint even the elevated surfaces and subdued icons from the
// same hue. The black theme should remain dark even with a white accent.
OpenAverPalette _paletteFor(AppThemeMode mode, Color? accent) {
  final base = basePalette(mode);
  final dark = base.brightness == Brightness.dark;
  final seed = accent ?? base.accent;
  final tint = readableAccent(seed, base.surfaceHigh);
  Color mix(int gray, double amount) =>
      Color.lerp(Color.fromARGB(255, gray, gray, gray), tint, amount)!;
  final deep = mode == AppThemeMode.dark;
  final high = accent == null
      ? base.surfaceHigh
      : dark
      ? mix(deep ? 24 : 32, .07)
      : mix(249, .068);
  final canvas = accent == null
      ? base.canvas
      : dark
      ? mix(deep ? 6 : 15, deep ? .012 : .021)
      : mix(251, .022);
  final surface = accent == null
      ? base.surface
      : dark
      ? mix(deep ? 14 : 22, .037)
      : mix(255, .008);
  final tone = readableAccent(seed, high);
  final muted = accent == null ? base.textMuted : mix(dark ? 142 : 103, .19);
  return base.copyWith(
    canvas: canvas,
    surface: surface,
    surfaceHigh: high,
    accent: tone,
    textSecondary: accent == null
        ? base.textSecondary
        : mix(dark ? 190 : 77, .12),
    textMuted: readableAccent(muted, high),
    stroke: accent == null
        ? base.stroke
        : mix(dark ? 213 : 33, .36).withValues(alpha: dark ? .17 : .14),
    warning: readableAccent(base.warning, high),
    danger: readableAccent(base.danger, high),
  );
}

/// Shared tap target and emphasis for controls next to a search field.
ButtonStyle searchToolbarStyle(BuildContext context) {
  final scheme = Theme.of(context).colorScheme;
  return IconButton.styleFrom(
    minimumSize: const Size.square(48),
    backgroundColor: scheme.primaryContainer,
    foregroundColor: scheme.onPrimaryContainer,
    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(13)),
  );
}

ThemeData buildOpenAverTheme(AppThemeMode mode, {Color? accent}) {
  final palette = _paletteFor(mode, accent);
  final seed = accent ?? basePalette(mode).accent;
  final dark = palette.brightness == Brightness.dark;
  final tone = palette.accent;
  final container = Color.alphaBlend(
    tone.withValues(alpha: dark ? .19 : .125),
    palette.surfaceHigh,
  );
  final onTint = readableAccent(seed, container);
  final selected = WidgetStateProperty.resolveWith<Color?>(
    (states) =>
        states.contains(WidgetState.selected) &&
            !states.contains(WidgetState.disabled)
        ? tone
        : null,
  );
  final enabled = WidgetStateProperty.resolveWith<Color?>(
    (states) => states.contains(WidgetState.disabled) ? null : tone,
  );
  final scheme = ColorScheme(
    brightness: palette.brightness,
    primary: seed,
    onPrimary: inkOn(seed),
    primaryContainer: container,
    onPrimaryContainer: onTint,
    secondary: tone,
    onSecondary: inkOn(tone),
    secondaryContainer: container,
    onSecondaryContainer: onTint,
    tertiary: tone,
    onTertiary: inkOn(tone),
    tertiaryContainer: container,
    onTertiaryContainer: onTint,
    error: palette.danger,
    onError: inkOn(palette.danger),
    errorContainer: Color.alphaBlend(
      palette.danger.withValues(alpha: .14),
      palette.surface,
    ),
    onErrorContainer: palette.danger,
    inverseSurface: palette.textPrimary,
    onInverseSurface: palette.canvas,
    inversePrimary: readableAccent(seed, palette.textPrimary),
    surfaceContainerLowest: palette.canvas,
    surfaceDim: dark ? palette.canvas : palette.surfaceHigh,
    surfaceBright: dark ? palette.surfaceHigh : palette.surface,
    surface: palette.surface,
    onSurface: palette.textPrimary,
    onSurfaceVariant: palette.textSecondary,
    surfaceContainer: palette.surface,
    surfaceContainerLow: palette.surface,
    surfaceContainerHigh: palette.surfaceHigh,
    surfaceContainerHighest: palette.surfaceHigh,
    outline: palette.stroke,
    outlineVariant: palette.stroke,
    surfaceTint: Colors.transparent,
  );
  final actionShape = RoundedRectangleBorder(
    borderRadius: BorderRadius.circular(14),
  );
  final actionStyle = ButtonStyle(
    minimumSize: const WidgetStatePropertyAll(Size(44, 46)),
    shape: WidgetStatePropertyAll(actionShape),
    padding: const WidgetStatePropertyAll(
      EdgeInsets.symmetric(horizontal: 16, vertical: 12),
    ),
    textStyle: const WidgetStatePropertyAll(
      TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
    ),
  );

  return ThemeData(
    useMaterial3: true,
    brightness: palette.brightness,
    colorScheme: scheme,
    primaryColor: tone,
    primaryColorDark: Color.lerp(tone, Colors.black, .23),
    primaryColorLight: Color.lerp(tone, Colors.white, .23),
    focusColor: tone.withValues(alpha: .12),
    hoverColor: tone.withValues(alpha: .08),
    highlightColor: tone.withValues(alpha: .11),
    splashColor: tone.withValues(alpha: .16),
    unselectedWidgetColor: palette.textMuted,
    scaffoldBackgroundColor: palette.canvas,
    canvasColor: palette.surface,
    badgeTheme: BadgeThemeData(
      backgroundColor: seed,
      textColor: scheme.onPrimary,
    ),
    popupMenuTheme: PopupMenuThemeData(
      color: palette.surface,
      iconColor: tone,
      surfaceTintColor: Colors.transparent,
    ),
    menuTheme: MenuThemeData(
      style: MenuStyle(
        backgroundColor: WidgetStatePropertyAll(palette.surface),
        surfaceTintColor: const WidgetStatePropertyAll(Colors.transparent),
      ),
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: palette.surface,
      iconColor: tone,
      surfaceTintColor: Colors.transparent,
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: palette.surface,
      modalBackgroundColor: palette.surface,
      dragHandleColor: palette.textMuted,
      surfaceTintColor: Colors.transparent,
    ),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: palette.surfaceHigh,
      contentTextStyle: TextStyle(color: palette.textPrimary),
      actionTextColor: tone,
      closeIconColor: tone,
    ),
    checkboxTheme: CheckboxThemeData(
      fillColor: selected,
      checkColor: WidgetStatePropertyAll(inkOn(tone)),
      side: BorderSide(color: palette.textMuted, width: 1.5),
    ),
    radioTheme: RadioThemeData(fillColor: selected),
    cardColor: palette.surface,
    iconTheme: IconThemeData(color: tone),
    primaryIconTheme: IconThemeData(color: scheme.onPrimary),
    iconButtonTheme: IconButtonThemeData(
      style: ButtonStyle(foregroundColor: enabled),
    ),
    floatingActionButtonTheme: FloatingActionButtonThemeData(
      backgroundColor: seed,
      foregroundColor: scheme.onPrimary,
    ),
    switchTheme: SwitchThemeData(
      trackColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return null;
        return states.contains(WidgetState.selected)
            ? tone
            : palette.surfaceHigh;
      }),
      trackOutlineColor: WidgetStateProperty.resolveWith(
        (states) =>
            states.contains(WidgetState.selected) ||
                states.contains(WidgetState.disabled)
            ? null
            : palette.textMuted.withValues(alpha: .55),
      ),
      thumbColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return null;
        return states.contains(WidgetState.selected)
            ? inkOn(tone)
            : palette.textMuted;
      }),
    ),
    sliderTheme: SliderThemeData(
      activeTrackColor: tone,
      thumbColor: tone,
      inactiveTrackColor: container,
    ),
    listTileTheme: ListTileThemeData(
      iconColor: tone,
      selectedColor: tone,
      subtitleTextStyle: TextStyle(color: palette.textSecondary, fontSize: 14),
    ),
    expansionTileTheme: ExpansionTileThemeData(
      iconColor: tone,
      collapsedIconColor: tone,
      textColor: tone,
      collapsedTextColor: palette.textPrimary,
    ),
    textSelectionTheme: TextSelectionThemeData(
      cursorColor: tone,
      selectionHandleColor: tone,
      selectionColor: tone.withValues(alpha: .24),
    ),
    cardTheme: CardThemeData(
      color: palette.surface,
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(18),
        side: BorderSide(color: palette.stroke),
      ),
    ),
    progressIndicatorTheme: ProgressIndicatorThemeData(
      color: tone,
      linearTrackColor: container,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: contrastRatio(seed, palette.surface) < 2
          ? actionStyle.copyWith(
              side: WidgetStateProperty.resolveWith(
                (states) => states.contains(WidgetState.disabled)
                    ? null
                    : BorderSide(color: tone),
              ),
            )
          : actionStyle,
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: actionStyle.copyWith(
        foregroundColor: enabled,
        side: WidgetStatePropertyAll(
          BorderSide(color: tone.withValues(alpha: .38)),
        ),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: ButtonStyle(foregroundColor: enabled),
    ),
    segmentedButtonTheme: SegmentedButtonThemeData(
      style: ButtonStyle(
        backgroundColor: WidgetStateProperty.resolveWith(
          (s) => s.contains(WidgetState.selected)
              ? container
              : palette.surfaceHigh,
        ),
        foregroundColor: WidgetStateProperty.resolveWith(
          (s) =>
              s.contains(WidgetState.selected) ? onTint : palette.textSecondary,
        ),
        side: WidgetStatePropertyAll(BorderSide(color: palette.stroke)),
        shape: WidgetStatePropertyAll(actionShape),
      ),
    ),
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: palette.surface,
      indicatorColor: container,
      selectedIconTheme: IconThemeData(color: tone),
      unselectedIconTheme: IconThemeData(color: palette.textMuted),
      selectedLabelTextStyle: TextStyle(
        color: tone,
        fontWeight: FontWeight.w600,
      ),
    ),
    dividerColor: palette.stroke,
    appBarTheme: AppBarTheme(
      backgroundColor: palette.surface,
      foregroundColor: palette.textPrimary,
      iconTheme: IconThemeData(color: tone),
      actionsIconTheme: IconThemeData(color: tone),
      titleTextStyle: TextStyle(
        fontSize: 18,
        fontWeight: FontWeight.w700,
        color: palette.textPrimary,
      ),
      elevation: 0,
      scrolledUnderElevation: 0,
      surfaceTintColor: Colors.transparent,
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: palette.surface,
      height: 68,
      indicatorColor: container,
      indicatorShape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
      ),
      surfaceTintColor: Colors.transparent,
      labelTextStyle: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return TextStyle(
          fontSize: 11,
          fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
          color: selected ? palette.accent : palette.textMuted,
        );
      }),
      iconTheme: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return IconThemeData(
          size: 22,
          color: selected ? palette.accent : palette.textMuted,
        );
      }),
    ),
    chipTheme: ChipThemeData(
      backgroundColor: palette.surfaceHigh,
      selectedColor: container,
      checkmarkColor: onTint,
      deleteIconColor: tone,
      iconTheme: IconThemeData(color: tone, size: 17),
      side: BorderSide(color: palette.stroke),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      labelStyle: TextStyle(
        color: WidgetStateColor.resolveWith(
          (s) =>
              s.contains(WidgetState.selected) ? onTint : palette.textSecondary,
        ),
        fontSize: 12.5,
        fontWeight: FontWeight.w500,
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      floatingLabelStyle: TextStyle(color: tone),
      iconColor: tone,
      prefixIconColor: tone,
      suffixIconColor: tone,
      fillColor: palette.surfaceHigh,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: BorderSide(color: palette.stroke),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: BorderSide(color: palette.stroke),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: BorderSide(color: palette.accent, width: 1.5),
      ),
      hintStyle: TextStyle(color: palette.textMuted, fontSize: 13),
    ),
    extensions: [palette],
  );
}
