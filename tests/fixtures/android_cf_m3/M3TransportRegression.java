package dev.openaver.mobile;

import android.app.Activity;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

/** Only compiled with the in-memory Android doubles in the accompanying pytest file. */
public final class M3TransportRegression {
    private static final String SITE = "javlibrary";
    private static final String DOCUMENT = "https://www.javlibrary.com/example";
    private static final String OTHER = "https://elsewhere.example/document";
    private final Activity activity = new Activity();
    private final FrameLayout root = new FrameLayout(activity);
    private final AndroidCfTransport transport = new AndroidCfTransport(activity, root);

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static Runnable nextTask() throws Exception {
        Runnable work = Handler.tasks.poll(2, TimeUnit.SECONDS);
        check(work != null, "expected UI callback");
        return work;
    }

    private static void drain() {
        Runnable work;
        while ((work = Handler.tasks.poll()) != null) work.run();
    }

    private static Object invoke(Method method, Object receiver, Object... args) throws Exception {
        method.setAccessible(true);
        try {
            return method.invoke(receiver, args);
        } catch (InvocationTargetException error) {
            throw (Exception) error.getCause();
        }
    }

    private Object requireSite(String key) throws Exception {
        return invoke(AndroidCfTransport.class.getDeclaredMethod("requireSite", String.class), transport, key);
    }

    private static final class Worker<T> extends FutureTask<T> {
        final Thread thread;
        Worker(Callable<T> call) {
            super(call);
            thread = new Thread(this);
            thread.setDaemon(true);
            thread.start();
        }
        T result() throws Exception { return get(2, TimeUnit.SECONDS); }
    }

    private static void expectClosed(Worker<?> job) throws Exception {
        try {
            job.result();
            throw new AssertionError("acquired a closed site");
        } catch (ExecutionException error) {
            check(error.getCause() instanceof AndroidCfTransport.TransportException, "unexpected failure: " + error);
        }
    }

    private WebView create(String key) throws Exception {
        Worker<Object> worker = new Worker<>(() -> requireSite(key));
        nextTask().run();
        Object owner = worker.result();
        WebView view = WebView.created.get(WebView.created.size() - 1);
        check(view.client == owner, "unowned WebView");
        return view;
    }

    private static WebResourceRequest request(String url, boolean main) {
        return new WebResourceRequest() {
            public Uri getUrl() { return Uri.parse(url); }
            public boolean isForMainFrame() { return main; }
            public boolean isRedirect() { return false; }
            public boolean hasGesture() { return false; }
            public String getMethod() { return "GET"; }
            public Map<String,String> getRequestHeaders() { return java.util.Collections.emptyMap(); }
        };
    }

    private void creationRace(String which) throws Exception {
        Worker<Object> worker = new Worker<>(() -> requireSite(SITE));
        Runnable queued = nextTask();
        if (which.equals("interrupted-create")) {
            worker.thread.interrupt();
            expectClosed(worker);
        } else if (which.equals("timed-out-create")) {
            try {
                worker.get(15, TimeUnit.SECONDS);
                throw new AssertionError("stalled UI creation succeeded");
            } catch (ExecutionException error) {
                check(error.getCause() instanceof AndroidCfTransport.TransportTimeoutException,
                        "wrong creation timeout result");
            }
        } else if (which.equals("creating-close")) {
            WebView.duringCreation = transport::destroy;
        } else {
            transport.destroy();
            expectClosed(worker); // The UI queue is still stalled.
        }
        queued.run();
        expectClosed(worker);
        drain();
        if (which.equals("creating-close")) {
            check(WebView.created.size() == 1 && WebView.created.get(0).disposals == 1,
                    "late allocation must be disposed exactly once");
        } else {
            check(WebView.created.isEmpty(), "abandoned UI request allocated a view");
        }
        transport.destroy();
        expectClosed(new Worker<>(() -> requireSite(SITE)));
        drain();
    }

