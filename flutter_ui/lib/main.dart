import 'dart:async';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:media_kit/media_kit.dart';
import 'core/app_providers.dart';
import 'core/app_theme.dart';
import 'core/native_bridge.dart';
import 'core/performance_metrics.dart';
import 'features/shared/diagnostic_image.dart';
import 'features/shared/openaver_image.dart';
import 'features/shared/thumbnail_warmup.dart';
import 'features/insights/insights_page.dart';
import 'features/player/builtin_player_page.dart';
import 'features/scanner/scanner_page.dart';
import 'features/search/search_page.dart';
import 'features/search/wishlist_cache_migration.dart';
import 'features/settings/ai_backfill_bar.dart';
import 'features/settings/settings_page.dart';
import 'features/showcase/showcase_page.dart';
import 'features/task_center/task_center_page.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  if (performanceEnabled) {
    CachedNetworkImageProvider.defaultCacheManager = DiagnosticCacheManager();
    UiWindow.install();
  }
  MediaKit.ensureInitialized();
  runApp(const ProviderScope(child: OpenAverApp()));
  WidgetsBinding.instance.addPostFrameCallback((_) {
    unawaited(retireWishlistImages());
  });
}

class OpenAverApp extends ConsumerStatefulWidget {
  const OpenAverApp({super.key});

  @override
  ConsumerState<OpenAverApp> createState() => _OpenAverAppState();
}

