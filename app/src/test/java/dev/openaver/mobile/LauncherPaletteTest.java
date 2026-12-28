package dev.openaver.mobile;

import org.junit.Test;
import static org.junit.Assert.*;

public class LauncherPaletteTest {
    @Test public void presetsRemainExactAndCustomTonesUseNearbyVariants() {
        int[] presets = {0xff8a4c, 0xedb742, 0x30c496, 0x38b8e0,
                0x638bff, 0xa78bfa, 0xef729b, 0x181d29, 0xe4e9f1};
        for (int rgb : presets) assertEquals(rgb, LauncherPalette.closest(rgb, presets));
        assertEquals(0xa78bfa, LauncherPalette.closest(0xff9a78fb, presets));
        assertEquals(0x38b8e0, LauncherPalette.closest(0x37bfdd, presets));
        assertEquals(0x181d29, LauncherPalette.closest(0, presets));
        assertEquals(0xe4e9f1, LauncherPalette.closest(0xffffffff, presets));
    }
}