    private void navigationPolicy() throws Exception {
        WebView view = create(SITE);
        WebSettings settings = view.getSettings();
        check(!settings.file && !settings.content && !settings.fileURLs && !settings.universal,
                "file or content access enabled");
        check(settings.mixed == WebSettings.MIXED_CONTENT_NEVER_ALLOW, "mixed content enabled");
        WebViewClient client = view.client;
        check(!client.shouldOverrideUrlLoading(view, request(DOCUMENT, true)), "configured origin denied");
        check(client.shouldInterceptRequest(view, request(DOCUMENT, true)) == null, "configured document blocked");
        for (String url : new String[]{OTHER, "https://jable.tv/", "http://www.javlibrary.com/"}) {
            check(client.shouldOverrideUrlLoading(view, request(url, true)), "top-level origin allowed");
            check(client.shouldOverrideUrlLoading(view, url), "legacy navigation allowed");
            check(client.shouldInterceptRequest(view, request(url, true)).status == 403, "main request allowed");
        }
        check(client.shouldInterceptRequest(view, request(OTHER, false)) == null, "remote HTTPS asset blocked");
        for (String url : new String[]{"file:///sample", "content://sample/item", "http://assets.example/image",
                "https://localhost/", "https://192.168.1.2/", "https://printer.local/"}) {
            check(client.shouldInterceptRequest(view, request(url, false)).status == 403, "unsafe resource accepted");
            check(client.shouldOverrideUrlLoading(view, request(url, false)), "unsafe subframe accepted");
        }
        try {
            transport.fetch(OTHER, SITE);
            throw new AssertionError("unexpected application URL accepted");
        } catch (AndroidCfTransport.TransportException expected) {
            check(Handler.tasks.isEmpty(), "invalid URL reached UI work");
        }
    }

    private void wrongDocument(String which) throws Exception {
        WebView view = create(SITE);
        WebViewClient client = view.client;
        view.url = DOCUMENT;
        if (which.equals("wrong-start")) {
            client.onPageStarted(view, OTHER, null);
        } else {
            client.onPageStarted(view, DOCUMENT, null);
            if (which.equals("wrong-finish")) view.url = OTHER;
            client.onPageFinished(view, DOCUMENT);
            if (which.equals("wrong-evaluation")) {
                view.scriptResult = "{\"url\":\"" + OTHER + "\",\"title\":\"Sample\",\"html\":\"\"}";
                Worker<Boolean> result = new Worker<>(() -> transport.isReady(SITE));
                nextTask().run();
                check(!result.result(), "unrelated document passed readiness");
            }
        }
        client.onPageFinished(view, DOCUMENT); // Stale callbacks cannot restore ownership.
        check(!transport.isReady(SITE), "closed view was reused");
        transport.destroy();
        drain();
        check(view.disposals == 1 && view.getParent() == null, "wrong document remained attached");
    }

    private void queuedCookie(boolean changeDocument) throws Exception {
        WebView view = create(SITE);
        view.url = DOCUMENT;
        view.client.onPageStarted(view, DOCUMENT, null);
        view.client.onPageFinished(view, DOCUMENT);
        Method cookie = AndroidCfTransport.class.getDeclaredMethod("setJavLibraryCookie", view.client.getClass());
        invoke(cookie, transport, view.client);
        if (changeDocument) {
            view.url = OTHER;
        } else {
            new Worker<>(() -> { transport.destroy(); return null; }).result();
        }
        drain();
        check(view.disposals == 1 && view.evaluations == 0 && CookieManager.writes == 0, "late cookie task ran");
    }

    @SuppressWarnings("unchecked")
    private static CompletableFuture<String> pending(WebView view) throws Exception {
        var field = view.client.getClass().getDeclaredField("pendingFetches");
        field.setAccessible(true);
        var requests = (Map<String, CompletableFuture<String>>) field.get(view.client);
        var result = new CompletableFuture<String>();
        requests.put("mock-request", result);
        return result;
    }

    private void failedMainDocument() throws Exception {
        WebView view = create(SITE);
        WebViewClient client = view.client;
        view.url = DOCUMENT;
        client.onPageStarted(view, DOCUMENT, null);
        var result = pending(view);
        client.onReceivedHttpError(view, request(DOCUMENT, true), null);
        client.onPageFinished(view, DOCUMENT);
        drain();
        check(result.isCompletedExceptionally() && view.disposals == 1, "failed main document remained active");

        WebView serverErrorView = create("jable");
        WebViewClient serverErrorClient = serverErrorView.client;
        serverErrorView.url = "https://jable.tv/videos/ssis-001/";
        serverErrorClient.onPageStarted(serverErrorView, serverErrorView.url, null);
        var serverResult = pending(serverErrorView);
        serverErrorClient.onReceivedHttpError(
                serverErrorView,
                request(serverErrorView.url, true),
                new WebResourceResponse("text/html", "UTF-8", 500, "Server Error", null, null)
        );
        serverErrorClient.onPageFinished(serverErrorView, serverErrorView.url);
        drain();
        check(serverResult.isCompletedExceptionally() && serverErrorView.disposals == 1,
                "500 main document remained active");
    }

