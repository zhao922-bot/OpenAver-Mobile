package dev.openaver.mobile;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Assume;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.List;
import java.util.Set;

public final class R3VideoShareProviderTest {
    private static final Set<String> VIDEO_EXTENSIONS = Set.of(".mp4", ".mkv");

    @Rule
    public final TemporaryFolder temp = new TemporaryFolder();

    @Test
    public void unindexedVideoWithReservedFilenameCharactersIsEligible() throws IOException {
        Path library = temp.newFolder("Library").toPath();
        Path folder = Files.createDirectory(library.resolve("hidden"));
        Files.createFile(folder.resolve(".nomedia"));
        Path video = Files.createFile(folder.resolve("100%20 #1.MKV"));
        assertEquals(video.toRealPath(), eligible(video, library));
    }

    @Test
    public void rejectsRelativePathsDirectoriesAndDisallowedExtensions() throws IOException {
        Path library = temp.newFolder("Library").toPath();
        Path directory = Files.createDirectory(library.resolve("Directory.mp4"));
        Path playlist = Files.createFile(library.resolve("Playlist.strm"));
        Path omittedVideo = Files.createFile(library.resolve("Clip.webm"));
        assertNull(eligible(Paths.get("relative.mp4"), library));
        assertNull(eligible(directory, library));
        assertNull(eligible(playlist, library));
        assertNull(eligible(omittedVideo, library));
    }

    @Test
    public void rejectsSiblingPrefixAndTraversalOutsideConfiguredLibrary() throws IOException {
        Path library = temp.newFolder("Movies").toPath();
        Path sibling = temp.newFolder("MoviesOther").toPath();
        Path video = Files.createFile(sibling.resolve("Outside.mp4"));
        assertNull(eligible(video, library));
        assertNull(eligible(library.resolve("..").resolve("MoviesOther").resolve("Outside.mp4"), library));
        assertNull(eligible(video, video.getRoot()));
        assertNull(VideoShareProvider.eligibleFile(video, List.of(), VIDEO_EXTENSIONS));
    }

    @Test
    public void checksTheSymlinkTargetDirectoryAndExtension() throws IOException {
        Path library = temp.newFolder("Library").toPath();
        Path outside = Files.createFile(temp.getRoot().toPath().resolve("Outside.mp4"));
        Path text = Files.createFile(library.resolve("Text.txt"));
        Path outsideAlias = library.resolve("Alias.mp4");
        Path textAlias = library.resolve("FakeVideo.mp4");
        try {
            Files.createSymbolicLink(outsideAlias, outside);
            Files.createSymbolicLink(textAlias, text);
        } catch (IOException | UnsupportedOperationException | SecurityException error) {
            Assume.assumeNoException(error);
        }
        assertNull(eligible(outsideAlias, library));
        assertNull(eligible(textAlias, library));
    }

    private static Path eligible(Path file, Path root) throws IOException {
        return VideoShareProvider.eligibleFile(file, List.of(root), VIDEO_EXTENSIONS);
    }
}
