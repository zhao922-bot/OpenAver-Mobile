package dev.openaver.mobile;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.UriPermission;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.DocumentsContract;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;

/**
 * Writes files below a user-granted Storage Access Framework tree.
 *
 * Android 10 grants legacy reads from a removable SD card but still rejects
 * arbitrary writes outside a SAF tree. Python uses this bridge only after a
 * direct filesystem write fails.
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
            } catch (Exception ignored) {
                return false;
            }
        }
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
        synchronized (LOCK) {
            try {
                String relative = relativePath(path);
                if (relative == null) {
                    return "path_outside_tree";
                }
                if (relative.isEmpty()) {
                    return "cannot_delete_tree_root";
                }
                Uri document = findDocument(path);
                if (document == null) {
                    return null;
                }
                if (isDirectory(document)) {
                    Boolean empty = isDirectoryEmpty(treeUri(), document);
                    if (empty == null) {
                        return "directory_check_failed";
                    }
                    if (!empty) {
                        return "directory_not_empty";
                    }
                }
                return DocumentsContract.deleteDocument(resolver(), document)
                        ? null : "delete_failed";
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    public static String deleteEmptyDirectory(String path) {
        synchronized (LOCK) {
            try {
                String relative = relativePath(path);
                if (relative == null) {
                    return "path_outside_tree";
                }
                if (relative.isEmpty()) {
                    return "cannot_delete_tree_root";
                }
                Uri document = findDocument(path);
                if (document == null) {
                    return null;
                }
                if (!isDirectory(document)) {
                    return "not_a_directory";
                }
                Boolean empty = isDirectoryEmpty(treeUri(), document);
                if (empty == null) {
                    return "directory_check_failed";
                }
                if (!empty) {
                    return "directory_not_empty";
                }
                return DocumentsContract.deleteDocument(resolver(), document)
                        ? null : "delete_failed";
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    public static String rename(String sourcePath, String targetPath) {
        synchronized (LOCK) {
            try {
                String sourceRelative = relativePath(sourcePath);
                String targetRelative = relativePath(targetPath);
                if (sourceRelative == null || targetRelative == null) {
                    return "path_outside_tree";
                }
                if (sourceRelative.isEmpty()) {
                    return "cannot_move_tree_root";
                }
                File source = new File(sourcePath);
                File target = new File(targetPath);
                String sourceParent = source.getParentFile() == null
                        ? null : source.getParentFile().getAbsolutePath();
                String targetParent = target.getParentFile() == null
                        ? null : target.getParentFile().getAbsolutePath();
                if (sourceParent == null || !sourceParent.equals(targetParent)) {
                    return "cross_directory_not_supported";
                }
                Uri sourceDoc = findDocument(sourcePath);
                if (sourceDoc == null) {
                    return "source_not_found";
                }
                String sourceName = expectedName(sourcePath);
                String targetName = expectedName(targetPath);
                if (sourceName.equals(targetName)) {
                    return null;
                }
                if (sourceName.equalsIgnoreCase(targetName)) {
                    return renameCaseOnly(sourceDoc, sourceName, targetName);
                }
                if (findDocument(targetPath) != null) {
                    return "target_exists";
                }
                Uri renamed = DocumentsContract.renameDocument(
                        resolver(), sourceDoc, targetName
                );
                if (renamed == null) {
                    return "rename_failed";
                }
                // MediaProvider can keep stale child listings and display names
                // briefly after a successful rename. A non-null URI is the
                // DocumentsContract success contract; the caller rescans after
                // the transaction instead of retrying an already-completed move.
                return null;
            } catch (Exception error) {
                return errorText(error);
            }
        }
    }

    public static String move(String sourcePath, String targetPath) {
        synchronized (LOCK) {
            try {
                String sourceRelative = relativePath(sourcePath);
                String targetRelative = relativePath(targetPath);
                if (sourceRelative == null || targetRelative == null) {
                    return "path_outside_tree";
                }
                if (sourceRelative.isEmpty()) {
                    return "cannot_move_tree_root";
                }
                Uri sourceDoc = findDocument(sourcePath);
                if (sourceDoc == null) {
                    return "source_not_found";
                }
                File source = new File(sourcePath);
                File target = new File(targetPath);
                File sourceParent = source.getParentFile();
                File targetParent = target.getParentFile();
                if (sourceParent == null || targetParent == null) {
                    return "invalid_move_path";
                }
                Uri sourceParentDoc = resolveDirectory(
                        sourceParent.getAbsolutePath(), false
                );
                Uri targetParentDoc = resolveDirectory(
                        targetParent.getAbsolutePath(), true
                );
                if (sourceParentDoc == null) {
                    return "source_parent_not_found";
                }
                if (targetParentDoc == null) {
                    return "target_parent_not_found";
                }
                String targetName = expectedName(targetPath);
                String sourceName = expectedName(sourcePath);
                if (sourceParentDoc.equals(targetParentDoc)) {
                    if (targetName.equals(sourceName)) {
                        return null;
                    }
                    if (sourceName.equalsIgnoreCase(targetName)) {
                        return renameCaseOnly(sourceDoc, sourceName, targetName);
                    }
                    if (findDocument(targetPath) != null) {
                        return "target_exists";
                    }
                    Uri renamed = DocumentsContract.renameDocument(
                            resolver(), sourceDoc, targetName
                    );
                    return renamed == null ? "move_failed" : null;
                }
                if (findDocument(targetPath) != null) {
                    return "target_exists";
                }
                Uri moved = DocumentsContract.moveDocument(
                        resolver(),
                        sourceDoc,
                        sourceParentDoc,
                        targetParentDoc
                );
                if (moved == null) {
                    return "move_failed";
                }
                if (!targetName.isEmpty()) {
                    String actualName = displayName(moved);
                    if ((actualName.isEmpty() && !targetName.equals(sourceName))
                            || (!actualName.isEmpty() && !targetName.equals(actualName))) {
                        Uri renamed = null;
                        Exception renameError = null;
                        try {
                            renamed = DocumentsContract.renameDocument(resolver(), moved, targetName);
                        } catch (Exception error) {
                            renameError = error;
                        }
                        if (renamed == null) {
                            try {
                                DocumentsContract.moveDocument(
                                        resolver(), moved, targetParentDoc, sourceParentDoc
                                );
                            } catch (Exception ignored) {
                                // Best-effort rollback so the document is not stranded.
                            }
                            return renameError != null ? errorText(renameError) : "move_failed";
                        }
                        moved = renamed;
                    }
                }
                return moved == null ? "move_failed" : null;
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
            Uri existing = null;
            boolean created = false;
            try {
                if (sourcePath == null || sourcePath.isEmpty()) {
                    return "source_not_found";
                }
                File source = new File(sourcePath);
                if (!source.isFile()) {
                    return "source_not_found";
                }
                existing = findExistingDocument(destinationPath);
                if (existing == null) {
                    if (!createParents) {
                        return "document_not_found";
                    }
                    existing = createDocument(destinationPath);
                    created = true;
                    if (existing == null) {
                        return "document_create_failed";
                    }
                }
                long expectedLength = source.length();
                long totalWritten = streamFileToDocument(source, existing);
                if (totalWritten != expectedLength) {
                    if (created) {
                        DocumentsContract.deleteDocument(resolver(), existing);
                    }
                    return "verify_failed";
                }
                return null;
            } catch (Exception error) {
                if (existing != null && created) {
                    try {
                        DocumentsContract.deleteDocument(resolver(), existing);
                    } catch (Exception ignored) {
                        // Preserve the primary write error.
                    }
                }
                return errorText(error);
            }
        }
    }

    public static String writeBytes(String path, byte[] data, boolean createParents) {
        synchronized (LOCK) {
            Uri existing = null;
            byte[] previous = null;
            boolean created = false;
            try {
                existing = findExistingDocument(path);
                if (existing != null) {
                    // Some Android document providers append ".xml" when an
                    // NFO is created as application/xml. Reuse and rename that
                    // legacy document instead of creating a numbered duplicate.
                    if (isNfoPath(path) && !expectedName(path).equals(displayName(existing))) {
                        Uri renamed = DocumentsContract.renameDocument(
                                resolver(), existing, expectedName(path)
                        );
                        if (renamed == null) {
                            return "document_rename_failed";
                        }
                        existing = renamed;
                    }
                    previous = readAll(resolver().openInputStream(existing));
                } else {
                    if (!createParents) {
                        return "document_not_found";
                    }
                    existing = createDocument(path);
                    created = true;
                    if (existing == null) {
                        return "document_create_failed";
                    }
                }

                writeAll(existing, data);
                byte[] actual = readAll(resolver().openInputStream(existing));
                if (!Arrays.equals(data, actual)) {
                    if (created) {
                        DocumentsContract.deleteDocument(resolver(), existing);
                    } else if (previous != null) {
                        writeAll(existing, previous);
                    }
                    return "verify_failed";
                }
                return null;
            } catch (Exception error) {
                if (existing != null) {
                    try {
                        if (created) {
                            DocumentsContract.deleteDocument(resolver(), existing);
                        } else if (previous != null) {
                            writeAll(existing, previous);
                        }
                    } catch (Exception ignored) {
                        // The original write error is the useful diagnostic.
                    }
                }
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
        String normalized = new File(absolutePath).getAbsolutePath().replace('\\', '/');
        return relativePathForTreeId(treeId, normalized);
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

    private static Uri findDocument(String path) {
        return findDocument(treeUri(), path);
    }

    private static Uri findDocument(Uri tree, String path) {
        String relative = relativePath(tree, path);
        if (relative == null) {
            return null;
        }
        String treeId = DocumentsContract.getTreeDocumentId(tree);
        String docId = relative.isEmpty() ? treeId : joinDocumentId(treeId, relative);
        Uri candidate = DocumentsContract.buildDocumentUriUsingTree(tree, docId);
        return documentExists(candidate) ? candidate : null;
    }

    private static Uri findExistingDocument(String path) {
        Uri exact = findDocument(path);
        if (exact != null || !isNfoPath(path)) {
            return exact;
        }

        // Older builds passed application/xml to DocumentsContract, causing
        // providers to save "movie.nfo.xml" (and later "movie.nfo (1).xml").
        // Find the first legacy variant so the next write can rename it.
        Uri legacy = findDocument(path + ".xml");
        if (legacy != null) {
            return legacy;
        }
        for (int i = 1; i <= 32; i++) {
            legacy = findDocument(path + " (" + i + ").xml");
            if (legacy != null) {
                return legacy;
            }
        }
        return null;
    }

    private static boolean isNfoPath(String path) {
        return path != null && path.toLowerCase().endsWith(".nfo");
    }

    private static String expectedName(String path) {
        File file = new File(path);
        return file.getName();
    }

    static String safeDisplayName(String value) {
        return value == null ? "" : value;
    }

    private static String displayName(Uri document) {
        try (Cursor cursor = resolver().query(
                document,
                new String[]{DocumentsContract.Document.COLUMN_DISPLAY_NAME},
                null, null, null
        )) {
            if (cursor != null && cursor.moveToFirst()) {
                return safeDisplayName(cursor.getString(0));
            }
        } catch (Exception ignored) {
            // Fall through to the path-derived name.
        }
        return "";
    }

    private static String renameCaseOnly(Uri sourceDoc, String sourceName, String targetName) {
        String tempName = ".openaver_tmp_"
                + UUID.randomUUID().toString().replace("-", "").substring(0, 8)
                + "_" + targetName;
        Uri tempDoc;
        try {
            tempDoc = DocumentsContract.renameDocument(resolver(), sourceDoc, tempName);
        } catch (Exception error) {
            return errorText(error);
        }
        if (tempDoc == null) {
            return "rename_failed";
        }
        Uri renamed = null;
        Exception secondError = null;
        try {
            renamed = DocumentsContract.renameDocument(resolver(), tempDoc, targetName);
        } catch (Exception error) {
            secondError = error;
        }
        if (renamed == null) {
            try {
                DocumentsContract.renameDocument(resolver(), tempDoc, sourceName);
            } catch (Exception ignored) {
                // Best-effort rollback back to the original case.
            }
            return secondError != null ? errorText(secondError) : "rename_failed";
        }
        return null;
    }

    private static boolean isDirectory(Uri document) {
        try (Cursor cursor = resolver().query(
                document,
                new String[]{DocumentsContract.Document.COLUMN_MIME_TYPE},
                null, null, null
        )) {
            if (cursor != null && cursor.moveToFirst()) {
                return DocumentsContract.Document.MIME_TYPE_DIR.equals(cursor.getString(0));
            }
        } catch (Exception ignored) {
            // Treat unreadable mime type conservatively.
        }
        return false;
    }

    private static Boolean isDirectoryEmpty(Uri tree, Uri directory) {
        if (tree == null || directory == null) {
            return null;
        }
        Uri childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(
                tree, documentId(directory)
        );
        try (Cursor cursor = resolver().query(
                childrenUri,
                new String[]{DocumentsContract.Document.COLUMN_DOCUMENT_ID},
                null, null, null
        )) {
            if (cursor == null) {
                return null;
            }
            return !cursor.moveToFirst();
        } catch (Exception ignored) {
            return null;
        }
    }

    private static Uri resolveDirectory(String path, boolean create) throws IOException {
        Uri tree = treeUri();
        String relative = relativePath(path);
        if (tree == null || relative == null) {
            throw new IOException("path_outside_tree");
        }
        String treeId = DocumentsContract.getTreeDocumentId(tree);
        Uri current = DocumentsContract.buildDocumentUriUsingTree(tree, treeId);
        if (relative.isEmpty()) {
            return current;
        }
        String[] segments = relative.split("/");
        for (String segment : segments) {
            if (segment.isEmpty()) {
                continue;
            }
            String childId = joinDocumentId(documentId(current), segment);
            Uri child = DocumentsContract.buildDocumentUriUsingTree(tree, childId);
            if (documentExists(child)) {
                current = child;
            } else if (create) {
                current = DocumentsContract.createDocument(
                        resolver(), current,
                        DocumentsContract.Document.MIME_TYPE_DIR,
                        segment
                );
                if (current == null) {
                    throw new IOException("directory_create_failed: " + segment);
                }
            } else {
                return null;
            }
        }
        return current;
    }

    private static Uri createDocument(String path) throws IOException {
        String relative = relativePath(path);
        if (relative == null || relative.isEmpty()) {
            return null;
        }
        int slash = relative.lastIndexOf('/');
        String parentPath = slash < 0 ? "" : relative.substring(0, slash);
        String name = slash < 0 ? relative : relative.substring(slash + 1);
        Uri tree = treeUri();
        String parentId = DocumentsContract.getTreeDocumentId(tree);
        if (!parentPath.isEmpty()) {
            parentId = joinDocumentId(parentId, parentPath);
        }
        Uri parent = resolveDirectoryById(tree, parentId, true);
        return DocumentsContract.createDocument(
                resolver(), parent, mimeType(name), name
        );
    }

    private static Uri resolveDirectoryById(Uri tree, String documentId, boolean create)
            throws IOException {
        String rootId = DocumentsContract.getTreeDocumentId(tree);
        Uri current = DocumentsContract.buildDocumentUriUsingTree(tree, rootId);
        if (documentId.equals(rootId)) {
            return current;
        }
        if (!documentId.startsWith(rootId)) {
            throw new IOException("path_outside_tree");
        }
        String suffix = documentId.substring(rootId.length());
        for (String segment : suffix.split("/")) {
            if (segment.isEmpty()) {
                continue;
            }
            String childId = joinDocumentId(DocumentsContract.getDocumentId(current), segment);
            Uri child = DocumentsContract.buildDocumentUriUsingTree(tree, childId);
            if (documentExists(child)) {
                current = child;
            } else if (create) {
                current = DocumentsContract.createDocument(
                        resolver(), current,
                        DocumentsContract.Document.MIME_TYPE_DIR,
                        segment
                );
                if (current == null) {
                    throw new IOException("directory_create_failed: " + segment);
                }
            } else {
                throw new IOException("directory_not_found: " + segment);
            }
        }
        return current;
    }

    private static boolean documentExists(Uri document) {
        try (Cursor cursor = resolver().query(
                document,
                new String[]{DocumentsContract.Document.COLUMN_DOCUMENT_ID},
                null, null, null
        )) {
            return cursor != null && cursor.moveToFirst();
        } catch (Exception ignored) {
            return false;
        }
    }

    private static String documentId(Uri document) {
        try (Cursor cursor = resolver().query(
                document,
                new String[]{DocumentsContract.Document.COLUMN_DOCUMENT_ID},
                null, null, null
        )) {
            if (cursor != null && cursor.moveToFirst()) {
                return cursor.getString(0);
            }
        } catch (Exception ignored) {
            // Fall through to DocumentsContract's URI identity.
        }
        return DocumentsContract.getDocumentId(document);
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
        String lower = name.toLowerCase();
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
        return error.getClass().getSimpleName()
                + (message == null || message.isEmpty() ? "" : ": " + message);
    }
}
