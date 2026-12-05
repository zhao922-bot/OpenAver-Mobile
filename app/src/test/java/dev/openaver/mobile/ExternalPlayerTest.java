package dev.openaver.mobile;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

public final class ExternalPlayerTest {
    @Test
    public void normalizePathPreservesHashQuestionAndDoubleEscapedPercent() {
        assertEquals(
                "/storage/emulated/0/Movies/Clip #1?part=2%20test.mp4",
                ExternalPlayer.normalizePath(
                        "file:////storage/emulated/0/Movies/Clip #1?part=2%2520test.mp4"
                )
        );
        assertEquals(
                "/storage/emulated/0/Title#2?v=1.mp4",
                ExternalPlayer.normalizePath("file:///storage/emulated/0/Title#2?v=1.mp4")
        );
        assertEquals(
                "/storage/emulated/0/日本語 100% ok#x.mp4",
                ExternalPlayer.normalizePath(
                        "file:////storage/emulated/0/%E6%97%A5%E6%9C%AC%E8%AA%9E 100% ok#x.mp4"
                )
        );
    }

    @Test
    public void normalizePathDoesNotPercentDecodeRawFilesystemPaths() {
        assertEquals(
                "/storage/1234-5678/100%20legit/a#b?c=1.mp4",
                ExternalPlayer.normalizePath("/storage/1234-5678/100%20legit/a#b?c=1.mp4")
        );
        assertEquals(
                "/storage/emulated/0/plain.mp4",
                ExternalPlayer.normalizePath("  //storage/emulated/0/plain.mp4 ")
        );
        assertEquals("", ExternalPlayer.normalizePath(null));
    }

    @Test
    public void relativePathForTreeIdSupportsSdcardAliasesAndCaseInsensitivity() {
        assertEquals(
                "Videos/ABC-123.mp4",
                StorageBridge.relativePathForTreeId(
                        "primary:Movies",
                        "/sdcard/movies/Videos/ABC-123.mp4"
                )
        );
        assertEquals(
                "Sub/Movie.mp4",
                StorageBridge.relativePathForTreeId(
                        "primary:Library",
                        "/mnt/sdcard/LIBRARY/Sub/Movie.mp4"
                )
        );
        assertEquals(
                "Collection/Item.mp4",
                StorageBridge.relativePathForTreeId(
                        "1A2B-3C4D:JAV/Sorted",
                        "/storage/1a2b-3c4d/jav/sorted/Collection/Item.mp4"
                )
        );
        assertEquals(
                "",
                StorageBridge.relativePathForTreeId(
                        "1A2B-3C4D:JAV/Sorted",
                        "/mnt/media_rw/1A2B-3C4D/jav/sorted"
                )
        );
        assertNull(
                StorageBridge.relativePathForTreeId(
                        "1A2B-3C4D:JAV",
                        "/storage/1A2B-3C4D/JAV2/clip.mp4"
                )
        );
    }
}
