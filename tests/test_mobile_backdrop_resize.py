"""Exercise the actual BackdropView resize/draw callbacks against local graphics fakes."""

from pathlib import Path
import os
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_backdrop_discards_both_glows_and_rebuilds_after_empty_layout(tmp_path):
    javac = shutil.which("javac")
    if not javac:
        pytest.skip("A local JDK is required for the Android view fixture")
    java = Path(javac).with_name("java.exe" if os.name == "nt" else "java")
    sources = {
        "android.content.Context": "public class Context {}",
        "dev.openaver.mobile.NativeUiTheme": """
            final class NativeUiTheme {
                static int accent(android.content.Context context, boolean light) {
                    return 0xff47caaf;
                }
            }
        """,
        "android.util.AttributeSet": "public interface AttributeSet {}",
        "android.view.View": """
            import android.content.Context;
            import android.util.AttributeSet;
            import android.graphics.Canvas;
            public class View {
                private final Context context;
                public View(Context context, AttributeSet attrs) { this.context = context; }
                public Context getContext() { return context; }
                public void setWillNotDraw(boolean value) {}
                protected void onSizeChanged(int w, int h, int oldW, int oldH) {}
                protected void onDraw(Canvas c) {}
                public int getWidth() { return 10; }
                public int getHeight() { return 10; }
            }
        """,
        "android.graphics.Paint": """
            public class Paint {
                public static final int ANTI_ALIAS_FLAG = 1;
                public Paint(int flags) {}
                public void setShader(Shader shader) {}
            }
        """,
        "android.graphics.Shader": "public class Shader { public enum TileMode { CLAMP } }",
        "android.graphics.RadialGradient": """
            public class RadialGradient extends Shader {
                public static int accentGlows;
                public RadialGradient(float x, float y, float radius, int[] colors,
                                      float[] stops, TileMode tileMode) {
                    if ((colors[0] & 0xffffff) == 0x47caaf) accentGlows++;
                    if (radius <= 0) throw new IllegalArgumentException("nonpositive radius");
                }
            }
        """,
        "android.graphics.Canvas": """
            public class Canvas {
                public int rectangles;
                public void drawColor(int color) {}
                public void drawRect(float l, float t, float r, float b, Paint p) { rectangles++; }
            }
        """,
        "dev.openaver.mobile.BackdropResizeFixture": """
            import android.graphics.Canvas;
            public class BackdropResizeFixture {
                public static void main(String[] args) {
                    BackdropView view = new BackdropView(null);
                    int[][] sizes = {{20, 10, 2}, {0, 10, 0}, {10, 20, 2}, {10, 0, 0},
                                     {0, 0, 0}, {1, 1, 2}};
                    int oldW = 0, oldH = 0, expectedAccents = 0;
                    for (int[] size : sizes) {
                        view.onSizeChanged(size[0], size[1], oldW, oldH);
                        Canvas canvas = new Canvas();
                        view.onDraw(canvas);
                        if (canvas.rectangles != size[2]) throw new AssertionError("stale/missing gradients");
                        if (size[2] > 0) expectedAccents++;
                        if (android.graphics.RadialGradient.accentGlows != expectedAccents)
                            throw new AssertionError("custom accent not used exactly once per layout");
                        oldW = size[0];
                        oldH = size[1];
                    }
                }
            }
        """,
    }
    files = [ROOT / "app/src/main/java/dev/openaver/mobile/BackdropView.java"]
    for name, source in sources.items():
        package, _, class_name = name.rpartition(".")
        file = tmp_path / f"{class_name}.java"
        file.write_text(f"package {package};\n{source}\n", encoding="utf-8")
        files.append(file)
    subprocess.run([javac, "-encoding", "UTF-8", "-d", tmp_path, *files], check=True)
    subprocess.run([java, "-cp", tmp_path, "dev.openaver.mobile.BackdropResizeFixture"], check=True)
