package dev.openaver.mobile;

import android.Manifest;
import android.app.Activity;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;

final class LegacyStoragePermissions {
    private static final String REQUESTED = "legacy_storage_requested";
    private static final String READ = Manifest.permission.READ_EXTERNAL_STORAGE;
    private static final String WRITE = Manifest.permission.WRITE_EXTERNAL_STORAGE;

    private LegacyStoragePermissions() {}

    static boolean shouldOpenSettings(Activity activity, SharedPreferences prefs) {
        boolean readGranted = activity.checkSelfPermission(READ) == PackageManager.PERMISSION_GRANTED;
        boolean writeGranted = activity.checkSelfPermission(WRITE) == PackageManager.PERMISSION_GRANTED;
        return (readGranted && writeGranted) || MobileSecurityPolicy.isLegacyStoragePermanentlyDenied(
                readGranted, writeGranted, prefs.getBoolean(REQUESTED, false),
                activity.shouldShowRequestPermissionRationale(READ),
                activity.shouldShowRequestPermissionRationale(WRITE));
    }

    static void recordResult(SharedPreferences prefs, int[] grantResults) {
        // Android supplies an empty array when the permission prompt is interrupted.
        if (grantResults.length > 0) {
            prefs.edit().putBoolean(REQUESTED, true).apply();
        }
    }
}