    private void cloudflareHttpError() throws Exception {
        String[][] cases = {
                {"javlibrary", "https://www.javlibrary.com/", "403"},
                {"fc-javten", "https://javten.com/search?kw=1", "503"},
                {"jable", "https://jable.tv/videos/ssis-404/", "404"},
        };
        for (String[] entry : cases) {
            String key = entry[0];
            String page = entry[1];
            int status = Integer.parseInt(entry[2]);
            WebView view = create(key);
            WebViewClient client = view.client;
            view.url = page;
            client.onPageStarted(view, page, null);
            var result = pending(view);
            client.onReceivedHttpError(
                    view,
                    request(page, true),
                    new WebResourceResponse("text/html", "UTF-8", status, "Challenge", null, null)
            );
            client.onPageFinished(view, page);
            drain();
            check(view.disposals == 0 && !result.isDone(),
                    "CF/404 status closed WebView: " + status);
        }
        transport.destroy();
        drain();
    }

    private void jable(String mode) throws Exception {
        final String page = "https://jable.tv/videos/tst-001/";
        final String sample = "<html><title>TST-001</title><div class='video-info'>Example</div></html>";
        WebView view = create("jable");
        view.navigate = true;
        if ("jable-close".equals(mode)) {
            transport.beginSolve(page, "jable");
            drain();
            transport.hideOverlay();
            drain();
            try {
                transport.readyForJob("jable");
                throw new AssertionError("verification still active after close");
            } catch (AndroidCfTransport.TransportException expected) {
                check(expected.getMessage().contains("closed"), "verification did not stop");
            }
            transport.destroy();
            drain();
            return;
        }
        int status = switch (mode) {
            case "jable-header", "jable-forbidden" -> 403;
            case "jable-missing" -> 404;
            case "jable-unavailable" -> 503;
            default -> 200;
        };
        if (status != 200) {
            Map<String, String> headers = "jable-header".equals(mode) ? Map.of("CF-Mitigated", "challenge") : null;
            view.duringNavigation = () -> view.client.onReceivedHttpError(view, request(page, true),
                    new WebResourceResponse("text/html", "UTF-8", status, "HTTP error", headers, null));
        }
        if ("jable-fresh".equals(mode)) {
            view.url = "https://jable.tv/";
            view.client.onPageStarted(view, view.url, null);
            view.client.onPageFinished(view, view.url);
            transport.beginSolve(page, "jable");
            var current = view.client.getClass().getDeclaredMethod("currentUrl");
            check("".equals(invoke(current, view.client)), "old document was still ready while solve queued");
            drain();
            view.scriptResult = new org.json.JSONObject().put("url", page).put("title", "Test").put("html", sample).toString();
            Worker<Boolean> ready = new Worker<>(() -> transport.isReady("jable"));
            nextTask().run();
            check(ready.result(), "verified page was not accepted");
            drain();
        }
        boolean challenge = "jable-challenge".equals(mode) || "jable-header".equals(mode);
        view.scriptResult = new org.json.JSONObject().put("url", page).put("title", "Test")
                .put("html", "jable-challenge".equals(mode) ? "<html><script>window._cf_chl_opt = {};</script></html>" : sample).toString();
        Worker<String> fetch = new Worker<>(() -> transport.fetch(page, "jable"));
        if (!"jable-fresh".equals(mode)) nextTask().run();
        nextTask().run();
        try {
            String text = fetch.result();
            check(status == 404 ? "<title>404</title>".equals(text)
                    : status == 200 && sample.equals(text) && !challenge, "wrong response for " + mode);
        } catch (ExecutionException ex) {
            if (challenge) {
                check(ex.getCause() instanceof AndroidCfTransport.ChallengeRequiredException,
                        "verification not surfaced");
            } else {
                check((status == 403 || status == 503) && ("HTTP " + status).equals(ex.getCause().getMessage()),
                        "ordinary HTTP error triggered verification");
            }
        }
        transport.destroy();
        drain();
    }

