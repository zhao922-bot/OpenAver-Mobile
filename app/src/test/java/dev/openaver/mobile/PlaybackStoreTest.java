package dev.openaver.mobile;

import org.junit.Test;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

public class PlaybackStoreTest {
    @Test public void stampedPositionRequiresTheSamePhysicalFile() {
        assertTrue(PlaybackStore.acceptsPosition("v1-a", "v1-a", "Original", "Translation", ""));
        assertFalse(PlaybackStore.acceptsPosition("v1-a", "v1-b", "Same", "Same", ""));
        assertFalse(PlaybackStore.acceptsPosition("v1-a", "", "Same", "Same", ""));
        assertFalse(PlaybackStore.acceptsPosition("v1-a", null, null, null, null));
    }

    @Test public void legacyPositionsMayMatchAnOriginalButNotAConflictingTitle() {
        assertTrue(PlaybackStore.acceptsPosition(null, "v1-a", "Original", "Translation", "Original"));
        assertTrue(PlaybackStore.acceptsPosition(null, "v1-a", null, "Same", ""));
        assertFalse(PlaybackStore.acceptsPosition(null, "v1-b", "Old", "New", ""));
    }
}
