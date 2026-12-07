"""Android wiring contracts for callbacks whose delivery is owned by the platform."""

from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "app/src/main/java/dev/openaver/mobile"
MAIN = (SOURCE / "MainActivity.java").read_text(encoding="utf-8")
FLUTTER = (SOURCE / "OpenAverFlutterActivity.java").read_text(encoding="utf-8")


def between(text, start, end):
    return text.split(start, 1)[1].split(end, 1)[0]


def test_late_startup_and_cookie_posts_check_liveness_on_delivery():
    post = between(MAIN, "private void postWhileActive", "private void updateLoadingText")
    assert post.index("mainHandler.post(") < post.index("if (isUiActive())") < post.index("action.run()")
    guard = between(MAIN, "private boolean isUiActive()", "private boolean isCurrentWebView")
    assert all(term in guard for term in ("!destroying", "!isFinishing()", "!isDestroyed()"))
    startup = between(MAIN, "private void startEmbeddedRuntime()", "private boolean waitForHealth")
    assert startup.count("postWhileActive(") == 2  # Success and failure, including pending launch.
    assert "catch (InterruptedException cancelled)" in startup
    cookie = between(MAIN, "private void applyLocalAuthCookie", '@SuppressLint("SetJavaScriptEnabled")')
    assert cookie.index("postWhileActive(") < cookie.index("isCurrentWebView(owner)") < cookie.index("afterCookieSet.run()")


def test_dialog_and_back_callbacks_check_the_originating_webview():
    leave = between(MAIN, "private void confirmNativeLeave", "private void showWebDialog")
    assert leave.index("value ->") < leave.index("!isCurrentWebView(view)") < leave.index("showWebDialog(")
    back = between(MAIN, "private void dispatchWebBack", "private void performWebHistoryBackOrExit()")
    assert back.index("result ->") < back.index("!isCurrentWebView(view)") < back.rindex("performWebHistoryBackOrExit();")
    confirm = between(MAIN, "public boolean onJsConfirm", "public void onProgressChanged")
    assert confirm.index("!isCurrentWebView(view)") < confirm.index("result.cancel()") < confirm.index("showWebDialog(")


def test_destroy_settles_chooser_before_releasing_webview():
    destroy = between(MAIN, "protected void onDestroy()", "private void completeFileChooser")
    assert destroy.index("destroying = true") < destroy.index("runtimeExecutor.shutdownNow()")
    assert destroy.index("cancelWebDialog();") < destroy.index("view.destroy();")
    assert destroy.index("completeFileChooser(null);") < destroy.index("webView = null;") < destroy.index("view.destroy();")
    complete = between(MAIN, "private void completeFileChooser", "protected void onActivityResult")
    assert complete.index("filePathCallback = null;") < complete.index("callback.onReceiveValue(result);")


def test_both_shells_remember_completed_permission_prompts_and_offer_settings():
    for activity in (MAIN, FLUTTER):
        assert 'PREFS_NAME = "openaver_mobile"' in activity
        request = between(activity, "private void openStoragePermission(", "requestPermissions(")
        assert "LegacyStoragePermissions.shouldOpenSettings(this, getSharedPreferences(PREFS_NAME, MODE_PRIVATE))" in request
        assert "openAppPermissionSettings();" in request or "Settings.ACTION_APPLICATION_DETAILS_SETTINGS" in request
        callback = activity.split("public void onRequestPermissionsResult(", 1)[1]
        assert callback.index("REQUEST_LEGACY_STORAGE") < callback.index("LegacyStoragePermissions.recordResult(")
    history = (SOURCE / "LegacyStoragePermissions.java").read_text(encoding="utf-8")
    assert history.index("if (grantResults.length > 0)") < history.index("putBoolean(REQUESTED, true)")
    assert "prefs.getBoolean(REQUESTED, false)" in history


def test_flutter_bridge_validates_before_launching_intent():
    launch = between(FLUTTER, 'case "openExternalUrl":', 'case "switchToClassicWeb":')
    assert launch.index("if (MobileSecurityPolicy.isAllowedExternalUrl(url))") < launch.index("startActivity(")
    assert "Uri.parse(url.trim()).normalizeScheme()" in launch
    assert "result.success(false)" in launch