    private void session(String mode) throws Exception {
        boolean early = mode.startsWith("early-");
        mode = mode.replace("early-", "session-");
        String site = mode.equals("session-403") ? "javlibrary" : "jable";
        String url = SITE.equals(site) ? "https://www.javlibrary.com/" : "https://jable.tv/";
        WebView view = create(site);
        view.navigate = true;
        String good = new org.json.JSONObject().put("url", url)
                .put("title", "Welcome").put("html", "<html><title>Welcome</title></html>").toString();
        view.scriptResult = good;
        if (mode.equals("session-save") || mode.equals("session-close")) {
            transport.beginSolve(url, site);
            drain();
            check(transport.isOverlayVisible(), "window not shown");
            if (mode.equals("session-close")) {
                Method close = AndroidCfTransport.class.getDeclaredMethod("cancelSolve", String.class);
                invoke(close, transport, "fc-javten");
                drain();
                check(transport.isOverlayVisible(), "unrelated dialog closed");
                invoke(close, transport, site);
                drain();
                check(!transport.isOverlayVisible() && CookieManager.flushes == 0, "cancel saved state");
                return;
            }
            Worker<Boolean> ok = new Worker<>(() -> transport.readyForJob(site));
            nextTask().run();
            check(ok.result(), "verification never completed");
            drain();
            check(CookieManager.flushes == 1, "verified session not persisted");
            check(!transport.isOverlayVisible(), "verification still visible");
            return;
        }
        boolean challenge = mode.equals("session-reuse");
        int status = switch (mode) {
            case "session-403", "session-reuse", "session-blocked" -> 403;
            case "session-429" -> 429;
            case "session-503" -> 503;
            case "session-missing" -> 404;
            default -> 200;
        };
        if (mode.equals("session-blocked")) {
            view.scriptResult = new org.json.JSONObject().put("url", url)
                    .put("title", "Attention Required! | Cloudflare")
                    .put("html", "<html>Sorry, you have been blocked.</html>").toString();
        }
        if (mode.equals("session-empty")) {
            view.scriptResult = new org.json.JSONObject().put("url", url).put("title", "").put("html", "").toString();
        }
        if (status != 200) {
            Map<String, String> headers = challenge ? Map.of("CF-Mitigated", "challenge") : null;
            Runnable error = () -> view.client.onReceivedHttpError(view, request(url, true),
                    new WebResourceResponse("text/html", "UTF-8", status, "HTTP error", headers, null));
            if (early) view.beforeNavigation = error;
            else view.duringNavigation = error;
        } else if (mode.equals("session-unrelated")) {
            view.beforeNavigation = () -> view.client.onReceivedHttpError(view, request(url + "old", true),
                    new WebResourceResponse("text/html", "UTF-8", 403, "HTTP error", null, null));
            mode = "session-check";
        }
        Method checkSite = AndroidCfTransport.class.getDeclaredMethod("checkSite", String.class, String.class);
        Worker<Boolean> task = new Worker<>(() -> (Boolean) invoke(checkSite, transport, url, site));
        long end = System.nanoTime() + TimeUnit.SECONDS.toNanos(2);
        while (!task.isDone() && System.nanoTime() < end) {
            Runnable work = Handler.tasks.poll(20, TimeUnit.MILLISECONDS);
            if (work != null) work.run();
        }
        try {
            check(task.result() && mode.equals("session-check"), "false positive for " + mode);
            check(CookieManager.flushes == 1, "WebView cookie store was not flushed");
        } catch (ExecutionException ex) {
            Throwable cause = ex.getCause();
            check(cause instanceof AndroidCfTransport.TransportException, "unexpected error " + cause);
            check(challenge == cause instanceof AndroidCfTransport.ChallengeRequiredException,
                    "HTTP error confused with a challenge");
            if (status != 200 && !challenge) check(("HTTP " + status).equals(cause.getMessage()), "lost HTTP status");
            check(CookieManager.flushes == 0, "unverified session saved");
        }
        check(!transport.isOverlayVisible(), "check opened an unsolicited dialog");
        if (challenge) {
            transport.beginSolve(url, site);
            drain();
            check(transport.isOverlayVisible() && view.loads == 1, "visible verification restarted the page");
            view.duringNavigation = null;
            view.client.onPageStarted(view, url, null);
            view.client.onPageFinished(view, url);
            Worker<Boolean> ok = new Worker<>(() -> transport.readyForJob(site));
            nextTask().run();
            check(ok.result() && CookieManager.flushes == 1, "verified page was discarded");
            drain();
            check(!transport.isOverlayVisible(), "verification did not close");
        }
        transport.destroy();
        drain();
    }

