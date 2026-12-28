package dev.openaver.mobile;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.UriPermission;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.os.storage.StorageManager;
import android.os.storage.StorageVolume;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.UUID;
import java.util.regex.Pattern;
import java.util.function.BiPredicate;

/**
 * Lists mounted storage for browsing and supports writes below a user-granted
 * Storage Access Framework tree.
 *
 * Android 10 grants legacy reads from a removable SD card but still rejects
 * arbitrary writes outside a SAF tree. Listing volumes does not request
 * write access or create app directories on external storage.
 */
public final class StorageBridge {
    private static final String PREFS = "openaver_storage";
    private static final String TREE_URI = "tree_uri";
    private static final int TREE_PERMISSIONS = Intent.FLAG_GRANT_READ_URI_PERMISSION
            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
    private static final Object LOCK = new Object();

    private static volatile Context context;

    private StorageBridge() {
    }

    public static void initialize(Context source) {
        context = source.getApplicationContext();
    }

    /** Android 10 cannot list /storage/emulated, even when both volumes are readable. */
    public static String[][] browseRoots() {
        Context app = context;
        StorageManager manager = app == null ? null : app.getSystemService(StorageManager.class);
        if (manager == null) return new String[0][];
        List<String[]> roots = new ArrayList<>();
        for (StorageVolume volume : manager.getStorageVolumes()) {
            try {
                String state = volume.getState();
                if (!Environment.MEDIA_MOUNTED.equals(state)
                        && !Environment.MEDIA_MOUNTED_READ_ONLY.equals(state)) continue;
                File root;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    root = volume.getDirectory();
                } else if (volume.isPrimary()) {
                    root = Environment.getExternalStorageDirectory();
                } else {
                    root = legacyVolumeRoot(volume.getUuid());
                }
                if (root == null || !root.isDirectory() || !root.canRead()) continue;
                String path = root.getAbsolutePath();
                String name = volume.getDescription(app);
                roots.add(new String[]{name == null || name.isEmpty() ? path : name, path});
            } catch (SecurityException | IllegalStateException ignored) {
                // A removable volume may disappear during enumeration.
            }
        }
        return roots.toArray(new String[0][]);
    }

    static File legacyVolumeRoot(String uuid) {
        if (uuid == null || !uuid.matches("[a-fA-F0-9]+(?:-[a-fA-F0-9]+)*")) return null;
        return new File("/storage", uuid);
    }

    public static boolean hasTreeAccess() {
        Uri tree = treeUri();
        return context != null && tree != null && hasPersistedWriteAccess(tree);
    }

    static Map<String, Object> treeInfo() {
        Uri tree = treeUri();
        Map<String, Object> info = new HashMap<>();
        info.put("saved", tree != null);
        info.put("granted", tree != null && hasPersistedWriteAccess(tree));
        info.put("description", treeDescription(tree));
        return info;
    }

    public static String treeDescription() {
        return treeDescription(treeUri());
    }

    private static String treeDescription(Uri tree) {
        if (tree == null) {
            return "";
        }
        try {
            return DocumentsContract.getTreeDocumentId(tree);
        } catch (Exception ignored) {
            return tree.toString();
        }
    }

    public static String setTreeUri(Activity activity, Uri tree) {
        if (activity == null || tree == null) {
            return "missing_tree_uri";
        }
        if (!"content".equals(tree.getScheme()) || !DocumentsContract.isTreeUri(tree)) {
            return "invalid_tree_uri";
        }
        return replaceTreeUri(tree);
    }

    public static String clearTreeUri() {
        return replaceTreeUri(null);
    }

    private static String replaceTreeUri(Uri tree) {
        synchronized (LOCK) {
            if (context == null) {
                return "bridge_not_initialized";
            }
            ContentResolver resolver = resolver();
            return replaceTreeUri(treeUri(), tree, new TreeGrants<Uri>() {
                @Override
                public int modes(Uri uri) {
                    return persistedModes(resolver, uri);
                }

                @Override
                public void take(Uri uri, int modes) {
                    resolver.takePersistableUriPermission(uri, modes);
                }

                @Override
                public boolean save(Uri uri) {
                    return saveTreeUri(uri);
                }

                @Override
                public void release(Uri uri, int modes) {
                    resolver.releasePersistableUriPermission(uri, modes);
                }
            });
        }
    }

    interface TreeGrants<T> {
        int modes(T tree);
        void take(T tree, int modes);
        boolean save(T tree);
        void release(T tree, int modes);
    }

    static <T> String replaceTreeUri(T previous, T tree, TreeGrants<T> grants) {
        int existingModes = 0;
        boolean takingGrant = false;
        boolean savingSelection = false;
        try {
            if (tree != null) {
                existingModes = grants.modes(tree);
                if (existingModes != TREE_PERMISSIONS) {
                    takingGrant = true;
                    grants.take(tree, TREE_PERMISSIONS);
                }
            }
            if (Objects.equals(previous, tree)) {
                return null;
            }
            savingSelection = true;
            if (!grants.save(tree)) {
                throw new IllegalStateException("storage_tree_save_failed");
            }
            if (previous != null) {
                releaseModes(grants, previous, grants.modes(previous));
            }
            return null;
        } catch (RuntimeException error) {
            if (savingSelection) {
                // SharedPreferences can update its in-memory value even when commit fails.
                try {
                    if (!grants.save(previous)) {
                        Log.w("StorageBridge", "Could not restore the storage tree selection");
                    }
                } catch (RuntimeException ignored) {
                    Log.w("StorageBridge", "Could not restore the storage tree selection");
                }
            }
            if (takingGrant) {
                try {
                    releaseModes(grants, tree, grants.modes(tree) & ~existingModes);
                } catch (RuntimeException ignored) {
                    Log.w("StorageBridge", "Could not roll back the new storage tree grant");
                }
            }
            return errorText(error);
        }
    }

    private static boolean saveTreeUri(Uri tree) {
        SharedPreferences.Editor edit = preferences().edit();
        if (tree == null) {
            edit.remove(TREE_URI);
        } else {
            edit.putString(TREE_URI, tree.toString());
        }
        return edit.commit();
    }

    private static <T> void releaseModes(TreeGrants<T> grants, T tree, int modes) {
        if (modes == 0) {
            return;
        }
        try {
            grants.release(tree, modes);
        } catch (SecurityException error) {
            if ((grants.modes(tree) & modes) != 0) {
                throw error;
            }
        }
    }

    public static boolean hasAccessForPath(String path) {
        synchronized (LOCK) {
            try {
                Uri tree = treeUri();
                return tree != null
                        && hasPersistedWriteAccess(tree)
                        && relativePath(path) != null;
            } catch (Exception ignored) {
                return false;
            }
        }
    }

    public static boolean exists(String path) {
        synchronized (LOCK) {
            try {
                return findDocument(path) != null;
            } catch (IOException error) {
                throw new IllegalStateException("document_query_failed", error);
            }
        }
    }

    // The scanner needs filesystem reads even when a tree can supply writes.
    // Probe outside LOCK so a large transfer does not stall the settings page.
    static Map<String, String> directoryAccess(List<String> paths) {
        Map<String, String> result = new HashMap<>();
        if (paths == null || paths.isEmpty()) return result;
        String treeId = null;
        Documents documents = null;
        try {
            Uri tree = treeUri();
            if (tree != null) {
                treeId = DocumentsContract.getTreeDocumentId(tree);
                if (hasPersistedWriteAccess(tree)) documents = new SafDocuments(tree);
            }
        } catch (RuntimeException ignored) {
            // A stale grant cannot rule out direct filesystem access.
        }
        for (String path : paths) {
            if (path == null) continue;
            String access = "unavailable";
            try {
                File dir = new File(path);
                if (dir.isAbsolute() && dir.isDirectory() && dir.canRead() && dir.canExecute()) {
                    String state = Environment.getExternalStorageState(dir);
                    // Opening and advancing the directory catches denied listings
                    // even when the emulated filesystem reports readable mode bits.
                    try (DirectoryStream<Path> entries = Files.newDirectoryStream(dir.toPath())) {
                        entries.iterator().hasNext();
                    }
                    access = classifyAccess(state, dir.canWrite(), treeId, path, documents);
                }
            } catch (Exception ignored) {
                // A missing mount or denied directory must not hide other results.
            }
            result.put(path, access);
        }
        return result;
    }

    static String classifyAccess(String state, boolean writable, String treeId, String path,
                                 Documents documents) {
        if (Environment.MEDIA_MOUNTED_READ_ONLY.equals(state)) return "readonly";
        if (!Environment.MEDIA_MOUNTED.equals(state)) return "unavailable";
        if (writable) return "direct";
        String relative = relativePathForTreeId(treeId, path);
        if (relative == null) return "outside";
        if (documents != null) {
            try {
                Metadata dir = documents.lookup(relative, false);
                if (dir != null && dir.directory && (relative.isEmpty() || Documents.leaf(relative).equals(dir.name))
                        && (dir.flags & Document.FLAG_DIR_SUPPORTS_CREATE) != 0) {
                    return "saf";
                }
            } catch (Exception ignored) {
                // Direct reads succeeded but we could not establish SAF write access.
            }
        }
        return "readonly";
    }

    public static Uri documentUriForPath(String path) {
        synchronized (LOCK) {
            return documentUriForPathReadOnly(path);
        }
    }

    public static Uri documentUriForPathReadOnly(String path) {
        try {
            Uri tree = treeUri();
            if (tree == null || !hasPersistedWriteAccess(tree)) {
                return null;
            }
            return findDocument(tree, path);
        } catch (Exception ignored) {
            return null;
        }
    }

    // The caller owns the returned descriptor. No second copy in internal
    // storage, even for a multi-gigabyte download on a removable SD card.
    public static int openDownloadPart(String path, boolean resume) throws IOException {
        synchronized (LOCK) {
            Uri tree = treeUri();
            String relative = relativePath(tree, path);
            if (relative == null || !hasPersistedWriteAccess(tree)) {
                throw new IOException("storage_tree_not_authorized");
            }
            SafDocuments documents = new SafDocuments(tree);
            String id = documents.downloadPart(relative, resume);
            try (ParcelFileDescriptor pfd =
                         resolver().openFileDescriptor(documents.uri(id), "rw")) {
                if (pfd == null) throw new IOException("document_open_failed");
                return pfd.detachFd();
            }
        }
    }

    public static String mkdirs(String path) {
        synchronized (LOCK) {
            try {
                return resolveDirectory(path, true) == null ? "document_not_found" : null;
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    public static String delete(String path) {
        return delete(path, false);
    }

    public static String deleteEmptyDirectory(String path) {
        return delete(path, true);
    }

    private static String delete(String path, boolean directory) {
        synchronized (LOCK) {
            try {
                String relative = relativePath(path);
                if (relative == null) return "path_outside_tree";
                return new SafDocuments(treeUri()).delete(relative, directory);
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    public static String rename(String sourcePath, String targetPath) {
        return transfer(sourcePath, targetPath, false);
    }

    public static String move(String sourcePath, String targetPath) {
        return transfer(sourcePath, targetPath, true);
    }

    private static String transfer(String sourcePath, String targetPath, boolean allowMove) {
        synchronized (LOCK) {
            try {
                Uri tree = treeUri();
                String source = relativePath(tree, sourcePath);
                String target = relativePath(tree, targetPath);
                if (source == null || target == null) return "path_outside_tree";
                return new SafDocuments(tree).transfer(source, target, allowMove);
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    public static String copyFromFile(String sourcePath, String destinationPath) {
        return copyFromFile(sourcePath, destinationPath, true);
    }

    public static String copyFromFile(
            String sourcePath,
            String destinationPath,
            boolean createParents
    ) {
        synchronized (LOCK) {
            try {
                if (sourcePath == null) return "source_not_found";
                File source = new File(sourcePath);
                if (!source.isFile()) return "source_not_found";
                String relative = relativePath(destinationPath);
                if (relative == null || relative.isEmpty()) return "invalid_destination";
                new SafDocuments(treeUri()).copy(source, relative, createParents);
                return null;
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    public static String writeBytes(String path, byte[] data, boolean createParents) {
        synchronized (LOCK) {
            try {
                String relative = relativePath(path);
                if (relative == null || relative.isEmpty()) return "invalid_destination";
                if (data == null) return "missing_data";
                new SafDocuments(treeUri()).writeBytes(relative, data, createParents);
                return null;
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    private static SharedPreferences preferences() {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static ContentResolver resolver() {
        if (context == null) {
            throw new IllegalStateException("bridge_not_initialized");
        }
        return context.getContentResolver();
    }

    private static Uri treeUri() {
        if (context == null) {
            return null;
        }
        String value = preferences().getString(TREE_URI, "");
        return value == null || value.isEmpty() ? null : Uri.parse(value);
    }

    private static boolean hasPersistedWriteAccess(Uri tree) {
        return context != null && persistedModes(resolver(), tree) == TREE_PERMISSIONS;
    }

    private static int persistedModes(ContentResolver resolver, Uri tree) {
        int modes = 0;
        if (tree != null) {
            for (UriPermission permission : resolver.getPersistedUriPermissions()) {
                if (!tree.equals(permission.getUri())) {
                    continue;
                }
                if (permission.isReadPermission()) {
                    modes |= Intent.FLAG_GRANT_READ_URI_PERMISSION;
                }
                if (permission.isWritePermission()) {
                    modes |= Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
                }
            }
        }
        return modes;
    }

    private static String relativePath(String absolutePath) {
        return relativePath(treeUri(), absolutePath);
    }

    private static String relativePath(Uri tree, String absolutePath) {
        if (tree == null || absolutePath == null || absolutePath.isEmpty()) {
            return null;
        }
        String treeId = DocumentsContract.getTreeDocumentId(tree);
        return relativePathForTreeId(treeId, absolutePath);
    }

    static String relativePathForTreeId(String treeId, String rawPath) {
        if (treeId == null || treeId.isEmpty() || rawPath == null || rawPath.isEmpty()) {
            return null;
        }

        int colon = treeId.indexOf(':');
        if (colon < 0) {
            return null;
        }
        String treeVolume = treeId.substring(0, colon);
        String treePath = normalizeRelativeSegments(treeId.substring(colon + 1));
        if (treePath == null) {
            return null;
        }

        String normalized = normalizePosixPath(rawPath);
        if (normalized == null) {
            return null;
        }
        String volume;
        String relative;
        if (normalized.equals("/storage/emulated")
                || normalized.startsWith("/storage/emulated/")) {
            String rest = normalized.equals("/storage/emulated")
                    ? "" : normalized.substring("/storage/emulated/".length());
            int slash = rest.indexOf('/');
            String uid = slash < 0 ? rest : rest.substring(0, slash);
            if (!isAllDigits(uid)) {
                return null;
            }
            volume = "primary";
            relative = slash < 0 ? "" : rest.substring(slash);
        } else if (normalized.equals("/storage/self/primary")
                || normalized.startsWith("/storage/self/primary/")) {
            volume = "primary";
            relative = normalized.substring("/storage/self/primary".length());
        } else if (normalized.equals("/sdcard")
                || normalized.startsWith("/sdcard/")) {
            volume = "primary";
            relative = normalized.substring("/sdcard".length());
        } else if (normalized.equals("/mnt/sdcard")
                || normalized.startsWith("/mnt/sdcard/")) {
            volume = "primary";
            relative = normalized.substring("/mnt/sdcard".length());
        } else if (normalized.startsWith("/storage/")) {
            String rest = normalized.substring("/storage/".length());
            int slash = rest.indexOf('/');
            volume = slash < 0 ? rest : rest.substring(0, slash);
            relative = slash < 0 ? "" : rest.substring(slash);
        } else if (normalized.startsWith("/mnt/media_rw/")) {
            String rest = normalized.substring("/mnt/media_rw/".length());
            int slash = rest.indexOf('/');
            volume = slash < 0 ? rest : rest.substring(0, slash);
            relative = slash < 0 ? "" : rest.substring(slash);
        } else {
            return null;
        }

        if (!treeVolume.equalsIgnoreCase(volume)) {
            return null;
        }
        relative = trimSlashes(relative);
        if (!treePath.isEmpty()) {
            if (relative.equalsIgnoreCase(treePath)) {
                return "";
            }
            if (relative.length() <= treePath.length()
                    || !relative.regionMatches(true, 0, treePath, 0, treePath.length())
                    || relative.charAt(treePath.length()) != '/') {
                return null;
            }
            relative = relative.substring(treePath.length() + 1);
        }
        return relative;
    }

    static String joinDocumentId(String baseId, String child) {
        if (child == null || child.isEmpty()) {
            return baseId == null ? "" : baseId;
        }
        String cleanChild = trimSlashes(child);
        if (cleanChild.isEmpty()) {
            return baseId == null ? "" : baseId;
        }
        if (baseId == null || baseId.isEmpty()) {
            return cleanChild;
        }
        if (baseId.endsWith(":") || baseId.endsWith("/")) {
            return baseId + cleanChild;
        }
        return baseId + "/" + cleanChild;
    }

    private static String normalizePosixPath(String rawPath) {
        String unix = rawPath.replace('\\', '/');
        if (!unix.startsWith("/")) {
            return null;
        }
        List<String> stack = new ArrayList<>();
        for (String segment : unix.split("/")) {
            if (segment.isEmpty() || ".".equals(segment)) {
                continue;
            }
            if ("..".equals(segment)) {
                if (stack.isEmpty()) {
                    return null;
                }
                stack.remove(stack.size() - 1);
            } else {
                stack.add(segment);
            }
        }
        if (stack.isEmpty()) {
            return "/";
        }
        return "/" + String.join("/", stack);
    }

    private static String normalizeRelativeSegments(String rawRelative) {
        String clean = trimSlashes(rawRelative == null ? "" : rawRelative.replace('\\', '/'));
        if (clean.isEmpty()) {
            return "";
        }
        List<String> stack = new ArrayList<>();
        for (String segment : clean.split("/")) {
            if (segment.isEmpty() || ".".equals(segment)) {
                continue;
            }
            if ("..".equals(segment)) {
                if (stack.isEmpty()) {
                    return null;
                }
                stack.remove(stack.size() - 1);
            } else {
                stack.add(segment);
            }
        }
        return String.join("/", stack);
    }

    private static boolean isAllDigits(String value) {
        if (value == null || value.isEmpty()) {
            return false;
        }
        for (int i = 0; i < value.length(); i++) {
            if (!Character.isDigit(value.charAt(i))) {
                return false;
            }
        }
        return true;
    }

    private static Uri findDocument(String path) throws IOException {
        return findDocument(treeUri(), path);
    }

    private static Uri findDocument(Uri tree, String path) throws IOException {
        String relative = relativePath(tree, path);
        if (relative == null) return null;
        SafDocuments documents = new SafDocuments(tree);
        Metadata found = documents.lookup(relative, false);
        return found == null ? null : documents.uri(found.id);
    }

    private static Uri resolveDirectory(String path, boolean create) throws IOException {
        String relative = relativePath(path);
        if (relative == null) throw new IOException("path_outside_tree");
        SafDocuments documents = new SafDocuments(treeUri());
        String id = documents.directory(relative, create);
        return id == null ? null : documents.uri(id);
    }

    static String safeDisplayName(String value) {
        return value == null ? "" : value;
    }

    static final class Metadata {
        private static final Pattern MIME = Pattern.compile("[a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+");
        final String id;
        final String name;
        final boolean directory;
        final int flags;

        Metadata(String id, String name, String mime, int flags) throws IOException {
            if (id == null || id.isEmpty() || name == null || name.isEmpty()
                    || mime == null || !MIME.matcher(mime).matches()) {
                throw new IOException("document_metadata_missing");
            }
            this.id = id;
            this.name = name;
            this.directory = Document.MIME_TYPE_DIR.equalsIgnoreCase(mime);
            this.flags = flags;
        }
    }

    /** Operations on the path-based IDs used by ExternalStorageProvider. */
    abstract static class Documents {
        final String root;

        Documents(String root) {
            this.root = root;
        }

        abstract Metadata query(String id) throws IOException;
        abstract boolean anyChild(String parent, BiPredicate<String, String> match) throws IOException;
        abstract String create(String parent, String mime, String name) throws IOException;
        abstract String rename(String id, String name) throws IOException;
        abstract String move(String id, String from, String to) throws IOException;
        abstract boolean remove(String id) throws IOException;
        abstract byte[] read(String id) throws IOException;
        abstract void write(String id, byte[] data) throws IOException;
        abstract long stream(File source, String id) throws IOException;
        abstract long size(String id) throws IOException;

        private static String parent(String relative) {
            int slash = relative.lastIndexOf('/');
            return slash < 0 ? "" : relative.substring(0, slash);
        }

        private static String leaf(String relative) {
            return relative.substring(relative.lastIndexOf('/') + 1);
        }

        private Metadata checkedQuery(String id) throws IOException {
            Metadata doc;
            try {
                doc = query(id);
            } catch (FileNotFoundException missing) {
                return null;
            } catch (RuntimeException error) {
                // DocumentsProvider may wrap FileNotFoundException for Binder.
                if (!(error instanceof SecurityException) && error.getCause() instanceof FileNotFoundException) {
                    return null;
                }
                // FileSystemProvider.isChildDocument embeds the IOException in
                // the message without retaining a cause. Match only that format.
                if (error instanceof IllegalArgumentException && error.getCause() == null) {
                    String prefix = "Failed to determine if " + id + " is child of " + root
                            + ": " + FileNotFoundException.class.getName();
                    String message = error.getMessage();
                    if (prefix.equals(message) || (message != null && message.startsWith(prefix + ":"))) {
                        return null; // Still requires a complete parent listing before creation.
                    }
                }
                throw new IOException("document_query_failed", error);
            }
            if (doc != null && !id.equals(doc.id)) throw new IOException("document_id_mismatch");
            return doc;
        }

        // A missing path can yield a null cursor or FileNotFoundException. Neither
        // proves absence. Find a readable ancestor and confirm the missing child
        // in its complete listing. An inaccessible tree root is always an error.
        Metadata lookup(String relative, boolean includeAliases) throws IOException {
            String id = joinDocumentId(root, relative);
            Metadata doc = checkedQuery(id);
            if (doc != null) return doc;
            String missing = relative;
            while (!missing.isEmpty()) {
                String ancestor = parent(missing);
                String parentId = joinDocumentId(root, ancestor);
                Metadata dir = checkedQuery(parentId);
                if (dir != null) {
                    if (!dir.directory) throw new IOException("not_a_directory");
                    return confirmMissing(parentId, leaf(missing), includeAliases && missing.equals(relative));
                }
                missing = ancestor;
            }
            throw new IOException("tree_query_failed");
        }

        private Metadata confirmMissing(String parent, String name, boolean includeAliases) throws IOException {
            String id = joinDocumentId(parent, name);
            // Legacy application/xml writes produced .nfo.xml and numbered
            // variants. Reuse this listing instead of 33 more failed queries.
            boolean nfo = includeAliases && name.toLowerCase(Locale.ROOT).endsWith(".nfo");
            Map<String, String> aliases = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
            if (anyChild(parent, (listedId, listedName) -> {
                if (nfo && listedName.regionMatches(true, 0, name, 0, name.length())) {
                    aliases.put(listedName, listedName);
                }
                return id.equalsIgnoreCase(listedId) || name.equalsIgnoreCase(listedName);
            })) {
                throw new IOException("document_query_inconsistent");
            }
            if (aliases.isEmpty()) return null;
            String alias = aliases.get(name + ".xml");
            for (int i = 1; alias == null && i <= 32; i++) {
                alias = aliases.get(name + " (" + i + ").xml");
            }
            return alias == null ? null : verify(joinDocumentId(parent, alias), parent, alias, false);
        }

        String delete(String relative, boolean directory) throws IOException {
            if (relative.isEmpty()) return "cannot_delete_tree_root";
            Metadata doc = lookup(relative, false);
            if (doc == null) return null;
            if (!leaf(relative).equals(doc.name)) return "document_name_mismatch";
            if (doc.directory != directory) return directory ? "not_a_directory" : "not_a_file";
            if (directory && anyChild(doc.id, (id, name) -> true)) return "directory_not_empty";
            return remove(doc.id) ? null : "delete_failed";
        }

        private Metadata verify(String id, String parent, String name, boolean directory) throws IOException {
            if (!joinDocumentId(parent, name).equals(id)) throw new IOException("document_id_mismatch");
            Metadata doc = checkedQuery(id);
            if (doc == null || !name.equals(doc.name)) throw new IOException("document_name_mismatch");
            if (doc.directory != directory) throw new IOException("document_type_mismatch");
            return doc;
        }

        // Only clean up the returned child, never a guess based on the requested
        // path. A provider can have chosen a different name on collision.
        private Metadata checkReturnedChild(String parent, String id, boolean directory) throws IOException {
            Metadata doc = checkedQuery(id);
            if (doc == null || doc.name.contains("/") || ".".equals(doc.name) || "..".equals(doc.name)
                    || !joinDocumentId(parent, doc.name).equals(id) || doc.directory != directory) {
                throw new IOException("unexpected_document");
            }
            return doc;
        }

        String transfer(String source, String target, boolean allowMove) throws IOException {
            if (source.isEmpty()) return "cannot_move_tree_root";
            if (target.isEmpty()) return "invalid_move_path";
            String from = parent(source);
            String to = parent(target);
            boolean cross = !from.equals(to);
            if (cross && !allowMove) return "cross_directory_not_supported";
            Metadata doc = lookup(source, false);
            if (doc == null) return "source_not_found";
            if (!leaf(source).equals(doc.name)) return "document_name_mismatch";
            if (source.equals(target)) return null;
            if (doc.directory && (to + "/").regionMatches(true, 0, source + "/", 0, source.length() + 1)) {
                return "invalid_move_path";
            }
            String origin = directory(from, false);
            if (origin == null) return "source_parent_not_found";
            String destination = cross ? directory(to, true) : origin;
            String name = leaf(target);
            boolean renaming = !doc.name.equals(name);
            boolean caseOnly = renaming && doc.name.equalsIgnoreCase(name);
            if (!cross && caseOnly) {
                // A case-insensitive query may resolve to the source itself.
                if (anyChild(origin, (id, child) -> !id.equals(doc.id)
                        && (child.equalsIgnoreCase(name) || id.equalsIgnoreCase(doc.id)))) return "target_exists";
            } else if (cross && renaming && lookup(target, false) != null) {
                return "target_exists";
            }

            Transfer transfer = new Transfer(origin, doc);
            try {
                String current = doc.name;
                // moveDocument retains the old basename. Stage under a unique name
                // when that intermediate path is taken or differs only in case.
                if (caseOnly || (cross && renaming && lookup(joinDocumentId(to, current), false) != null)) {
                    current = ".openaver_tmp_" + UUID.randomUUID() + ".tmp";
                    transfer.step(origin, current);
                }
                if (cross) transfer.step(destination, current);
                if (!name.equals(current)) transfer.step(destination, name);
                return null;
            } catch (Exception failure) {
                try {
                    transfer.restore(origin, doc);
                } catch (Exception restoreError) {
                    failure.addSuppressed(restoreError);
                    throw new IOException(errorText(failure) + ", restore_failed", failure);
                }
                throw failure;
            }
        }

        // A provider may return a sibling URI on failure. Never use an existing
        // sibling as a newly owned file for cleanup, writeback or rollback.
        private TreeSet<String> beforeCreate(String parent, String name) throws IOException {
            String expected = joinDocumentId(parent, name);
            if (checkedQuery(expected) != null) throw new IOException("target_exists");
            TreeSet<String> existing = new TreeSet<>(String.CASE_INSENSITIVE_ORDER);
            if (anyChild(parent, (child, display) -> {
                existing.add(child);
                return expected.equalsIgnoreCase(child) || name.equalsIgnoreCase(display);
            })) throw new IOException("target_exists");
            return existing;
        }

        // Track the returned ID even on a provider-chosen collision suffix. A
        // rollback must never operate on the requested path by assumption.
        private final class Transfer {
            String parent;
            String id;
            final boolean directory;

            Transfer(String parent, Metadata source) {
                this.parent = parent;
                id = source.id;
                directory = source.directory;
            }

            void step(String nextParent, String name) throws IOException {
                TreeSet<String> existing = beforeCreate(nextParent, name);
                boolean sameParent = parent.equals(nextParent);
                String result = sameParent ? rename(id, name) : move(id, parent, nextParent);
                if (result == null) throw new IOException(sameParent ? "rename_failed" : "move_failed");
                if (existing.contains(result)) throw new IOException("unexpected_document");
                parent = nextParent;
                id = result;
                verify(id, parent, name, directory);
            }

            void restore(String origin, Metadata source) throws IOException {
                if (id.equals(source.id)) return;
                Metadata actual = checkReturnedChild(parent, id, directory);
                if (checkedQuery(source.id) != null) throw new IOException("source_replaced");
                confirmMissing(origin, source.name, false);
                String name = actual.name;
                if (!parent.equals(origin)) {
                    // The provider's unexpected basename can also be occupied
                    // in the original directory. Never move onto that sibling.
                    if (!name.equals(source.name) && (name.equalsIgnoreCase(source.name)
                            || checkedQuery(joinDocumentId(origin, name)) != null)) {
                        name = ".openaver_tmp_" + UUID.randomUUID() + ".tmp";
                        step(parent, name);
                    }
                    step(origin, name);
                }
                if (!name.equals(source.name)) step(origin, source.name);
            }
        }

        private IOException cleanup(String parent, String id, boolean directory, Exception failure) {
            try {
                checkReturnedChild(parent, id, directory);
                if ((directory && anyChild(id, (child, name) -> true)) || !remove(id)) {
                    throw new IOException("unsafe_or_failed_delete");
                }
            } catch (Exception cleanupError) {
                failure.addSuppressed(cleanupError);
                return new IOException(errorText(failure) + ", cleanup_failed", failure);
            }
            return new IOException(errorText(failure), failure);
        }

        private String createVerified(String parent, String name, boolean directory) throws IOException {
            TreeSet<String> existing = beforeCreate(parent, name);
            String id = create(parent, directory ? Document.MIME_TYPE_DIR : mimeType(name), name);
            if (id == null) throw new IOException("document_create_failed");
            if (existing.contains(id)) throw new IOException("unexpected_document");
            try {
                return verify(id, parent, name, directory).id;
            } catch (Exception error) {
                throw cleanup(parent, id, directory, error);
            }
        }

        String downloadPart(String relative, boolean resume) throws IOException {
            String name = leaf(relative);
            if (!name.matches("\\.openaver_[0-9a-f]{32}\\.part")) {
                throw new IOException("invalid_part");
            }
            Metadata found = lookup(relative, false);
            if (resume) {
                if (found == null || found.directory || !name.equals(found.name)) {
                    throw new IOException("missing_part");
                }
                return found.id;
            }
            if (found != null) throw new IOException("target_exists");
            String parentId = directory(parent(relative), false);
            if (parentId == null) throw new IOException("directory_not_found");
            return createVerified(parentId, name, false);
        }

        String directory(String relative, boolean create) throws IOException {
            Metadata tree = lookup("", false);
            if (!tree.directory) throw new IOException("not_a_directory");
            String current = root;
            for (String segment : relative.split("/")) {
                if (segment.isEmpty()) continue;
                String id = joinDocumentId(current, segment);
                Metadata child = checkedQuery(id);
                if (child != null) {
                    if (!child.directory) throw new IOException("not_a_directory");
                    if (!segment.equals(child.name)) throw new IOException("document_name_mismatch");
                    current = id;
                } else {
                    if (!create) {
                        confirmMissing(current, segment, false);
                        return null;
                    }
                    current = createVerified(current, segment, true);
                }
            }
            return current;
        }

        void copy(File source, String relative, boolean createParents) throws IOException {
            if (lookup(relative, true) != null) throw new IOException("target_exists");
            String parent = directory(parent(relative), createParents);
            if (parent == null) throw new IOException("directory_not_found");
            String name = leaf(relative);
            long expected = Files.size(source.toPath());
            String owned = createVerified(parent, ".openaver_tmp_" + UUID.randomUUID() + ".tmp", false);
            try {
                if (stream(source, owned) != expected || size(owned) != expected
                        || Files.size(source.toPath()) != expected) throw new IOException("verify_failed");
                // SAF has no atomic no-replace flag. Recheck under LOCK and
                // reject a provider's collision suffix after the rename as well.
                if (lookup(relative, true) != null) throw new IOException("target_exists");
                TreeSet<String> existing = beforeCreate(parent, name);
                String published = rename(owned, name);
                if (published == null) throw new IOException("document_rename_failed");
                if (existing.contains(published)) throw new IOException("unexpected_document");
                owned = published;
                verify(owned, parent, name, false);
                if (size(owned) != expected) throw new IOException("verify_failed");
            } catch (Exception error) {
                throw cleanup(parent, owned, false, error);
            }
        }

        void writeBytes(String relative, byte[] data, boolean createParents) throws IOException {
            String name = leaf(relative);
            String parent = joinDocumentId(root, parent(relative));
            Metadata doc = lookup(relative, true);
            String id;
            byte[] previous = null;
            if (doc == null) {
                if (!createParents) throw new IOException("document_not_found");
                id = createVerified(directory(parent(relative), true), name, false);
            } else {
                if (doc.directory) throw new IOException("not_a_file");
                id = doc.id;
                boolean legacy = !id.equals(joinDocumentId(parent, name));
                if (!legacy && !name.equals(doc.name)) throw new IOException("document_name_mismatch");
                previous = read(id);
                if (legacy) {
                    TreeSet<String> existing = beforeCreate(parent, name);
                    id = rename(id, name);
                    if (id == null) throw new IOException("document_rename_failed");
                    if (existing.contains(id)) throw new IOException("unexpected_document");
                    try {
                        verify(id, parent, name, false);
                    } catch (Exception error) {
                        restoreAlias(doc, parent, id, previous, error);
                        throw error;
                    }
                }
            }
            try {
                writeVerified(id, data);
            } catch (Exception error) {
                if (doc == null) throw cleanup(parent, id, false, error);
                try {
                    verify(id, parent, name, false);
                    writeVerified(id, previous);
                } catch (Exception restoreError) {
                    error.addSuppressed(restoreError);
                    throw new IOException(errorText(error) + ", restore_failed", error);
                }
                if (!doc.id.equals(id)) restoreAlias(doc, parent, id, previous, error);
                throw error;
            }
        }

        private void restoreAlias(Metadata alias, String parent, String id, byte[] previous,
                                  Exception failure) throws IOException {
            try {
                if (alias.id.equals(id)) return;
                checkReturnedChild(parent, id, false);
                if (!Arrays.equals(previous, read(id)) || checkedQuery(alias.id) != null) {
                    throw new IOException("alias_changed");
                }
                confirmMissing(parent, alias.name, false);
                verify(rename(id, alias.name), parent, alias.name, false);
            } catch (Exception restoreError) {
                failure.addSuppressed(restoreError);
                throw new IOException(errorText(failure) + ", alias_restore_failed", failure);
            }
        }

        private void writeVerified(String id, byte[] data) throws IOException {
            write(id, data);
            if (!Arrays.equals(data, read(id))) throw new IOException("verify_failed");
        }
    }

    private static final class SafDocuments extends Documents {
        private final Uri tree;

        SafDocuments(Uri tree) {
            super(DocumentsContract.getTreeDocumentId(tree));
            this.tree = tree;
        }

        Uri uri(String id) {
            return DocumentsContract.buildDocumentUriUsingTree(tree, id);
        }

        private String returnedId(Uri result) throws IOException {
            if (result == null) return null;
            String id = DocumentsContract.getDocumentId(result);
            if (id == null || id.isEmpty() || !uri(id).equals(result)) {
                throw new IOException("unexpected_document_uri");
            }
            return id;
        }

        private static int count(Cursor cursor) throws IOException {
            if (cursor == null) throw new IOException("document_query_failed");
            Bundle extras = cursor.getExtras();
            if (extras != null && (extras.getBoolean(DocumentsContract.EXTRA_LOADING)
                    || extras.containsKey(DocumentsContract.EXTRA_ERROR))) {
                throw new IOException("document_query_incomplete");
            }
            int rows = cursor.getCount();
            if (rows < 0) throw new IOException("document_query_failed");
            return rows;
        }

        @Override Metadata query(String id) throws IOException {
            try (Cursor cursor = resolver().query(uri(id), new String[]{Document.COLUMN_DOCUMENT_ID,
                    Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE, Document.COLUMN_FLAGS},
                    null, null, null)) {
                if (cursor == null) return null;
                int rows = count(cursor);
                if (rows == 0) return null;
                if (rows != 1 || !cursor.moveToFirst()) throw new IOException("document_query_failed");
                return new Metadata(cursor.getString(cursor.getColumnIndexOrThrow(Document.COLUMN_DOCUMENT_ID)),
                        cursor.getString(cursor.getColumnIndexOrThrow(Document.COLUMN_DISPLAY_NAME)),
                        cursor.getString(cursor.getColumnIndexOrThrow(Document.COLUMN_MIME_TYPE)),
                        cursor.getInt(cursor.getColumnIndexOrThrow(Document.COLUMN_FLAGS)));
            }
        }

        @Override boolean anyChild(String parent, BiPredicate<String, String> match) throws IOException {
            Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent);
            try (Cursor cursor = resolver().query(children, new String[]{Document.COLUMN_DOCUMENT_ID,
                    Document.COLUMN_DISPLAY_NAME}, null, null, null)) {
                int rows = count(cursor);
                int idIndex = cursor.getColumnIndexOrThrow(Document.COLUMN_DOCUMENT_ID);
                int nameIndex = cursor.getColumnIndexOrThrow(Document.COLUMN_DISPLAY_NAME);
                for (int i = 0; i < rows; i++) {
                    if (!cursor.moveToNext()) throw new IOException("directory_check_failed");
                    String id = cursor.getString(idIndex);
                    String name = cursor.getString(nameIndex);
                    if (id == null || id.isEmpty() || name == null || name.isEmpty()) {
                        throw new IOException("directory_check_failed");
                    }
                    if (match.test(id, name)) return true;
                }
                return false;
            }
        }

        @Override String create(String parent, String mime, String name) throws IOException {
            return returnedId(DocumentsContract.createDocument(resolver(), uri(parent), mime, name));
        }

        @Override String rename(String id, String name) throws IOException {
            return returnedId(DocumentsContract.renameDocument(resolver(), uri(id), name));
        }

        @Override String move(String id, String from, String to) throws IOException {
            return returnedId(DocumentsContract.moveDocument(resolver(), uri(id), uri(from), uri(to)));
        }

        @Override boolean remove(String id) throws IOException {
            return DocumentsContract.deleteDocument(resolver(), uri(id));
        }

        @Override byte[] read(String id) throws IOException {
            return readAll(resolver().openInputStream(uri(id)));
        }

        @Override void write(String id, byte[] data) throws IOException {
            writeAll(uri(id), data);
        }

        @Override long stream(File source, String id) throws IOException {
            return streamFileToDocument(source, uri(id));
        }

        @Override long size(String id) throws IOException {
            try (ParcelFileDescriptor fd = resolver().openFileDescriptor(uri(id), "r")) {
                if (fd == null) throw new IOException("document_open_failed");
                long length = fd.getStatSize();
                if (length < 0) throw new IOException("document_size_unknown");
                return length;
            }
        }
    }

    private static long streamFileToDocument(File source, Uri document) throws IOException {
        long total = 0L;
        try (InputStream input = new FileInputStream(source);
             ParcelFileDescriptor descriptor =
                     resolver().openFileDescriptor(document, "wt")) {
            if (descriptor == null) {
                throw new IOException("document_open_failed");
            }
            try (FileOutputStream output =
                         new FileOutputStream(descriptor.getFileDescriptor())) {
                byte[] buffer = new byte[65536];
                int count;
                while ((count = input.read(buffer)) >= 0) {
                    if (count > 0) {
                        output.write(buffer, 0, count);
                        total += count;
                    }
                }
                output.flush();
                descriptor.getFileDescriptor().sync();
            }
        }
        return total;
    }

    private static void writeAll(Uri document, byte[] data) throws IOException {
        try (ParcelFileDescriptor descriptor =
                     resolver().openFileDescriptor(document, "wt")) {
            if (descriptor == null) {
                throw new IOException("document_open_failed");
            }
            try (FileOutputStream output =
                         new FileOutputStream(descriptor.getFileDescriptor())) {
                output.write(data);
                output.flush();
                descriptor.getFileDescriptor().sync();
            }
        }
    }

    private static byte[] readAll(InputStream input) throws IOException {
        if (input == null) {
            throw new IOException("document_read_failed");
        }
        try (InputStream source = input;
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int count;
            while ((count = source.read(buffer)) >= 0) {
                output.write(buffer, 0, count);
            }
            return output.toByteArray();
        }
    }

    private static String mimeType(String name) {
        String lower = name.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) {
            return "image/jpeg";
        }
        if (lower.endsWith(".png")) {
            return "image/png";
        }
        if (lower.endsWith(".webp")) {
            return "image/webp";
        }
        if (lower.endsWith(".nfo")) {
            // Do not use application/xml here: several Android document
            // providers append ".xml" to the requested display name.
            return "application/octet-stream";
        }
        if (lower.endsWith(".xml")) {
            return "application/xml";
        }
        return "application/octet-stream";
    }

    private static String trimSlashes(String value) {
        String result = value == null ? "" : value;
        while (result.startsWith("/")) {
            result = result.substring(1);
        }
        while (result.endsWith("/")) {
            result = result.substring(0, result.length() - 1);
        }
        return result;
    }

    private static String errorText(Exception error) {
        String message = error.getMessage();
        if (error.getClass() == IOException.class && message != null && !message.isEmpty()) {
            return message;
        }
        return error.getClass().getSimpleName()
                + (message == null || message.isEmpty() ? "" : ": " + message);
    }
}
