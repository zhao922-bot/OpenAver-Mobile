package dev.openaver.mobile;

import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.view.View;

/** Native dialogs and system bars share the WebView's selected palette. */
final class NativeUiTheme {
    private static final String PREFS = "native_appearance";
    private static final String KEY = "theme";

    private NativeUiTheme() {}

    static boolean isLight(Context context) {
        return "light".equals(context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY, "dim"));
    }

    static int dialogStyle(Context context) {
        return isLight(context)
                ? R.style.Theme_OpenAverMobile_Dialog_Light
                : R.style.Theme_OpenAverMobile_Dialog;
    }

    static void persist(Context context, String theme) {
        if (!"light".equals(theme) && !"dim".equals(theme) && !"dark".equals(theme)) return;
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, theme).apply();
    }

    static void applyStored(Activity activity) {
        String stored = activity.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, "dim");
        apply(activity, stored);
    }

    static void apply(Activity activity, String theme) {
        if (!"light".equals(theme) && !"dim".equals(theme) && !"dark".equals(theme)) return;
        persist(activity, theme);
        boolean light = "light".equals(theme);
        int color = Color.parseColor(light ? "#FFFFFF" : ("dark".equals(theme) ? "#12151B" : "#1A1D24"));
        activity.getWindow().setStatusBarColor(color);
        activity.getWindow().setNavigationBarColor(color);
        View decor = activity.getWindow().getDecorView();
        int flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        int current = decor.getSystemUiVisibility();
        decor.setSystemUiVisibility(light ? current | flags : current & ~flags);
    }
}
