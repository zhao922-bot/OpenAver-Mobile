package dev.openaver.mobile;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.provider.OpenableColumns;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;
import android.webkit.MimeTypeMap;

import com.chaquo.python.Kwarg;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;

import java.io.FileNotFoundException;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

/** Provides a temporary, exact-URI read grant for one local library video. */
public final class VideoShareProvider extends ContentProvider {
    private static final String AUTHORITY_SUFFIX = ".external-video";
    private static final int MAX_SHARES = 64;
    private static final long SHARE_LIFETIME_MS = TimeUnit.HOURS.toMillis(12);
    private static final LinkedHashMap<String, Share> SHARES = new LinkedHashMap<>();

    static Uri createShare(Context context, String path) {
        try {
            Path file = configuredVideo(context, path);
            if (file == null) {
                return null;
            }
            try (ParcelFileDescriptor descriptor = openReadOnly(file)) {
                StructStat stat = Os.fstat(descriptor.getFileDescriptor());
                if (!OsConstants.S_ISREG(stat.st_mode)) {
                    return null;
                }
                String mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(
                        extension(file).substring(1));
                String mimeType = mime != null && mime.startsWith("video/") ? mime : "video/*";
                String token = UUID.randomUUID().toString();
                long now = SystemClock.elapsedRealtime();
                synchronized (SHARES) {
                    SHARES.values().removeIf(share -> share.expiresAt <= now);
                    if (SHARES.size() >= MAX_SHARES) {
                        SHARES.remove(SHARES.keySet().iterator().next());
                    }
                    SHARES.put(token, new Share(file, stat, mimeType, now + SHARE_LIFETIME_MS));
                }
                return shareUri(context, token);
            }
        } catch (IOException | ErrnoException | RuntimeException ignored) {
            return null;
        }
    }

    static void discardShare(Context context, Uri uri) {
        synchronized (SHARES) {
            SHARES.remove(token(context, uri));
        }
    }

    private static Path configuredVideo(Context context, String path) throws IOException {
        if (!OpenAverFlutterActivity.hasStorageAccess(context) || !Python.isStarted()) {
            return null;
        }
        Python python = Python.getInstance();
        PyObject configModule = python.getModule("core.config");
        PyObject config = configModule.callAttr("load_config_readonly");
        PyObject gallery = config.callAttr("get", "gallery");
        if (gallery == null) {
            return null;
        }
        PyObject pathUtils = python.getModule("core.path_utils");
        Path file = Paths.get(pathUtils.callAttr("uri_to_local_fs_path", path,
                gallery.callAttr("get", "path_mappings")).toString());
        List<Path> roots = new ArrayList<>();
        for (PyObject root : configModule.callAttr("get_gallery_source_paths", gallery).asList()) {
            try {
                roots.add(Paths.get(pathUtils.callAttr("uri_to_fs_path", root).toString()));
            } catch (InvalidPathException ignored) {
                // Other configured library roots can still be usable.
            }
        }
        Set<String> extensions = new HashSet<>();
        for (PyObject extension : python.getModule("core.video_extensions")
                .callAttr("get_proxy_extensions", config).asSet()) {
            extensions.add(extension.toString());
        }
        return eligibleFile(file, roots, extensions);
    }

    static Path eligibleFile(Path file, List<Path> roots, Set<String> extensions) throws IOException {
        if (!file.isAbsolute()) {
            return null;
        }
        Path realFile = file.toRealPath();
        if (!Files.isRegularFile(realFile) || !extensions.contains(extension(realFile))) {
            return null;
        }
        for (Path root : roots) {
            if (!root.isAbsolute()) {
                continue;
            }
            try {
                Path realRoot = root.toRealPath();
                if (realRoot.getNameCount() > 0 && Files.isDirectory(realRoot)
                        && realFile.startsWith(realRoot)) {
                    return realFile;
                }
            } catch (IOException ignored) {
                // A different source may still be mounted.
            }
        }
        return null;
    }

    private static String extension(Path file) {
        String name = file.getFileName().toString();
        int dot = name.lastIndexOf('.');
        return dot > 0 ? name.substring(dot).toLowerCase(Locale.ROOT) : "";
    }

