package dev.openaver.mobile;

import java.io.DataInputStream;
import java.io.EOFException;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.IOException;

/** Pure-JVM helpers for cached temp-file validation and safe download filenames. */
final class DownloadFileUtils {
    private DownloadFileUtils() {}

    static File resolveCachedFile(File cacheDir, String tempPath) {
        if (cacheDir == null || tempPath == null || tempPath.isEmpty()) {
            return null;
        }
        try {
            File canonicalCache = cacheDir.getCanonicalFile();
            File canonicalTarget = new File(tempPath).getCanonicalFile();
            String cachePrefix = canonicalCache.getPath();
            if (!cachePrefix.endsWith(File.separator)) {
                cachePrefix = cachePrefix + File.separator;
            }
            if (!canonicalTarget.getPath().startsWith(cachePrefix) || !canonicalTarget.isFile()) {
                return null;
            }
            return canonicalTarget;
        } catch (IOException | SecurityException error) {
            return null;
        }
    }

    /** Compare the exported bytes before a reset. The caller owns the copy stream. */
    static boolean matchesCopy(File source, InputStream copy) throws IOException {
        if (copy == null || source.length() == 0) {
            return false;
        }
        byte[] a = new byte[65536];
        byte[] b = new byte[a.length];
        DataInputStream saved = new DataInputStream(copy);
        try (FileInputStream expected = new FileInputStream(source)) {
            int read;
            while ((read = expected.read(a)) != -1) {
                saved.readFully(b, 0, read);
                for (int i = 0; i < read; i++) {
                    if (a[i] != b[i]) {
                        return false;
                    }
                }
            }
            return saved.read() == -1;
        } catch (EOFException truncated) {
            return false;
        }
    }

    static String sanitizeDownloadFilename(String rawFilename) {
        if (rawFilename == null) {
            return "download";
        }
        String normalized = rawFilename.replace('\0', '_').replace('\\', '/').trim();
        int slash = normalized.lastIndexOf('/');
        String base = slash >= 0 ? normalized.substring(slash + 1) : normalized;
        StringBuilder clean = new StringBuilder(base.length());
        for (int i = 0; i < base.length(); i++) {
            char ch = base.charAt(i);
            if (ch > 0x1F && ch != 0x7F && ch != '/' && ch != '\\') {
                clean.append(ch);
            }
        }
        String result = clean.toString().trim();
        if (result.isEmpty() || ".".equals(result) || "..".equals(result)) {
            return "download";
        }
        return result;
    }
}
