package dev.openaver.mobile;

import android.app.Activity;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.widget.ImageView;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.view.View;
import android.widget.Button;

/** Native dialogs and system bars share the WebView's selected palette. */
final class NativeUiTheme {
    private static final String PREFS = "native_appearance";
    private static final String KEY = "theme";

    private NativeUiTheme() {}

    static void persistAccent(Context context, String hex) {
        if (hex == null || (!hex.isEmpty() && !hex.matches("#[0-9a-fA-F]{6}"))) return;
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString("accentColor", hex).apply();
        LauncherPalette.sync(context, hex);
    }

    static int accent(Context context, boolean light) {
        String hex = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString("accentColor", "");
        if (hex == null || !hex.matches("#[0-9a-fA-F]{6}")) {
            return context.getColor(light ? R.color.accent_light : R.color.accent);
        }
        int color = Color.parseColor(hex);
        int ink = light ? Color.BLACK : Color.WHITE;
        for (int i = 0; i < 16; i++) {
            double luminance = Color.luminance(color);
            if (light ? luminance < .19 : luminance > .22) break;
            color = Color.rgb(
                    (Color.red(color) * 3 + Color.red(ink)) / 4,
                    (Color.green(color) * 3 + Color.green(ink)) / 4,
                    (Color.blue(color) * 3 + Color.blue(ink)) / 4);
        }
        return color;
    }

    // Keep the original pressed and disabled feedback on the setup screen.
    static void tintPrimary(Button button, int color) {
        final int[][] states = {
                {-android.R.attr.state_enabled},
                {android.R.attr.state_pressed},
                {}
        };
        int pressed = Color.rgb(Color.red(color) * 9 / 10, Color.green(color) * 9 / 10,
                Color.blue(color) * 9 / 10);
        button.setBackgroundTintList(new ColorStateList(states, new int[]{
                0xFF3D4451, pressed, color
        }));
        button.setTextColor(new ColorStateList(states, new int[]{
                0xFFB4BCC9, Color.luminance(pressed) > .179 ? Color.BLACK : Color.WHITE,
                Color.luminance(color) > .179 ? Color.BLACK : Color.WHITE
        }));
    }

    private static int launchBackground(Context context) {
        String mode = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY, "dim");
        if ("light".equals(mode)) return context.getColor(R.color.bg_light);
        return "dark".equals(mode) ? 0xff090b0e : context.getColor(R.color.bg);
    }

    private static void mark(Activity host, int id, int color) {
        ImageView view = host.findViewById(id);
        GradientDrawable tile = new GradientDrawable();
        tile.setColor(color);
        int size = view.getLayoutParams().width;
        tile.setCornerRadius(size * .255f);
        view.setBackground(tile);
        view.setClipToOutline(true);
        view.setScaleType(ImageView.ScaleType.CENTER_CROP);
        view.setImageResource(Color.luminance(color) < .135
                ? R.drawable.ic_launcher_foreground_light : R.drawable.ic_launcher_foreground);
    }

    static void styleLaunch(Activity host) {
        String hex = host.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString("accentColor", "");
        int raw = hex != null && hex.matches("#[0-9a-fA-F]{6}")
                ? Color.parseColor(hex) : host.getColor(R.color.accent);
        boolean light = isLight(host);
        int bg = launchBackground(host);
        int indicator = accent(host, light);
        mark(host, R.id.startupMark, raw);
        mark(host, R.id.setupMark, raw);
        mark(host, R.id.errorMark, raw);
        host.findViewById(R.id.loadingOverlay).setBackgroundColor(bg);
        ((TextView) host.findViewById(R.id.startupTitle)).setTextColor(
                host.getColor(light ? R.color.text_primary_light : R.color.text_primary));
        ((TextView) host.findViewById(R.id.loadingText)).setTextColor(
                host.getColor(light ? R.color.text_secondary_light : R.color.text_secondary));
        ((ProgressBar) host.findViewById(R.id.startupSpinner))
                .setIndeterminateTintList(ColorStateList.valueOf(indicator));
        host.getWindow().setBackgroundDrawable(new ColorDrawable(bg));
        LauncherPalette.sync(host, hex);
    }

    static void launchBars(Activity activity) {
        applyStored(activity);
        int bg = launchBackground(activity);
        activity.getWindow().setStatusBarColor(bg);
        activity.getWindow().setNavigationBarColor(bg);
        activity.getWindow().setBackgroundDrawable(new ColorDrawable(bg));
    }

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
        apply(activity, stored, false);
    }

    static void apply(Activity activity, String theme) {
        apply(activity, theme, true);
    }

    static void apply(Activity activity, String theme, boolean save) {
        if (!"light".equals(theme) && !"dim".equals(theme) && !"dark".equals(theme)) return;
        if (save) persist(activity, theme);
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
