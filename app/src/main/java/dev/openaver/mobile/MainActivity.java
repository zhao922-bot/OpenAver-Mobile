package dev.openaver.mobile;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JsResult;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.SslErrorHandler;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;

import java.io.File;
import java.net.MalformedURLException;
import java.net.URL;
import java.util.Locale;
import android.system.Os;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.LongConsumer;

public final class MainActivity extends Activity {
    private static final String TAG = "OpenAverStartup";
    private static final String LOCAL_HOST = "127.0.0.1";
    private static final int LOCAL_PORT = 8765;
    private static final int REQUEST_FILE_CHOOSER = 4101;
    private static final int REQUEST_ALL_FILES_ACCESS = 4102;
    private static final int REQUEST_LEGACY_STORAGE = 4103;
    private static final int REQUEST_STORAGE_TREE = 4104;
    private static final int REQUEST_FLUTTER_UI = 4105;
    private static final long EXIT_BACK_WINDOW_MS = 2000L;
    private static final long PAGE_LOAD_TIMEOUT_MS = 30000L;
    private static final long LOCAL_START_TIMEOUT_MS = 300_000L;
    // The web UI uses import maps, Object.hasOwn and AbortSignal.timeout.
    private static final int MIN_WEBVIEW_MAJOR = 103;
    private static final boolean NATIVE_LOADED;
    private static final String PREFS_NAME = "openaver_mobile";
    private static final String PREF_UI_LOCALE = "ui_locale";
    private static final String PREF_UI_MODE = "ui_mode";
    private static final String UI_MODE_FLUTTER = "flutter";
    private static final String UI_MODE_WEB = "web";
    private static final String DEFAULT_UI_LOCALE = "zh-CN";
    private static final String[] SUPPORTED_UI_LOCALES = {
            "zh-CN", "zh-TW", "ja", "en", "ko"
    };

    static {
        boolean loaded = false;
        try {
            System.loadLibrary("openaver_mobile");
            loaded = true;
        } catch (UnsatisfiedLinkError ignored) {
            // ABI reporting is informational; the embedded Python runtime is separate.
        }
        NATIVE_LOADED = loaded;
    }

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService runtimeExecutor = Executors.newSingleThreadExecutor();

    private FrameLayout root;
    private ScrollView setupScroll;
    private TextView permissionLabel;
    private TextView permissionTitle;
    private TextView permissionBody;
    private TextView localStep1Title;
    private TextView localStep1Body;
    private TextView permissionStatus;
    private TextView storagePathText;
    private Button permissionButton;
    private FrameLayout webContainer;
    private WebView webView;
    private ProgressBar pageProgress;
    private LinearLayout webError;
    private TextView webErrorTitle;
    private TextView webErrorBody;
    private Button webErrorRetryButton;
    private Button webErrorSecondaryButton;
    private FrameLayout loadingOverlay;
    private TextView loadingText;
    private FrameLayout fullscreenContainer;
    private AndroidCfTransport cfTransport;
    private CfMobileAgent cfMobile;

    private AlertDialog webDialog;
    private volatile boolean destroying;
    private Runnable pageLoadTimeout;
    private ValueCallback<Uri[]> filePathCallback;
    private boolean fileChooserInFlight;
    private View customView;
    private WebChromeClient.CustomViewCallback customViewCallback;
    private boolean webPageLoading;
    private boolean webBackDispatchPending;
    private boolean runtimeStarting;
    private boolean runtimeReady;
    private boolean runtimeFailed;
    private boolean taskCenterRequested;
    private final FlutterLaunchGate flutterLaunch = new FlutterLaunchGate();
    private volatile int localPort = LOCAL_PORT;
    private volatile String localAuthToken = "";
    private volatile String localAuthCookieName = "";
    private String currentLocalPath = "/scanner";
    private long lastBackPressMs;
    private long lastWebRendererRecoveryMs;
    private boolean webRendererRecoveryPending;
    private boolean webViewCompatibilityError;
    private int webViewMajorVersion = -1;
    private String webViewVersionLabel = "";

    private static native String nativeAbi();

    @Override
    protected void attachBaseContext(Context newBase) {
        SharedPreferences preferences =
                newBase.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        String localeTag = preferences.getString(PREF_UI_LOCALE, DEFAULT_UI_LOCALE);
        Locale locale = Locale.forLanguageTag(localeTag);
        Locale.setDefault(locale);
        Configuration configuration = new Configuration(
                newBase.getResources().getConfiguration()
        );
        configuration.setLocale(locale);
        super.attachBaseContext(newBase.createConfigurationContext(configuration));
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        boolean fromNotification = OpenAverFlutterActivity.takeTaskCenterRequest(getIntent());
        taskCenterRequested = shouldLaunchFlutterUi() && (fromNotification
                || (savedInstanceState != null
                    && savedInstanceState.getBoolean(OpenAverFlutterActivity.STATE_TASK_CENTER_REQUESTED)));
        setContentView(R.layout.activity_main);
        StorageBridge.initialize(this);

        pageLoadTimeout = () -> {
            if (isUiActive() && webPageLoading) {
                showPageError();
            }
        };

        bindViews();
        configureSystemBars();
        configureSetupUi();
        configureErrorUi();
        updatePermissionUi();

        if (MobileRuntimeSession.isReady()) {
            runtimeReady = true;
            runtimeStarting = false;
            runtimeFailed = false;
            localPort = MobileRuntimeSession.getPort();
            localAuthToken = MobileRuntimeSession.getAuthToken();
            localAuthCookieName = MobileRuntimeSession.getAuthCookieName();
            cfTransport = MobileRuntimeSession.getCfTransport();
            cfMobile = MobileRuntimeSession.getCfMobile();
            hideLoading();
            setupScroll.setVisibility(View.GONE);
            if (shouldLaunchFlutterUi()) {
                startCfMobile();
                FlutterEngineManager.notifyRuntimeReady(this);
                launchFlutterUi();
            } else {
                webContainer.setVisibility(View.VISIBLE);
                applyLocalAuthCookie(() -> {
                    openLocalPath("/scanner");
                    startCfMobile();
                });
            }
        }
    }

    private void bindViews() {
        root = findViewById(R.id.root);
        setupScroll = findViewById(R.id.setupScroll);
        permissionLabel = findViewById(R.id.permissionLabel);
        permissionTitle = findViewById(R.id.permissionTitle);
        permissionBody = findViewById(R.id.permissionBody);
        localStep1Title = findViewById(R.id.localStep1Title);
        localStep1Body = findViewById(R.id.localStep1Body);
        permissionStatus = findViewById(R.id.permissionStatus);
        permissionStatus.setTextIsSelectable(true);
        storagePathText = findViewById(R.id.storagePathText);
        permissionButton = findViewById(R.id.permissionButton);
        webContainer = findViewById(R.id.webContainer);
        pageProgress = findViewById(R.id.pageProgress);
        android.content.res.ColorStateList accent = android.content.res.ColorStateList.valueOf(
                NativeUiTheme.accent(this, false));
        pageProgress.setProgressTintList(accent);
        webError = findViewById(R.id.webError);
        webErrorTitle = findViewById(R.id.webErrorTitle);
        webErrorBody = findViewById(R.id.webErrorBody);
        webErrorRetryButton = findViewById(R.id.errorRetryButton);
        webErrorSecondaryButton = findViewById(R.id.errorServerButton);
        int tint = accent.getDefaultColor();
        NativeUiTheme.tintPrimary(permissionButton, tint);
        NativeUiTheme.tintPrimary(webErrorRetryButton, tint);
        ((TextView) findViewById(R.id.instanceBadge)).setTextColor(tint);
        int line = Math.max(1, Math.round(getResources().getDisplayMetrics().density));
        for (int id : new int[]{R.id.setupStep1, R.id.setupStep2, R.id.setupStep3}) {
            TextView number = findViewById(id);
            number.setTextColor(tint);
            GradientDrawable badge = (GradientDrawable) number.getBackground().mutate();
            badge.setColor((tint & 0x00FFFFFF) | 0x1E000000);
            badge.setStroke(line, (tint & 0x00FFFFFF) | 0x4D000000);
        }
        loadingOverlay = findViewById(R.id.loadingOverlay);
        loadingText = findViewById(R.id.loadingText);
        fullscreenContainer = findViewById(R.id.fullscreenContainer);
        NativeUiTheme.styleLaunch(this);
    }

