package dev.openaver.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ComponentName;
import android.content.ContentUris;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.net.Uri;
import android.provider.MediaStore;
import android.webkit.MimeTypeMap;
import android.widget.Toast;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

final class ExternalPlayer {
    private static final ExecutorService RESOLVE_EXECUTOR = Executors.newSingleThreadExecutor(runnable -> {
        Thread thread = new Thread(runnable, "external-player-resolve");
        thread.setDaemon(true);
        return thread;
    });

    private ExternalPlayer() {
    }

    interface ResultCallback {
        void onResult(boolean handled);
    }

    /** The Flutter player waits for this dialog's selection or dismissal. */
    static final class Handoff {
        private final Activity activity;
        private final String rawPath;
        private ResultCallback callback;
        private Uri uri;
        private AlertDialog dialog;

        Handoff(Activity activity, String rawPath, ResultCallback callback) {
            this.activity = activity;
            this.rawPath = rawPath;
            this.callback = callback;
        }

        void start() {
            String path = normalizePath(rawPath);
            if (path.isEmpty() || !VideoPartParser.looksLikeVideoPath(path)) {
                fail(R.string.video_file_unavailable);
                return;
            }
            RESOLVE_EXECUTOR.execute(() -> {
                Uri resolvedUri = null;
                String mimeType = null;
                try {
                    resolvedUri = resolveUri(activity, rawPath, path);
                    if (resolvedUri != null) {
                        mimeType = resolveVideoMimeType(activity, resolvedUri, path);
                    }
                } catch (RuntimeException error) {
                    discardFallbackShare(activity, rawPath, resolvedUri);
                    resolvedUri = null;
                }
                Uri videoUri = resolvedUri;
                String videoMime = mimeType;
                activity.runOnUiThread(() -> showPlayers(videoUri, videoMime));
            });
        }

        private void showPlayers(Uri videoUri, String mimeType) {
            if (callback == null) {
                discardFallbackShare(activity, rawPath, videoUri);
                return;
            }
            uri = videoUri;
            if (activity.isFinishing() || activity.isDestroyed()) {
                cancel();
                return;
            }
            if (uri == null) {
                fail(R.string.video_file_unavailable);
                return;
            }
            try {
                Intent target = videoIntent(uri, mimeType);
                PackageManager packages = activity.getPackageManager();
                List<ComponentName> players = new ArrayList<>();
                List<CharSequence> labels = new ArrayList<>();
                for (ResolveInfo handler : packages.queryIntentActivities(
                        target, PackageManager.MATCH_DEFAULT_ONLY)) {
                    ActivityInfo player = handler.activityInfo;
                    if (player == null || !player.exported || (player.permission != null
                            && activity.checkSelfPermission(player.permission)
                            != PackageManager.PERMISSION_GRANTED)) {
                        continue;
                    }
                    players.add(new ComponentName(player.packageName, player.name));
                    labels.add(handler.loadLabel(packages));
                }
                if (players.isEmpty()) {
                    fail(R.string.video_player_missing);
                    return;
                }
                dialog = new AlertDialog.Builder(activity, NativeUiTheme.dialogStyle(activity))
                        .setTitle(R.string.choose_video_player)
                        .setItems(labels.toArray(new CharSequence[0]),
                                (ignored, index) -> launch(target, players.get(index)))
                        .setNegativeButton(R.string.cancel, null)
                        .create();
                dialog.setOnDismissListener(ignored -> cancel());
                dialog.show();
            } catch (RuntimeException error) {
                fail(R.string.video_player_missing);
            }
        }

        private void launch(Intent target, ComponentName player) {
            if (callback == null || activity.isFinishing() || activity.isDestroyed()) {
                cancel();
                return;
            }
            try {
                activity.startActivity(new Intent(target).setComponent(player));
            } catch (RuntimeException error) {
                fail(R.string.video_player_missing);
                return;
            }
            complete(true);
        }

        void cancel() {
            complete(false);
        }

        private void fail(int message) {
            toast(activity, message);
            cancel();
        }

