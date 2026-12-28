package dev.openaver.mobile;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/**
 * A launcher alias cannot own the app task. Android 10 can finish a task whose
 * root alias is disabled, even when DONT_KILL_APP was requested. This no-UI
 * activity has its own affinity and exits as soon as the stable task is shown.
 */
public final class LauncherActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            startActivity(new Intent(this, MainActivity.class)
                    .setAction(Intent.ACTION_MAIN)
                    .addCategory(Intent.CATEGORY_LAUNCHER)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED));
        } finally {
            finish();
        }
    }
}
