package dev.openaver.mobile;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public final class MobileShellUrlPermissionPolicyTest {
    @Test
    public void externalIntentsAcceptAbsoluteHttpAndHttps() {
        assertTrue(MobileSecurityPolicy.isAllowedExternalUrl("http://example.test:8080/video"));
        assertTrue(MobileSecurityPolicy.isAllowedExternalUrl(" HTTPS://example.test/watch?q=a%20b#item "));
        for (String url : new String[]{null, "", "/video", "https:video", "https://", "tel:123",
                "content://example.test/item", "file:///video", "demo://example.test/watch",
                "https://example.test:70000/", "https://example.test/\n"}) {
            assertFalse(String.valueOf(url), MobileSecurityPolicy.isAllowedExternalUrl(url));
        }
    }

    @Test
    public void siteOriginsMatchOnlyTheirOwnConfiguredHttpsHosts() {
        String[][] origins = {
                {"javlibrary", "www.javlibrary.com"},
                {"fc-javten", "javten.com"}, {"fc-javten", "www.javten.com"},
                {"jable", "jable.tv"}, {"jable", "www.jable.tv"}
        };
        for (String[] entry : origins) {
            String key = entry[0];
            String host = entry[1];
            assertTrue(MobileSecurityPolicy.isAllowedSiteUrl(key, "https://" + host + "/"));
            assertTrue(MobileSecurityPolicy.isAllowedSiteUrl(key, "HTTPS://" + host + ":443/item?p=1"));
            for (String url : new String[]{"http://" + host, "https://" + host + ":8443",
                    "https://user@" + host, "https://example.test/", "https://127.0.0.1/",
                    "https://[::1]/", "https://" + host + "/\t"}) {
                assertFalse(url, MobileSecurityPolicy.isAllowedSiteUrl(key, url));
            }
        }
        assertFalse(MobileSecurityPolicy.isAllowedSiteUrl("jable", "https://www.javlibrary.com/"));
        assertFalse(MobileSecurityPolicy.isAllowedSiteUrl("unknown", "https://jable.tv/"));
        assertFalse(MobileSecurityPolicy.isAllowedSiteUrl(null, "https://example.test/"));
    }

    @Test
    public void localAndMalformedTargetsAreBlockedWithoutNetworkLookup() {
        for (String url : new String[]{null, "https://", "http://localhost./", "http://127.0.0.1/",
                "http://[::1]/", "http://0.0.0.0/", "about:blank"}) {
            assertTrue(String.valueOf(url), MobileSecurityPolicy.isBlockedLocalTarget(url));
        }
        assertFalse(MobileSecurityPolicy.isBlockedLocalTarget("https://example.test/"));
    }

    @Test
    public void storageRequestDistinguishesFirstRetryableAndPermanentDenials() {
        assertFalse(denied(false, false, false, false, false));
        assertFalse(denied(false, false, true, true, true));
        assertFalse(denied(true, false, true, false, true));
        assertFalse(denied(false, true, true, true, false));
        assertTrue(denied(false, false, true, false, false));
        assertTrue(denied(false, true, true, false, false));
        assertTrue(denied(true, false, true, false, false));
        assertTrue(denied(false, false, true, true, false));
        assertFalse(denied(true, true, true, false, false));
    }

    private static boolean denied(boolean read, boolean write, boolean requested,
                                  boolean explainRead, boolean explainWrite) {
        return MobileSecurityPolicy.isLegacyStoragePermanentlyDenied(
                read, write, requested, explainRead, explainWrite);
    }
}
