package dev.openaver.mobile;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.nio.file.Files;
import java.util.Arrays;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class BackupCopyTest {
    @Rule public TemporaryFolder tmp = new TemporaryFolder();

    @Test public void requiresExactContentsEvenWithShortReads() throws Exception {
        File source = tmp.newFile();
        byte[] data = new byte[65539];
        Arrays.fill(data, (byte) 37);
        Files.write(source.toPath(), data);
        assertTrue(DownloadFileUtils.matchesCopy(source, new ByteArrayInputStream(data) {
            @Override public int read(byte[] buffer, int off, int length) {
                return super.read(buffer, off, Math.min(length, 37));
            }
        }));
        assertFalse(DownloadFileUtils.matchesCopy(source,
                new ByteArrayInputStream(Arrays.copyOf(data, data.length - 1))));
        assertFalse(DownloadFileUtils.matchesCopy(source,
                new ByteArrayInputStream(Arrays.copyOf(data, data.length + 1))));
        data[data.length - 1] = 99;
        assertFalse(DownloadFileUtils.matchesCopy(source, new ByteArrayInputStream(data)));
        assertFalse(DownloadFileUtils.matchesCopy(source, null));
    }
}
