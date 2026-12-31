package dev.openaver.mobile;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.content.MutableContextWrapper;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;
import org.json.JSONTokener;

import java.net.URI;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Android WebView-backed implementation of the desktop CF transport.
 *
 * <p>The Python server already exposes the same CF handoff protocol used by
 * the desktop shell.  This class is the Android shell side: it keeps a
 * cookie-bearing WebView per site, lets the user solve a challenge in a
 * visible overlay, and executes same-origin fetches for the Python scraper.</p>
 */
public final class AndroidCfTransport {
    public static final String SITE_JAVLIBRARY = "javlibrary";
    public static final String SITE_FC2_JAVTEN = "fc-javten";
    public static final String SITE_JABLE = "jable";

    private static final long PAGE_TIMEOUT_MS = 45_000L;
    private static final long FETCH_TIMEOUT_MS = 60_000L;
    private static final long READY_TIMEOUT_MS = 10_000L;
    private static final long SITE_CREATE_TIMEOUT_MS = 10_000L;
    private static final List<String> KNOWN_SITES = Arrays.asList(
            SITE_JAVLIBRARY, SITE_FC2_JAVTEN, SITE_JABLE
    );

    private final Context appContext;
    private final MutableContextWrapper webViewContext;
    private Activity activity;
    private FrameLayout root;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Map<String, SiteView> sites = new ConcurrentHashMap<>();
    private final Object siteCreateLock = new Object();
    // A view belongs to its creation request until a waiting caller adopts it
    // into sites. Timeout, interruption and shutdown can each relinquish it.
    private static final class Creation {
        final CompletableFuture<SiteView> result = new CompletableFuture<>();
        SiteView unclaimed;
        int waiters;
    }

    private final Map<String, Creation> pendingCreates = new HashMap<>();
    private volatile boolean closed;

    private FrameLayout overlay;
    private FrameLayout webHost;
    private TextView statusText;
    private volatile SiteView activeSite;

    public AndroidCfTransport(Activity activity, FrameLayout root) {
        this.appContext = activity.getApplicationContext();
        this.webViewContext = new MutableContextWrapper(activity);
        this.activity = activity;
        this.root = root;
        createOverlay();
    }

    /**
     * Reattach the Cloudflare solve overlay onto the currently visible host
     * Activity (MainActivity or OpenAverFlutterActivity) without rebuilding
     * underlying site WebViews.
     */
    public void setHost(Activity newActivity, FrameLayout newRoot) {
        if (newActivity == null || newRoot == null) {
            return;
        }
        Runnable attach = () -> {
            if (closed) {
                return;
            }
            this.activity = newActivity;
            this.root = newRoot;
            this.webViewContext.setBaseContext(newActivity);
            if (overlay == null) {
                createOverlay();
                return;
            }
            if (overlay.getParent() == newRoot) {
                if (overlay.getVisibility() == View.VISIBLE) {
                    overlay.bringToFront();
                    overlay.requestApplyInsets();
                }
                return;
            }
            if (overlay.getParent() instanceof ViewGroup) {
                ((ViewGroup) overlay.getParent()).removeView(overlay);
            }
            newRoot.addView(overlay, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT
            ));
            overlay.requestApplyInsets();
            if (overlay.getVisibility() == View.VISIBLE) {
                overlay.bringToFront();
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            attach.run();
        } else {
            mainHandler.post(attach);
        }
    }

    public void detachHost(Activity host) {
        if (host == null) {
            return;
        }
        Runnable detach = () -> {
            if (this.activity != host) {
                return;
            }
            if (overlay != null && overlay.getParent() instanceof ViewGroup) {
                ((ViewGroup) overlay.getParent()).removeView(overlay);
            }
            this.activity = null;
            this.root = null;
            this.webViewContext.setBaseContext(appContext);
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            detach.run();
        } else {
            mainHandler.post(detach);
        }
    }

    public boolean isOverlayVisible() {
        return !closed && overlay != null && overlay.getVisibility() == View.VISIBLE;
    }

    public void hideOverlay() {
        mainHandler.post(this::cancelVerification);
    }

    private void cancelVerification() {
        SiteView site = activeSite;
        activeSite = null;
        hideOverlayNow();
        if (site != null) {
            site.close("Verification closed");
        }
    }

    boolean hasWebViews() {
        return !sites.isEmpty();
    }

