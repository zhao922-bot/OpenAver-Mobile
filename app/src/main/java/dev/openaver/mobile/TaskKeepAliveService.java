package dev.openaver.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Log;

import java.util.Locale;
import java.util.Objects;

public final class TaskKeepAliveService extends Service {
    private static final String TAG = "OpenAverTaskKeepAlive";
    private static final String CHANNEL_ID = "openaver_task";
    private static final int NOTIFICATION_ID = 17061;
    private static final String PREFS_NAME = "openaver_mobile";
    private static final String PREF_UI_LOCALE = "ui_locale";
    private static final String DEFAULT_UI_LOCALE = "zh-CN";
    private static final long NOTIFICATION_REFRESH_INTERVAL_MS = 750L;

    private static final Object LOCK = new Object();
    private static TaskKeepAliveService runningService;
    private static boolean requested = false;
    private static boolean classicRequested = false;
    private static boolean flutterRequested = false;
    private static long requestGeneration = 0L;
    private static int flutterTaskCount;
    private static int flutterProgressCurrent;
    private static int flutterProgressTotal;
    private static String flutterTaskSummary;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable notificationRefresh = this::refreshNotificationNow;
    private long instanceGeneration = 0L;

    @Override
    protected void attachBaseContext(Context newBase) {
        SharedPreferences preferences =
                newBase.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
        String localeTag = preferences.getString(PREF_UI_LOCALE, DEFAULT_UI_LOCALE);
        Configuration configuration = new Configuration(
                newBase.getResources().getConfiguration()
        );
        configuration.setLocale(Locale.forLanguageTag(localeTag));
        super.attachBaseContext(newBase.createConfigurationContext(configuration));
    }

    static boolean isRunning() {
        synchronized (LOCK) {
            return runningService != null;
        }
    }

    static void start(Context context) {
        synchronized (LOCK) {
            classicRequested = true;
            updateRequested(context);
        }
    }

    static void stop(Context context) {
        synchronized (LOCK) {
            classicRequested = false;
            updateRequested(context);
        }
    }

    static void setFlutterActive(Context context, boolean active) {
        synchronized (LOCK) {
            if (active == flutterRequested) {
                return;
            }
            flutterRequested = active;
            if (!active) {
                clearFlutterNotification();
            }
            updateRequested(context);
        }
        refreshNotification();
    }

    static void stopAll(Context context) {
        synchronized (LOCK) {
            classicRequested = false;
            flutterRequested = false;
            clearFlutterNotification();
            updateRequested(context);
        }
    }

    static void updateFlutterNotification(int taskCount, int current, int total, String summary) {
        TaskKeepAliveService target;
        synchronized (LOCK) {
            if (!flutterRequested) {
                return;
            }
            taskCount = Math.max(0, taskCount);
            total = taskCount > 0 ? Math.max(0, total) : 0;
            current = Math.max(0, Math.min(current, total));
            summary = taskCount > 0 && summary != null && !summary.trim().isEmpty() ? summary : null;
            if (taskCount == flutterTaskCount && current == flutterProgressCurrent
                    && total == flutterProgressTotal && Objects.equals(summary, flutterTaskSummary)) {
                return;
            }
            flutterTaskCount = taskCount;
            flutterProgressCurrent = current;
            flutterProgressTotal = total;
            flutterTaskSummary = summary;
            target = runningService;
        }
        if (target != null) {
            target.scheduleNotificationRefresh();
        }
    }

    static void refreshNotification() {
        TaskKeepAliveService target;
        synchronized (LOCK) {
            target = runningService;
        }
        if (target != null) {
            target.refreshNotificationNow();
        }
    }

    private static void clearFlutterNotification() {
        flutterTaskCount = 0;
        flutterProgressCurrent = 0;
        flutterProgressTotal = 0;
        flutterTaskSummary = null;
    }

    private static void updateRequested(Context context) {
        boolean active = classicRequested || flutterRequested;
        if (active == requested) {
            return;
        }
        requested = active;
        requestGeneration++;
        if (active) {
            createNotificationChannel(context);
            startNow(context);
        } else {
            stopNow(context);
        }
    }

    private static void startNow(Context context) {
        Intent intent = new Intent(context, TaskKeepAliveService.class);
        try {
            context.startForegroundService(intent);
        } catch (RuntimeException error) {
            synchronized (LOCK) {
                requested = false;
                classicRequested = false;
                flutterRequested = false;
                clearFlutterNotification();
            }
            Log.w(TAG, "Unable to start task keep-alive service", error);
        }
    }

