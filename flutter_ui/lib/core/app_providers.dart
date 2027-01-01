import 'package:flutter/material.dart' show Color, ThemeData;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'api_client.dart';
import 'app_theme.dart';
import 'l10n.dart';
import 'native_bridge.dart';

class BootstrapNotifier extends Notifier<BootstrapInfo> {
  @override
  BootstrapInfo build() => const BootstrapInfo(
        ready: false,
        port: 8765,
        token: '',
        cookieName: 'openaver_loopback',
        dataDir: '',
        version: '',
        openaverRelease: '',
        abi: '',
        uiLocale: 'zh-CN',
        theme: 'dim',
        hasStorageAccess: false,
        hasTreeAccess: false,
        treeDescription: '',
      );

  void setBootstrap(BootstrapInfo info) => state = info;
}

final bootstrapProvider = NotifierProvider<BootstrapNotifier, BootstrapInfo>(
  BootstrapNotifier.new,
);

final apiClientProvider = Provider<ApiClient>((ref) {
  final boot = ref.watch(bootstrapProvider);
  return ApiClient(port: boot.port, token: boot.token);
});

class ThemeModeNotifier extends Notifier<AppThemeMode> {
  @override
  AppThemeMode build() => AppThemeMode.dim;

  void setTheme(AppThemeMode mode) => state = mode;
}

final themeModeProvider = NotifierProvider<ThemeModeNotifier, AppThemeMode>(
  ThemeModeNotifier.new,
);

class AccentColorNotifier extends Notifier<Color?> {
  @override
  Color? build() => null;

  void setAccent(Color? color) => state = color;
}

final accentColorProvider = NotifierProvider<AccentColorNotifier, Color?>(
  AccentColorNotifier.new,
);

// Changing tabs shouldn't create a new ThemeData and animate every hidden tab.
final appThemeProvider = Provider<ThemeData>((ref) {
  return buildOpenAverTheme(
    ref.watch(themeModeProvider),
    accent: ref.watch(accentColorProvider),
  );
});

class LocaleNotifier extends Notifier<String> {
  @override
  String build() => 'zh-CN';

  void setLocale(String locale) => state = locale;
}

final localeProvider = NotifierProvider<LocaleNotifier, String>(
  LocaleNotifier.new,
);

final stringsProvider = Provider<AppStrings>((ref) {
  return AppStrings(ref.watch(localeProvider));
});

double fontScaleFor(String size) {
  return switch (size) {
    'xs' => 0.88,
    'sm' => 0.94,
    'lg' => 1.08,
    'xl' => 1.16,
    _ => 1.0,
  };
}

class FontSizeNotifier extends Notifier<String> {
  @override
  String build() => 'md';

  void setFontSize(String size) {
    state = const {'xs', 'sm', 'md', 'lg', 'xl'}.contains(size) ? size : 'md';
  }
}

final fontSizeProvider = NotifierProvider<FontSizeNotifier, String>(
  FontSizeNotifier.new,
);

class LibraryRevisionNotifier extends Notifier<int> {
  @override
  int build() => 0;

  void bump() => state = state + 1;

  // A write can finish after its initiating route closes or the server changes.
  bool Function() refreshOnCommit(ApiClient api) {
    final owner = ref;
    return () {
      if (!owner.mounted || !identical(owner.read(apiClientProvider), api)) return false;
      bump();
      return true;
    };
  }
}

final libraryRevisionProvider = NotifierProvider<LibraryRevisionNotifier, int>(
  LibraryRevisionNotifier.new,
);

// Let an already-open settings draft merge a folder added on the library tab.
class FirstLibraryFolderNotifier extends Notifier<String?> {
  @override
  String? build() => null;
  void added(String path) => state = path;
  @override
  bool updateShouldNotify(String? previous, String? next) => true;
}

final firstLibraryFolderProvider = NotifierProvider<FirstLibraryFolderNotifier, String?>(
  FirstLibraryFolderNotifier.new,
);

class ActiveTabNotifier extends Notifier<int> {
  @override
  int build() => 0;

  void setTab(int index) => state = index;
}

final activeTabProvider = NotifierProvider<ActiveTabNotifier, int>(
  ActiveTabNotifier.new,
);

/// A one-session set of library IDs, never written to the user's preferences.
typedef InsightSelection = ({List<int> ids, String label});

class InsightSelectionNotifier extends Notifier<InsightSelection?> {
  @override
  InsightSelection? build() => null;

  void set(InsightSelection? value) => state = value;
}

final insightSelectionProvider = NotifierProvider<InsightSelectionNotifier, InsightSelection?>(
  InsightSelectionNotifier.new,
);

final openMetadataChoicesProvider = NotifierProvider<MetadataIntentNotifier, bool>(
  MetadataIntentNotifier.new,
);

class MetadataIntentNotifier extends Notifier<bool> {
  @override
  bool build() => false;
  void request() => state = true;
  void clear() => state = false;
}

class ShowcaseActressFilterNotifier extends Notifier<String?> {
  @override
  String? build() => null;

  void setActress(String? actress) => state = actress;
}

final showcaseActressFilterProvider =
    NotifierProvider<ShowcaseActressFilterNotifier, String?>(
  ShowcaseActressFilterNotifier.new,
);

class ShowcaseTagFilterNotifier extends Notifier<String?> {
  @override
  String? build() => null;

  void setTag(String? tag) => state = tag;
}

final showcaseTagFilterProvider =
    NotifierProvider<ShowcaseTagFilterNotifier, String?>(
  ShowcaseTagFilterNotifier.new,
);

class ShowcaseSearchTextFilterNotifier extends Notifier<String?> {
  @override
  String? build() => null;

  void setText(String? text) => state = text;
}

final showcaseSearchTextFilterProvider =
    NotifierProvider<ShowcaseSearchTextFilterNotifier, String?>(
  ShowcaseSearchTextFilterNotifier.new,
);