        private void complete(boolean opened) {
            ResultCallback result = callback;
            if (result == null) {
                return;
            }
            callback = null;
            if (dialog != null) {
                dialog.dismiss();
                dialog = null;
            }
            if (!opened) {
                discardFallbackShare(activity, rawPath, uri);
            }
            result.onResult(opened);
        }
    }

    interface BuiltInFallback {
        void open(String rawPath, int partNumber);
    }

    interface BuiltInMultipartFallback {
        void open(String rawPath, int partNumber, List<VideoPartParser.Part> parts);
    }

    static boolean open(Activity activity, String rawPath) {
        return open(activity, rawPath, null);
    }

    static boolean open(Activity activity, String rawPath, String rawParts) {
        return open(activity, rawPath, rawParts, null);
    }

    static void openExternalDirectAsync(
            Activity activity,
            String rawPath,
            String rawParts,
            BuiltInMultipartFallback fallback,
            ResultCallback callback
    ) {
        List<VideoPartParser.Part> parts = VideoPartParser.parse(rawPath, rawParts);
        if (parts.size() > 1) {
            showPartPicker(activity, parts, null, fallback);
            if (callback != null) {
                callback.onResult(true);
            }
            return;
        }
        String selectedPath = parts.isEmpty() ? rawPath : parts.get(0).path;
        VideoPartParser.Part selectedPart = parts.isEmpty()
                ? new VideoPartParser.Part(selectedPath, "", 1)
                : parts.get(0);
        openExternalOrFallbackAsync(activity, selectedPart, parts, fallback, callback);
    }

    static boolean openExternalDirect(
            Activity activity,
            String rawPath,
            String rawParts,
            BuiltInMultipartFallback fallback
    ) {
        List<VideoPartParser.Part> parts = VideoPartParser.parse(rawPath, rawParts);
        if (parts.size() > 1) {
            showPartPicker(activity, parts, null, fallback);
            return true;
        }
        String selectedPath = parts.isEmpty() ? rawPath : parts.get(0).path;
        VideoPartParser.Part selectedPart = parts.isEmpty()
                ? new VideoPartParser.Part(selectedPath, "", 1)
                : parts.get(0);
        return openExternalOrFallback(activity, selectedPart, parts, fallback);
    }

    static boolean open(
            Activity activity,
            String rawPath,
            String rawParts,
            BuiltInFallback fallback
    ) {
        List<VideoPartParser.Part> parts = VideoPartParser.parse(rawPath, rawParts);
        if (parts.size() > 1) {
            showPartPicker(activity, parts, fallback, null);
            return true;
        }

        String selectedPath = parts.isEmpty() ? rawPath : parts.get(0).path;
        VideoPartParser.Part selectedPart = parts.isEmpty()
                ? new VideoPartParser.Part(selectedPath, "", 1)
                : parts.get(0);
        if (fallback != null) {
            showPlayerChoice(activity, selectedPart, fallback);
            return true;
        }
        openExternalOrFallbackAsync(activity, selectedPart, parts, null, null);
        return true;
    }

    private static BuiltInMultipartFallback wrapFallback(BuiltInFallback fallback) {
        if (fallback == null) {
            return null;
        }
        return (selectedPath, partNumber, parts) -> fallback.open(selectedPath, partNumber);
    }

    private static void showPartPicker(
            Activity activity,
            List<VideoPartParser.Part> parts,
            BuiltInFallback classicFallback,
            BuiltInMultipartFallback multipartFallback
    ) {
        String[] labels = buildPartLabels(activity, parts);
        BuiltInMultipartFallback effectiveFallback = multipartFallback != null
                ? multipartFallback
                : wrapFallback(classicFallback);
        AlertDialog.Builder builder = new AlertDialog.Builder(
                activity,
                NativeUiTheme.dialogStyle(activity)
        )
                .setTitle(R.string.choose_video_part)
                .setItems(labels, (dialog, which) ->
                        openExternalOrFallbackAsync(
                                activity,
                                parts.get(which),
                                parts,
                                effectiveFallback,
                                null
                        ))
                .setNegativeButton(R.string.cancel, null);
        if (classicFallback != null) {
            builder.setNeutralButton(
                    R.string.play_in_builtin_player,
                    (dialog, which) ->
                            showBuiltInPartPicker(activity, parts, classicFallback)
            );
        }
        builder.show();
    }