class _OpenAverAppState extends ConsumerState<OpenAverApp> with WidgetsBindingObserver {
  ThumbnailWarmup? _warmup;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _warmup?.foreground = state == AppLifecycleState.resumed;
  }

  static const _taskCenterTab = 5;

  final GlobalKey<NavigatorState> _navKey = GlobalKey<NavigatorState>();
  final GlobalKey<SearchPageState> _searchKey = GlobalKey<SearchPageState>();
  final _visitedTabs = <int, Widget>{};
  final _initialTaskRequest = Completer<void>();
  int? _taskReturnTab;
  bool _initialTabChosen = false;
  bool _initialized = false;
  bool _bootstrapApplied = false;
  DateTime? _lastBackPress;
  Timer? _bootstrapPoll;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    NativeBridge.instance.onOpenBuiltInPlayer = (path, part, parts) {
      final api = ref.read(apiClientProvider);
      final partPaths = parts.isNotEmpty ? parts.map((e) => e.path).toList() : [path];
      final partTokens = parts.map((e) => e.label).toList();
      final maxIdx = partPaths.isEmpty ? 0 : partPaths.length - 1;
      final selectedIdx = (part - 1).clamp(0, maxIdx);
      final displayTitle = (selectedIdx < partPaths.length ? partPaths[selectedIdx] : path).split('/').last;

      _navKey.currentState?.push(
        MaterialPageRoute<void>(
          builder: (_) => BuiltInPlayerPage(
            api: api,
            title: displayTitle,
            partPaths: partPaths,
            partTokens: partTokens,
            initialPartIndex: selectedIdx,
          ),
        ),
      );
    };
    NativeBridge.instance.onRuntimeReady = _applyBootstrapInfo;
    NativeBridge.instance.onTaskCenterRequested = _onTaskCenterRequested;
    ref.listenManual(stringsProvider, (_, strings) {
      NativeBridge.instance.setTaskNotificationStrings(strings);
    }, fireImmediately: true);
    _bootstrap();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // A prewarmed engine has no activity to supply its launch intent yet.
    if (!_initialTaskRequest.isCompleted && !MediaQuery.sizeOf(context).isEmpty) {
      _initialTaskRequest.complete(_openTaskCenter());
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _bootstrapPoll?.cancel();
    final bridge = NativeBridge.instance;
    if (bridge.onTaskCenterRequested == _onTaskCenterRequested) {
      bridge.onTaskCenterRequested = null;
    }
    if (bridge.onRuntimeReady == _applyBootstrapInfo) {
      bridge.onRuntimeReady = null;
    }
    super.dispose();
  }

  void _onTaskCenterRequested() => unawaited(_openTaskCenter());

  Future<void> _openTaskCenter() async {
    if (!await NativeBridge.instance.consumeTaskCenterRequest() || !mounted) return;
    _navKey.currentState?.popUntil((route) => route.isFirst);
    final previous = ref.read(activeTabProvider);
    if (previous != _taskCenterTab) _taskReturnTab = previous;
    _selectTab(_taskCenterTab);
  }

  void _selectTab(int index) {
    if (!_initialTabChosen) setState(() => _initialTabChosen = true);
    if (index != _taskCenterTab) _taskReturnTab = null;
    _lastBackPress = null;
    ref.read(activeTabProvider.notifier).setTab(index);
    if (index == _taskCenterTab && _initialized && _bootstrapApplied) {
      unawaited(AiBackfillTask.refreshKnown(ref.read(apiClientProvider)));
    }
  }

  Future<void> _applyBootstrapInfo(BootstrapInfo info) async {
    if (!mounted || !info.ready || _bootstrapApplied) return;
    _bootstrapApplied = true;
    _bootstrapPoll?.cancel();
    ref.read(bootstrapProvider.notifier).setBootstrap(info);
    OpenAverNetworkImage.restoreGalleryRevision(ref.read(apiClientProvider), info.galleryRevision);
    ref.read(accentColorProvider.notifier).setAccent(parseAccent(info.accentColor));
    final theme = AppThemeMode.fromString(info.theme);
    ref.read(themeModeProvider.notifier).setTheme(theme);
    ref.read(localeProvider.notifier).setLocale(info.uiLocale);
    await NativeBridge.instance.syncNativeTheme(theme.id);
    await _initialTaskRequest.future;
    if (!mounted) return;
    setState(() => _initialized = true);
    if (ref.read(activeTabProvider) == _taskCenterTab) {
      unawaited(AiBackfillTask.refreshKnown(ref.read(apiClientProvider)));
    }
    unawaited(_loadStartupGeneralPrefs());
  }

  Future<void> _loadStartupGeneralPrefs() async {
    try {
      final resp = await ref.read(apiClientProvider).getJson('/api/config');
      if (!mounted) return;
      final data = resp['data'];
      if (data is! Map) return;
      final warmup = ref.read(thumbnailWarmupProvider);
      _warmup = warmup;
      warmup.viewport = () => _navKey.currentContext;
      warmup.foreground = WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed;
      warmup.configure(data['thumbnail_cache_enabled'] == true);
      final general = data['general'];
      if (general is! Map) return;
      final accent = parseAccent(general['accent_color']);
      if (accent != ref.read(accentColorProvider)) {
        ref.read(accentColorProvider.notifier).setAccent(accent);
        unawaited(NativeBridge.instance.syncNativeAccent(accentHex(accent)));
      }
      final fontSize = (general['font_size'] ?? '').toString();
      if (fontSize.isNotEmpty) {
        ref.read(fontSizeProvider.notifier).setFontSize(fontSize);
      }
      final defaultPage = (general['default_page'] ?? '').toString();
      final targetTab = switch (defaultPage) {
        'search' => 1,
        'scanner' || 'gallery' => 2,
        'showcase' => 0,
        _ => null,
      };
      if (!_initialTabChosen && targetTab != null) {
        ref.read(activeTabProvider.notifier).setTab(targetTab);
      }
    } catch (e) {
      debugPrint('loadStartupGeneralPrefs skipped: $e');
    } finally {
      if (mounted && !_initialTabChosen) setState(() => _initialTabChosen = true);
    }
  }

  Future<void> _bootstrap() async {
    try {
      final info = await NativeBridge.instance.getBootstrapInfo();
      if (!mounted || _bootstrapApplied) return;
      if (info.ready) {
        await _applyBootstrapInfo(info);
        return;
      }
      // Engine was pre-warmed while Chaquopy Python was still booting: apply visual theme early
      // and wait for onRuntimeReady (with a light polling safety net).
      ref.read(accentColorProvider.notifier).setAccent(parseAccent(info.accentColor));
      final earlyTheme = AppThemeMode.fromString(info.theme);
      ref.read(themeModeProvider.notifier).setTheme(earlyTheme);
      ref.read(localeProvider.notifier).setLocale(info.uiLocale);
      _bootstrapPoll = Timer.periodic(const Duration(milliseconds: 300), (_) async {
        try {
          final fresh = await NativeBridge.instance.getBootstrapInfo();
          if (fresh.ready) {
            await _applyBootstrapInfo(fresh);
          }
        } catch (e) {
          debugPrint('Bootstrap poll error: $e');
        }
      });
    } catch (e) {
      debugPrint('Bootstrap error: $e');
      await _initialTaskRequest.future;
      if (mounted) {
        setState(() {
          _initialTabChosen = true;
          _initialized = true;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!_initialTaskRequest.isCompleted) return const SizedBox.shrink();
    final theme = ref.watch(appThemeProvider);
    final fontSize = ref.watch(fontSizeProvider);
    final strings = ref.watch(stringsProvider);
    final activeTab = ref.watch(activeTabProvider);

    final destinations = [
      (Icons.grid_view_rounded, strings.tabShowcase, () => const ShowcasePage()),
      (Icons.search_rounded, strings.tabSearch, () => SearchPage(key: _searchKey)),
      (Icons.radar_rounded, strings.tabScanner, () => const ScannerPage()),
      (Icons.pie_chart_outline_rounded, strings.tabInsights, () => const InsightsPage()),
      (Icons.settings_outlined, strings.tabSettings, () => const SettingsPage()),
      (Icons.task_alt_rounded, strings.taskCenterTab, () => const TaskCenterPage()),
    ];
    if (_initialized && _initialTabChosen) {
      _visitedTabs.putIfAbsent(activeTab, destinations[activeTab].$3);
    }

    final scale = fontScaleFor(fontSize);
    return MaterialApp(
      navigatorKey: _navKey,
      debugShowCheckedModeBanner: false,
      title: 'OpenAver Mobile',
      theme: theme,
      builder: (context, child) {
        if (child == null) return const SizedBox.shrink();
        final colors = Theme.of(context).colorScheme;
        final light = colors.brightness == Brightness.light;
        return AnnotatedRegion<SystemUiOverlayStyle>(
          value: (light ? SystemUiOverlayStyle.dark : SystemUiOverlayStyle.light).copyWith(
            statusBarColor: colors.surfaceContainerLowest,
            systemNavigationBarColor: colors.surface,
            systemNavigationBarIconBrightness: light ? Brightness.dark : Brightness.light,
          ),
          child: Listener(
            onPointerDown: (_) => _warmup?.interaction(),
            onPointerSignal: (_) => _warmup?.interaction(),
            child: NotificationListener<ScrollNotification>(
              onNotification: (notification) {
                _warmup?.scroll(notification);
                return false;
              },
              child: scale == 1.0
                  ? child
                  : MediaQuery(
                      data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(scale)),
                      child: child,
                    ),
            ),
          ),
        );
      },
      home: !_initialized
          ? Scaffold(
              body: Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const CircularProgressIndicator(),
                    const SizedBox(height: 16),
                    Text(strings.startingServer),
                  ],
                ),
              ),
            )
          : PopScope(
              canPop: false,
              onPopInvokedWithResult: (didPop, _) {
                if (didPop) return;
                if (activeTab == 1 && _searchKey.currentState?.clearSearchResults() == true) {
                  return;
                }
                if (activeTab != 0) {
                  _selectTab(activeTab == _taskCenterTab ? _taskReturnTab ?? 0 : 0);
                  return;
                }
                final now = DateTime.now();
                if (_lastBackPress != null &&
                    now.difference(_lastBackPress!) <= const Duration(seconds: 2)) {
                  NativeBridge.instance.exitApp();
                } else {
                  _lastBackPress = now;
                  final navCtx = _navKey.currentContext;
                  if (navCtx != null) {
                    ScaffoldMessenger.of(navCtx).showSnackBar(
                      SnackBar(
                        content: Text(strings.exitHint),
                        duration: const Duration(seconds: 2),
                      ),
                    );
                  }
                }
              },
              child: LayoutBuilder(
                builder: (_, constraints) {
                  final useRail = constraints.maxWidth >= 840;
                  return Scaffold(
                    body: Row(
                      children: [
                        if (useRail) ...[
                          SafeArea(
                            right: false,
                            child: NavigationRail(
                              scrollable: true,
                              selectedIndex: activeTab,
                              labelType: NavigationRailLabelType.all,
                              onDestinationSelected: _selectTab,
                              destinations: [
                                for (final (icon, label, _) in destinations)
                                  NavigationRailDestination(
                                    icon: Icon(icon),
                                    label: Text(label),
                                  ),
                              ],
                            ),
                          ),
                          const VerticalDivider(width: 1),
                        ],
                        Expanded(
                          key: const ValueKey('app-tabs'),
                          child: !_initialTabChosen
                              ? const Center(child: CircularProgressIndicator())
                              : IndexedStack(
                                  index: activeTab,
                                  children: [
                                    for (var i = 0; i < destinations.length; i++)
                                      TickerMode(
                                        enabled: i == activeTab,
                                        child: _visitedTabs[i] ?? const SizedBox.shrink(),
                                      ),
                                  ],
                                ),
                        ),
                      ],
                    ),
                    bottomNavigationBar: useRail
                        ? null
                        : NavigationBar(
                            selectedIndex: activeTab,
                            labelBehavior: constraints.maxWidth < 320 ||
                                (constraints.maxWidth < 530 && destinations.any((item) => item.$2.length > 4))
                                ? NavigationDestinationLabelBehavior.onlyShowSelected
                                : NavigationDestinationLabelBehavior.alwaysShow,
                            onDestinationSelected: _selectTab,
                            destinations: [
                              for (final (icon, label, _) in destinations)
                                NavigationDestination(icon: Icon(icon), label: label),
                            ],
                          ),
                  );
                },
              ),
            ),
    );
  }
}