    private void agentDelivery(String mode) throws Exception {
        // Only the loopback handoff is disrupted. The operation is never
        // executed again, and one worker cannot complete another worker's job.
        var server = com.sun.net.httpserver.HttpServer.create(
                new java.net.InetSocketAddress("127.0.0.1", 0), 0);
        var reports = new java.util.concurrent.CopyOnWriteArrayList<String>();
        server.createContext("/api/cf/mobile/result", exchange -> {
            try {
                reports.add(new String(exchange.getRequestBody().readAllBytes(), java.nio.charset.StandardCharsets.UTF_8));
                if (mode.equals("agent-undelivered") || (reports.size() == 1 && mode.equals("agent-interrupted"))) {
                    exchange.close();
                    return;
                }
                byte[] data = "{\"ok\":true,\"accepted\":true}".getBytes(java.nio.charset.StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(200, data.length);
                exchange.getResponseBody().write(data);
            } finally {
                exchange.close();
            }
        });
        server.start();
        try {
            var agent = new CfMobileAgent("http://127.0.0.1:" + server.getAddress().getPort(), "fixture", transport);
            var args = new org.json.JSONObject().put("cache_key", "jable");
            var job = new org.json.JSONObject().put("id", "demo-7").put("kind", "cancel_solve").put("args", args);
            invoke(CfMobileAgent.class.getDeclaredMethod("executeJob", org.json.JSONObject.class), agent, job);
            check(reports.size() == (mode.equals("agent-delivered") ? 1 : 2), "wrong delivery count " + reports.size());
            check(new org.json.JSONObject(reports.get(0)).getBoolean("ok"), "lost original status");
            check(reports.stream().allMatch(reports.get(0)::equals), "report changed between attempts");
            var poll = (org.json.JSONObject) invoke(CfMobileAgent.class.getDeclaredMethod("pollBody"), agent);
            if (mode.equals("agent-undelivered")) {
                check("demo-7".equals(poll.getString("undelivered")), "server left waiting for lost job");
            } else {
                check(!poll.has("undelivered"), "completed job marked as lost");
            }
        } finally {
            server.stop(0);
        }
    }

    private void isolatedTeardown() throws Exception {
        WebView first = create(SITE);
        WebView other = create("jable");
        var firstResult = pending(first);
        var otherResult = pending(other);
        first.client.onRenderProcessGone(first, null);
        check(firstResult.isCompletedExceptionally() && !otherResult.isDone(), "renderer cleanup crossed owners");
        transport.destroy();
        transport.destroy();
        drain();
        check(otherResult.isCompletedExceptionally(), "shutdown left a waiter pending");
        check(first.disposals == 1 && other.disposals == 1, "each owned view must be disposed once");
    }

    public static void main(String[] args) throws Exception {
        Looper.ui = Thread.currentThread();
        var test = new M3TransportRegression();
        switch (args[0]) {
            case "agent-interrupted": case "agent-undelivered": case "agent-delivered":
                test.agentDelivery(args[0]); break;
            case "queued-close": case "creating-close": case "interrupted-create": case "timed-out-create":
                test.creationRace(args[0]); break;
            case "navigation-policy": test.navigationPolicy(); break;
            case "wrong-start": case "wrong-finish": case "wrong-evaluation": test.wrongDocument(args[0]); break;
            case "queued-cookie": test.queuedCookie(false); break;
            case "wrong-cookie-document": test.queuedCookie(true); break;
            case "failed-main-document": test.failedMainDocument(); break;
            case "cloudflare-http-error": test.cloudflareHttpError(); break;
            case "jable-fresh": case "jable-cold": case "jable-challenge": case "jable-close":
            case "jable-header": case "jable-missing": case "jable-forbidden": case "jable-unavailable":
                test.jable(args[0]); break;
            case "session-save": case "session-close": case "session-check": case "session-reuse":
            case "session-blocked":
            case "early-403": case "early-429": case "early-503": case "early-missing":
            case "early-reuse": case "early-unrelated":
            case "session-403": case "session-429": case "session-503": case "session-missing": case "session-empty":
                test.session(args[0]); break;
            case "isolated-teardown": test.isolatedTeardown(); break;
            default: throw new AssertionError(args[0]);
        }
    }
}