    public void onPause() {
        Runnable pauseTask = () -> {
            for (SiteView site : sites.values()) {
                if (!site.isDestroyed()) {
                    site.webView.onPause();
                }
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            pauseTask.run();
        } else {
            mainHandler.post(pauseTask);
        }
    }

    public void onResume() {
        Runnable resumeTask = () -> {
            for (SiteView site : sites.values()) {
                if (!site.isDestroyed()) {
                    site.webView.onResume();
                }
            }
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            resumeTask.run();
        } else {
            mainHandler.post(resumeTask);
        }
    }

    public void destroy() {
        List<SiteView> owned;
        synchronized (siteCreateLock) {
            if (closed) {
                return;
            }
            closed = true;
            owned = new ArrayList<>(sites.values());
            for (Creation creation : pendingCreates.values()) {
                creation.result.completeExceptionally(new TransportException("CF transport destroyed"));
                if (creation.unclaimed != null) {
                    owned.add(creation.unclaimed);
                }
            }
            pendingCreates.clear();
        }
        for (SiteView site : owned) {
            site.close("CF transport destroyed");
        }
        Runnable detach = () -> {
            hideOverlayNow();
            if (overlay.getParent() instanceof ViewGroup) {
                ((ViewGroup) overlay.getParent()).removeView(overlay);
            }
            activity = null;
            root = null;
            webViewContext.setBaseContext(appContext);
        };
        if (Looper.myLooper() == Looper.getMainLooper()) {
            detach.run();
        } else {
            mainHandler.post(detach);
        }
    }

    // WebView callbacks and queued disposal both run on the UI thread.
    private void destroySite(SiteView site, boolean rendererGone) {
        if (site.viewDisposed) {
            return;
        }
        site.viewDisposed = true;
        ViewGroup parent = site.webView.getParent() instanceof ViewGroup
                ? (ViewGroup) site.webView.getParent()
                : null;
        if (parent != null) {
            parent.removeView(site.webView);
        }
        if (!rendererGone) {
            site.webView.removeJavascriptInterface("OpenAverNative");
            site.webView.stopLoading();
            site.webView.setWebChromeClient(null);
            site.webView.setWebViewClient(null);
        }
        site.webView.destroy();
        if (site == activeSite) {
            activeSite = null;
            hideOverlayNow();
        }
    }

    // Called on the CF agent thread. Let WebView persist only what the site
    // permits. No cookie contents leave its cookie store.
    private void persistSession(SiteView site, boolean verified) {
        if (site.isDestroyed() || site.httpStatus >= 400 || Looper.myLooper() == Looper.getMainLooper()) {
            return;
        }
        long now = System.nanoTime();
        if (!verified && site.lastFlush != 0 && now - site.lastFlush < TimeUnit.MINUTES.toNanos(1)) {
            return;
        }
        try {
            CookieManager.getInstance().flush();
            site.lastFlush = now;
        } catch (RuntimeException ignored) {
            // A storage failure should not invalidate an already usable page.
        }
    }

    boolean checkSite(String origin, String cacheKey) throws TransportException {
        requireAllowedUrl(cacheKey, origin);
        SiteView site = requireSite(cacheKey);
        requireIdle(site);
        long generation = site.load(origin);
        site.awaitPage(generation, PAGE_TIMEOUT_MS);
        boolean ready = evaluateReady(site);
        if (site.challengeDocument) {
            throw new ChallengeRequiredException("Cloudflare verification is required");
        }
        if (site.httpStatus >= 400) {
            throw new TransportException("HTTP " + site.httpStatus);
        }
        if (!ready || site.isDestroyed() || generation != site.generation) {
            throw new TransportException("Verification load failed");
        }
        persistSession(site, true);
        return true;
    }

    void cancelSolve(String cacheKey) {
        SiteView site = sites.get(cacheKey);
        if (site == null) return;
        long generation = site.generation;
        mainHandler.post(() -> {
            if (activeSite == site && generation == site.generation) {
                cancelVerification();
            }
        });
    }

    private void requireIdle(SiteView site) throws ChallengeRequiredException {
        if (activeSite == site) {
            throw new ChallengeRequiredException("Verification already in progress");
        }
    }

    public void beginSolve(String originUrl, String cacheKey) throws TransportException {
        requireAllowedUrl(cacheKey, originUrl);
        SiteView site = requireSite(cacheKey);
        if (activeSite == site) return;
        if (activeSite != null) throw new TransportException("Another verification is active");
        mainHandler.post(() -> {
            if (site.isDestroyed()) {
                return;
            }
            if (SITE_JAVLIBRARY.equals(cacheKey)) {
                CookieManager.getInstance().setCookie("https://www.javlibrary.com/", "over18=18; path=/");
            }
            showSite(site);
            statusText.setText("请在下方完成 Cloudflare 验证");
        });
        // Invalidate the old document synchronously. load() queues navigation
        // after the UI work above. A fast poll cannot accept yesterday's page.
        if (!site.challengeDocument || !originUrl.equals(site.currentUrl())) {
            site.load(originUrl);
        }
    }

    boolean readyForJob(String cacheKey) throws TransportException {
        SiteView site = sites.get(cacheKey);
        if (site == null || site.isDestroyed()) {
            throw new TransportException("Verification closed");
        }
        boolean ready = isReady(cacheKey);
        synchronized (site.lock) {
            if (site.isDestroyed()) {
                throw new TransportException("Verification closed");
            }
            if (site.error != null || site.denied != 0) {
                String reason = site.denied != 0 ? "HTTP " + site.denied : "Verification load failed";
                site.close(reason);
                throw new TransportException(reason);
            }
        }
        if (ready) {
            persistSession(site, true);
        }
        return ready;
    }

    public boolean isReady(String cacheKey) {
        SiteView site = sites.get(cacheKey);
        if (site == null || site.isDestroyed()) {
            return false;
        }
        long generation = site.generation;
        boolean ready = evaluateReady(site) && generation == site.generation;
        if (ready) {
            if (SITE_JABLE.equals(cacheKey) && site == activeSite) {
                synchronized (site.lock) {
                    if (generation == site.generation) site.freshUrl = site.currentUrl;
                }
            }
            mainHandler.post(() -> {
                if (site == activeSite && generation == site.generation) {
                    activeSite = null;
                    hideOverlayNow();
                }
            });
        }
        return ready;
    }

    public String fetch(String url, String cacheKey) throws TransportException {
        requireAllowedUrl(cacheKey, url);
        SiteView site = requireSite(cacheKey);
        requireIdle(site);
        if (SITE_JAVLIBRARY.equals(cacheKey)) {
            primeJavLibraryCookie(site);
        }
        ensurePageForUrl(site, url);
        if (SITE_JABLE.equals(cacheKey) && site.consumeFreshDocument(url)) {
            // The initial navigation or user verification already fetched this
            // exact detail. Use it once, never a previous movie's DOM.
            JSONObject document = site.evaluateJson(
                    "(function(){return {url:location.href,title:document.title||''," +
                    "html:document.documentElement?document.documentElement.outerHTML:''};})()", 5_000L);
            if (document == null || !site.checkDocument(document.optString("url", ""))
                    || !url.equals(document.optString("url", ""))) {
                throw new TransportException("Unexpected WebView document");
            }
            String html = document.optString("html", "");
            if (site.challengeHeader || isChallengeHtml(html) || isChallengeTitle(document.optString("title", ""))) {
                site.challengeDocument = true;
                throw new ChallengeRequiredException("Cloudflare verification is required");
            }
            if (isAccessFailure(site.httpStatus)) {
                throw new TransportException("HTTP " + site.httpStatus);
            }
            if (site.httpStatus == 404) {
                return "<title>404</title>";
            }
            if (html.isEmpty()) {
                throw new TransportException("Empty WebView document");
            }
            persistSession(site, false);
            return html;
        }
        if (!evaluateReady(site)) {
            if (site.isDestroyed()) {
                throw new TransportException("CF WebView was closed");
            }
            if (site.challengeDocument) {
                throw new ChallengeRequiredException("Cloudflare verification is not complete");
            }
            if (site.denied != 0) throw new TransportException("HTTP " + site.denied);
            throw new TransportException("Verification load failed");
        }
        if (SITE_JAVLIBRARY.equals(cacheKey)) {
            setJavLibraryCookie(site);
        }
        String html = fetchHtml(site, url);
        persistSession(site, false);
        return html;
    }

    public String navigateAndSettle(String url, String cacheKey) throws TransportException {
        requireAllowedUrl(cacheKey, url);
        SiteView site = requireSite(cacheKey);
        requireIdle(site);
        long generation = site.load(url);
        site.awaitPage(generation, PAGE_TIMEOUT_MS);

        long deadline = System.currentTimeMillis() + READY_TIMEOUT_MS;
        while (System.currentTimeMillis() < deadline) {
            if (evaluateReady(site)) {
                String document = site.evaluateString("location.href", 5_000L);
                if (site.checkDocument(document)) {
                    persistSession(site, false);
                    return document;
                }
                throw new TransportException("Unexpected WebView document");
            }
            if (site.isDestroyed()) {
                throw new TransportException("CF WebView was closed");
            }
            if (site.denied != 0) throw new TransportException("HTTP " + site.denied);
            if (site.challengeDocument) throw new ChallengeRequiredException("Cloudflare verification is required");
            sleepQuietly(100L);
        }
        throw new TransportTimeoutException("page did not become ready");
    }

    private SiteView requireSite(String key) throws TransportException {
        if (!KNOWN_SITES.contains(key)) {
            throw new TransportException("unknown CF site: " + key);
        }

        final Creation creation;
        synchronized (siteCreateLock) {
            if (closed) {
                throw new TransportException("CF transport destroyed");
            }
            SiteView existing = sites.get(key);
            if (existing != null && !existing.isDestroyed()) {
                return existing;
            }
            Creation pending = pendingCreates.get(key);
            if (pending == null) {
                creation = new Creation();
                pendingCreates.put(key, creation);
                if (!mainHandler.post(() -> createForWaiters(key, creation))) {
                    pendingCreates.remove(key);
                    throw new TransportException("CF WebView creation unavailable");
                }
            } else {
                creation = pending;
            }
            creation.waiters++;
        }
        try {
            SiteView site = creation.result.get(SITE_CREATE_TIMEOUT_MS, TimeUnit.MILLISECONDS);
            synchronized (siteCreateLock) {
                if (closed || site.isDestroyed()) {
                    throw new TransportException("CF WebView was closed");
                }
                if (pendingCreates.remove(key, creation)) {
                    sites.put(key, site);
                    creation.unclaimed = null;
                }
                return site;
            }
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
            throw new TransportException("CF WebView creation interrupted");
        } catch (TimeoutException exc) {
            throw new TransportTimeoutException("CF WebView creation timed out");
        } catch (ExecutionException exc) {
            throw new TransportException("CF WebView creation failed: " + exc.getCause().getMessage());
        } finally {
            synchronized (siteCreateLock) {
                if (--creation.waiters == 0 && pendingCreates.remove(key, creation)
                        && creation.unclaimed != null) {
                    creation.unclaimed.close("CF WebView creation abandoned");
                }
            }
        }
    }

    private void createForWaiters(String key, Creation creation) {
        synchronized (siteCreateLock) {
            if (pendingCreates.get(key) != creation) {
                return;
            }
        }
        try {
            SiteView site = createSiteView(key);
            synchronized (siteCreateLock) {
                if (pendingCreates.get(key) == creation) {
                    creation.unclaimed = site;
                    creation.result.complete(site);
                    return;
                }
            }
            site.close("CF WebView creation abandoned");
        } catch (RuntimeException exc) {
            creation.result.completeExceptionally(exc);
        }
    }

    private static void requireAllowedUrl(String key, String url) throws TransportException {
        if (!MobileSecurityPolicy.isAllowedSiteUrl(key, url)) {
            throw new TransportException("URL outside the configured site");
        }
    }

    private void ensurePageForUrl(SiteView site, String url) throws TransportException {
        String current = site.currentUrl();
        if (!sameOrigin(current, url) || isAccessFailure(site.httpStatus)) {
            long generation = site.load(url);
            site.awaitPage(generation, PAGE_TIMEOUT_MS);
        }
    }

    private void primeJavLibraryCookie(SiteView site) {
        mainHandler.post(() -> {
            if (site.isDestroyed()) {
                return;
            }
            CookieManager.getInstance().setCookie("https://www.javlibrary.com/", "over18=18; path=/");
        });
    }

    private void setJavLibraryCookie(SiteView site) {
        mainHandler.post(() -> {
            if (!site.hasLiveDocument()) {
                return;
            }
            String origin = "https://www.javlibrary.com/";
            CookieManager.getInstance().setCookie(origin, "over18=18; path=/");
            site.webView.evaluateJavascript(
                    "if(location.origin==='https://www.javlibrary.com'){document.cookie='over18=18; path=/';}", null);
        });
    }

    private String fetchHtml(SiteView site, String url) throws TransportException {
        String requestId = UUID.randomUUID().toString();
        CompletableFuture<String> future = new CompletableFuture<>();
        synchronized (site.lock) {
            if (site.isDestroyed()) {
                throw new TransportException("CF WebView was closed");
            }
            site.pendingFetches.put(requestId, future);
        }

        String id = JSONObject.quote(requestId);
        String target = JSONObject.quote(url);
        String script =
                "(function(){var id=" + id + ";var u=" + target + ";" +
                "(async function(){try{" +
                "var r=await fetch(u,{mode:'same-origin',credentials:'include',cache:'no-store'});" +
                "var h=await r.text();" +
                "window.OpenAverNative.onFetchResult(id,JSON.stringify(" +
                "{finalUrl:r.url,status:r.status,mitigated:r.headers.get('cf-mitigated')||'',html:h}));" +
                "}catch(e){" +
                "window.OpenAverNative.onFetchResult(id,JSON.stringify(" +
                "{finalUrl:u,status:0,html:'',error:String(e)}));" +
                "}})();return true;})()";

        mainHandler.post(() -> {
            if (site.pendingFetches.get(requestId) != future) {
                return;
            }
            if (site.hasLiveDocument() && sameOrigin(site.webView.getUrl(), url)) {
                site.webView.evaluateJavascript(script, null);
            } else {
                future.completeExceptionally(new TransportException("Unexpected WebView document"));
            }
        });

        String raw;
        try {
            raw = future.get(FETCH_TIMEOUT_MS, TimeUnit.MILLISECONDS);
        } catch (ExecutionException exc) {
            throw new TransportException(exc.getCause().getMessage());
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
            throw new TransportException("WebView fetch interrupted");
        } catch (TimeoutException exc) {
            throw new TransportTimeoutException("WebView fetch timed out");
        } finally {
            site.pendingFetches.remove(requestId);
        }

        JSONObject result;
        try {
            result = new JSONObject(raw);
        } catch (Exception exc) {
            throw new TransportException("invalid WebView fetch result");
        }

        String error = result.optString("error", "");
        if (!error.isEmpty()) {
            throw new TransportException("WebView fetch failed: " + error);
        }
        String finalUrl = result.optString("finalUrl", "");
        requireAllowedUrl(site.key, finalUrl);
        if (!sameOrigin(url, finalUrl) || site.isDestroyed()) {
            throw new TransportException("Unexpected WebView fetch result");
        }
        int status = result.optInt("status", 0);
        String html = result.optString("html", "");
        if ("challenge".equalsIgnoreCase(result.optString("mitigated", "")) || isChallengeHtml(html)) {
            throw new ChallengeRequiredException("Cloudflare challenge returned");
        }
        if (isAccessFailure(status)) {
            throw new TransportException("HTTP " + status);
        }
        if (SITE_JABLE.equals(site.key)) {
            if (status == 404) {
                return "<title>404</title>";
            }
            if (!url.equals(finalUrl)) {
                throw new TransportException("Unexpected Jable detail redirect");
            }
        }
        if (status == 0) {
            throw new TransportException("WebView fetch returned status 0");
        }
        // 4xx responses are still source content. Scrapers use them to detect
        // missing titles (for example, Jable returns 404 for an unknown number).
        if (status >= 500) {
            throw new TransportException("WebView fetch returned HTTP " + status);
        }
        return html;
    }

    private SiteView createSiteView(String key) {
        WebView webView = new WebView(webViewContext);
        SiteView site = new SiteView(key, webView);
        try {
            configureSiteView(site);
        } catch (RuntimeException exc) {
            site.close("WebView configuration failed");
            throw exc;
        }
        return site;
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void configureSiteView(SiteView site) {
        WebView webView = site.webView;
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setSupportZoom(true);
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportMultipleWindows(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setUserAgentString(settings.getUserAgentString());

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(webView, true);

        webView.setBackgroundColor(Color.WHITE);
        webView.setWebViewClient(site);
        webView.setWebChromeClient(new WebChromeClient());
        webView.addJavascriptInterface(new NativeBridge(site), "OpenAverNative");
        webHost.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        webView.setVisibility(View.GONE);
    }

    private void createOverlay() {
        overlay = new FrameLayout(webViewContext);
        overlay.setBackgroundColor(Color.WHITE);
        overlay.setVisibility(View.GONE);
        overlay.setOnApplyWindowInsetsListener((view, windowInsets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets bars = windowInsets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout()
                );
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            } else {
                view.setPadding(
                        windowInsets.getSystemWindowInsetLeft(),
                        windowInsets.getSystemWindowInsetTop(),
                        windowInsets.getSystemWindowInsetRight(),
                        windowInsets.getSystemWindowInsetBottom()
                );
            }
            return windowInsets;
        });

        LinearLayout panel = new LinearLayout(webViewContext);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(Color.WHITE);

        LinearLayout toolbar = new LinearLayout(webViewContext);
        toolbar.setGravity(Gravity.CENTER_VERTICAL);
        toolbar.setOrientation(LinearLayout.HORIZONTAL);
        toolbar.setPadding(dp(16), dp(8), dp(8), dp(8));

        TextView title = new TextView(webViewContext);
        title.setText("Cloudflare 验证");
        title.setTextSize(16);
        title.setTextColor(Color.rgb(32, 32, 32));
        title.setGravity(Gravity.CENTER_VERTICAL);
        toolbar.addView(title, new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        Button close = new Button(webViewContext);
        close.setText("关闭");
        close.setAllCaps(false);
        close.setOnClickListener(view -> cancelVerification());
        toolbar.addView(close, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        ));

        statusText = new TextView(webViewContext);
        statusText.setText("请完成验证后返回 OpenAver");
        statusText.setTextSize(12);
        statusText.setTextColor(Color.rgb(90, 90, 90));
        statusText.setPadding(dp(16), 0, dp(16), dp(8));

        webHost = new FrameLayout(webViewContext);
        panel.addView(toolbar, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        ));
        panel.addView(statusText, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        ));
        panel.addView(webHost, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
        ));

        overlay.addView(panel, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
        ));
        if (root != null) {
            root.addView(overlay, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT
            ));
            overlay.requestApplyInsets();
        }
    }

    private void showSite(SiteView site) {
        activeSite = site;
        for (SiteView candidate : sites.values()) {
            candidate.webView.setVisibility(candidate == site ? View.VISIBLE : View.GONE);
        }
        overlay.setVisibility(View.VISIBLE);
        overlay.bringToFront();
        overlay.requestApplyInsets();
    }

    private void hideOverlayNow() {
        if (overlay != null) {
            overlay.setVisibility(View.GONE);
        }
    }

    private static boolean isAccessFailure(int status) {
        return status == 403 || status == 429 || status == 503;
    }

    private boolean evaluateReady(SiteView site) {
        try {
            JSONObject data = site.evaluateJson(
                    "(function(){return {url:location.href,title:(document.title||'')," +
                    "html:(document.documentElement?document.documentElement.outerHTML:'').slice(0,300000)};})()",
                    5_000L
            );
            if (data == null || !site.checkDocument(data.optString("url", ""))) {
                return false;
            }
            String title = data.optString("title", "").trim();
            String html = data.optString("html", "");
            site.challengeDocument = site.challengeHeader || isChallengeTitle(title) || isChallengeHtml(html)
                    || (SITE_JAVLIBRARY.equals(site.key) && html.contains("agreeBtn"));
            if (site.challengeDocument) return false;
            if (isAccessFailure(site.httpStatus)) {
                site.denied = site.httpStatus;
                return false;
            }
            if (title.isEmpty() && site.httpStatus != 404) {
                return false;
            }
            return true;
        } catch (Exception ignored) {
            return false;
        }
    }

    private static boolean isChallengeTitle(String title) {
        // A generic "Attention Required" block or a phrase in a movie title
        // isn't an interactive challenge. Forms and response headers are
        // checked separately.
        String lower = title.trim().toLowerCase(Locale.ROOT);
        return lower.startsWith("just a moment") || lower.startsWith("請稍候") || lower.startsWith("请稍候");
    }

    private static boolean isChallengeHtml(String html) {
        if (html == null || html.isEmpty()) {
            return false;
        }
        String lower = html.toLowerCase(Locale.ROOT);
        return lower.contains("<title>just a moment")
                || lower.contains("_cf_chl_opt")
                || lower.contains("/orchestrate/chl_page/")
                || lower.contains("challenge-form")
                || lower.contains("cf-turnstile-response");
    }

    private static boolean allowsResource(String url) {
        if (MobileSecurityPolicy.isBlockedLocalTarget(url)) {
            return false;
        }
        // Only HTTPS DNS names for remote assets. Exclude local names and IP
        // literals without resolving a hostname on a WebView callback thread.
        URI uri = URI.create(url.trim());
        String host = uri.getHost().toLowerCase(Locale.ROOT);
        if (host.endsWith(".")) {
            host = host.substring(0, host.length() - 1);
        }
        int dot = host.lastIndexOf('.');
        return "https".equalsIgnoreCase(uri.getScheme()) && uri.getRawUserInfo() == null
                && dot > 0 && !host.startsWith("[")
                && Character.isLetter(host.charAt(dot + 1))
                && !host.endsWith(".localhost") && !host.endsWith(".local")
                && !host.endsWith(".lan") && !host.endsWith(".internal")
                && !host.equals("home.arpa") && !host.endsWith(".home.arpa");
    }

    private static boolean sameOrigin(String left, String right) {
        try {
            Uri a = Uri.parse(left);
            Uri b = Uri.parse(right);
            return a.getScheme() != null
                    && a.getScheme().equalsIgnoreCase(b.getScheme())
                    && a.getHost() != null
                    && a.getHost().equalsIgnoreCase(b.getHost())
                    && effectivePort(a) == effectivePort(b);
        } catch (Exception ignored) {
            return false;
        }
    }

    private static int effectivePort(Uri uri) {
        int port = uri.getPort();
        if (port != -1) {
            return port;
        }
        return "https".equalsIgnoreCase(uri.getScheme()) ? 443 : 80;
    }

    private void sleepQuietly(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
    }

    private int dp(int value) {
        return Math.round(value * webViewContext.getResources().getDisplayMetrics().density);
    }

    private static final class NativeBridge {
        private final SiteView owner;

        NativeBridge(SiteView owner) {
            this.owner = owner;
        }

        @JavascriptInterface
        public void onFetchResult(String requestId, String json) {
            CompletableFuture<String> future = owner.pendingFetches.get(requestId);
            if (future != null && !owner.isDestroyed()) {
                future.complete(json);
            }
        }
    }

    private final class SiteView extends WebViewClient {
        final String key;
        final WebView webView;
        final Object lock = new Object();
        final java.util.Set<CountDownLatch> evalLatches = ConcurrentHashMap.newKeySet();
        final Map<String, CompletableFuture<String>> pendingFetches = new ConcurrentHashMap<>();

        volatile long generation;
        volatile int httpStatus;
        volatile int denied;
        volatile boolean challengeHeader;
        volatile boolean challengeDocument;
        long lastFlush;
        String freshUrl = "";
        long documentVersion;
        String startedUrl = "";
        // Some WebViews deliver the main HTTP response before onPageStarted.
        // Keep only the next document's status, never response headers or a body.
        String earlyResponseUrl;
        int earlyStatus;
        boolean earlyChallenge;
        boolean started;
        boolean finished;
        boolean viewDisposed; // UI thread only
        boolean destroyed;
        String error;
        String currentUrl = "";

        SiteView(String key, WebView webView) {
            this.key = key;
            this.webView = webView;
        }

        boolean isDestroyed() {
            synchronized (lock) {
                return closed || destroyed;
            }
        }

        void close(String reason) {
            if (markClosed(reason)) {
                mainHandler.post(() -> destroySite(this, false));
            }
        }

        boolean markClosed(String message) {
            synchronized (lock) {
                if (destroyed) {
                    return false;
                }
                destroyed = true;
                error = message;
                finished = true;
                currentUrl = "";
                lock.notifyAll();
                for (CountDownLatch latch : evalLatches) {
                    latch.countDown();
                }
                failPendingFetches(message);
            }
            sites.remove(key, this);
            return true;
        }

        private void failPendingFetches(String message) {
            for (CompletableFuture<String> fetch : pendingFetches.values()) {
                fetch.completeExceptionally(new TransportException(message));
            }
        }

        boolean checkDocument(String url) {
            if (!MobileSecurityPolicy.isAllowedSiteUrl(key, url)) {
                close("Unexpected WebView document");
                return false;
            }
            return !isDestroyed();
        }

        // Called on the UI thread just before using the current document.
        boolean hasLiveDocument() {
            synchronized (lock) {
                if (isDestroyed() || !finished || error != null || currentUrl.isEmpty()) {
                    return false;
                }
            }
            String url = webView.getUrl();
            return checkDocument(url) && url.equals(currentUrl());
        }

        String currentUrl() {
            synchronized (lock) {
                return currentUrl;
            }
        }

        boolean consumeFreshDocument(String url) {
            synchronized (lock) {
                boolean fresh = url.equals(freshUrl) && url.equals(currentUrl)
                        && finished && error == null && !isDestroyed();
                freshUrl = "";
                return fresh;
            }
        }

        long load(String url) throws TransportException {
            requireAllowedUrl(key, url);
            long generation;
            synchronized (lock) {
                if (isDestroyed()) {
                    throw new TransportException("CF WebView was destroyed");
                }
                generation = ++this.generation;
                freshUrl = SITE_JABLE.equals(key) && url.startsWith("https://jable.tv/videos/") ? url : "";
                denied = 0;
                earlyResponseUrl = null;
                started = false;
                finished = false;
                error = null;
                currentUrl = "";
            }
            mainHandler.post(() -> {
                synchronized (lock) {
                    if (isDestroyed() || this.generation != generation) {
                        return;
                    }
                }
                webView.loadUrl(url);
            });
            return generation;
        }

        void awaitPage(long generation, long timeoutMs) throws TransportException {
            long deadline = System.currentTimeMillis() + timeoutMs;
            synchronized (lock) {
                while (this.generation == generation && !finished && !isDestroyed()) {
                    long remaining = deadline - System.currentTimeMillis();
                    if (remaining <= 0) {
                        currentUrl = "";
                        throw new TransportTimeoutException("page load timed out");
                    }
                    try {
                        lock.wait(Math.min(remaining, 500L));
                    } catch (InterruptedException exc) {
                        Thread.currentThread().interrupt();
                        throw new TransportException("page load interrupted");
                    }
                }
                if (isDestroyed()) {
                    throw new TransportException(error != null && !error.isEmpty() ? error : "CF WebView was destroyed");
                }
                if (this.generation != generation) {
                    throw new TransportException("WebView navigation was superseded");
                }
                if (error != null && !error.isEmpty()) {
                    throw new TransportException("page load failed: " + error);
                }
            }
        }

        JSONObject evaluateJson(String script, long timeoutMs) throws TransportException {
            String raw = evaluateRaw(script, timeoutMs);
            if (raw == null || "null".equals(raw)) {
                return null;
            }
            try {
                return new JSONObject(raw);
            } catch (Exception exc) {
                return null;
            }
        }

        String evaluateString(String script, long timeoutMs) throws TransportException {
            String raw = evaluateRaw(script, timeoutMs);
            if (raw == null || "null".equals(raw)) {
                return "";
            }
            try {
                Object value = new JSONTokener(raw).nextValue();
                return value == null ? "" : String.valueOf(value);
            } catch (Exception exc) {
                return "";
            }
        }

        private String evaluateRaw(String script, long timeoutMs) throws TransportException {
            CountDownLatch latch = new CountDownLatch(1);
            AtomicReference<String> value = new AtomicReference<>();
            final long expectedDocument;
            synchronized (lock) {
                if (isDestroyed()) {
                    throw new TransportException("CF WebView was destroyed");
                }
                expectedDocument = documentVersion;
                evalLatches.add(latch);
            }
            try {
                mainHandler.post(() -> {
                    if (!evalLatches.contains(latch) || documentVersion != expectedDocument || !hasLiveDocument()) {
                        latch.countDown();
                        return;
                    }
                    webView.evaluateJavascript(script, result -> {
                        if (documentVersion == expectedDocument && hasLiveDocument()) {
                            value.set(result);
                        }
                        latch.countDown();
                    });
                });
                if (!latch.await(timeoutMs, TimeUnit.MILLISECONDS)) {
                    throw new TransportTimeoutException("JavaScript evaluation timed out");
                }
                if (isDestroyed()) {
                    throw new TransportException("CF WebView was destroyed");
                }
            } catch (InterruptedException exc) {
                Thread.currentThread().interrupt();
                throw new TransportException("JavaScript evaluation interrupted");
            } finally {
                evalLatches.remove(latch);
            }
            return value.get();
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return !allowsRequest(request);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, String url) {
            return isDestroyed() || !MobileSecurityPolicy.isAllowedSiteUrl(key, url);
        }

        private boolean allowsRequest(WebResourceRequest request) {
            if (isDestroyed() || request == null || request.getUrl() == null) {
                return false;
            }
            String url = request.getUrl().toString();
            return request.isForMainFrame() ? MobileSecurityPolicy.isAllowedSiteUrl(key, url)
                    : allowsResource(url);
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            return allowsRequest(request) ? null : new WebResourceResponse(
                    "text/plain", "UTF-8", 403, "Forbidden", null, null);
        }

        @Override
        public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
            if (!checkDocument(url)) {
                return;
            }
            synchronized (lock) {
                documentVersion++;
                boolean early = url.equals(earlyResponseUrl);
                httpStatus = early ? earlyStatus : 0;
                denied = 0;
                challengeHeader = early && earlyChallenge;
                earlyResponseUrl = null;
                challengeDocument = false;
                startedUrl = url;
                started = true;
                finished = false;
                currentUrl = "";
                error = null;
            }
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (!checkDocument(url) || !checkDocument(view.getUrl())) {
                return;
            }
            synchronized (lock) {
                if (started && !destroyed && error == null && url.equals(startedUrl) && url.equals(view.getUrl())) {
                    currentUrl = url;
                    finished = true;
                    lock.notifyAll();
                }
            }
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request,
                                    WebResourceError errorInfo) {
            if (request.isForMainFrame()) {
                synchronized (lock) {
                    currentUrl = "";
                    error = errorInfo.getDescription() == null
                            ? "WebView error"
                            : errorInfo.getDescription().toString();
                    finished = true;
                    lock.notifyAll();
                }
            }
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request,
                                        WebResourceResponse errorResponse) {
            if (request.isForMainFrame()) {
                int status = errorResponse != null ? errorResponse.getStatusCode() : 0;
                if (status == 403 || status == 404 || status == 429 || status == 503) {
                    String url = request.getUrl().toString();
                    boolean challenge = false;
                    Map<String, String> headers = errorResponse.getResponseHeaders();
                    if (headers != null) {
                        for (Map.Entry<String, String> header : headers.entrySet()) {
                            if ("cf-mitigated".equalsIgnoreCase(header.getKey())
                                    && "challenge".equalsIgnoreCase(header.getValue())) {
                                challenge = true;
                                break;
                            }
                        }
                    }
                    synchronized (lock) {
                        if (destroyed) return;
                        if (started && !finished && startedUrl.equals(url)) {
                            httpStatus = status;
                            challengeHeader = challenge;
                        } else {
                            earlyResponseUrl = url;
                            earlyStatus = status;
                            earlyChallenge = challenge;
                        }
                    }
                    return;
                }
                close("Main document returned an HTTP error");
            }
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            String message = detail != null && detail.didCrash()
                    ? "WebView renderer crashed"
                    : "WebView renderer stopped to reclaim memory";
            markClosed(message);
            destroySite(this, true);
            return true;
        }
    }

    public static class TransportException extends Exception {
        TransportException(String message) {
            super(message);
        }
    }

    public static final class ChallengeRequiredException extends TransportException {
        ChallengeRequiredException(String message) {
            super(message);
        }
    }

    public static final class TransportTimeoutException extends TransportException {
        TransportTimeoutException(String message) {
            super(message);
        }
    }
}
