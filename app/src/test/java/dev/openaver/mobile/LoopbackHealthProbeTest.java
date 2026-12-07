package dev.openaver.mobile;

import static org.junit.Assert.*;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.net.URLConnection;
import java.net.URLStreamHandler;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.Test;

public final class LoopbackHealthProbeTest {
    private static final class Endpoint extends URLStreamHandler {
        final URL url;
        final int code;
        final byte[] body;
        boolean disconnected;
        int attempts;

        Endpoint(int code, String body) throws IOException {
            this.code = code;
            this.body = body.getBytes(StandardCharsets.UTF_8);
            url = new URL(null, "http://127.0.0.1:8765/api/mobile/health", this);
        }

        @Override protected URLConnection openConnection(URL url) {
            throw new AssertionError("Loopback probe used the default proxy selector");
        }

        @Override protected URLConnection openConnection(URL url, Proxy proxy) {
            assertSame(Proxy.NO_PROXY, proxy);
            attempts++;
            return new HttpURLConnection(url) {
                @Override public void connect() {}
                @Override public void disconnect() { disconnected = true; }
                @Override public boolean usingProxy() { return false; }
                @Override public int getResponseCode() {
                    assertFalse(getInstanceFollowRedirects());
                    return code;
                }
                @Override public InputStream getInputStream() {
                    return new ByteArrayInputStream(body) {
                        @Override public int read(byte[] buffer, int offset, int length) {
                            return super.read(buffer, offset, Math.min(length, 4));
                        }
                    };
                }
            };
        }
    }

    @Test
    public void directProbeReadsSplitBodyAndDisconnects() throws Exception {
        Endpoint endpoint = new Endpoint(200, "{\"status\":\"ok\"}");
        assertTrue(LoopbackHealthProbe.isReady(endpoint.url));
        assertTrue(endpoint.disconnected);
        Endpoint redirect = new Endpoint(302, "{\"status\":\"ok\"}");
        assertFalse(LoopbackHealthProbe.isReady(redirect.url));
        assertTrue(redirect.disconnected);
    }

    @Test
    public void cancelledOwnerNeverProbesOrPublishesProgress() throws Exception {
        Endpoint endpoint = new Endpoint(200, "{\"status\":\"ok\"}");
        assertThrows(InterruptedException.class, () -> LoopbackHealthProbe.await(
                endpoint.url, 1000, () -> 0, () -> true,
                () -> { throw new AssertionError(); }, elapsed -> fail("late progress")));
        assertEquals(0, endpoint.attempts);
    }

    @Test
    public void ownerDestroyedDuringSuccessfulResponseDiscardsReadiness() throws Exception {
        Endpoint endpoint = new Endpoint(200, "{\"status\":\"ok\"}");
        assertThrows(InterruptedException.class, () -> LoopbackHealthProbe.await(
                endpoint.url, 1000, () -> 0, () -> endpoint.disconnected,
                () -> { throw new AssertionError(); }, elapsed -> {}));
        assertEquals(1, endpoint.attempts);
    }

    @Test
    public void interruptDuringRetryStopsWithoutAnotherProbe() throws Exception {
        Endpoint endpoint = new Endpoint(200, "{\"status\":\"starting\"}");
        CountDownLatch retry = new CountDownLatch(1);
        AtomicBoolean interrupted = new AtomicBoolean();
        AtomicReference<Throwable> error = new AtomicReference<>();
        Thread worker = new Thread(() -> {
            try {
                LoopbackHealthProbe.await(endpoint.url, 5000, System::currentTimeMillis,
                        () -> false, () -> { retry.countDown(); return true; }, elapsed -> {});
            } catch (InterruptedException expected) {
                interrupted.set(true);
            } catch (Throwable unexpected) {
                error.set(unexpected);
            }
        });
        worker.start();
        try {
            assertTrue(retry.await(2, TimeUnit.SECONDS));
        } finally {
            worker.interrupt();
            worker.join(2000);
        }
        assertFalse(worker.isAlive());
        assertNull(error.get());
        assertTrue(interrupted.get());
        assertEquals(1, endpoint.attempts);
        assertTrue(endpoint.disconnected);
    }
}
