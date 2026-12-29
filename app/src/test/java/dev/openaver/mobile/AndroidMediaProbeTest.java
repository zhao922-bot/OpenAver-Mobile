package dev.openaver.mobile;

import org.junit.Test;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

public final class AndroidMediaProbeTest {
    @Test public void explicitSubtitleTracksIncludeMp4AndMatroskaTextFormats() {
        for (String mime : new String[]{
                "text/vtt", "text/x-ssa", "application/x-subrip", "application/ttml+xml",
                "application/cea-708", "application/x-quicktime-tx3g",
                "application/x-mp4-vtt", "application/pgs", "application/dvbsubs"
        }) {
            assertTrue(mime, AndroidMediaProbe.isSubtitle(mime));
        }
    }

    @Test public void audioVideoAndMetadataAreNeverClassedAsSubtitles() {
        for (String mime : new String[]{null, "", "video/avc", "audio/mp4a-latm",
                "application/id3", "application/octet-stream", "video/subtitle-demo"}) {
            assertFalse(mime, AndroidMediaProbe.isSubtitle(mime));
        }
    }
}
