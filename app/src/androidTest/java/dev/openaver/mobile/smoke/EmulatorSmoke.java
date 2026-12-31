package dev.openaver.mobile.smoke;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.graphics.Rect;
import android.os.Bundle;
import android.os.Environment;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;

import dev.openaver.mobile.ColdTaskNotification;
import dev.openaver.mobile.R;
import dev.openaver.mobile.VideoShareSmoke;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.function.Predicate;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Exercises the installed Android host, Flutter UI, and local Python runtime. */
public final class EmulatorSmoke extends Instrumentation {
    private static final long UI_TIMEOUT_MS = 20_000;
    private static final String MOVIE = "TST-12400";
    private static final Pattern PLAYER_TIME = Pattern.compile("(\\d{2}):(\\d{2}) / (\\d{2}:\\d{2})");

    private UiAutomation automation;
    private boolean launcherRecovered;
    private boolean coldNotification;
    private boolean imageLibrariesOnly;

    @Override
    public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        imageLibrariesOnly = arguments != null && "image-libraries".equals(arguments.getString("scenario"));
        coldNotification = arguments != null && "cold-notification".equals(arguments.getString("scenario"));
        start();
    }

    @Override
    public void onStart() {
        Bundle result = new Bundle();
        try {
            automation = getUiAutomation();
            AccessibilityServiceInfo info = automation.getServiceInfo();
            info.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
            automation.setServiceInfo(info);
            if (coldNotification) {
                verifyColdNotification();
                result.putString("stream", "\nCold notification opened Task Center\n");
            } else {
                startHost();
                verifyImageLibraries();
                if (imageLibrariesOnly) {
                    result.putString("stream", "\nJPEG, fonts and native portrait classifier passed\n");
                    finish(Activity.RESULT_OK, result);
                    return;
                }
                enableTaskNotifications();
                File library = installFixture();
                configureLibrary(library);
                boolean hasExternalPlayer = VideoShareSmoke.verify(getTargetContext(),
                        new File(library, MOVIE + "-CD1.mp4"));
                stage("Android read the unindexed library video through the fallback content provider");
                scanAndPlay(hasExternalPlayer);
                cancelScan(library);
                verifyBackgroundNotification();
                result.putString("stream", "\nOpenAver emulator smoke passed\n");
            }
            finish(Activity.RESULT_OK, result);
        } catch (Exception | AssertionError error) {
            result.putString("stream", "\n" + android.util.Log.getStackTraceString(error)
                    + "\nVisible controls: " + visibleLabels() + "\n");
            finish(Activity.RESULT_CANCELED, result);
        }
    }

    private void startHost() {
        String target = getTargetContext().getPackageName();
        Intent intent = new Intent(Intent.ACTION_MAIN)
                .setClassName(target, "dev.openaver.mobile.MainActivity")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        getTargetContext().startActivity(intent);

        if (!Environment.isExternalStorageManager()) {
            tap(awaitNode("storage permission button", node -> {
                String id = node.getViewIdResourceName();
                return id != null && id.endsWith(":id/permissionButton");
            }, 75_000, intent));
            tap(awaitNode("Android all-files access switch", node ->
                    "com.android.settings".equals(String.valueOf(node.getPackageName()))
                            && node.isCheckable() && !node.isChecked(), UI_TIMEOUT_MS));
            back();
        }

        awaitNode("Flutter settings tab", node -> labelled(node, "Settings", "设置"),
                90_000, intent);
        stage("Host and Flutter UI launched");
    }

    @SuppressWarnings("deprecation")
    private void verifyImageLibraries() {
        Python python = Python.getInstance();
        PyObject image = python.getModule("PIL.Image");
        PyObject buffer = python.getModule("io").callAttr("BytesIO");
        PyObject size = python.getModule("builtins").callAttr("tuple", new int[]{16, 16});
        image.callAttr("new", "RGB", size, "red").callAttr("save", buffer, "JPEG");
        buffer.callAttr("seek", 0);
        PyObject origin = python.getModule("builtins").callAttr("tuple", new int[]{0, 0});
        PyObject pixel = image.callAttr("open", buffer).callAttr("getpixel", origin);
        if (pixel.asList().get(0).toInt() < 240 || pixel.asList().get(1).toInt() > 10) {
            throw new AssertionError("JPEG round-trip changed the test color");
        }
        if (python.getModule("PIL.ImageFont")
                .callAttr("truetype", "/system/fonts/Roboto-Regular.ttf", 24)
                .callAttr("getmask", "OpenAver").callAttr("getbbox") == null) {
            throw new AssertionError("Pillow returned empty glyphs");
        }
        PyObject testSize = python.getModule("builtins").callAttr("tuple", new int[]{160, 200});
        PyObject blank = image.callAttr("new", "RGB", testSize, "gray");
        String kind = python.getModule("core.focal.detector").callAttr("check_portrait", blank).toString();
        if (!"none".equals(kind)) {
            throw new AssertionError("Native portrait check of a blank sample returned " + kind);
        }
        android.graphics.Bitmap sample = android.graphics.Bitmap.createBitmap(
                96, 120, android.graphics.Bitmap.Config.ARGB_8888);
        java.io.ByteArrayOutputStream bytes = new java.io.ByteArrayOutputStream();
        try {
            sample.eraseColor(android.graphics.Color.CYAN);
            if (!sample.compress(android.graphics.Bitmap.CompressFormat.WEBP, 90, bytes)) {
                throw new AssertionError("Unable to generate sample WebP");
            }
        } finally {
            sample.recycle();
        }
        PyObject content = python.getModule("base64").callAttr("b64decode",
                android.util.Base64.encodeToString(bytes.toByteArray(), android.util.Base64.NO_WRAP));
        PyObject check = python.getModule("web.routers.actress").callAttr("_validate_uploaded_photo", content);
        PyObject extension = check.asList().get(2);
        if (extension == null || !".webp".equals(extension.toString())) {
            throw new AssertionError("WebP verification failed " + check);
        }
        stage("WebP input validated, original file format retained");
        stage("Pillow decoded JPEG and rendered TrueType glyphs, page size "
                + android.system.Os.sysconf(android.system.OsConstants._SC_PAGESIZE));
    }

    private void enableTaskNotifications() {
        Context context = getTargetContext();
        android.app.NotificationManager notifications = context.getSystemService(android.app.NotificationManager.class);
        if (notifications.areNotificationsEnabled()) return;
        context.startActivity(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, context.getPackageName())
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        Predicate<AccessibilityNodeInfo> toggle = node ->
                "com.android.settings".contentEquals(String.valueOf(node.getPackageName()))
                        && node.isCheckable() && node.isEnabled();
        tap(awaitNode("Android app notifications switch", toggle.and(node -> !node.isChecked()), UI_TIMEOUT_MS));
        awaitNode("notifications enabled in Android settings", toggle.and(node -> node.isChecked()
                && notifications.areNotificationsEnabled()), UI_TIMEOUT_MS);
        back();
        awaitNode("OpenAver after notification settings", node -> labelled(node, "Settings", "设置"), UI_TIMEOUT_MS);
    }

    private File installFixture() throws IOException {
        // Public Movies survives uninstall. Never scan an earlier run's cancellation files.
        File movies = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MOVIES);
        Files.createDirectories(movies.toPath());
        File folder = new File(movies, "OpenAverSmoke-" + System.currentTimeMillis());
        Files.createDirectory(folder.toPath());
        stage("Created isolated test library " + folder.getName());
        Files.write(folder.toPath().resolve(".nomedia"), new byte[0]);
        for (int part = 1; part <= 2; part++) {
            File target = new File(folder, MOVIE + "-CD" + part + ".mp4");
            try (InputStream clip = getContext().getAssets().open("smoke.mp4")) {
                Files.copy(clip, target.toPath());
            }
        }
        return folder;
    }

    private void configureLibrary(File folder) {
        selectTab("Settings", "设置");
        // Wait for the settings sections before reading the active language.
        AccessibilityNodeInfo section = awaitNode("settings sections", node -> node.isClickable()
                && labelled(node, "Library & Display", "片库目录与展示"), UI_TIMEOUT_MS);
        if (labelled(section, "片库目录与展示")) {
            // The segment can move while the first settings frame settles.
            // Activate the Flutter semantics action instead of tapping stale bounds.
            clickAccessible("English language", node -> labelled(node, "EN", "English"));
        }
        clickAccessible("English library section", node -> labelled(node, "Library & Display"));
        scrollTo("Add Library Folder", "添加扫描目录");
        click("Add Library Folder", "添加扫描目录");
        openFolder(folder.getParentFile());
        openFolder(folder);
        click("Select Current Folder", "选择当前目录");
        click("Save Settings", "保存设置");
        awaitNode("save confirmed", node -> labelled(node, "Saved", "已保存"), UI_TIMEOUT_MS);
        stage("Library folder saved through Settings");
    }

    private void openFolder(File folder) {
        clickAccessible(folder.getName(), node -> labelled(node, folder.getName()));
        awaitNode("folder path " + folder, node -> labelled(node, folder.getPath()), UI_TIMEOUT_MS);
    }

    private void scanAndPlay(boolean hasExternalPlayer) {
        selectTab("Scanner", "片库");
        click("Scan Library", "扫描片库");
        awaitNode("successful scan completion", node -> label(node).contains("100%"), 45_000);
        selectTab("Showcase", "浏览");
        clickAccessible("indexed video", node -> label(node).contains(MOVIE));
        awaitNode("video details", node -> labelled(node, "Built-in Player", "内置播放器"),
                UI_TIMEOUT_MS);
        openPart("CD1");
        verifyExternalPlaybackResumes(hasExternalPlayer);
        awaitPlaybackTime(18, 45_000);
        leavePlayer();
        openPart("CD2");
        int secondPart = awaitPlaybackTime(0, 9_000);
        if (secondPart > 8) {
            throw new AssertionError("CD2 inherited CD1's position: " + secondPart);
        }
        leavePlayer();
        int bookmark = savedFirstPartSeconds();
        if (bookmark < 15) {
            throw new AssertionError("CD1 bookmark was " + bookmark + " seconds after exit");
        }
        stage("CD1 saved at " + bookmark + "s");
        openPart("CD1");
        int resumed = awaitPlaybackTime(bookmark - 2, 10_000);
        // Advance beyond the restored bookmark so CD1 is the latest save after CD2.
        awaitPlaybackTime(bookmark + 2, 10_000);
        leavePlayer();
        back();
        stage("Media scanned, segments stayed independent, and CD1 resumed at " + resumed + "s");

        int latest = savedFirstPartSeconds();
        // The tile can appear while the detail route is still sliding away.
        // Activate its clickable semantics directly, using the first line of the
        // merged ListTile label to avoid matching its separate remove button.
        clickAccessible("Continue Watching tile", node -> {
            String title = label(node).split("\n", 2)[0];
            return title.equals("Continue Watching") || title.equals("继续观看");
        });
        awaitNode("selected CD1 in the resumed playlist", node -> labelled(node, "CD1")
                && node.isSelected(), UI_TIMEOUT_MS);
        int continued = awaitPlaybackTime(Math.max(bookmark, latest) - 2, 10_000);
        if (continued > latest + 10) {
            throw new AssertionError("Continue Watching jumped from " + latest + "s to " + continued + "s");
        }
        click("Back");
        stage("Continue Watching reopened CD1 at " + continued + "s");
    }

    private void verifyExternalPlaybackResumes(boolean hasExternalPlayer) {
        int before = awaitPlaybackTime(1, 10_000);
        click("External Player", "外部播放器");
        if (hasExternalPlayer) {
            String title = getTargetContext().getString(R.string.choose_video_player);
            awaitNode("external player selection", node -> labelled(node, title), UI_TIMEOUT_MS);
            back();
        }
        awaitPlaybackTime(before + 5, 20_000);
        stage(hasExternalPlayer ? "Built-in playback resumed after canceling the external player selection"
                : "Built-in playback resumed when no external player was installed");
    }

    private int savedFirstPartSeconds() {
        SharedPreferences storage = getTargetContext().getSharedPreferences(
                "playback_positions", Context.MODE_PRIVATE);
        String filename = MOVIE + "-CD1.mp4";
        for (var entry : storage.getAll().entrySet()) {
            if (Uri.decode(entry.getKey()).endsWith("/" + filename)
                    && entry.getValue() instanceof Long milliseconds) {
                return (int) (milliseconds / 1000);
            }
        }
        return 0;
    }

    private void openPart(String part) {
        click(part);
        awaitNode("player controls", node -> labelled(node, "1.0x"), UI_TIMEOUT_MS);
    }

    private void leavePlayer() {
        click("Back");
        awaitNode("video details", node -> labelled(node, "Built-in Player", "内置播放器"),
                UI_TIMEOUT_MS);
    }

    private void cancelScan(File library) throws Exception {
        // Enough local entries to keep the real scanner busy while the test presses Stop.
        File folder = new File(library, "cancel-fixtures");
        Files.createDirectories(folder.toPath());
        byte[] contents = {0};
        for (int i = 0; i < 4_096; i++) {
            Files.write(new File(folder, "ZZZ-" + (20000 + i) + ".mp4").toPath(), contents);
        }
        selectTab("Scanner", "片库");
        click("Scan Library", "扫描片库");
        click("Stop Task", "停止任务");
        awaitNode("cancelled task", node -> {
            String text = label(node);
            return text.contains("Cancelled by user") || text.contains("用户已请求中止任务");
        }, UI_TIMEOUT_MS);
        if (find(node -> label(node).contains("100%")) != null) {
            throw new AssertionError("A cancelled scan rendered as complete");
        }
        selectTab("Tasks", "任务");
        awaitTaskCenter(UI_TIMEOUT_MS);
        awaitNode("recent cancelled scan", node -> {
            String text = label(node);
            return text.contains("Cancelled by user") || text.contains("用户已请求中止任务");
        }, UI_TIMEOUT_MS);
        stage("Active scan cancelled and recorded in Task Center");
    }

    private void verifyBackgroundNotification() {
        // Reuse the large fixture after the original cancellation check has completed.
        selectTab("Scanner", "片库");
        click("Scan Library", "扫描片库");
        awaitNode("active scan before Home", node -> labelled(node, "Stop Task", "停止任务"), UI_TIMEOUT_MS);
        goHome();
        tapTaskNotification();
        awaitTaskCenter(UI_TIMEOUT_MS);
        stage("Scan notification returned the background app to Task Center");
    }

    private void verifyColdNotification() {
        // This invocation starts before either activity or the cached Flutter engine.
        // Model a pending task with the same service lease used by the Flutter bridge.
        goHome();
        runOnMainSync(() -> ColdTaskNotification.start(getTargetContext()));
        try {
            tapTaskNotification();
            awaitTaskCenter(90_000);
            awaitNode("cancelled scan restored after restart", node -> {
                String text = label(node);
                return text.contains("Cancelled by user") || text.contains("用户已请求中止任务");
            }, UI_TIMEOUT_MS);
        } finally {
            runOnMainSync(() -> ColdTaskNotification.stop(getTargetContext()));
        }
    }

    private void goHome() {
        Intent home = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME);
        String launcher = home.resolveActivity(getTargetContext().getPackageManager()).getPackageName();
        if (!automation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME)) {
            throw new AssertionError("Android could not go Home");
        }
        awaitNode("home launcher " + launcher, node -> launcher.equals(String.valueOf(node.getPackageName())),
                UI_TIMEOUT_MS);
    }

    private void tapTaskNotification() {
        if (!automation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS)) {
            throw new AssertionError("Android could not open the notification shade");
        }
        awaitNode("System UI notification shade", node -> "com.android.systemui".equals(
                String.valueOf(node.getPackageName())), UI_TIMEOUT_MS);
        tap(awaitNode("OpenAver task notification title", node -> labelled(node,
                "OpenAver is working", "OpenAver 正在处理任务"), UI_TIMEOUT_MS));
    }

    private void awaitTaskCenter(long timeout) {
        awaitNode("task center", node -> labelled(node, "Task Center", "任务中心")
                && getTargetContext().getPackageName().equals(String.valueOf(node.getPackageName())), timeout);
    }

    private int awaitPlaybackTime(int minimum, long timeout) {
        long deadline = SystemClock.uptimeMillis() + timeout;
        long lastReveal = 0;
        String lastClock = "hidden";
        while (SystemClock.uptimeMillis() < deadline) {
            AccessibilityNodeInfo timer = find(node -> PLAYER_TIME.matcher(label(node)).find());
            if (timer != null) {
                Matcher match = PLAYER_TIME.matcher(label(timer));
                if (match.find()) {
                    lastClock = match.group();
                    // A visible 00:00 / 00:00 clock is still loading. Wait for the fixture.
                    if ("02:00".equals(match.group(3))) {
                        int seconds = 60 * Integer.parseInt(match.group(1))
                                + Integer.parseInt(match.group(2));
                        if (seconds >= minimum) return seconds;
                    }
                }
            } else if (SystemClock.uptimeMillis() - lastReveal > 600) {
                Rect screen = screenBounds();
                // If accessibility lags behind the overlay, another tap near the
                // center can press pause. Reveal in empty space above the controls.
                tap(screen.left + screen.width() * 0.24f, screen.top + screen.height() * 0.32f);
                lastReveal = SystemClock.uptimeMillis();
            }
            SystemClock.sleep(100);
        }
        throw new AssertionError("Playback did not reach " + minimum + " seconds, last clock " + lastClock);
    }

    private void scrollTo(String... labels) {
        for (int i = 0; i < 5 && find(node -> labelled(node, labels)) == null; i++) {
            Rect screen = screenBounds();
            long down = SystemClock.uptimeMillis();
            float x = screen.left + screen.width() * 0.35f;
            float bottom = screen.top + screen.height() * 0.79f;
            float step = screen.height() * 0.03f;
            touch(MotionEvent.ACTION_DOWN, down, x, bottom);
            for (int j = 1; j <= 12; j++) {
                SystemClock.sleep(18);
                touch(MotionEvent.ACTION_MOVE, down, x, bottom - step * j);
            }
            touch(MotionEvent.ACTION_UP, down, x, bottom - step * 12);
            SystemClock.sleep(360);
        }
    }

    private void back() {
        sendKeyDownUpSync(KeyEvent.KEYCODE_BACK);
        SystemClock.sleep(320);
    }

    private void stage(String message) {
        Bundle status = new Bundle();
        status.putString("stream", "\n" + message + "\n");
        sendStatus(0, status);
    }

    private void selectTab(String... labels) {
        // After Android permission screens the Flutter view can still be
        // laying out. Activate the navigation item, not its old coordinates.
        Predicate<AccessibilityNodeInfo> tab = node -> labelled(node, labels)
                && label(node).contains("\nTab ");
        AccessibilityNodeInfo item = awaitNode(labels[0] + " tab", tab, UI_TIMEOUT_MS);
        if (!item.isSelected()) {
            clickAccessible(labels[0] + " tab", tab);
            awaitNode(labels[0] + " tab selected", tab.and(AccessibilityNodeInfo::isSelected), UI_TIMEOUT_MS);
        }
    }

    private void click(String... labels) {
        tap(awaitNode(String.join(" / ", labels), node -> labelled(node, labels), UI_TIMEOUT_MS));
    }

    private void clickAccessible(String description, Predicate<AccessibilityNodeInfo> matches) {
        AccessibilityNodeInfo node = awaitNode(description,
                candidate -> candidate.isClickable() && matches.test(candidate), UI_TIMEOUT_MS);
        if (!node.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
            throw new AssertionError("Could not activate " + description);
        }
    }

    private void tap(AccessibilityNodeInfo node) {
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        tap(bounds.centerX(), bounds.centerY());
    }

    private void tap(float x, float y) {
        long down = SystemClock.uptimeMillis();
        touch(MotionEvent.ACTION_DOWN, down, x, y);
        touch(MotionEvent.ACTION_UP, down, x, y);
    }

    private void touch(int action, long down, float x, float y) {
        MotionEvent event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, x, y, 0);
        event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        try {
            if (!automation.injectInputEvent(event, true)) {
                throw new AssertionError("Could not inject emulator touch at " + x + ", " + y);
            }
        } finally {
            event.recycle();
        }
    }

    private Rect screenBounds() {
        Rect bounds = new Rect();
        awaitNode("active window", node -> true, UI_TIMEOUT_MS).getBoundsInScreen(bounds);
        return bounds;
    }

    private AccessibilityNodeInfo awaitNode(String description, Predicate<AccessibilityNodeInfo> test,
                                             long timeout) {
        return awaitNode(description, test, timeout, null);
    }

    private AccessibilityNodeInfo awaitNode(String description, Predicate<AccessibilityNodeInfo> test,
                                             long timeout, Intent startup) {
        long deadline = SystemClock.uptimeMillis() + timeout;
        do {
            AccessibilityNodeInfo found = find(test);
            if (found != null) return found;
            if (startup != null && !launcherRecovered && dismissLauncherAnr()) {
                launcherRecovered = true;
                stage("Closed the emulator's unresponsive Pixel Launcher and reopened OpenAver");
                getTargetContext().startActivity(startup);
            }
            SystemClock.sleep(50);
        } while (SystemClock.uptimeMillis() < deadline);
        throw new AssertionError("Timed out waiting for " + description);
    }

    private boolean dismissLauncherAnr() {
        // A hosted emulator can surface the launcher error while the app is starting.
        // Only recover from this system dialog, leaving OpenAver errors visible.
        if (find(node -> labelled(node, "Pixel Launcher isn't responding")) == null) return false;
        AccessibilityNodeInfo close = find(node -> node.isClickable() && labelled(node, "Close app"));
        if (close == null) return false;
        tap(close);
        return true;
    }

    private AccessibilityNodeInfo find(Predicate<AccessibilityNodeInfo> test) {
        if (automation == null) return null;
        AccessibilityNodeInfo root = automation.getRootInActiveWindow();
        if (root == null) return null;
        ArrayDeque<AccessibilityNodeInfo> remaining = new ArrayDeque<>();
        remaining.add(root);
        while (!remaining.isEmpty()) {
            AccessibilityNodeInfo node = remaining.removeFirst();
            if (node.isVisibleToUser() && test.test(node)) return node;
            for (int i = 0; i < node.getChildCount(); i++) {
                AccessibilityNodeInfo child = node.getChild(i);
                if (child != null) remaining.addLast(child);
            }
        }
        return null;
    }

    private List<String> visibleLabels() {
        List<String> labels = new ArrayList<>();
        find(node -> {
            String text = label(node);
            if (!text.isEmpty() && labels.size() < 30) labels.add(text);
            return false;
        });
        return labels;
    }

    private static boolean labelled(AccessibilityNodeInfo node, String... labels) {
        String text = label(node);
        for (String expected : labels) {
            if (text.equals(expected) || text.startsWith(expected + "\nTab ")) return true;
        }
        return false;
    }

    private static String label(AccessibilityNodeInfo node) {
        CharSequence value = node.getContentDescription();
        if (value == null || value.length() == 0) value = node.getText();
        return value == null ? "" : value.toString();
    }
}