    private static void showPlayerChoice(
            Activity activity,
            VideoPartParser.Part part,
            BuiltInFallback fallback
    ) {
        String[] choices = {
                activity.getString(R.string.play_with_external_player),
                activity.getString(R.string.play_in_builtin_player),
        };
        new AlertDialog.Builder(activity, NativeUiTheme.dialogStyle(activity))
                .setTitle(R.string.choose_video_player)
                .setItems(choices, (dialog, which) -> {
                    if (which == 0) {
                        openExternalOrFallbackAsync(
                                activity,
                                part,
                                Collections.singletonList(part),
                                wrapFallback(fallback),
                                null
                        );
                    } else {
                        fallback.open(part.path, part.number);
                    }
                })
                .setNegativeButton(R.string.cancel, null)
                .show();
    }

    private static void openExternalOrFallbackAsync(
            Activity activity,
            VideoPartParser.Part part,
            List<VideoPartParser.Part> parts,
            BuiltInMultipartFallback fallback,
            ResultCallback callback
    ) {
        String rawPath = part.path;
        boolean notifyFailure = fallback == null;
        String path = normalizePath(rawPath);
        if (path.isEmpty() || !VideoPartParser.looksLikeVideoPath(path)) {
            if (notifyFailure) {
                toast(activity, R.string.video_file_unavailable);
            }
            if (!notifyFailure && fallback != null) {
                toast(activity, R.string.opened_with_builtin_player);
                fallback.open(part.path, part.number, parts);
                if (callback != null) {
                    callback.onResult(true);
                }
                return;
            }
            if (callback != null) {
                callback.onResult(false);
            }
            return;
        }

        RESOLVE_EXECUTOR.execute(() -> {
            Uri uri = resolveUri(activity, rawPath, path);
            String resolvedMime = uri != null ? resolveVideoMimeType(activity, uri, path) : null;
            activity.runOnUiThread(() -> {
                if (activity.isFinishing() || activity.isDestroyed()) {
                    discardFallbackShare(activity, rawPath, uri);
                    if (callback != null) {
                        callback.onResult(false);
                    }
                    return;
                }
                if (uri == null) {
                    if (notifyFailure) {
                        toast(activity, R.string.video_file_unavailable);
                        if (callback != null) {
                            callback.onResult(false);
                        }
                        return;
                    }
                    toast(activity, R.string.opened_with_builtin_player);
                    fallback.open(part.path, part.number, parts);
                    if (callback != null) {
                        callback.onResult(true);
                    }
                    return;
                }
                boolean opened = launchExternalIntent(activity, uri, resolvedMime, notifyFailure);
                if (!opened) {
                    discardFallbackShare(activity, rawPath, uri);
                }
                if (opened || fallback == null) {
                    if (callback != null) {
                        callback.onResult(opened);
                    }
                    return;
                }
                toast(activity, R.string.opened_with_builtin_player);
                fallback.open(part.path, part.number, parts);
                if (callback != null) {
                    callback.onResult(true);
                }
            });
        });
    }

    private static boolean openExternalOrFallback(
            Activity activity,
            VideoPartParser.Part part,
            List<VideoPartParser.Part> parts,
            BuiltInMultipartFallback fallback
    ) {
        boolean opened = openSelected(activity, part.path, fallback == null);
        if (opened || fallback == null) {
            return opened;
        }
        toast(activity, R.string.opened_with_builtin_player);
        fallback.open(part.path, part.number, parts);
        return true;
    }

    private static void showBuiltInPartPicker(
            Activity activity,
            List<VideoPartParser.Part> parts,
            BuiltInFallback fallback
    ) {
        String[] labels = buildPartLabels(activity, parts);
        new AlertDialog.Builder(activity, NativeUiTheme.dialogStyle(activity))
                .setTitle(R.string.choose_video_part)
                .setItems(labels, (dialog, which) -> {
                    VideoPartParser.Part part = parts.get(which);
                    fallback.open(part.path, part.number);
                })
                .setNegativeButton(R.string.cancel, null)
                .show();
    }

