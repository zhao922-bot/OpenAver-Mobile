package dev.openaver.mobile;

import android.Manifest;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.widget.FrameLayout;
import android.widget.Toast;

import androidx.annotation.NonNull;
import androidx.annotation.Nullable;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.embedding.android.FlutterActivity;
import io.flutter.embedding.engine.FlutterEngine;
import io.flutter.embedding.engine.FlutterEngineCache;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

/**
 * Primary Flutter UI host Activity backed by the in-process Chaquopy Python
 * FastAPI server started by MainActivity.
 */
public final class OpenAverFlutterActivity extends FlutterActivity {
    public static final String CHANNEL_NAME = "dev.openaver.mobile/bridge";
    public static final int RESULT_EXIT_APP = 1001;
    public static final int RESULT_SWITCH_CLASSIC_WEB = 1002;
    static final int RESULT_RESTORE_RUNTIME = 1003;
    public static final String EXTRA_TARGET_PATH = "target_path";
    static final String ACTION_OPEN_TASK_CENTER = "dev.openaver.mobile.action.OPEN_TASK_CENTER";
    static final String STATE_TASK_CENTER_REQUESTED = "task_center_requested";

    private static final int REQUEST_ALL_FILES_ACCESS = 5101;
    private static final int REQUEST_LEGACY_STORAGE = 5102;
    private static final int REQUEST_STORAGE_TREE = 5103;
    private static final int REQUEST_PICK_FILE = 5104;

    private static final String PREFS_NAME = "openaver_mobile";
    private static final String PREF_UI_LOCALE = "ui_locale";
    private static final String PREF_UI_MODE = "ui_mode";
    private static final String DEFAULT_UI_LOCALE = "zh-CN";

    private static final long PICKED_CACHE_MAX_AGE_MS = 24L * 60L * 60L * 1000L;

