package dev.openaver.mobile;

import static android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION;
import static android.content.Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;

import org.junit.Test;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

public final class R3StorageTreeLifecycleTest {
    private static final String PRIOR = "old-tree";
    private static final String PICKED = "new-tree";
    private static final String UNRELATED = "unrelated-tree";
    private static final int READ = FLAG_GRANT_READ_URI_PERMISSION;
    private static final int WRITE = FLAG_GRANT_WRITE_URI_PERMISSION;
    private static final int BOTH = READ | WRITE;

    @Test
    public void replacesSelectionBeforeReleasingOnlyThePriorHeldModes() {
        TestGrants grants = new TestGrants(READ);
        assertNull(grants.select(PICKED));
        assertEquals(PICKED, grants.selected);
        assertEquals(Map.of(PICKED, BOTH, UNRELATED, BOTH), grants.persisted);
        assertEquals(List.of("take:new-tree:3", "save:new-tree", "release:old-tree:1"), grants.calls);
    }

    @Test
    public void unlinkReleasesThePriorGrantAndIsIdempotent() {
        TestGrants grants = new TestGrants(BOTH);
        assertNull(grants.select(null));
        assertNull(grants.select(null));
        assertNull(grants.selected);
        assertEquals(Map.of(UNRELATED, BOTH), grants.persisted);
        assertEquals(List.of("save:null", "release:old-tree:3"), grants.calls);
    }

    @Test
    public void unlinkAcceptsAStaleSelectionWithNoPersistedGrant() {
        TestGrants grants = new TestGrants(0);
        assertNull(grants.select(null));
        assertEquals(Map.of(UNRELATED, BOTH), grants.persisted);
        assertEquals(List.of("save:null"), grants.calls);
    }

    @Test
    public void repickingTheSameTreeNeverReleasesIt() {
        TestGrants grants = new TestGrants(READ);
        assertNull(grants.select(PRIOR));
        assertNull(grants.select(PRIOR));
        assertEquals(PRIOR, grants.selected);
        assertEquals(Map.of(PRIOR, BOTH, UNRELATED, BOTH), grants.persisted);
        assertEquals(List.of("take:old-tree:3"), grants.calls);
    }

    @Test
    public void failedTakePreservesExistingSelectionAndGrants() {
        TestGrants grants = new TestGrants(BOTH);
        grants.rejectTake = true;
        assertNotNull(grants.select(PICKED));
        assertEquals(PRIOR, grants.selected);
        assertEquals(Map.of(PRIOR, BOTH, UNRELATED, BOTH), grants.persisted);
        assertEquals(List.of("take:new-tree:3"), grants.calls);
    }

    @Test
    public void failedSaveRestoresSelectionAndRollsBackOnlyNewModes() {
        TestGrants grants = new TestGrants(BOTH);
        grants.persisted.put(PICKED, READ);
        grants.rejectSave = true;
        assertNotNull(grants.select(PICKED));
        assertEquals(PRIOR, grants.selected);
        assertEquals(Map.of(PRIOR, BOTH, PICKED, READ, UNRELATED, BOTH), grants.persisted);
        assertEquals(List.of("take:new-tree:3", "save:new-tree", "save:old-tree",
                "release:new-tree:2"), grants.calls);
    }

    @Test
    public void failedReleaseLeavesTheOldTreeSelectedAndRetryable() {
        TestGrants grants = new TestGrants(BOTH);
        grants.rejectRelease = true;
        assertNotNull(grants.select(PICKED));
        assertEquals(PRIOR, grants.selected);
        assertEquals(Map.of(PRIOR, BOTH, UNRELATED, BOTH), grants.persisted);
        assertNull(grants.select(null));
        assertEquals(Map.of(UNRELATED, BOTH), grants.persisted);
    }

    private static final class TestGrants implements StorageBridge.TreeGrants<String> {
        final Map<String, Integer> persisted = new HashMap<>();
        final List<String> calls = new ArrayList<>();
        String selected = PRIOR;
        boolean rejectTake;
        boolean rejectSave;
        boolean rejectRelease;

        TestGrants(int modes) {
            persisted.put(UNRELATED, BOTH);
            if (modes != 0) {
                persisted.put(PRIOR, modes);
            }
        }

        String select(String tree) {
            return StorageBridge.replaceTreeUri(selected, tree, this);
        }

        @Override
        public int modes(String tree) {
            return persisted.getOrDefault(tree, 0);
        }

        @Override
        public void take(String tree, int modes) {
            calls.add("take:" + tree + ":" + modes);
            if (rejectTake) {
                throw new SecurityException("No picker grant");
            }
            persisted.put(tree, modes(tree) | modes);
        }

        @Override
        public boolean save(String tree) {
            calls.add("save:" + tree);
            selected = tree;
            if (rejectSave) {
                rejectSave = false;
                return false;
            }
            return true;
        }

        @Override
        public void release(String tree, int modes) {
            calls.add("release:" + tree + ":" + modes);
            if (rejectRelease) {
                rejectRelease = false;
                throw new SecurityException("Grant could not be released");
            }
            int remaining = modes(tree) & ~modes;
            if (remaining == 0) {
                persisted.remove(tree);
            } else {
                persisted.put(tree, remaining);
            }
        }
    }
}