    private static void stopNow(Context context) {
        // A pending foreground start must reach startForeground before being
        // stopped, otherwise Android can kill the app for missing its deadline.
        if (!isRunning()) {
            return;
        }
        try {
            context.stopService(new Intent(context, TaskKeepAliveService.class));
        } catch (RuntimeException error) {
            Log.w(TAG, "Unable to stop task keep-alive service", error);
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        createNotificationChannel(this);
        synchronized (LOCK) {
            instanceGeneration = requestGeneration;
        }
        startForeground(NOTIFICATION_ID, buildNotification());
        boolean shouldStop;
        synchronized (LOCK) {
            runningService = this;
            shouldStop = !requested;
        }
        if (shouldStop) {
            stopSelf();
        }
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        boolean restartNeeded = false;
        synchronized (LOCK) {
            boolean isCurrent = runningService == this;
            if (isCurrent) {
                runningService = null;
            }
            if (requested && requestGeneration > instanceGeneration) {
                // A newer start/restart request superseded this teardown.
                restartNeeded = isCurrent;
            } else if (!requested || isCurrent) {
                requested = false;
                classicRequested = false;
                flutterRequested = false;
                clearFlutterNotification();
            }
        }
        handler.removeCallbacks(notificationRefresh);
        stopForeground(true);
        if (restartNeeded) {
            createNotificationChannel(getApplicationContext());
            startNow(getApplicationContext());
        }
        super.onDestroy();
    }

    private void scheduleNotificationRefresh() {
        if (!handler.hasCallbacks(notificationRefresh)) {
            handler.postDelayed(notificationRefresh, NOTIFICATION_REFRESH_INTERVAL_MS);
        }
    }

    private void refreshNotificationNow() {
        handler.removeCallbacks(notificationRefresh);
        if (!requested) {
            return;
        }
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) {
            manager.notify(NOTIFICATION_ID, buildNotification());
        }
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private static void createNotificationChannel(Context context) {
        NotificationManager manager =
                (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID,
                context.getString(R.string.task_keepalive_channel),
                NotificationManager.IMPORTANCE_LOW
        );
        channel.setDescription(context.getString(R.string.task_keepalive_message));
        channel.setShowBadge(false);
        manager.createNotificationChannel(channel);
    }

    private Notification buildNotification() {
        boolean isFlutterRequested;
        int taskCount;
        int progressCurrent;
        int progressTotal;
        String taskSummary;
        synchronized (LOCK) {
            isFlutterRequested = flutterRequested;
            taskCount = flutterTaskCount;
            progressCurrent = flutterProgressCurrent;
            progressTotal = flutterProgressTotal;
            taskSummary = flutterTaskSummary;
        }
        SharedPreferences prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);
        boolean flutterUi = "flutter".equals(prefs.getString("ui_mode", "flutter"));
        Class<?> launchActivity = flutterUi && MobileRuntimeSession.isReady()
                ? OpenAverFlutterActivity.class : MainActivity.class;
        Intent launchIntent = new Intent(this, launchActivity)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        if (flutterUi) {
            launchIntent.setAction(OpenAverFlutterActivity.ACTION_OPEN_TASK_CENTER);
        }
        PendingIntent contentIntent = PendingIntent.getActivity(
                this,
                0,
                launchIntent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        boolean showFlutterTasks = flutterUi && isFlutterRequested && taskCount > 0;
        String message = showFlutterTasks && taskSummary != null
                ? taskSummary : getString(R.string.task_keepalive_message);
        Notification.Builder builder = new Notification.Builder(this, CHANNEL_ID)
                .setSmallIcon(R.drawable.ic_openaver_mono)
                .setContentTitle(getString(R.string.task_keepalive_title))
                .setContentText(message)
                .setContentIntent(contentIntent)
                .setColor(NativeUiTheme.accent(this, NativeUiTheme.isLight(this)))
                .setCategory(Notification.CATEGORY_PROGRESS)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setShowWhen(false)
                .setVisibility(Notification.VISIBILITY_PUBLIC);
        if (showFlutterTasks) {
            builder.setNumber(taskCount);
            if (progressTotal > 0) {
                builder.setProgress(progressTotal, progressCurrent, false);
            }
        }
        return builder.build();
    }
}
