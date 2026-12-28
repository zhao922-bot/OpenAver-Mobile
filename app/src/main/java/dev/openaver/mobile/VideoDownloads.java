package dev.openaver.mobile;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;

import com.chaquo.python.Python;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.plugin.common.MethodChannel;

/** Native-only queue commands. Signed URLs never go to the local web server. */
final class VideoDownloads {
    private static final ExecutorService COMMANDS = Executors.newSingleThreadExecutor();
    private static final ExecutorService CHECKS = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private VideoDownloads() {}

    static void run(Context context, String request, boolean check, MethodChannel.Result reply) {
        Context app = context.getApplicationContext();
        // A remote link check must not block pause, cancel or progress updates.
        (check ? CHECKS : COMMANDS).execute(() -> {
            if (request != null && request.length() < 65536 && MobileRuntimeSession.isReady()) {
                try {
                    String data = Python.getInstance().getModule("core.mobile_download")
                            .callAttr("bridge", app.getNoBackupFilesDir().getAbsolutePath(),
                                    MobileRuntimeSession.getPort(), request).toString();
                    MAIN.post(() -> reply.success(data));
                    return;
                } catch (RuntimeException ignored) {
                    // Do not include a URL, cookies, file path or remote body in logs.
                }
            }
            MAIN.post(() -> reply.success("{\"error\":\"io\"}"));
        });
    }
}