    private static ParcelFileDescriptor openReadOnly(Path file) {
        // Walk the canonical path using openat semantics so a component replaced
        // by a symlink after validation cannot redirect the open. O_PATH lets us
        // traverse searchable directories even when the app cannot list them.
        PyObject os = Python.getInstance().getModule("os");
        int dirFlags = os.get("O_PATH").toInt() | os.get("O_DIRECTORY").toInt()
                | OsConstants.O_NOFOLLOW | OsConstants.O_CLOEXEC;
        int readFlags = OsConstants.O_RDONLY | OsConstants.O_NOFOLLOW
                | OsConstants.O_NONBLOCK | OsConstants.O_CLOEXEC;
        int directory = os.callAttr("open", file.getRoot().toString(), dirFlags).toInt();
        try {
            for (Path name : file.getParent()) {
                int child = os.callAttr("open", name.toString(), dirFlags,
                        new Kwarg("dir_fd", directory)).toInt();
                int parent = directory;
                directory = child;
                os.callAttr("close", parent);
            }
            int fd = os.callAttr("open", file.getFileName().toString(), readFlags,
                    new Kwarg("dir_fd", directory)).toInt();
            return ParcelFileDescriptor.adoptFd(fd);
        } finally {
            os.callAttr("close", directory);
        }
    }

    private static Uri shareUri(Context context, String token) {
        return new Uri.Builder().scheme("content")
                .authority(context.getPackageName() + AUTHORITY_SUFFIX)
                .appendPath("video").appendPath(token).build();
    }

    private static String token(Context context, Uri uri) {
        if (uri == null || uri.getPathSegments().size() != 2) {
            return null;
        }
        String token = uri.getLastPathSegment();
        return uri.equals(shareUri(context, token)) ? token : null;
    }

    private Share lookup(Uri uri) {
        String token = token(getContext(), uri);
        synchronized (SHARES) {
            Share share = SHARES.get(token);
            if (share != null && share.expiresAt <= SystemClock.elapsedRealtime()) {
                SHARES.remove(token);
                return null;
            }
            return share;
        }
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public String getType(Uri uri) {
        Share share = lookup(uri);
        return share != null ? share.mimeType : null;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs,
            String sortOrder) {
        Share share = lookup(uri);
        if (share == null) {
            return null;
        }
        String[] columns = projection != null ? projection
                : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(columns, 1);
        MatrixCursor.RowBuilder row = cursor.newRow();
        for (String column : columns) {
            if (OpenableColumns.DISPLAY_NAME.equals(column)) {
                row.add(share.file.getFileName().toString());
            } else if (OpenableColumns.SIZE.equals(column)) {
                row.add(share.stat.st_size);
            } else {
                row.add(null);
            }
        }
        return cursor;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) {
            throw new SecurityException("Video shares are read-only");
        }
        Share share = lookup(uri);
        if (share == null) {
            throw new FileNotFoundException("Video share expired or unavailable");
        }
        ParcelFileDescriptor descriptor = null;
        try {
            if (share.file.equals(configuredVideo(getContext(), share.file.toString()))) {
                descriptor = openReadOnly(share.file);
                StructStat stat = Os.fstat(descriptor.getFileDescriptor());
                if (OsConstants.S_ISREG(stat.st_mode) && stat.st_dev == share.stat.st_dev
                        && stat.st_ino == share.stat.st_ino
                        && stat.st_ctime == share.stat.st_ctime
                        && stat.st_ctim.tv_nsec == share.stat.st_ctim.tv_nsec) {
                    ParcelFileDescriptor result = descriptor;
                    descriptor = null;
                    return result;
                }
            }
        } catch (IOException | ErrnoException | RuntimeException ignored) {
            // A revoked grant, changed library configuration or removed file can invalidate a share.
        } finally {
            if (descriptor != null) {
                try {
                    descriptor.close();
                } catch (IOException ignored) {
                    // The file could not be shared.
                }
            }
        }
        throw new FileNotFoundException("Video share expired or unavailable");
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException();
    }

    private static final class Share {
        final Path file;
        final StructStat stat;
        final String mimeType;
        final long expiresAt;

        Share(Path file, StructStat stat, String mimeType, long expiresAt) {
            this.file = file;
            this.stat = stat;
            this.mimeType = mimeType;
            this.expiresAt = expiresAt;
        }
    }
}
