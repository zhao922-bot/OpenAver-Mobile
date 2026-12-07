package dev.openaver.mobile;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.Test;

public class R2CriticalHighFixesTest {

    @Test
    public void storageBridgeJoinAndTreeRelativePathsHandleColonsMultiUserAndTraversal() {
        assertEquals("primary:clip.mp4", StorageBridge.joinDocumentId("primary:", "clip.mp4"));
        assertEquals(
                "primary:Movies/Sub/clip.mp4",
                StorageBridge.joinDocumentId("primary:Movies", "Sub/clip.mp4")
        );

        assertEquals(
                "Sub/clip.mp4",
                StorageBridge.relativePathForTreeId(
                        "primary:Movies",
                        "/storage/emulated/0/Movies/Sub/clip.mp4"
                )
        );
        assertEquals(
                "clip.mp4",
                StorageBridge.relativePathForTreeId(
                        "primary:Movies",
                        "/storage/emulated/10/Movies/clip.mp4"
                )
        );
        assertEquals(
                "clip.mp4",
                StorageBridge.relativePathForTreeId(
                        "primary:Movies",
                        "/storage/emulated/0/Movies/Sub/../clip.mp4"
                )
        );
        assertNull(
                StorageBridge.relativePathForTreeId(
                        "primary:Movies",
                        "/storage/emulated/0/Movies/../Secret/clip.mp4"
                )
        );
    }

    @Test
    public void storageBridgeSafeDisplayNameAndBackslashTraversal() {
        assertEquals("", StorageBridge.safeDisplayName(null));
        assertEquals("ABC-123.mp4", StorageBridge.safeDisplayName("ABC-123.mp4"));
        assertNull(
                StorageBridge.relativePathForTreeId(
                        "primary:Movies",
                        "/storage/emulated/0/Movies\\..\\Secret\\clip.mp4"
                )
        );
    }

    @Test
    public void downloadFileUtilsResolveCachedFileBlocksTraversalAndSanitizesFilename()
            throws Exception {
        Path root = Files.createTempDirectory("openaver-r2-cache-");
        File cacheDir = root.resolve("cache").toFile();
        assertTrue(cacheDir.mkdirs());
        File inside = new File(cacheDir, "export.zip");
        assertTrue(inside.createNewFile());
        File outside = root.resolve("secret.db").toFile();
        assertTrue(outside.createNewFile());

        File resolved = DownloadFileUtils.resolveCachedFile(cacheDir, inside.getAbsolutePath());
        assertNotNull(resolved);
        assertEquals(inside.getCanonicalFile(), resolved);

        assertNull(DownloadFileUtils.resolveCachedFile(cacheDir, outside.getAbsolutePath()));
        assertNull(
                DownloadFileUtils.resolveCachedFile(
                        cacheDir,
                        inside.getAbsolutePath() + "/../../secret.db"
                )
        );

        String safeName = DownloadFileUtils.sanitizeDownloadFilename("../../evil/dir\\db\n.zip");
        assertFalse(safeName.contains("/"));
        assertFalse(safeName.contains("\\"));
        assertFalse(safeName.contains(".."));
        assertTrue(safeName.endsWith(".zip"));
    }

    @Test
    public void externalPlayerExtractsBasenameExtensionAndNormalizesStorageAliases() {
        assertEquals(
                "mp4",
                ExternalPlayer.extensionFromPath("/storage/emulated/0/v1.2.dir/video.MP4?token=1#frag")
        );
        assertEquals(
                "",
                ExternalPlayer.extensionFromPath("/storage/emulated/0/v1.2.dir/video_without_ext")
        );

        assertEquals(
                "/storage/emulated/0/Movies/a.mp4",
                ExternalPlayer.normalizeMediaStorePath("/sdcard/Movies/a.mp4")
        );
        assertEquals(
                "/storage/emulated/0/Movies/a.mp4",
                ExternalPlayer.normalizeMediaStorePath("/mnt/sdcard/Movies/a.mp4")
        );
        assertEquals(
                "/storage/emulated/0/Movies/a.mp4",
                ExternalPlayer.normalizeMediaStorePath("/storage/self/primary/Movies/a.mp4")
        );
    }

    @Test
    public void videoPartParserAllowsContentUrisAndRejectsDottedDirectories() {
        assertTrue(
                VideoPartParser.looksLikeVideoPath(
                        "content://com.android.externalstorage.documents/tree/primary/document/1"
                )
        );
        assertTrue(VideoPartParser.looksLikeVideoPath("/storage/emulated/0/v1.2/ABC-123.mp4"));
        assertFalse(VideoPartParser.looksLikeVideoPath("/storage/emulated/0/movie.mp4/readme"));
    }
}
