"""Run the M3 WebView callbacks on a local JVM with a manually driven UI queue."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "app/src/main/java/dev/openaver/mobile"
HARNESS = ROOT / "tests/fixtures/android_cf_m3/M3TransportRegression.java"

# The SDK supplies the callback interfaces. These doubles implement just the
# Android operations used by the transport. They never navigate or execute JS.
DOUBLES = {
    "android.os.Looper": """
        public class Looper {
            private static final Looper MAIN = new Looper();
            public static Thread ui;
            public static Looper getMainLooper() { return MAIN; }
            public static Looper myLooper() { return Thread.currentThread() == ui ? MAIN : null; }
        }""",
    "android.os.Handler": """
        public class Handler {
            public static final java.util.concurrent.BlockingQueue<Runnable> tasks =
                    new java.util.concurrent.LinkedBlockingQueue<>();
            public Handler(Looper l) {}
            public boolean post(Runnable r) { return tasks.add(r); }
        }""",
    "android.content.Context": """
        public class Context {
            public Context getApplicationContext() { return this; }
            public android.content.res.Resources getResources() { return new android.content.res.Resources(); }
        }""",
    "android.content.res.Resources": """
        public class Resources {
            public android.util.DisplayMetrics getDisplayMetrics() { return new android.util.DisplayMetrics(); }
        }""",
    "android.util.DisplayMetrics": "public class DisplayMetrics { public float density = 1; }",
    "android.content.MutableContextWrapper": """
        public class MutableContextWrapper extends Context {
            public MutableContextWrapper(Context c) {} public void setBaseContext(Context c) {}
        }""",
    "android.app.Activity": "public class Activity extends android.content.Context {}",
    "android.graphics.Color": "public class Color { public static final int WHITE=-1; public static int rgb(int r,int g,int b){return 0;} }",
    "android.net.Uri": """
        public class Uri {
            final java.net.URI value;
            Uri(String s) { value=java.net.URI.create(s); }
            public static Uri parse(String s) { return new Uri(s); }
            public String getScheme(){return value.getScheme();} public String getHost(){return value.getHost();}
            public int getPort(){return value.getPort();} public String toString(){return value.toString();}
        }""",
    "android.view.View": """
        public class View {
            public static final int VISIBLE=0, GONE=8;
            ViewGroup parent; private int visibility;
            public ViewGroup getParent(){return parent;} public void setVisibility(int v){visibility=v;}
            public int getVisibility(){return visibility;} public void bringToFront(){} public void requestApplyInsets(){}
            public void setPadding(int a,int b,int c,int d){} public void setBackgroundColor(int c){}
            public interface InsetsListener { WindowInsets apply(View v, WindowInsets i); }
            public void setOnApplyWindowInsetsListener(InsetsListener l){}
        }""",
    "android.view.ViewGroup": """
        public class ViewGroup extends View {
            public static class LayoutParams { public static final int MATCH_PARENT=-1, WRAP_CONTENT=-2; }
            public void addView(View v, LayoutParams p){v.parent=this;}
            public void removeView(View v){v.parent=null;}
        }""",
    "android.widget.FrameLayout": """
        public class FrameLayout extends android.view.ViewGroup {
            public FrameLayout(android.content.Context c){}
            public static class LayoutParams extends android.view.ViewGroup.LayoutParams { public LayoutParams(int w,int h){} }
        }""",
    "android.widget.LinearLayout": """
        public class LinearLayout extends android.view.ViewGroup {
            public static final int HORIZONTAL=0,VERTICAL=1;
            public LinearLayout(android.content.Context c){} public void setGravity(int g){} public void setOrientation(int o){}
            public static class LayoutParams extends android.view.ViewGroup.LayoutParams {
                public LayoutParams(int w,int h){} public LayoutParams(int w,int h,float weight){}
            }
        }""",
    "android.widget.TextView": """
        public class TextView extends android.view.View {
            public TextView(android.content.Context c){} public void setText(String s){} public void setTextSize(float s){}
            public void setGravity(int g){} public void setTextColor(int c){}
        }""",
    "android.widget.Button": """
        public class Button extends TextView {
            public Button(android.content.Context c){super(c);} public void setAllCaps(boolean b){}
            public void setOnClickListener(java.util.function.Consumer<android.view.View> l){}
        }""",
    "android.webkit.WebViewClient": """
        public class WebViewClient {
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r){return false;}
            public boolean shouldOverrideUrlLoading(WebView v, String u){return false;}
            public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r){return null;}
            public void onPageStarted(WebView v,String u,android.graphics.Bitmap b){} public void onPageFinished(WebView v,String u){}
            public void onReceivedError(WebView v,WebResourceRequest r,WebResourceError e){}
            public void onReceivedHttpError(WebView v,WebResourceRequest r,WebResourceResponse e){}
            public boolean onRenderProcessGone(WebView v,RenderProcessGoneDetail d){return false;}
        }""",
    "android.webkit.WebResourceResponse": """
        public class WebResourceResponse {
            public final int status;
            private final java.util.Map<String,String> headers;
            public WebResourceResponse(String mime,String encoding,int code,String reason,java.util.Map<String,String> headers,java.io.InputStream body){
                status=code;this.headers=headers;
            }
            public int getStatusCode(){return status;}
            public java.util.Map<String,String> getResponseHeaders(){return headers;}
        }""",
    "android.webkit.WebChromeClient": "public class WebChromeClient {}",
    "android.webkit.CookieManager": """
        public class CookieManager {
            public static int writes, flushes;
            public void flush(){
                if(Thread.currentThread()==android.os.Looper.ui)throw new AssertionError("main thread disk I/O");
                flushes++;
            }
            public static CookieManager getInstance(){return new CookieManager();}
            public void setCookie(String u,String v){writes++;} public void setAcceptCookie(boolean b){}
            public void setAcceptThirdPartyCookies(WebView v, boolean b){}
        }""",
    "android.webkit.WebSettings": """
        public class WebSettings {
            public static final int MIXED_CONTENT_NEVER_ALLOW=1;
            public boolean file=true,content=true,fileURLs=true,universal=true; public int mixed=-1;
            public void setAllowFileAccess(boolean v){file=v;} public void setAllowContentAccess(boolean v){content=v;}
            public void setAllowFileAccessFromFileURLs(boolean v){fileURLs=v;}
            public void setAllowUniversalAccessFromFileURLs(boolean v){universal=v;}
            public void setMixedContentMode(int v){mixed=v;}
            public String getUserAgentString(){return "mock";} public void setUserAgentString(String s){}
        """ + "\n".join(f"public void set{name}(boolean v) {{}}" for name in (
            "JavaScriptEnabled", "DomStorageEnabled", "DatabaseEnabled", "LoadWithOverviewMode", "UseWideViewPort",
            "SupportZoom", "BuiltInZoomControls", "DisplayZoomControls", "JavaScriptCanOpenWindowsAutomatically",
            "SupportMultipleWindows", "MediaPlaybackRequiresUserGesture",
        )) + "}",
    "android.webkit.WebView": """
        public class WebView extends android.view.View {
            public static final java.util.List<WebView> created=new java.util.ArrayList<>();
            public static Runnable duringCreation;
            public String url, scriptResult; public int evaluations, disposals; public WebViewClient client;
            private final WebSettings settings=new WebSettings();
            public WebView(android.content.Context c){created.add(this); if(duringCreation!=null)duringCreation.run();}
            public WebSettings getSettings(){return settings;} public String getUrl(){return url;}
            public boolean navigate; public int loads; public Runnable beforeNavigation,duringNavigation;
            public void loadUrl(String s){
                if(!navigate)throw new AssertionError("unexpected navigation");
                loads++;url=s;
                if(beforeNavigation!=null)beforeNavigation.run();
                client.onPageStarted(this,s,null);
                if(duringNavigation!=null)duringNavigation.run();
                client.onPageFinished(this,s);
            }
            public void evaluateJavascript(String s,ValueCallback<String> cb){evaluations++; if(cb!=null)cb.onReceiveValue(scriptResult);}
            public void stopLoading(){} public void destroy(){
                if(Thread.currentThread()!=android.os.Looper.ui || getParent()!=null)throw new AssertionError("invalid disposal");
                disposals++;
            }
            public void setWebViewClient(WebViewClient c){client=c;} public void setWebChromeClient(WebChromeClient c){}
            public void addJavascriptInterface(Object o,String name){} public void removeJavascriptInterface(String name){}
            public void onPause(){} public void onResume(){}
        }""",
}


@pytest.fixture(scope="module")
def java_command(tmp_path_factory):
    work = tmp_path_factory.mktemp("android_cf_m3")
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    javac = shutil.which("javac")
    if not javac or not sdk:
        pytest.skip("M3 JVM harness requires a JDK and a local Android SDK")
    api = Path(sdk) / "platforms/android-36/android.jar"
    gradle_cache = Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle")) / "caches/modules-2/files-2.1"
    json_jar = next(gradle_cache.glob("org.json/json/20240303/*/json-20240303.jar"), None)
    if not api.exists() or not json_jar:
        pytest.skip("M3 JVM harness requires local Android 36 and the app's cached org.json test dependency")
    sources = [PACKAGE / "AndroidCfTransport.java", PACKAGE / "MobileSecurityPolicy.java",
               PACKAGE / "CfMobileAgent.java", HARNESS]
    for name, body in DOUBLES.items():
        package, cls = name.rsplit(".", 1)
        source = work / package.replace(".", "/") / f"{cls}.java"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(f"package {package};\n{body}\n", encoding="utf-8")
        sources.append(source)
    classpath = os.pathsep.join(map(str, [work, json_jar, api]))
    subprocess.run([javac, "-encoding", "UTF-8", "-cp", classpath, "-d", str(work), *map(str, sources)], check=True)
    java = Path(javac).with_name("java.exe" if os.name == "nt" else "java")
    return [str(java), "-cp", classpath, "dev.openaver.mobile.M3TransportRegression"]


@pytest.mark.parametrize("case", [
    "queued-close", "creating-close", "interrupted-create", "navigation-policy", "wrong-start",
    "wrong-finish", "wrong-evaluation", "queued-cookie", "wrong-cookie-document", "isolated-teardown",
    "timed-out-create", "failed-main-document", "cloudflare-http-error",
    "jable-fresh", "jable-cold", "jable-challenge", "jable-header", "jable-close",
    "jable-forbidden", "jable-unavailable", "jable-missing",
    "session-save", "session-check", "session-reuse", "session-close",
    "session-403", "session-429", "session-503", "session-missing", "session-empty",
    "agent-interrupted", "agent-undelivered", "agent-delivered",
    "session-blocked", "early-403", "early-429", "early-503", "early-missing", "early-reuse", "early-unrelated",
])
def test_transport_boundary(java_command, case):
    subprocess.run([*java_command, case], check=True, timeout=20)
