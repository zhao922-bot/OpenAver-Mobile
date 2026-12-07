package dev.openaver.mobile;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;

/** Pure-JVM URL/origin and legacy-permission policy helpers for unit testing. */
final class MobileSecurityPolicy {
    private MobileSecurityPolicy() {}

    static boolean isAllowedSiteUrl(String cacheKey, String rawUrl) {
        URI uri = parseWebUrl(rawUrl);
        if (uri == null || cacheKey == null || !"https".equalsIgnoreCase(uri.getScheme())) {
            return false;
        }
        if (uri.getRawUserInfo() != null) {
            return false;
        }
        int port = uri.getPort();
        if (port != -1 && port != 443) {
            return false;
        }
        String lowerHost = uri.getHost().toLowerCase(Locale.ROOT);
        switch (cacheKey) {
            case "javlibrary":
                return "www.javlibrary.com".equals(lowerHost);
            case "fc-javten":
                return "javten.com".equals(lowerHost) || "www.javten.com".equals(lowerHost);
            case "jable":
                return "jable.tv".equals(lowerHost) || "www.jable.tv".equals(lowerHost);
            default:
                return false;
        }
    }

    static boolean isBlockedLocalTarget(String rawUrl) {
        URI uri = parseWebUrl(rawUrl);
        if (uri == null) {
            return true;
        }
        String lowerHost = uri.getHost().toLowerCase(Locale.ROOT);
        if (lowerHost.endsWith(".")) {
            lowerHost = lowerHost.substring(0, lowerHost.length() - 1);
        }
        if (lowerHost.startsWith("[") && lowerHost.endsWith("]")) {
            lowerHost = lowerHost.substring(1, lowerHost.length() - 1);
        }
        return "localhost".equals(lowerHost)
                || "127.0.0.1".equals(lowerHost)
                || lowerHost.startsWith("127.")
                || "::1".equals(lowerHost)
                || "0:0:0:0:0:0:0:1".equals(lowerHost)
                || "0.0.0.0".equals(lowerHost)
                || "::".equals(lowerHost)
                || "::ffff:127.0.0.1".equals(lowerHost);
    }

    static boolean isAllowedExternalUrl(String rawUrl) {
        return parseWebUrl(rawUrl) != null;
    }

    private static URI parseWebUrl(String rawUrl) {
        if (rawUrl == null || hasControlOrBackslash(rawUrl)) {
            return null;
        }
        try {
            URI uri = new URI(rawUrl.trim());
            if (!("http".equalsIgnoreCase(uri.getScheme()) || "https".equalsIgnoreCase(uri.getScheme()))
                    || uri.getHost() == null || uri.getPort() > 65535
                    || uri.getRawAuthority().endsWith(":")) {
                return null;
            }
            return uri;
        } catch (URISyntaxException error) {
            return null;
        }
    }

    static boolean isLegacyStoragePermanentlyDenied(
            boolean readGranted,
            boolean writeGranted,
            boolean previouslyRequested,
            boolean showReadRationale,
            boolean showWriteRationale
    ) {
        if ((readGranted && writeGranted) || !previouslyRequested) {
            return false;
        }
        return (!readGranted && !showReadRationale) || (!writeGranted && !showWriteRationale);
    }

    private static boolean hasControlOrBackslash(String value) {
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            if (ch <= 0x1F || ch == 0x7F || ch == '\\') {
                return true;
            }
        }
        return false;
    }
}
