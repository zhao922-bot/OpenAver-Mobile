package dev.openaver.mobile;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.function.BooleanSupplier;
import java.util.function.LongConsumer;
import java.util.function.LongSupplier;

final class LoopbackHealthProbe {
    private LoopbackHealthProbe() {}

    static boolean await(URL url, long timeoutMs, LongSupplier elapsedTime, BooleanSupplier cancelled,
                         BooleanSupplier serverAlive, LongConsumer reportProgress) throws InterruptedException {
        long start = elapsedTime.getAsLong();
        long elapsed;
        while ((elapsed = elapsedTime.getAsLong() - start) < timeoutMs) {
            checkCancelled(cancelled);
            reportProgress.accept(elapsed);
            checkCancelled(cancelled);
            boolean ready = isReady(url);
            checkCancelled(cancelled);
            if (ready || !serverAlive.getAsBoolean()) {
                return ready;
            }
            Thread.sleep(700L);
        }
        checkCancelled(cancelled);
        return false;
    }

    private static void checkCancelled(BooleanSupplier cancelled) throws InterruptedException {
        if (Thread.currentThread().isInterrupted() || cancelled.getAsBoolean()) {
            throw new InterruptedException();
        }
    }

    static boolean isReady(URL url) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) url.openConnection(Proxy.NO_PROXY);
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(1200);
            connection.setReadTimeout(1500);
            connection.setUseCaches(false);
            if (connection.getResponseCode() != HttpURLConnection.HTTP_OK) {
                return false;
            }
            try (InputStream input = connection.getInputStream()) {
                byte[] buffer = new byte[128];
                int length = 0;
                while (length < buffer.length && !Thread.currentThread().isInterrupted()) {
                    int count = input.read(buffer, length, buffer.length - length);
                    if (count <= 0) {
                        break;
                    }
                    length += count;
                    if (new String(buffer, 0, length, StandardCharsets.UTF_8).contains("\"status\":\"ok\"")) {
                        return true;
                    }
                }
            }
        } catch (IOException ignored) {
            // The server may still be starting up.
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
        return false;
    }
}
