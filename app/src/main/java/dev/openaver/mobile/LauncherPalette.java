package dev.openaver.mobile;

import android.content.ComponentName;
import android.content.Context;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.Build;
import android.util.Log;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Resolve only our packaged launcher aliases. Never disable the target activity. */
final class LauncherPalette {
    private static final int ORIGINAL = 0xff8a4c;
    private static final int KEEP = PackageManager.DONT_KILL_APP;
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();
    private static int applied = -1;

    private LauncherPalette() {}

    static int closest(int rgb, int[] variants) {
        int best = ORIGINAL;
        double distance = Double.POSITIVE_INFINITY;
        for (int color : variants) {
            // Red-mean weighted RGB is sufficient for the small fixed swatch set.
            int red = (rgb >> 16) & 255;
            int r = red - ((color >> 16) & 255);
            int g = ((rgb >> 8) & 255) - ((color >> 8) & 255);
            int b = (rgb & 255) - (color & 255);
            double mid = (red + ((color >> 16) & 255)) / 512.0;
            double d = (2 + mid) * r * r + 4.0 * g * g + (3 - mid) * b * b;
            if (d < distance) {
                distance = d;
                best = color;
            }
        }
        return best;
    }

    static void sync(Context context, String hex) {
        Context app = context.getApplicationContext();
        int desired = hex != null && hex.matches("#[0-9a-fA-F]{6}")
                ? Color.parseColor(hex) & 0xffffff : ORIGINAL;
        IO.execute(() -> {
            if (applied == desired) return;
            try {
                update(app, desired);
                applied = desired;
            } catch (PackageManager.NameNotFoundException | RuntimeException ignored) {
                // A restricted launcher must not prevent saving the theme.
                Log.w("OpenAver", "Could not update launcher color");
            }
        });
    }

    private static void update(Context app, int desired) throws PackageManager.NameNotFoundException {
        String pkg = app.getPackageName();
        String prefix = pkg + ".launcher.C";
        PackageManager pm = app.getPackageManager();
        ActivityInfo[] entries = pm.getPackageInfo(pkg,
                PackageManager.GET_ACTIVITIES | PackageManager.MATCH_DISABLED_COMPONENTS).activities;
        Map<Integer, ComponentName> aliases = new LinkedHashMap<>();
        for (ActivityInfo info : entries) {
            if (info.name.startsWith(prefix) && info.targetActivity != null) {
                aliases.put(Integer.parseInt(info.name.substring(prefix.length()), 16),
                        new ComponentName(pkg, info.name));
            }
        }
        if (!aliases.containsKey(ORIGINAL)) return;
        int next = closest(desired, aliases.keySet().stream().mapToInt(i -> i).toArray());
        ComponentName target = aliases.get(next);
        List<ComponentName> old = new ArrayList<>();
        boolean alreadyActive = false;
        for (Map.Entry<Integer, ComponentName> alias : aliases.entrySet()) {
            int status = pm.getComponentEnabledSetting(alias.getValue());
            boolean active = status == PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                    || (status == PackageManager.COMPONENT_ENABLED_STATE_DEFAULT
                    && alias.getKey() == ORIGINAL);
            if (active && target.equals(alias.getValue())) alreadyActive = true;
            else if (active) old.add(alias.getValue());
        }
        if (alreadyActive && old.isEmpty()) return;
        if (Build.VERSION.SDK_INT >= 33) {
            Api33.swap(pm, target, old);
        } else {
            // Enable first so even an interrupted switch keeps the app reachable.
            if (!alreadyActive) pm.setComponentEnabledSetting(target,
                    PackageManager.COMPONENT_ENABLED_STATE_ENABLED, KEEP);
            for (ComponentName current : old) {
                pm.setComponentEnabledSetting(current,
                        PackageManager.COMPONENT_ENABLED_STATE_DISABLED, KEEP);
            }
        }
    }

    @android.annotation.TargetApi(33)
    private static final class Api33 {
        static void swap(PackageManager pm, ComponentName target, List<ComponentName> old) {
            List<PackageManager.ComponentEnabledSetting> updates = new ArrayList<>();
            updates.add(new PackageManager.ComponentEnabledSetting(target,
                    PackageManager.COMPONENT_ENABLED_STATE_ENABLED, KEEP));
            for (ComponentName current : old) {
                updates.add(new PackageManager.ComponentEnabledSetting(current,
                        PackageManager.COMPONENT_ENABLED_STATE_DISABLED, KEEP));
            }
            pm.setComponentEnabledSettings(updates);
        }
    }
}