    private final ExecutorService ioExecutor = Executors.newSingleThreadExecutor();
    private final Set<MethodChannel.Result> inFlightIoResults =
            Collections.newSetFromMap(new IdentityHashMap<>());
    private MethodChannel bridgeChannel;
    private ExternalPlayer.Handoff pendingExternalHandoff;
    private MethodChannel.Result pendingTreeResult;
    private MethodChannel.Result pendingPickFileResult;
    private MethodChannel.Result pendingPermissionResult;
    private boolean taskCenterRequested;
    private final Object engineHost = new Object();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        boolean fromNotification = takeTaskCenterRequest(getIntent());
        taskCenterRequested = fromNotification || (savedInstanceState != null
                && savedInstanceState.getBoolean(STATE_TASK_CENTER_REQUESTED));
        super.onCreate(savedInstanceState);
        NativeUiTheme.launchBars(this);
        boolean classicSelected = "web".equals(getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                .getString(PREF_UI_MODE, "flutter"));
        // MainActivity owns the runtime and receives the UI switch and exit results.
        boolean needsLauncher = taskCenterRequested && (classicSelected || getCallingActivity() == null);
        if (!MobileRuntimeSession.isReady() && getCallingActivity() != null) {
            // Return to our existing parent. CLEAR_TOP would cancel the original
            // request before the parent can distinguish a restore from Back.
            Intent result = new Intent();
            if (taskCenterRequested && !classicSelected) result.setAction(ACTION_OPEN_TASK_CENTER);
            setResult(RESULT_RESTORE_RUNTIME, result);
            finish();
            return;
        }
        if (!MobileRuntimeSession.isReady() || needsLauncher) {
            Intent intent = new Intent(this, MainActivity.class);
            intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            if (taskCenterRequested && !classicSelected) {
                intent.setAction(ACTION_OPEN_TASK_CENTER);
            }
            startActivity(intent);
            finish();
        }
    }

    @Override
    protected void onNewIntent(@NonNull Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        taskCenterRequested |= takeTaskCenterRequest(intent);
    }

    @Override
    protected void onSaveInstanceState(@NonNull Bundle outState) {
        super.onSaveInstanceState(outState);
        outState.putBoolean(STATE_TASK_CENTER_REQUESTED, taskCenterRequested);
    }

    static boolean takeTaskCenterRequest(@Nullable Intent intent) {
        if (intent == null || !ACTION_OPEN_TASK_CENTER.equals(intent.getAction())) {
            return false;
        }
        intent.setAction(null);
        return true;
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (taskCenterRequested && bridgeChannel != null && !isFinishing()) {
            bridgeChannel.invokeMethod("taskCenterRequested", null);
        }
        AndroidCfTransport cfTransport = MobileRuntimeSession.getCfTransport();
        FrameLayout contentRoot = findViewById(android.R.id.content);
        if (cfTransport != null) {
            if (contentRoot != null) {
                cfTransport.setHost(this, contentRoot);
            }
            cfTransport.onResume();
        }
    }

    @Override
    protected void onPause() {
        AndroidCfTransport cfTransport = MobileRuntimeSession.getCfTransport();
        if (cfTransport != null) {
            cfTransport.onPause();
        }
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        AndroidCfTransport cfTransport = MobileRuntimeSession.getCfTransport();
        if (cfTransport != null) {
            cfTransport.detachHost(this);
        }
        if (pendingExternalHandoff != null) {
            pendingExternalHandoff.cancel();
        }
        if (pendingTreeResult != null) {
            pendingTreeResult.success(null);
            pendingTreeResult = null;
        }
        if (pendingPickFileResult != null) {
            pendingPickFileResult.success(null);
            pendingPickFileResult = null;
        }
        if (pendingPermissionResult != null) {
            pendingPermissionResult.success(false);
            pendingPermissionResult = null;
        }
        List<MethodChannel.Result> orphanedIoResults;
        synchronized (inFlightIoResults) {
            orphanedIoResults = new ArrayList<>(inFlightIoResults);
            inFlightIoResults.clear();
        }
        for (MethodChannel.Result pendingIo : orphanedIoResults) {
            pendingIo.success(null);
        }
        ioExecutor.shutdownNow();
        super.onDestroy();
        FlutterEngineManager.detached(engineHost);
    }

    @Override
    public void cleanUpFlutterEngine(@NonNull FlutterEngine flutterEngine) {
        // The embedding detaches the old host before configuring a new one.
        // Releasing the bridge here keeps a late onDestroy from replacing it.
        if (bridgeChannel != null) {
            if (shouldDestroyEngineWithHost()) {
                bridgeChannel.setMethodCallHandler(null);
                TaskKeepAliveService.setFlutterActive(this, false);
            } else {
                FlutterEngineManager.installBackgroundBridge(bridgeChannel, this);
            }
            bridgeChannel = null;
        }
        super.cleanUpFlutterEngine(flutterEngine);
    }

    @Override
    public void onBackPressed() {
        AndroidCfTransport cfTransport = MobileRuntimeSession.getCfTransport();
        if (cfTransport != null && cfTransport.isOverlayVisible()) {
            cfTransport.hideOverlay();
            return;
        }
        super.onBackPressed();
    }

    @Nullable
    @Override
    public FlutterEngine provideFlutterEngine(@NonNull Context context) {
        FlutterEngine cached = FlutterEngineCache.getInstance().get(MobileRuntimeSession.FLUTTER_ENGINE_ID);
        return cached != null ? cached : super.provideFlutterEngine(context);
    }

    @Override
    public boolean shouldDestroyEngineWithHost() {
        return FlutterEngineCache.getInstance().get(MobileRuntimeSession.FLUTTER_ENGINE_ID) == null;
    }

    @Override
    public void configureFlutterEngine(@NonNull FlutterEngine flutterEngine) {
        FlutterEngine cached = FlutterEngineCache.getInstance().get(MobileRuntimeSession.FLUTTER_ENGINE_ID);
        if (cached != flutterEngine) {
            super.configureFlutterEngine(flutterEngine);
        } else {
            FlutterEngineManager.attached(engineHost);
        }
        bridgeChannel = new MethodChannel(
                flutterEngine.getDartExecutor().getBinaryMessenger(),
                CHANNEL_NAME
        );
        bridgeChannel.setMethodCallHandler(this::handleMethodCall);
    }

    private void handleMethodCall(MethodCall call, MethodChannel.Result result) {
        switch (call.method) {
            case "getBootstrapInfo": {
                result.success(FlutterEngineManager.buildBootstrapPayload(this));
                break;
            }
            case "openExternalPlayer": {
                String path = call.argument("path");
                String parts = call.argument("parts");
                Boolean allowFallbackArg = call.argument("allowFallback");
                if (Boolean.FALSE.equals(allowFallbackArg)) {
                    if (pendingExternalHandoff != null || isFinishing() || isDestroyed()) {
                        result.success(false);
                        break;
                    }
                    pendingExternalHandoff = new ExternalPlayer.Handoff(this, path, opened -> {
                        pendingExternalHandoff = null;
                        result.success(opened);
                    });
                    pendingExternalHandoff.start();
                    break;
                }
                ExternalPlayer.BuiltInMultipartFallback fallback =
                        (selectedPath, partNumber, parsedParts) -> runOnUiThread(() -> {
                            if (bridgeChannel != null) {
                                List<Map<String, String>> serializedParts = new ArrayList<>();
                                for (VideoPartParser.Part item : parsedParts) {
                                    Map<String, String> entry = new HashMap<>();
                                    entry.put("path", item.path);
                                    entry.put("label", item.label);
                                    serializedParts.add(entry);
                                }
                                Map<String, Object> payload = new HashMap<>();
                                payload.put("path", selectedPath);
                                payload.put("part", partNumber);
                                payload.put("parts", serializedParts);
                                bridgeChannel.invokeMethod("openBuiltInPlayer", payload);
                            }
                        });
                ExternalPlayer.openExternalDirectAsync(
                        this,
                        path,
                        parts,
                        fallback,
                        result::success
                );
                break;
            }
            case "consumeTaskCenterRequest": {
                boolean requested = taskCenterRequested && !isFinishing()
                        && MobileRuntimeSession.isReady();
                if (requested) {
                    taskCenterRequested = false;
                }
                result.success(requested);
                break;
            }
            case "probeVideoDownload":
            case "videoDownloads":
                VideoDownloads.run(this, call.argument("request"), "probeVideoDownload".equals(call.method), result);
                break;
            case "setTaskKeepAlive": {
                TaskKeepAliveService.setFlutterActive(
                        this, Boolean.TRUE.equals(call.argument("active")));
                result.success(null);
                break;
            }
            case "updateTaskNotification": {
                FlutterEngineManager.updateTaskNotification(call);
                result.success(null);
                break;
            }
            case "hasStorageAccess": {
                result.success(hasStorageAccess());
                break;
            }
            case "playbackHasAudio": {
                String path = call.argument("path");
                readStorageInfo(() -> AndroidMediaProbe.playbackHasAudio(path), result);
                break;
            }
            case "getStorageTreeInfo": {
                readStorageInfo(StorageBridge::treeInfo, result);
                break;
            }
            case "directoryAccess": {
                List<String> paths = call.argument("paths");
                readStorageInfo(() -> StorageBridge.directoryAccess(paths), result);
                break;
            }
            case "openStoragePermission": {
                openStoragePermission(result);
                break;
            }
            case "openStorageTreePicker": {
                openStorageTreePicker(result);
                break;
            }
            case "clearStorageTree": {
                updateStorageTree(null, result);
                break;
            }
            case "pickFile": {
                List<String> mimeTypes = call.argument("mimeTypes");
                openFilePicker(mimeTypes, result);
                break;
            }
            case "getExportCacheDirectory": {
                // Use the same app-private root as resolveCachedFile below.
                result.success(getCacheDir().getAbsolutePath());
                break;
            }
            case "saveTempFileToDownloads": {
                String tempPath = call.argument("tempPath");
                boolean verifyCopy = Boolean.TRUE.equals(call.argument("verifyCopy"));
                String filename = call.argument("filename");
                String mimeType = call.argument("mimeType");
                synchronized (inFlightIoResults) {
                    inFlightIoResults.add(result);
                }
                try {
                    ioExecutor.execute(() -> {
                        String saved = null;
                        try {
                            saved = saveToDownloads(tempPath, filename, mimeType, verifyCopy);
                        } catch (Throwable ignored) {
                            saved = null;
                        }
                        final String resolvedSaved = saved;
                        runOnUiThread(() -> {
                            boolean active;
                            synchronized (inFlightIoResults) {
                                active = inFlightIoResults.remove(result);
                            }
                            if (active && !isDestroyed()) {
                                result.success(resolvedSaved);
                            }
                        });
                    });
                } catch (RuntimeException error) {
                    boolean active;
                    synchronized (inFlightIoResults) {
                        active = inFlightIoResults.remove(result);
                    }
                    if (active) {
                        result.success(null);
                    }
                }
                break;
            }
            case "saveUiChoices":
                FlutterEngineManager.saveUiChoices(this, call.argument("json"));
                result.success(null);
                break;
            case "saveGalleryRevision":
                FlutterEngineManager.saveGalleryRevision(this, call.argument("revision"));
                result.success(null);
                break;
            case "syncNativeAccent":
                NativeUiTheme.persistAccent(this, call.argument("accentColor"));
                result.success(null);
                break;
            case "syncNativeTheme": {
                String theme = call.argument("theme");
                if (theme != null) {
                    NativeUiTheme.apply(this, theme, !Boolean.TRUE.equals(call.argument("preview")));
                }
                result.success(null);
                break;
            }
            case "syncUiLocale": {
                String locale = call.argument("locale");
                if (locale != null && !locale.isEmpty()) {
                    getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                            .edit()
                            .putString(PREF_UI_LOCALE, locale)
                            .apply();
                }
                result.success(null);
                break;
            }
            case "openExternalUrl": {
                String url = call.argument("url");
                if (MobileSecurityPolicy.isAllowedExternalUrl(url)) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url.trim()).normalizeScheme()));
                        result.success(true);
                    } catch (Exception ignored) {
                        Toast.makeText(this, R.string.external_browser_missing, Toast.LENGTH_SHORT).show();
                        result.success(false);
                    }
                } else {
                    result.success(false);
                }
                break;
            }
            case "switchToClassicWeb": {
                String path = call.argument("path");
                getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                        .edit()
                        .putString(PREF_UI_MODE, "web")
                        .apply();
                TaskKeepAliveService.refreshNotification();
                Intent data = new Intent();
                data.putExtra(EXTRA_TARGET_PATH, path == null || path.isEmpty() ? "/showcase" : path);
                setResult(RESULT_SWITCH_CLASSIC_WEB, data);
                result.success(true);
                finish();
                break;
            }
            case "exitApp": {
                setResult(RESULT_EXIT_APP);
                result.success(true);
                finish();
                break;
            }
            default:
                PlaybackStore.handle(this, call, result);
                break;
        }
    }

    static boolean hasStorageAccess(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            return context.checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE)
                    == PackageManager.PERMISSION_GRANTED
                    && context.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    == PackageManager.PERMISSION_GRANTED;
        }
        return Environment.isExternalStorageManager();
    }

    private boolean hasStorageAccess() {
        return hasStorageAccess(this);
    }

    private void openStoragePermission(MethodChannel.Result result) {
        if (pendingPermissionResult != null) {
            result.success(hasStorageAccess());
            return;
        }
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            if (LegacyStoragePermissions.shouldOpenSettings(this, getSharedPreferences(PREFS_NAME, MODE_PRIVATE))) {
                pendingPermissionResult = result;
                try {
                    Intent appSettings = new Intent(
                            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.parse("package:" + getPackageName())
                    );
                    startActivityForResult(appSettings, REQUEST_ALL_FILES_ACCESS);
                } catch (Exception error) {
                    pendingPermissionResult = null;
                    result.success(hasStorageAccess());
                }
                return;
            }
            pendingPermissionResult = result;
            requestPermissions(
                    new String[]{
                            Manifest.permission.READ_EXTERNAL_STORAGE,
                            Manifest.permission.WRITE_EXTERNAL_STORAGE
                    },
                    REQUEST_LEGACY_STORAGE
            );
            return;
        }
        pendingPermissionResult = result;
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
                pendingPermissionResult = null;
                result.success(false);
            }
        }
    }

    private void openStorageTreePicker(MethodChannel.Result result) {
        if (pendingTreeResult != null) {
            pendingTreeResult.success(null);
            pendingTreeResult = null;
        }
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        intent.addFlags(
                Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                        | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
        );
        try {
            pendingTreeResult = result;
            startActivityForResult(intent, REQUEST_STORAGE_TREE);
        } catch (Exception error) {
            pendingTreeResult = null;
            Toast.makeText(this, R.string.storage_tree_open_failed, Toast.LENGTH_LONG).show();
            result.success(null);
        }
    }

    private void readStorageInfo(Callable<?> read, MethodChannel.Result result) {
        synchronized (inFlightIoResults) {
            inFlightIoResults.add(result);
        }
        try {
            ioExecutor.execute(() -> {
                Object value;
                try {
                    value = read.call();
                } catch (Exception ignored) {
                    value = null;
                }
                Object reply = value;
                runOnUiThread(() -> {
                    synchronized (inFlightIoResults) {
                        if (!inFlightIoResults.remove(result)) return;
                    }
                    result.success(reply);
                });
            });
        } catch (java.util.concurrent.RejectedExecutionException ignored) {
            synchronized (inFlightIoResults) {
                inFlightIoResults.remove(result);
            }
            result.success(null);
        }
    }

    private void updateStorageTree(Uri tree, MethodChannel.Result result) {
        synchronized (inFlightIoResults) {
            inFlightIoResults.add(result);
        }
        try {
            ioExecutor.execute(() -> {
                String error = tree == null ? StorageBridge.clearTreeUri()
                        : StorageBridge.setTreeUri(this, tree);
                Map<String, Object> info = tree == null ? null : StorageBridge.treeInfo();
                if (info != null && error != null) {
                    info.put("error", error);
                }
                runOnUiThread(() -> {
                    synchronized (inFlightIoResults) {
                        if (!inFlightIoResults.remove(result)) {
                            return;
                        }
                    }
                    if (error != null) {
                        Toast.makeText(this, tree == null ? R.string.storage_tree_unlink_failed
                                : R.string.storage_tree_authorize_failed, Toast.LENGTH_LONG).show();
                    }
                    result.success(info);
                });
            });
        } catch (java.util.concurrent.RejectedExecutionException ignored) {
            synchronized (inFlightIoResults) {
                inFlightIoResults.remove(result);
            }
            result.success(null);
        }
    }

    private void openFilePicker(List<String> mimeTypes, MethodChannel.Result result) {
        if (pendingPickFileResult != null) {
            pendingPickFileResult.success(null);
            pendingPickFileResult = null;
        }
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        if (mimeTypes != null && !mimeTypes.isEmpty()) {
            intent.putExtra(Intent.EXTRA_MIME_TYPES, mimeTypes.toArray(new String[0]));
        }
        try {
            pendingPickFileResult = result;
            startActivityForResult(
                    Intent.createChooser(intent, getString(R.string.file_chooser_title)),
                    REQUEST_PICK_FILE
            );
        } catch (Exception error) {
            pendingPickFileResult = null;
            result.success(null);
        }
    }

    private Map<String, Object> copyPickedUriToCache(Uri uri) {
        if (uri == null) {
            return null;
        }
        ContentResolver resolver = getContentResolver();
        String name = "upload.bin";
        long size = 0L;
        try (Cursor cursor = resolver.query(uri, null, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                int sizeIdx = cursor.getColumnIndex(OpenableColumns.SIZE);
                if (nameIdx >= 0) {
                    String candidate = cursor.getString(nameIdx);
                    if (candidate != null && !candidate.trim().isEmpty()) {
                        name = candidate.replace('/', '_').replace('\\', '_');
                    }
                }
                if (sizeIdx >= 0) {
                    size = cursor.getLong(sizeIdx);
                }
            }
        } catch (Exception ignored) {
        }

        File pickedDir = new File(getCacheDir(), "picked");
        if (!pickedDir.exists()) {
            pickedDir.mkdirs();
        } else {
            long cutoff = System.currentTimeMillis() - PICKED_CACHE_MAX_AGE_MS;
            File[] existingFiles = pickedDir.listFiles();
            if (existingFiles != null) {
                for (File stale : existingFiles) {
                    if (stale.isFile() && stale.lastModified() < cutoff) {
                        stale.delete();
                    }
                }
            }
        }
        String mimeType = null;
        try {
            mimeType = resolver.getType(uri);
        } catch (Exception ignored) {
        }
        File target = new File(pickedDir, System.currentTimeMillis() + "_" + name);
        try (InputStream in = resolver.openInputStream(uri);
             OutputStream out = new FileOutputStream(target)) {
            if (in == null) {
                return null;
            }
            byte[] buffer = new byte[65536];
            int read;
            long total = 0L;
            while ((read = in.read(buffer)) != -1) {
                out.write(buffer, 0, read);
                total += read;
            }
            out.flush();
            if (size <= 0L) {
                size = total;
            }
            Map<String, Object> payload = new HashMap<>();
            payload.put("path", target.getAbsolutePath());
            payload.put("name", name);
            payload.put("size", size);
            if (mimeType != null && !mimeType.isEmpty()) {
                payload.put("mimeType", mimeType);
            }
            return payload;
        } catch (Exception error) {
            target.delete();
            return null;
        }
    }

    static File resolveCachedFile(File cacheDir, String tempPath) {
        return DownloadFileUtils.resolveCachedFile(cacheDir, tempPath);
    }

    static String sanitizeDownloadFilename(String rawFilename) {
        return DownloadFileUtils.sanitizeDownloadFilename(rawFilename);
    }

    private String saveToDownloads(String tempPath, String filename, String mimeType, boolean verifyCopy) {
        if (tempPath == null || filename == null || filename.isEmpty()) {
            return null;
        }
        File source = resolveCachedFile(getCacheDir(), tempPath);
        if (source == null) {
            if (BuildConfig.DEBUG && verifyCopy) android.util.Log.w("IndexBackup", "Missing cache file");
            return null;
        }
        String safeFilename = sanitizeDownloadFilename(filename);
        String resolvedMime = (mimeType == null || mimeType.isEmpty())
                ? "application/octet-stream"
                : mimeType;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ContentResolver resolver = getContentResolver();
            ContentValues values = new ContentValues();
            values.put(MediaStore.Downloads.DISPLAY_NAME, safeFilename);
            values.put(MediaStore.Downloads.MIME_TYPE, resolvedMime);
            values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/OpenAver");
            values.put(MediaStore.Downloads.IS_PENDING, 1);
            Uri item = null;
            try {
                item = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                if (item == null) {
                    return null;
                }
                try (InputStream in = new FileInputStream(source);
                     OutputStream out = resolver.openOutputStream(item)) {
                    if (out == null) {
                        resolver.delete(item, null, null);
                        return null;
                    }
                    byte[] buf = new byte[65536];
                    int read;
                    while ((read = in.read(buf)) != -1) {
                        out.write(buf, 0, read);
                    }
                    out.flush();
                }
                ContentValues done = new ContentValues();
                done.put(MediaStore.Downloads.IS_PENDING, 0);
                if (resolver.update(item, done, null, null) != 1) {
                    resolver.delete(item, null, null);
                    return null;
                }
                if (verifyCopy) {
                    try (InputStream saved = resolver.openInputStream(item)) {
                        if (!DownloadFileUtils.matchesCopy(source, saved)) {
                            resolver.delete(item, null, null);
                            return null;
                        }
                    }
                }
                String actualName = safeFilename;
                try (Cursor cursor = resolver.query(
                        item,
                        new String[]{MediaStore.MediaColumns.DISPLAY_NAME},
                        null, null, null
                )) {
                    if (cursor != null && cursor.moveToFirst()) {
                        String queried = cursor.getString(0);
                        if (queried != null && !queried.trim().isEmpty()) {
                            actualName = queried.trim();
                        }
                    }
                } catch (Throwable ignored) {
                }
                return "Download/OpenAver/" + actualName;
            } catch (Throwable error) {
                if (BuildConfig.DEBUG && verifyCopy) {
                    android.util.Log.w("IndexBackup", "Downloads export " + error.getClass().getSimpleName());
                }
                if (item != null) {
                    try {
                        resolver.delete(item, null, null);
                    } catch (Throwable ignored) {
                    }
                }
                return null;
            }
        }
        try {
            File downloads = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
            File targetDir = new File(downloads, "OpenAver");
            if (!targetDir.exists()) {
                targetDir.mkdirs();
            }
            File target = new File(targetDir, safeFilename);
            try (InputStream in = new FileInputStream(source);
                 OutputStream out = new FileOutputStream(target)) {
                byte[] buf = new byte[65536];
                int read;
                while ((read = in.read(buf)) != -1) {
                    out.write(buf, 0, read);
                }
                out.flush();
            }
            if (verifyCopy) {
                try (InputStream saved = new FileInputStream(target)) {
                    if (!DownloadFileUtils.matchesCopy(source, saved)) {
                        return null;
                    }
                }
            }
            return target.getAbsolutePath();
        } catch (Throwable error) {
            return null;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQUEST_ALL_FILES_ACCESS) {
            if (pendingPermissionResult != null) {
                pendingPermissionResult.success(hasStorageAccess());
                pendingPermissionResult = null;
            }
            return;
        }
        if (requestCode == REQUEST_STORAGE_TREE) {
            MethodChannel.Result callback = pendingTreeResult;
            pendingTreeResult = null;
            if (callback != null) {
                if (resultCode == RESULT_OK && data != null && data.getData() != null) {
                    updateStorageTree(data.getData(), callback);
                } else {
                    callback.success(null);
                }
            }
            return;
        }
        if (requestCode == REQUEST_PICK_FILE) {
            MethodChannel.Result callback = pendingPickFileResult;
            pendingPickFileResult = null;
            if (callback != null) {
                if (resultCode == RESULT_OK && data != null && data.getData() != null) {
                    Uri pickedUri = data.getData();
                    synchronized (inFlightIoResults) {
                        inFlightIoResults.add(callback);
                    }
                    try {
                        ioExecutor.execute(() -> {
                            Map<String, Object> copied = null;
                            try {
                                copied = copyPickedUriToCache(pickedUri);
                            } catch (Throwable ignored) {
                                copied = null;
                            }
                            final Map<String, Object> resolvedCopied = copied;
                            runOnUiThread(() -> {
                                boolean active;
                                synchronized (inFlightIoResults) {
                                    active = inFlightIoResults.remove(callback);
                                }
                                if (active && !isDestroyed()) {
                                    callback.success(resolvedCopied);
                                }
                            });
                        });
                    } catch (RuntimeException error) {
                        boolean active;
                        synchronized (inFlightIoResults) {
                            active = inFlightIoResults.remove(callback);
                        }
                        if (active) {
                            callback.success(null);
                        }
                    }
                } else {
                    callback.success(null);
                }
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onRequestPermissionsResult(
            int requestCode,
            @NonNull String[] permissions,
            @NonNull int[] grantResults
    ) {
        if (requestCode == REQUEST_LEGACY_STORAGE) {
            LegacyStoragePermissions.recordResult(getSharedPreferences(PREFS_NAME, MODE_PRIVATE), grantResults);
            if (pendingPermissionResult != null) {
                pendingPermissionResult.success(hasStorageAccess());
                pendingPermissionResult = null;
            }
            return;
        }
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
    }
}