    private void configureSystemBars() {
        Window window = getWindow();
        window.setStatusBarColor(getColor(R.color.bg));
        window.setNavigationBarColor(getColor(R.color.bg));
        window.setNavigationBarContrastEnforced(false);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets bars = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout()
                );
                view.setPadding(0, bars.top, 0, bars.bottom);
                return insets;
            });
            root.requestApplyInsets();
        } else {
            root.setFitsSystemWindows(true);
        }
    }

    private void configureSetupUi() {
        boolean legacyStorage = usesLegacyStorage();
        TextView releasePill = findViewById(R.id.releasePill);
        releasePill.setText(getString(R.string.release_badge, BuildConfig.OPENAVER_RELEASE));
        permissionLabel.setText(legacyStorage
                ? R.string.permission_label_legacy
                : R.string.permission_label);
        permissionTitle.setText(legacyStorage
                ? R.string.permission_title_legacy
                : R.string.permission_title);
        permissionBody.setText(legacyStorage
                ? R.string.permission_body_legacy
                : R.string.permission_body);
        localStep1Title.setText(legacyStorage
                ? R.string.local_step1_title_legacy
                : R.string.local_step1_title);
        localStep1Body.setText(legacyStorage
                ? R.string.local_step1_body_legacy
                : R.string.local_step1_body);
        storagePathText.setText(getString(
                R.string.storage_root,
                Environment.getExternalStorageDirectory().getAbsolutePath()
        ));
        permissionButton.setOnClickListener(view -> {
            if (runtimeFailed && hasStorageAccess() && !runtimeStarting) {
                startEmbeddedRuntime();
            } else {
                openStoragePermission();
            }
        });
    }

    private void configureErrorUi() {
        webErrorRetryButton.setOnClickListener(view -> {
            if (webViewCompatibilityError) {
                detectWebViewVersion();
                if (isWebViewVersionSupported()) {
                    webViewCompatibilityError = false;
                    openLocalPath(currentLocalPath);
                } else {
                    showWebViewCompatibilityError();
                }
                return;
            }
            if (!hasStorageAccess()) {
                showPermissionUi();
                openStoragePermission();
                return;
            }
            webError.setVisibility(View.GONE);
            if (runtimeReady) {
                refreshWeb();
            } else {
                startEmbeddedRuntime();
            }
        });
        webErrorSecondaryButton.setText(storagePermissionButtonText());
        webErrorSecondaryButton.setOnClickListener(view -> {
            if (webViewCompatibilityError) {
                openWebViewUpdate();
            } else {
                openStoragePermission();
            }
        });
    }

    private void updatePermissionUi() {
        boolean granted = hasStorageAccess();
        boolean legacyStorage = usesLegacyStorage();
        permissionButton.setText(runtimeFailed && granted
                ? R.string.retry_start_local
                : (granted
                    ? R.string.menu_storage_settings
                    : storagePermissionButtonText()));
        permissionStatus.setText(granted
                ? (legacyStorage
                    ? R.string.permission_granted_legacy
                    : R.string.permission_granted)
                : (legacyStorage
                    ? R.string.permission_required_legacy
                    : R.string.permission_required));
        permissionStatus.setTextColor(granted ? NativeUiTheme.accent(this, false) : getColor(R.color.warm));
        permissionStatus.setVisibility(View.VISIBLE);
    }

    private void showPermissionUi() {
        webContainer.setVisibility(View.GONE);
        setupScroll.setVisibility(View.VISIBLE);
        hideLoading();
        updatePermissionUi();
    }

    private boolean hasStorageAccess() {
        if (usesLegacyStorage()) {
            return checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE)
                    == PackageManager.PERMISSION_GRANTED
                    && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    == PackageManager.PERMISSION_GRANTED;
        }
        return Environment.isExternalStorageManager();
    }

    private boolean usesLegacyStorage() {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.R;
    }

    private int storagePermissionButtonText() {
        return usesLegacyStorage()
                ? R.string.open_permission_settings_legacy
                : R.string.open_permission_settings;
    }

    private void openStoragePermission() {
        if (usesLegacyStorage()) {
            if (LegacyStoragePermissions.shouldOpenSettings(this, getSharedPreferences(PREFS_NAME, MODE_PRIVATE))) {
                openAppPermissionSettings();
                return;
            }
            requestPermissions(
                    new String[]{
                            Manifest.permission.READ_EXTERNAL_STORAGE,
                            Manifest.permission.WRITE_EXTERNAL_STORAGE
                    },
                    REQUEST_LEGACY_STORAGE
            );
            return;
        }
        try {
            Intent intent = new Intent(
                    Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                    Uri.parse("package:" + getPackageName())
            );
            startActivityForResult(intent, REQUEST_ALL_FILES_ACCESS);
        } catch (Exception first) {
            try {
                Intent fallback = new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION);
                startActivityForResult(fallback, REQUEST_ALL_FILES_ACCESS);
            } catch (Exception second) {
                permissionStatus.setText(R.string.permission_open_failed);
                permissionStatus.setTextColor(getColor(R.color.danger));
                permissionStatus.setVisibility(View.VISIBLE);
            }
        }
    }

    private void openStorageTreePicker() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        intent.addFlags(
                Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
        );
        try {
            startActivityForResult(intent, REQUEST_STORAGE_TREE);
        } catch (Exception error) {
            Toast.makeText(
                    this,
                    R.string.storage_tree_open_failed,
                    Toast.LENGTH_LONG
            ).show();
        }
    }

    private void openAppPermissionSettings() {
        try {
            Intent intent = new Intent(
                    Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName())
            );
            startActivity(intent);
        } catch (Exception ignored) {
            permissionStatus.setText(usesLegacyStorage()
                    ? R.string.permission_open_failed_legacy
                    : R.string.permission_open_failed);
            permissionStatus.setTextColor(getColor(R.color.danger));
            permissionStatus.setVisibility(View.VISIBLE);
        }
    }

    private void startEmbeddedRuntime() {
        if (!isUiActive() || runtimeStarting || runtimeReady) {
            return;
        }
        if (!hasStorageAccess()) {
            showPermissionUi();
            return;
        }

        runtimeStarting = true;
        runtimeFailed = false;
        setupScroll.setVisibility(View.GONE);
        showLoading(getString(R.string.starting_local));
        runtimeExecutor.execute(() -> {
            String stage = getString(R.string.starting_python);
            try {
                updateLoadingText(stage);
                Python py = Python.getInstance();
                stage = getString(R.string.loading_openaver_service);
                updateLoadingText(stage);
                PyObject boot = py.getModule("openaver_boot");
                String dataDir = new File(getFilesDir(), "openaver_data").getAbsolutePath();
                String cascadePath = new File(
                        getFilesDir(),
                        "chaquopy/AssetFinder/app/core/focal/facefinder"
                ).getAbsolutePath();
                Os.setenv("OPENAVER_NATIVE_LIB", getApplicationInfo().nativeLibraryDir
                        + "/libopenaver_mobile.so", true);
                Os.setenv("OPENAVER_CASCADE_PATH", cascadePath, true);
                Os.setenv("OPENAVER_FOCAL_NATIVE", "1", true);
                stage = getString(R.string.starting_local_server);
                updateLoadingText(stage);
                if (destroying || Thread.currentThread().isInterrupted()) {
                    return;
                }
                int serverPort = boot.callAttr(
                        "start_server", LOCAL_HOST, LOCAL_PORT, dataDir,
                        getApplicationInfo().nativeLibraryDir + "/libopenaver_mobile.so",
                        cascadePath, BuildConfig.VERSION_NAME, getNoBackupFilesDir().getAbsolutePath()
                ).toInt();
                localPort = serverPort;
                localAuthToken = boot.callAttr("server_token").toString();
                localAuthCookieName = boot.callAttr("auth_cookie_name").toString();
                if (localAuthToken == null || localAuthToken.isEmpty()
                        || localAuthCookieName == null || localAuthCookieName.isEmpty()) {
                    throw new IllegalStateException("local authentication token unavailable");
                }
                stage = getString(R.string.waiting_local_server);
                updateLoadingText(stage);
                if (!waitForHealth(LOCAL_START_TIMEOUT_MS, boot, serverPort)) {
                    String serverError = serverErrorMessage(boot);
                    if (serverError.isEmpty()) {
                        serverError = "local health check timed out after "
                                + (LOCAL_START_TIMEOUT_MS / 1000L) + " seconds";
                    }
                    String startupPhase = startupStatus(boot);
                    String serverStack = serverStackSummary(boot);
                    throw new IllegalStateException(
                            serverError + "\nphase=" + startupPhase + "\n" + serverStack
                    );
                }
                postWhileActive(() -> {
                    runtimeStarting = false;
                    runtimeReady = true;
                    runtimeFailed = false;
                    hideLoading();
                    setupScroll.setVisibility(View.GONE);
                    if (shouldLaunchFlutterUi()) {
                        startCfMobile();
                        MobileRuntimeSession.markReady(
                                localPort,
                                localAuthToken,
                                localAuthCookieName,
                                dataDir,
                                nativeAbiSafe(),
                                cfTransport,
                                cfMobile
                        );
                        FlutterEngineManager.notifyRuntimeReady(this);
                        launchFlutterUi();
                    } else {
                        MobileRuntimeSession.markReady(
                                localPort,
                                localAuthToken,
                                localAuthCookieName,
                                dataDir,
                                nativeAbiSafe(),
                                null,
                                null
                        );
                        webContainer.setVisibility(View.VISIBLE);
                        applyLocalAuthCookie(() -> {
                            openLocalPath("/scanner");
                            // Keep the CF poller available, but do not put WebView
                            // construction on the page's startup critical path.
                            startCfMobile();
                        });
                    }
                });
            } catch (InterruptedException cancelled) {
                Thread.currentThread().interrupt();
            } catch (Throwable error) {
                final String failureStage = stage;
                Log.e(TAG, failureStage, error);
                postWhileActive(() -> {
                    runtimeStarting = false;
                    runtimeReady = false;
                    runtimeFailed = true;
                    hideLoading();
                    showPermissionUi();
                    permissionStatus.setText(getString(
                            R.string.local_runtime_failed_detail,
                            failureStage + "\n" + error
                    ));
                    permissionStatus.setTextColor(getColor(R.color.danger));
                    permissionStatus.setVisibility(View.VISIBLE);
                });
            }
        });
        // The worker posts its result back to this thread. Start it first so
        // Python imports can overlap the main-thread Flutter engine setup.
        if (shouldLaunchFlutterUi()) {
            FlutterEngineManager.prewarm(getApplicationContext());
        }
    }

    private boolean waitForHealth(long timeoutMs, PyObject boot, int port)
            throws MalformedURLException, InterruptedException {
        URL healthUrl = new URL(localBaseUrl(port) + "/api/mobile/health");
        return LoopbackHealthProbe.await(healthUrl, timeoutMs, SystemClock::elapsedRealtime,
                () -> destroying, () -> isServerAlive(boot), new StartupProgress(boot));
    }

    private final class StartupProgress implements LongConsumer {
        private final PyObject boot;
        private long lastElapsedSecond = -1L;
        private String lastPhase = "";

        StartupProgress(PyObject boot) {
            this.boot = boot;
        }

        @Override
        public void accept(long elapsedMs) {
            String phase = startupStatus(boot);
            if (!phase.equals(lastPhase)) {
                lastPhase = phase;
                int phaseText = startupPhaseText(phase);
                if (phaseText != 0) {
                    updateLoadingText(getString(phaseText));
                }
            }
            long elapsedSecond = elapsedMs / 1000L;
            if (elapsedSecond >= 5L && elapsedSecond / 5L != lastElapsedSecond / 5L) {
                lastElapsedSecond = elapsedSecond;
                final long statusSecond = elapsedSecond;
                postWhileActive(() -> loadingText.setText(getString(
                        R.string.waiting_local_server_elapsed,
                        statusSecond
                )));
            }
        }
    }

    private boolean isServerAlive(PyObject boot) {
        try {
            return boot.callAttr("is_server_alive").toBoolean();
        } catch (Throwable error) {
            Log.w(TAG, "server liveness probe failed", error);
            return true;
        }
    }

    private String serverErrorMessage(PyObject boot) {
        try {
            String value = boot.callAttr("server_error").toString();
            return value == null ? "" : value;
        } catch (Throwable error) {
            Log.w(TAG, "server error probe failed", error);
            return "";
        }
    }

    private String startupStatus(PyObject boot) {
        try {
            String value = boot.callAttr("startup_status").toString();
            return value == null ? "unknown" : value;
        } catch (Throwable error) {
            Log.w(TAG, "startup status probe failed", error);
            return "unknown";
        }
    }

    private String serverStackSummary(PyObject boot) {
        try {
            String value = boot.callAttr("server_stack").toString();
            return value == null ? "" : value;
        } catch (Throwable error) {
            Log.w(TAG, "server stack probe failed", error);
            return "";
        }
    }

    private int startupPhaseText(String phase) {
        switch (phase) {
            case "uvicorn_running":
            case "app_imported":
                return R.string.starting_local_server;
            case "data_layout":
                return R.string.startup_phase_data_layout;
            case "database":
                return R.string.startup_phase_database;
            case "notifications":
                return R.string.startup_phase_notifications;
            case "access_auth":
                return R.string.startup_phase_access_auth;
            case "background_tasks":
                return R.string.startup_phase_background_tasks;
            default:
                return 0;
        }
    }

    private boolean isUiActive() {
        return !destroying && !isFinishing() && !isDestroyed();
    }

    private boolean isCurrentWebView(WebView view) {
        return isUiActive() && view != null && view == webView;
    }

    private void postWhileActive(Runnable action) {
        mainHandler.post(() -> {
            if (isUiActive()) {
                action.run();
            }
        });
    }

    private void updateLoadingText(String text) {
        postWhileActive(() -> loadingText.setText(text));
    }

    private void ensureWebView() {
        if (webView != null) {
            return;
        }
        webView = new WebView(this);
        webContainer.addView(webView, 0, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        configureWebView();
    }

    private void openLocalPath(String path) {
        confirmNativeLeave(() -> openLocalPathNow(path));
    }

    private void openLocalPathNow(String path) {
        ensureWebView();
        currentLocalPath = path == null || path.isEmpty() ? "/scanner" : path;
        if (!isWebViewVersionSupported()) {
            showWebViewCompatibilityError();
            return;
        }
        webError.setVisibility(View.GONE);
        webPageLoading = true;
        pageProgress.setVisibility(View.VISIBLE);
        webView.loadUrl(localBaseUrl() + currentLocalPath);
        mainHandler.removeCallbacks(pageLoadTimeout);
        mainHandler.postDelayed(pageLoadTimeout, PAGE_LOAD_TIMEOUT_MS);
    }

    private void openBuiltInPlayer(String rawPath, int partNumber) {
        if (rawPath == null || rawPath.trim().isEmpty()) {
            toast(R.string.video_file_unavailable);
            return;
        }
        int safePart = Math.max(1, partNumber);
        openLocalPath(
                "/api/gallery/player?path=" + Uri.encode(rawPath)
                        + "&part=" + safePart
        );
    }

    private void recoverWebView(WebView deadView, RenderProcessGoneDetail detail) {
        if (!isCurrentWebView(deadView) || webRendererRecoveryPending) {
            return;
        }
        webRendererRecoveryPending = true;
        boolean didCrash = detail != null && detail.didCrash();
        Log.e(TAG, "WebView renderer gone (didCrash=" + didCrash + ")");

        mainHandler.post(() -> {
            if (!isUiActive()) {
                webRendererRecoveryPending = false;
                return;
            }
            if (deadView != webView) {
                webRendererRecoveryPending = false;
                return;
            }
            try {
                String restorePath = currentLocalPath;
                String deadUrl = deadView.getUrl();
                String localBase = localBaseUrl();
                if (deadUrl != null && deadUrl.startsWith(localBase)) {
                    restorePath = deadUrl.substring(localBase.length());
                    if (restorePath.isEmpty()) {
                        restorePath = "/scanner";
                    }
                    currentLocalPath = restorePath;
                }
                final String resolvedRestorePath = restorePath;
                cancelWebDialog();
                completeFileChooser(null);
                webBackDispatchPending = false;
                ViewGroup parent = deadView.getParent() instanceof ViewGroup
                        ? (ViewGroup) deadView.getParent()
                        : null;
                if (parent != null) {
                    parent.removeView(deadView);
                }
                deadView.stopLoading();
                deadView.setWebChromeClient(null);
                deadView.setWebViewClient(null);
                deadView.destroy();

                webView = new WebView(this);
                webContainer.addView(webView, 0, new FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT
                ));
                configureWebView();

                long now = SystemClock.elapsedRealtime();
                boolean repeated = lastWebRendererRecoveryMs > 0
                        && now - lastWebRendererRecoveryMs < 15_000L;
                lastWebRendererRecoveryMs = now;
                webPageLoading = false;
                pageProgress.setVisibility(View.GONE);
                if (repeated) {
                    // Avoid a tight renderer death/reload loop. Keep the fresh
                    // WebView idle until the user explicitly retries.
                    showPageError();
                } else {
                    applyLocalAuthCookie(() -> openLocalPath(resolvedRestorePath));
                }
                Toast.makeText(this, R.string.web_renderer_restarted, Toast.LENGTH_SHORT).show();
            } catch (Throwable error) {
                Log.e(TAG, "failed to recreate WebView", error);
                showPageError();
            } finally {
                webRendererRecoveryPending = false;
            }
        });
    }

    private void applyLocalAuthCookie(Runnable afterCookieSet) {
        // The callback checks ownership. Create the classic view before
        // capturing its identity, including on a Flutter-to-web switch.
        ensureWebView();
        String cookie = localAuthCookieName + "=" + localAuthToken
                + "; Path=/; HttpOnly; SameSite=Strict";
        WebView owner = webView;
        CookieManager.getInstance().setCookie(
                localBaseUrl(),
                cookie,
                accepted -> {
                    if (!accepted) {
                        Log.w(TAG, "WebView rejected loopback authentication cookie");
                    }
                    postWhileActive(() -> {
                        if (isCurrentWebView(owner)) {
                            afterCookieSet.run();
                        }
                    });
                }
        );
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void configureWebView() {
        detectWebViewVersion();
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(true);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportMultipleWindows(false);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        settings.setUserAgentString(
                settings.getUserAgentString() + " OpenAverMobile/" + BuildConfig.VERSION_NAME
        );

        CookieManager cookieManager = CookieManager.getInstance();
        cookieManager.setAcceptCookie(true);
        cookieManager.setAcceptThirdPartyCookies(webView, false);

        if (BuildConfig.DEBUG) {
            WebView.setWebContentsDebuggingEnabled(true);
        }

        webView.setBackgroundColor(getColor(R.color.bg));
        webView.setOverScrollMode(View.OVER_SCROLL_NEVER);
        webView.setWebViewClient(new OpenAverWebViewClient());
        webView.setWebChromeClient(new OpenAverChromeClient());
        webView.setDownloadListener(new OpenAverDownloadListener());
    }

    private void syncUiLocaleFromWebView(WebView view) {
        try {
            view.evaluateJavascript(
                    "(function(){return window.__locale"
                            + "||document.documentElement.lang||'';})()",
                    value -> {
                        if (isCurrentWebView(view)) {
                            applyUiLocale(decodeJavascriptString(value));
                        }
                    }
            );
        } catch (Throwable error) {
            Log.w(TAG, "Unable to read the web UI locale", error);
        }
    }

    private static String decodeJavascriptString(String value) {
        if (value == null) {
            return "";
        }
        String trimmed = value.trim();
        if (trimmed.length() >= 2
                && trimmed.charAt(0) == '"'
                && trimmed.charAt(trimmed.length() - 1) == '"') {
            return trimmed.substring(1, trimmed.length() - 1);
        }
        return trimmed;
    }

    private void applyUiLocale(String localeTag) {
        boolean supported = false;
        for (String candidate : SUPPORTED_UI_LOCALES) {
            if (candidate.equals(localeTag)) {
                supported = true;
                break;
            }
        }
        if (!supported) {
            return;
        }

        SharedPreferences preferences =
                getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        if (localeTag.equals(preferences.getString(PREF_UI_LOCALE, DEFAULT_UI_LOCALE))) {
            return;
        }

        preferences.edit().putString(PREF_UI_LOCALE, localeTag).apply();
        Locale locale = Locale.forLanguageTag(localeTag);
        Locale.setDefault(locale);
        Configuration configuration = new Configuration(
                getResources().getConfiguration()
        );
        configuration.setLocale(locale);
        getResources().updateConfiguration(
                configuration,
                getResources().getDisplayMetrics()
        );
    }

    private void confirmNativeLeave(Runnable action) {
        if (!isUiActive()) {
            return;
        }
        WebView view = webView;
        if (view == null || view.getUrl() == null || view.getUrl().isEmpty()) {
            action.run();
            return;
        }
        try {
            view.evaluateJavascript(
                    "(function(){try{return window.__openaverNativeLeaveMessage"
                            + "?window.__openaverNativeLeaveMessage():'';}"
                            + "catch(e){return '';}})()",
                    value -> {
                        if (!isCurrentWebView(view)) {
                            return;
                        }
                        String message = decodeJavascriptString(value);
                        if (message.isEmpty()) {
                            action.run();
                            return;
                        }
                        showWebDialog(new AlertDialog.Builder(
                                MainActivity.this,
                                NativeUiTheme.dialogStyle(MainActivity.this)
                        )
                                .setTitle(R.string.confirm_title)
                                .setMessage(message)
                                .setPositiveButton(R.string.ok, (dialog, which) -> {
                                    if (isCurrentWebView(view)) {
                                        action.run();
                                    }
                                })
                                .setNegativeButton(R.string.cancel, null)
                                .create());
                    }
            );
        } catch (Throwable error) {
            Log.w(TAG, "Unable to check unsaved changes before navigation", error);
            action.run();
        }
    }

    private void showWebDialog(AlertDialog dialog) {
        cancelWebDialog();
        webDialog = dialog;
        dialog.setOnDismissListener(ignored -> {
            if (webDialog == dialog) {
                webDialog = null;
            }
        });
        dialog.show();
    }

    private void cancelWebDialog() {
        if (webDialog != null) {
            webDialog.cancel();
            webDialog = null;
        }
    }

    private void refreshWeb() {
        confirmNativeLeave(this::refreshWebNow);
    }

    private void refreshWebNow() {
        if (webView == null || webView.getUrl() == null || webView.getUrl().isEmpty()) {
            openLocalPathNow(currentLocalPath);
            return;
        }
        webError.setVisibility(View.GONE);
        webPageLoading = true;
        pageProgress.setVisibility(View.VISIBLE);
        webView.reload();
        mainHandler.removeCallbacks(pageLoadTimeout);
        mainHandler.postDelayed(pageLoadTimeout, PAGE_LOAD_TIMEOUT_MS);
    }

    private void startCfMobile() {
        AndroidCfTransport existingTransport = MobileRuntimeSession.getCfTransport();
        CfMobileAgent existingMobile = MobileRuntimeSession.getCfMobile();
        if (existingTransport != null && existingMobile != null) {
            cfTransport = existingTransport;
            cfMobile = existingMobile;
            cfTransport.setHost(this, root);
            return;
        }
        if (cfMobile != null) {
            return;
        }
        cfTransport = new AndroidCfTransport(this, root);
        cfMobile = new CfMobileAgent(localBaseUrl(), localAuthToken, cfTransport);
        MobileRuntimeSession.setCfAgent(cfTransport, cfMobile);
        cfMobile.start();
    }

    private boolean shouldLaunchFlutterUi() {
        if (getIntent() != null && getIntent().getBooleanExtra("force_classic_web", false)) {
            return false;
        }
        String uiMode = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                .getString(PREF_UI_MODE, UI_MODE_FLUTTER);
        return !UI_MODE_WEB.equals(uiMode);
    }

    private void launchFlutterUi() {
        if (isFinishing() || destroying || !flutterLaunch.begin(
                runtimeReady && MobileRuntimeSession.isReady(), taskCenterRequested)) {
            return;
        }
        TaskKeepAliveService.stop(this);
        webContainer.setVisibility(View.GONE);
        Intent intent = new Intent(this, OpenAverFlutterActivity.class);
        intent.addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
        if (taskCenterRequested) {
            intent.setAction(OpenAverFlutterActivity.ACTION_OPEN_TASK_CENTER);
            taskCenterRequested = false;
        }
        startActivityForResult(intent, REQUEST_FLUTTER_UI);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (!OpenAverFlutterActivity.takeTaskCenterRequest(intent) || !shouldLaunchFlutterUi()) {
            return;
        }
        taskCenterRequested = true;
        if (runtimeReady) {
            launchFlutterUi();
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        outState.putBoolean(OpenAverFlutterActivity.STATE_TASK_CENTER_REQUESTED, taskCenterRequested);
    }

    private void showPageError() {
        webViewCompatibilityError = false;
        webErrorTitle.setText(R.string.page_error_title);
        webErrorBody.setText(R.string.page_error_body);
        webErrorRetryButton.setText(R.string.retry);
        webErrorSecondaryButton.setText(storagePermissionButtonText());
        showPageErrorOverlay();
    }

    private void showWebViewCompatibilityError() {
        webViewCompatibilityError = true;
        webErrorTitle.setText(R.string.webview_too_old_title);
        webErrorBody.setText(getString(
                R.string.webview_too_old_body,
                MIN_WEBVIEW_MAJOR,
                webViewVersionLabel.isEmpty() ? "unknown" : webViewVersionLabel
        ));
        webErrorRetryButton.setText(R.string.retry);
        webErrorSecondaryButton.setText(R.string.update_webview);
        showPageErrorOverlay();
    }

    private void showPageErrorOverlay() {
        webPageLoading = false;
        mainHandler.removeCallbacks(pageLoadTimeout);
        pageProgress.setVisibility(View.GONE);
        webError.setVisibility(View.VISIBLE);
        webError.bringToFront();
    }

    private void detectWebViewVersion() {
        try {
            PackageInfo packageInfo = WebView.getCurrentWebViewPackage();
            if (packageInfo == null) {
                webViewVersionLabel = "";
                webViewMajorVersion = -1;
                return;
            }
            webViewVersionLabel = packageInfo.versionName == null
                    ? ""
                    : packageInfo.versionName;
            webViewMajorVersion = parseMajorVersion(webViewVersionLabel);
            Log.i(TAG, "WebView version=" + webViewVersionLabel
                    + " major=" + webViewMajorVersion);
        } catch (Throwable error) {
            webViewVersionLabel = "";
            webViewMajorVersion = -1;
            Log.w(TAG, "Unable to read WebView version", error);
        }
    }

    private static int parseMajorVersion(String version) {
        if (version == null || version.isEmpty()) {
            return -1;
        }
        int dot = version.indexOf('.');
        String major = dot >= 0 ? version.substring(0, dot) : version;
        try {
            return Integer.parseInt(major.trim());
        } catch (NumberFormatException ignored) {
            return -1;
        }
    }

    private boolean isWebViewVersionSupported() {
        // Unknown OEM versions are allowed through; the web page remains the
        // source of truth for unusual WebView implementations.
        return webViewMajorVersion < 0 || webViewMajorVersion >= MIN_WEBVIEW_MAJOR;
    }

    private void openWebViewUpdate() {
        Intent market = new Intent(
                Intent.ACTION_VIEW,
                Uri.parse("market://details?id=com.google.android.webview")
        );
        try {
            startActivity(market);
            return;
        } catch (Exception ignored) {
            // Fall through to the browser listing.
        }
        try {
            startActivity(new Intent(
                    Intent.ACTION_VIEW,
                    Uri.parse("https://play.google.com/store/apps/details?id=com.google.android.webview")
            ));
        } catch (Exception error) {
            Toast.makeText(
                    this,
                    R.string.webview_update_unavailable,
                    Toast.LENGTH_LONG
            ).show();
        }
    }

    private void showWebMenu() {
        Dialog dialog = new Dialog(this, android.R.style.Theme_Material_Dialog_NoActionBar);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        dialog.setContentView(R.layout.dialog_web_menu);
        dialog.setCanceledOnTouchOutside(true);

        boolean light = NativeUiTheme.isLight(this);
        int textPrimary = getColor(light ? R.color.text_primary_light : R.color.text_primary);
        int textMuted = getColor(light ? R.color.text_muted_light : R.color.text_muted);
        int textSecondary = getColor(light ? R.color.text_secondary_light : R.color.text_secondary);
        int accent = NativeUiTheme.accent(this, light);
        int danger = getColor(light ? R.color.danger_light : R.color.danger);
        int dividerColor = light ? 0x18181B20 : 0x14FFFFFF;
        int itemBg = light ? R.drawable.bg_sheet_item_light : R.drawable.bg_sheet_item;

        dialog.findViewById(R.id.menuSheetCard).setBackgroundResource(
                light ? R.drawable.bg_sheet_light : R.drawable.bg_sheet
        );
        dialog.findViewById(R.id.menuDragHandle).setBackgroundResource(
                light ? R.drawable.bg_drag_handle_light : R.drawable.bg_drag_handle
        );
        ((TextView) dialog.findViewById(R.id.menuTitle)).setTextColor(textPrimary);

        TextView serverText = dialog.findViewById(R.id.menuServer);
        serverText.setText(getString(
                R.string.menu_connected_to,
                LOCAL_HOST + ":" + localPort
        ));
        serverText.setTextColor(textMuted);

        dialog.findViewById(R.id.menuDivider1).setBackgroundColor(dividerColor);
        dialog.findViewById(R.id.menuDivider2).setBackgroundColor(dividerColor);

        int[] rowIds = {
                R.id.menuRefresh,
                R.id.menuScanner,
                R.id.menuStorageSettings,
                R.id.menuStorageTree,
                R.id.menuFlutterUi,
                R.id.menuAbout,
                R.id.menuExit
        };
        for (int rowId : rowIds) {
            dialog.findViewById(rowId).setBackgroundResource(itemBg);
        }

        int[] labelIds = {
                R.id.menuLabelRefresh,
                R.id.menuLabelScanner,
                R.id.menuLabelStorageSettings,
                R.id.menuLabelStorageTree,
                R.id.menuLabelFlutterUi,
                R.id.menuLabelAbout
        };
        for (int labelId : labelIds) {
            ((TextView) dialog.findViewById(labelId)).setTextColor(textPrimary);
        }
        ((TextView) dialog.findViewById(R.id.menuLabelExit)).setTextColor(danger);

        int[] iconIds = {
                R.id.menuIconRefresh,
                R.id.menuIconScanner,
                R.id.menuIconStorage,
                R.id.menuIconTree,
                R.id.menuIconFlutterUi,
                R.id.menuIconAbout
        };
        for (int iconId : iconIds) {
            ((ImageView) dialog.findViewById(iconId)).setColorFilter(accent);
        }
        ((ImageView) dialog.findViewById(R.id.menuIconExit)).setColorFilter(danger);

        int[] chevronIds = {
                R.id.menuChevronRefresh,
                R.id.menuChevronScanner,
                R.id.menuChevronStorage,
                R.id.menuChevronTree,
                R.id.menuChevronFlutterUi,
                R.id.menuChevronAbout
        };
        for (int chevronId : chevronIds) {
            ((ImageView) dialog.findViewById(chevronId)).setColorFilter(textMuted);
        }

        TextView treeDetail = dialog.findViewById(R.id.menuStorageTreeDetail);
        if (StorageBridge.hasTreeAccess()) {
            String desc = StorageBridge.treeDescription();
            if (desc != null && !desc.isEmpty()) {
                treeDetail.setText(desc);
                treeDetail.setTextColor(accent);
                treeDetail.setVisibility(View.VISIBLE);
            }
        }

        Button cancelButton = dialog.findViewById(R.id.menuCancel);
        cancelButton.setBackgroundResource(
                light ? R.drawable.bg_ghost_button_light : R.drawable.bg_ghost_button
        );
        cancelButton.setTextColor(textSecondary);

        dialog.findViewById(R.id.menuRefresh).setOnClickListener(view -> {
            dialog.dismiss();
            refreshWeb();
        });
        dialog.findViewById(R.id.menuScanner).setOnClickListener(view -> {
            dialog.dismiss();
            openLocalPath("/scanner");
        });
        dialog.findViewById(R.id.menuStorageSettings).setOnClickListener(view -> {
            dialog.dismiss();
            openStoragePermission();
        });
        dialog.findViewById(R.id.menuStorageTree).setOnClickListener(view -> {
            dialog.dismiss();
            openStorageTreePicker();
        });
        dialog.findViewById(R.id.menuFlutterUi).setOnClickListener(view -> {
            dialog.dismiss();
            getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                    .edit()
                    .putString(PREF_UI_MODE, UI_MODE_FLUTTER)
                    .apply();
            TaskKeepAliveService.stop(this);
            TaskKeepAliveService.refreshNotification();
            launchFlutterUi();
        });
        dialog.findViewById(R.id.menuAbout).setOnClickListener(view -> {
            dialog.dismiss();
            showAbout();
        });
        dialog.findViewById(R.id.menuExit).setOnClickListener(view -> {
            dialog.dismiss();
            finish();
        });
        cancelButton.setOnClickListener(view -> dialog.dismiss());

        Window window = dialog.getWindow();
        if (window != null) {
            window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            WindowManager.LayoutParams params = window.getAttributes();
            params.dimAmount = light ? 0.45f : 0.72f;
            window.setAttributes(params);
        }
        dialog.show();
        if (window != null) {
            window.setGravity(Gravity.BOTTOM);
            window.setLayout(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
            );
        }
    }

    private void showAbout() {
        String dataDir = new File(getFilesDir(), "openaver_data").getAbsolutePath();
        String message = getString(
                R.string.about_message,
                BuildConfig.VERSION_NAME,
                BuildConfig.OPENAVER_RELEASE,
                BuildConfig.OPENAVER_COMMIT,
                dataDir
        );
        message += "\n\n" + getString(R.string.native_abi, nativeAbiSafe());

        new AlertDialog.Builder(this, NativeUiTheme.dialogStyle(MainActivity.this))
                .setTitle(R.string.about_title)
                .setMessage(message)
                .setPositiveButton(R.string.ok, null)
                .show();
    }

    private void openExternal(Uri uri) {
        Intent intent = new Intent(Intent.ACTION_VIEW, uri);
        try {
            startActivity(intent);
        } catch (Exception ignored) {
            toast(R.string.external_browser_missing);
        }
    }

    private boolean handleNavigation(Uri uri) {
        if (uri == null) {
            return false;
        }
        if (isLocalServer(uri)) {
            return false;
        }

        String scheme = uri.getScheme();
        if (scheme == null) {
            return false;
        }
        scheme = scheme.toLowerCase(Locale.ROOT);

        if ("openaver-player".equals(scheme)) {
            ExternalPlayer.open(
                    this,
                    uri.getQueryParameter("path"),
                    uri.getQueryParameter("parts"),
                    this::openBuiltInPlayer
            );
            return true;
        }
        if ("openaver-tools".equals(scheme)) {
            showWebMenu();
            return true;
        }
        if ("openaver-theme".equals(scheme)) {
            NativeUiTheme.apply(this, uri.getHost());
            return true;
        }
        if ("openaver-task".equals(scheme)) {
            String action = uri.getHost();
            if ("start".equals(action)) {
                TaskKeepAliveService.start(this);
            } else if ("stop".equals(action)) {
                TaskKeepAliveService.stop(this);
            }
            return true;
        }
        if ("http".equals(scheme) || "https".equals(scheme)
                || "mailto".equals(scheme) || "tel".equals(scheme)) {
            openExternal(uri);
            return true;
        }
        if ("intent".equals(scheme)) {
            return true;
        }
        return !("blob".equals(scheme) || "data".equals(scheme) || "javascript".equals(scheme));
    }

    private boolean isLocalServer(Uri target) {
        return isLocalServerUri(target, localPort);
    }

    static boolean isLocalServerUri(Uri target, int expectedPort) {
        if (target == null || expectedPort <= 0) {
            return false;
        }
        String scheme = target.getScheme();
        if (!"http".equalsIgnoreCase(scheme)) {
            return false;
        }
        String host = target.getHost();
        if (host == null || !LOCAL_HOST.equalsIgnoreCase(host)) {
            return false;
        }
        return target.getPort() == expectedPort;
    }

    private String localBaseUrl() {
        return localBaseUrl(localPort);
    }

    private String localBaseUrl(int port) {
        return "http://" + LOCAL_HOST + ":" + port;
    }

    private void download(String url, String userAgent, String contentDisposition,
                          String mimeType) {
        if (url == null || !(url.startsWith("http://") || url.startsWith("https://"))) {
            toast(R.string.download_failed);
            return;
        }
        try {
            Uri downloadUri = Uri.parse(url);
            String fileName = URLUtil.guessFileName(url, contentDisposition, mimeType);
            DownloadManager.Request request = new DownloadManager.Request(downloadUri);
            request.setTitle(fileName);
            request.setDescription(getString(R.string.app_name));
            if (mimeType != null && !mimeType.isEmpty()) {
                request.setMimeType(mimeType);
            }
            if (userAgent != null && !userAgent.isEmpty()) {
                request.addRequestHeader("User-Agent", userAgent);
            }
            if (isLocalServer(downloadUri)) {
                String cookie = CookieManager.getInstance().getCookie(url);
                if (cookie != null && !cookie.isEmpty()) {
                    request.addRequestHeader("Cookie", cookie);
                }
            }
            request.setAllowedOverMetered(true);
            request.setAllowedOverRoaming(false);
            request.setNotificationVisibility(
                    DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED
            );
            request.setDestinationInExternalPublicDir(
                    Environment.DIRECTORY_DOWNLOADS,
                    fileName
            );

            DownloadManager manager =
                    (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            if (manager == null) {
                throw new IllegalStateException("download manager unavailable");
            }
            manager.enqueue(request);
            toast(R.string.download_started);
        } catch (Exception ignored) {
            toast(R.string.download_failed);
        }
    }

    private void showFullscreen(View view, WebChromeClient.CustomViewCallback callback) {
        if (customView != null && customViewCallback != null) {
            customViewCallback.onCustomViewHidden();
        }
        customView = view;
        customViewCallback = callback;
        fullscreenContainer.removeAllViews();
        fullscreenContainer.addView(view, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        fullscreenContainer.setVisibility(View.VISIBLE);
        fullscreenContainer.bringToFront();
        root.setPadding(0, 0, 0, 0);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        hideSystemBars();
    }

    private void hideFullscreen() {
        if (customView == null) {
            return;
        }
        fullscreenContainer.removeAllViews();
        fullscreenContainer.setVisibility(View.GONE);
        customView = null;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        showSystemBars();
        root.requestApplyInsets();
        if (customViewCallback != null) {
            customViewCallback.onCustomViewHidden();
            customViewCallback = null;
        }
    }

    private void hideSystemBars() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller != null) {
                controller.hide(WindowInsets.Type.systemBars());
                controller.setSystemBarsBehavior(
                        WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                );
            }
        } else {
            getWindow().getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                            | View.SYSTEM_UI_FLAG_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                            | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                            | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
            );
        }
    }

    private void showSystemBars() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller != null) {
                controller.show(WindowInsets.Type.systemBars());
            }
        } else {
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_VISIBLE);
        }
    }

    private void showLoading(String text) {
        NativeUiTheme.launchBars(this);
        loadingText.setText(text);
        loadingOverlay.setVisibility(View.VISIBLE);
        loadingOverlay.bringToFront();
    }

    private void hideLoading() {
        loadingOverlay.setVisibility(View.GONE);
    }

    private String nativeAbiSafe() {
        if (NATIVE_LOADED) {
            try {
                String abi = nativeAbi();
                if (abi != null && !abi.isEmpty()) {
                    return abi;
                }
            } catch (Throwable ignored) {
                // Fall through to the platform's ABI list.
            }
        }
        if (Build.SUPPORTED_ABIS.length > 0) {
            return Build.SUPPORTED_ABIS[0];
        }
        return "unknown";
    }

    private void toast(int stringResource) {
        Toast.makeText(this, stringResource, Toast.LENGTH_SHORT).show();
    }

    @Override
    public void onBackPressed() {
        if (customView != null) {
            hideFullscreen();
            return;
        }
        if (cfTransport != null && cfTransport.isOverlayVisible()) {
            cfTransport.hideOverlay();
            return;
        }
        if (webContainer.getVisibility() == View.VISIBLE) {
            dispatchWebBack();
            return;
        }
        super.onBackPressed();
    }

    private void dispatchWebBack() {
        if (webView == null) {
            performWebHistoryBackOrExit();
            return;
        }
        if (webBackDispatchPending) {
            return;
        }
        webBackDispatchPending = true;
        WebView view = webView;
        try {
            view.evaluateJavascript(
                    "(function(){try{return !!(window.OpenAverMobileBack"
                            + "&&window.OpenAverMobileBack());}catch(e){return false;}})()",
                    result -> {
                        if (!isCurrentWebView(view)) {
                            return;
                        }
                        webBackDispatchPending = false;
                        if (!"true".equals(result)) {
                            performWebHistoryBackOrExit();
                        }
                    }
            );
        } catch (Throwable error) {
            webBackDispatchPending = false;
            performWebHistoryBackOrExit();
        }
    }

    private void performWebHistoryBackOrExit() {
        confirmNativeLeave(this::performWebHistoryBackOrExitNow);
    }

    private void performWebHistoryBackOrExitNow() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
            return;
        }
        long now = System.currentTimeMillis();
        if (now - lastBackPressMs <= EXIT_BACK_WINDOW_MS) {
            super.onBackPressed();
        } else {
            lastBackPressMs = now;
            toast(R.string.exit_hint);
        }
    }

    @Override
    protected void onPause() {
        if (cfTransport != null) {
            cfTransport.onPause();
        }
        if (webView != null && !TaskKeepAliveService.isRunning()) {
            webView.onPause();
        }
        // CookieManager itself initializes the system WebView provider.
        if (webView != null || (cfTransport != null && cfTransport.hasWebViews())) {
            CookieManager.getInstance().flush();
        }
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (cfTransport != null) {
            cfTransport.onResume();
        }
        if (webView != null && webContainer.getVisibility() == View.VISIBLE) {
            webView.onResume();
        }
        updatePermissionUi();
        if (hasStorageAccess() && !runtimeReady && !runtimeStarting) {
            startEmbeddedRuntime();
        }
    }

    @Override
    protected void onDestroy() {
        destroying = true;
        boolean finishing = isFinishing();
        CfMobileAgent mobileToStop = cfMobile != null ? cfMobile : MobileRuntimeSession.getCfMobile();
        AndroidCfTransport transportToStop = cfTransport != null
                ? cfTransport : MobileRuntimeSession.getCfTransport();
        String cookieNameToClear = (localAuthCookieName != null && !localAuthCookieName.isEmpty())
                ? localAuthCookieName : MobileRuntimeSession.getAuthCookieName();
        int portToClear = localPort > 0 ? localPort : MobileRuntimeSession.getPort();

        if (finishing) {
            FlutterEngineManager.destroy();
            MobileRuntimeSession.clear();
            TaskKeepAliveService.stopAll(this);
        }
        mainHandler.removeCallbacksAndMessages(null);
        runtimeExecutor.shutdownNow();
        if (finishing && cookieNameToClear != null && !cookieNameToClear.isEmpty() && portToClear > 0) {
            CookieManager.getInstance().setCookie(
                    localBaseUrl(portToClear),
                    cookieNameToClear + "=; Max-Age=0; Path=/"
            );
        }
        if (finishing) {
            if (mobileToStop != null) {
                mobileToStop.stop();
            }
            cfMobile = null;
            if (transportToStop != null) {
                transportToStop.destroy();
            }
            cfTransport = null;
        } else if (transportToStop != null) {
            transportToStop.detachHost(this);
            cfTransport = null;
            cfMobile = null;
        }
        cancelWebDialog();
        hideFullscreen();
        completeFileChooser(null);
        WebView view = webView;
        webView = null;
        if (view != null) {
            view.setWebChromeClient(null);
            view.setWebViewClient(null);
            view.setDownloadListener(null);
            webContainer.removeView(view);
            view.stopLoading();
            view.destroy();
        }
        super.onDestroy();
    }

    private void completeFileChooser(Uri[] result) {
        ValueCallback<Uri[]> callback = filePathCallback;
        filePathCallback = null;
        if (callback != null) {
            callback.onReceiveValue(result);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (!isUiActive()) {
            return;
        }
        if (requestCode == REQUEST_FILE_CHOOSER) {
            fileChooserInFlight = false;
            if (filePathCallback == null) {
                return;
            }
            Uri[] result = null;
            if (resultCode == RESULT_OK) {
                result = WebChromeClient.FileChooserParams.parseResult(resultCode, data);
            }
            completeFileChooser(result);
            return;
        }
        if (requestCode == REQUEST_ALL_FILES_ACCESS) {
            updatePermissionUi();
            if (hasStorageAccess()) {
                startEmbeddedRuntime();
            } else {
                showPermissionUi();
            }
            return;
        }
        if (requestCode == REQUEST_FLUTTER_UI) {
            if (resultCode == OpenAverFlutterActivity.RESULT_RESTORE_RUNTIME) {
                // The restored child came back before the local server. onResume
                // starts it and the ready callback opens Flutter exactly once.
                taskCenterRequested |= OpenAverFlutterActivity.takeTaskCenterRequest(data);
                if (runtimeReady && shouldLaunchFlutterUi()) launchFlutterUi();
                return;
            }
            if (resultCode == RESULT_CANCELED
                    && !flutterLaunch.acceptCancel(runtimeReady && MobileRuntimeSession.isReady())) {
                return;
            }
            flutterLaunch.returned();
            if (resultCode == OpenAverFlutterActivity.RESULT_EXIT_APP) {
                finish();
                return;
            }
            if (resultCode == OpenAverFlutterActivity.RESULT_SWITCH_CLASSIC_WEB) {
                if (cfTransport != null) {
                    cfTransport.setHost(this, root);
                }
                String targetPath = data == null
                        ? null
                        : data.getStringExtra(OpenAverFlutterActivity.EXTRA_TARGET_PATH);
                if (targetPath != null && !targetPath.isEmpty()) {
                    currentLocalPath = targetPath;
                }
                setupScroll.setVisibility(View.GONE);
                webContainer.setVisibility(View.VISIBLE);
                applyLocalAuthCookie(() -> openLocalPathNow(currentLocalPath));
                return;
            }
            if (!shouldLaunchFlutterUi()) {
                if (cfTransport != null) {
                    cfTransport.setHost(this, root);
                }
                setupScroll.setVisibility(View.GONE);
                webContainer.setVisibility(View.VISIBLE);
                applyLocalAuthCookie(() -> openLocalPathNow(currentLocalPath));
            } else {
                finish();
            }
            return;
        }
        if (requestCode == REQUEST_STORAGE_TREE) {
            if (resultCode == RESULT_OK && data != null && data.getData() != null) {
                Uri tree = data.getData();
                runtimeExecutor.execute(() -> {
                    String error = StorageBridge.setTreeUri(this, tree);
                    postWhileActive(() -> Toast.makeText(
                            this,
                            error == null
                                    ? R.string.storage_tree_authorized
                                    : R.string.storage_tree_authorize_failed,
                            Toast.LENGTH_LONG
                    ).show());
                });
            }
        }
    }

    @Override
    public void onRequestPermissionsResult(
            int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQUEST_LEGACY_STORAGE) {
            return;
        }
        LegacyStoragePermissions.recordResult(getSharedPreferences(PREFS_NAME, MODE_PRIVATE), grantResults);
        if (!isUiActive()) {
            return;
        }
        updatePermissionUi();
        if (hasStorageAccess()) {
            startEmbeddedRuntime();
        } else {
            showPermissionUi();
        }
    }

    private final class OpenAverWebViewClient extends WebViewClient {
        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            recoverWebView(view, detail);
            return true;
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return !isCurrentWebView(view) || handleNavigation(request.getUrl());
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, String url) {
            return !isCurrentWebView(view) || handleNavigation(Uri.parse(url));
        }

        @Override
        public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
            super.onPageStarted(view, url, favicon);
            if (!isCurrentWebView(view)) {
                return;
            }
            webBackDispatchPending = false;
            webError.setVisibility(View.GONE);
            pageProgress.setVisibility(View.VISIBLE);
            pageProgress.setProgress(0);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            if (!isCurrentWebView(view)) {
                return;
            }
            webPageLoading = false;
            mainHandler.removeCallbacks(pageLoadTimeout);
            pageProgress.setVisibility(View.GONE);
            syncUiLocaleFromWebView(view);
            view.evaluateJavascript(
                    "(function(){function sync(){location.href='openaver-theme://'"
                            + "+document.documentElement.dataset.theme;}"
                            + "sync();if(!window.__nativeThemeObserver){"
                            + "window.__nativeThemeObserver=new MutationObserver(sync);"
                            + "window.__nativeThemeObserver.observe(document.documentElement,"
                            + "{attributes:true,attributeFilter:['data-theme']});}})()", null);
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request,
                                    WebResourceError error) {
            super.onReceivedError(view, request, error);
            if (isCurrentWebView(view) && request.isForMainFrame()) {
                showPageError();
            }
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request,
                                        WebResourceResponse errorResponse) {
            super.onReceivedHttpError(view, request, errorResponse);
            if (isCurrentWebView(view) && request.isForMainFrame() && errorResponse.getStatusCode() >= 400) {
                showPageError();
            }
        }

        @Override
        public void onReceivedSslError(WebView view, SslErrorHandler handler,
                                       android.net.http.SslError error) {
            handler.cancel();
            if (isCurrentWebView(view)) {
                showPageError();
            }
        }
    }

    private final class OpenAverChromeClient extends WebChromeClient {
        @Override
        public boolean onJsConfirm(WebView view, String url, String message,
                                   final JsResult result) {
            if (!isCurrentWebView(view)) {
                result.cancel();
                return true;
            }
            showWebDialog(new AlertDialog.Builder(
                    MainActivity.this,
                    NativeUiTheme.dialogStyle(MainActivity.this)
            )
                    .setTitle(R.string.confirm_title)
                    .setMessage(message)
                    .setPositiveButton(R.string.ok, (dialog, which) -> result.confirm())
                    .setNegativeButton(R.string.cancel, (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel())
                    .create());
            return true;
        }

        @Override
        public void onProgressChanged(WebView view, int newProgress) {
            super.onProgressChanged(view, newProgress);
            if (!isCurrentWebView(view)) {
                return;
            }
            if (newProgress >= 100) {
                pageProgress.setVisibility(View.GONE);
            } else {
                pageProgress.setVisibility(View.VISIBLE);
                pageProgress.setProgress(newProgress);
            }
        }

        @Override
        public boolean onShowFileChooser(WebView webView,
                                         ValueCallback<Uri[]> callback,
                                         FileChooserParams fileChooserParams) {
            if (!isCurrentWebView(webView) || fileChooserInFlight) {
                callback.onReceiveValue(null);
                return true;
            }
            filePathCallback = callback;
            fileChooserInFlight = true;
            try {
                Intent intent = fileChooserParams.createIntent();
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                startActivityForResult(
                        Intent.createChooser(intent, getString(R.string.file_chooser_title)),
                        REQUEST_FILE_CHOOSER
                );
                return true;
            } catch (Exception ignored) {
                fileChooserInFlight = false;
                filePathCallback = null;
                return false;
            }
        }

        @Override
        public void onShowCustomView(View view, CustomViewCallback callback) {
            if (isUiActive()) {
                showFullscreen(view, callback);
            } else {
                callback.onCustomViewHidden();
            }
        }

        @Override
        public void onHideCustomView() {
            if (isUiActive()) {
                hideFullscreen();
            }
        }

        @Override
        public void onPermissionRequest(PermissionRequest request) {
            request.deny();
        }
    }

    private final class OpenAverDownloadListener implements DownloadListener {
        @Override
        public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                    String mimetype, long contentLength) {
            if (isUiActive()) {
                download(url, userAgent, contentDisposition, mimetype);
            }
        }
    }
}