    private static String[] buildPartLabels(Activity activity, List<VideoPartParser.Part> parts) {
        String[] labels = new String[parts.size()];
        for (int index = 0; index < parts.size(); index++) {
            VideoPartParser.Part part = parts.get(index);
            labels[index] = part.label.isEmpty()
                    ? activity.getString(R.string.video_part_number, part.number)
                    : part.label;
        }
        return labels;
    }

    private static boolean openSelected(
            Activity activity,
            String rawPath,
            boolean notifyFailure
    ) {
        String path = normalizePath(rawPath);
        if (path.isEmpty() || !VideoPartParser.looksLikeVideoPath(path)) {
            if (notifyFailure) {
                toast(activity, R.string.video_file_unavailable);
            }
            return false;
        }

        Uri uri = resolveUri(activity, rawPath, path);
        if (uri == null) {
            if (notifyFailure) {
                toast(activity, R.string.video_file_unavailable);
            }
            return false;
        }

        String mimeType = resolveVideoMimeType(activity, uri, path);
        boolean opened = launchExternalIntent(activity, uri, mimeType, notifyFailure);
        if (!opened) {
            discardFallbackShare(activity, rawPath, uri);
        }
        return opened;
    }

    private static void discardFallbackShare(Activity activity, String rawPath, Uri uri) {
        if (uri != null && (rawPath == null
                || !"content".equalsIgnoreCase(Uri.parse(rawPath).getScheme()))) {
            VideoShareProvider.discardShare(activity, uri);
        }
    }

    private static String resolveVideoMimeType(Activity activity, Uri uri, String path) {
        String mimeType = null;
        try {
            mimeType = activity.getContentResolver().getType(uri);
        } catch (SecurityException ignored) {
            // A SAF grant can be revoked between resolution and launch.
        }
        if (mimeType == null || !mimeType.startsWith("video/")) {
            String extension = extensionFromPath(path);
            if (!extension.isEmpty()) {
                mimeType = MimeTypeMap.getSingleton()
                        .getMimeTypeFromExtension(extension.toLowerCase(Locale.ROOT));
            }
        }
        if (mimeType == null || !mimeType.startsWith("video/")) {
            mimeType = "video/*";
        }
        return mimeType;
    }

    private static Intent videoIntent(Uri uri, String mimeType) {
        String safeMime = (mimeType == null || !mimeType.startsWith("video/"))
                ? "video/*" : mimeType;
        Intent target = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, safeMime)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        target.setClipData(ClipData.newRawUri("video", uri));
        return target;
    }

    private static boolean launchExternalIntent(
            Activity activity,
            Uri uri,
            String mimeType,
            boolean notifyFailure
    ) {
        Intent target = videoIntent(uri, mimeType);
        if (activity.getPackageManager() == null
                || target.resolveActivity(activity.getPackageManager()) == null) {
            if (notifyFailure) {
                toast(activity, R.string.video_player_missing);
            }
            return false;
        }
        Intent chooser = Intent.createChooser(
                target,
                activity.getString(R.string.choose_video_player)
        );
        chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);

        try {
            activity.startActivity(chooser);
            return true;
        } catch (ActivityNotFoundException | SecurityException error) {
            if (notifyFailure) {
                toast(activity, R.string.video_player_missing);
            }
            return false;
        }
    }

    static String extensionFromPath(String path) {
        if (path == null || path.isEmpty()) {
            return "";
        }
        String trimmed = path.trim();
        int hash = trimmed.indexOf('#');
        if (hash >= 0) {
            trimmed = trimmed.substring(0, hash);
        }
        int query = trimmed.indexOf('?');
        if (query >= 0) {
            trimmed = trimmed.substring(0, query);
        }
        int slash = Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('\\'));
        String base = slash >= 0 ? trimmed.substring(slash + 1) : trimmed;
        int dot = base.lastIndexOf('.');
        if (dot <= 0 || dot >= base.length() - 1) {
            return "";
        }
        return base.substring(dot + 1).toLowerCase(Locale.ROOT);
    }

    static String normalizeMediaStorePath(String path) {
        if (path == null) {
            return "";
        }
        String value = path.trim().replace('\\', '/');
        if (value.equals("/sdcard")) {
            return "/storage/emulated/0";
        }
        if (value.startsWith("/sdcard/")) {
            return "/storage/emulated/0" + value.substring("/sdcard".length());
        }
        if (value.equals("/mnt/sdcard")) {
            return "/storage/emulated/0";
        }
        if (value.startsWith("/mnt/sdcard/")) {
            return "/storage/emulated/0" + value.substring("/mnt/sdcard".length());
        }
        if (value.equals("/storage/self/primary")) {
            return "/storage/emulated/0";
        }
        if (value.startsWith("/storage/self/primary/")) {
            return "/storage/emulated/0" + value.substring("/storage/self/primary".length());
        }
        return value;
    }

    private static Uri resolveUri(Activity activity, String rawPath, String path) {
        if (rawPath != null) {
            Uri parsed = Uri.parse(rawPath);
            if ("content".equalsIgnoreCase(parsed.getScheme())) {
                return parsed;
            }
        }

        Uri safUri = StorageBridge.documentUriForPathReadOnly(path);
        if (safUri != null) {
            return safUri;
        }

        String mediaStorePath = normalizeMediaStorePath(path);
        Uri uri = queryMediaStore(activity, mediaStorePath);
        if (uri == null && !mediaStorePath.equals(path)) {
            uri = queryMediaStore(activity, path);
        }
        return uri != null ? uri : VideoShareProvider.createShare(activity, path);
    }

    private static Uri queryMediaStore(Activity activity, String path) {
        String[] projection = {MediaStore.Video.Media._ID};
        String selection = MediaStore.Video.Media.DATA + "=?";
        try (Cursor cursor = activity.getContentResolver().query(
                MediaStore.Video.Media.EXTERNAL_CONTENT_URI,
                projection,
                selection,
                new String[]{path},
                null
        )) {
            if (cursor != null && cursor.moveToFirst()) {
                long id = cursor.getLong(0);
                return ContentUris.withAppendedId(
                        MediaStore.Video.Media.EXTERNAL_CONTENT_URI,
                        id
                );
            }
        } catch (Exception ignored) {
            // SAF is the primary path on removable storage; MediaStore is a fallback.
        }
        return null;
    }

    static String normalizePath(String rawPath) {
        if (rawPath == null) {
            return "";
        }
        String value = rawPath.trim();
        if (value.regionMatches(true, 0, "file://", 0, 7)) {
            value = value.substring(7);
            if (value.regionMatches(true, 0, "localhost/", 0, 10)) {
                value = value.substring(9);
            }
            value = decodePercentUtf8(value);
        }
        while (value.startsWith("//")) {
            value = value.substring(1);
        }
        return value;
    }

    private static String decodePercentUtf8(String input) {
        if (input.indexOf('%') < 0) {
            return input;
        }
        StringBuilder out = new StringBuilder(input.length());
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        int i = 0;
        int len = input.length();
        while (i < len) {
            char ch = input.charAt(i);
            if (ch == '%' && i + 2 < len) {
                int hi = Character.digit(input.charAt(i + 1), 16);
                int lo = Character.digit(input.charAt(i + 2), 16);
                if (hi >= 0 && lo >= 0) {
                    bytes.write((hi << 4) | lo);
                    i += 3;
                    continue;
                }
            }
            if (bytes.size() > 0) {
                out.append(new String(bytes.toByteArray(), StandardCharsets.UTF_8));
                bytes.reset();
            }
            out.append(ch);
            i++;
        }
        if (bytes.size() > 0) {
            out.append(new String(bytes.toByteArray(), StandardCharsets.UTF_8));
        }
        return out.toString();
    }

    private static void toast(Activity activity, int message) {
        Toast.makeText(activity, message, Toast.LENGTH_LONG).show();
    }
}
