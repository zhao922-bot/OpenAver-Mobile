package dev.openaver.mobile;

import static android.provider.DocumentsContract.Document.FLAG_DIR_SUPPORTS_CREATE;
import static android.provider.DocumentsContract.Document.MIME_TYPE_DIR;
import static org.junit.Assert.*;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.nio.file.Files;
import java.util.HashMap;
import java.util.Map;
import java.util.function.BiPredicate;

import dev.openaver.mobile.StorageBridge.Metadata;

public class StorageBridgeSafetyTest {
    private static final String ROOT = "1234-ABCD:Movies";
    private static final String LIBRARY = "/storage/1234-abcd/Movies";
    private static final String FILE = "application/octet-stream";
    private static final byte[] ORIGINAL = {1, 2, 3};
    private static final byte[] NEW = {4, 5, 6, 7};

    @Rule public final TemporaryFolder temp = new TemporaryFolder();

    @Test public void androidTenVolumePathUsesOnlyTheMountedVolumeId() {
        assertEquals(new File("/storage/1234-ABCD"), StorageBridge.legacyVolumeRoot("1234-ABCD"));
        assertEquals(new File("/storage/ab12-34ef"), StorageBridge.legacyVolumeRoot("ab12-34ef"));
        for (String id : new String[]{null, "", ".", "..", "../other", "abc/cache", "/data", "A-B-"}) {
            assertNull(StorageBridge.legacyVolumeRoot(id));
        }
    }

    @Test public void downloadPartsAreExclusiveAndResumableOnlyUnderTheExistingParent() throws Exception {
        Provider p = new Provider();
        String part = "Sample/.openaver_0123456789abcdef0123456789abcdef.part";
        assertThrows(IOException.class, () -> p.downloadPart(part, false));
        p.put("Sample", MIME_TYPE_DIR);
        assertThrows(IOException.class, () -> p.downloadPart(part, true));
        String id = p.downloadPart(part, false);
        assertEquals(ROOT + "/" + part, id);
        assertThrows(IOException.class, () -> p.downloadPart(part, false));
        assertEquals(id, p.downloadPart(part, true));
        assertThrows(IOException.class, () -> p.downloadPart("Sample/Movie.mp4", false));
        assertThrows(IOException.class, () -> p.downloadPart("Sample/untrusted.part", true));
        assertEquals(1, p.creates);
    }

    @Test public void downloadPartProviderSubstitutionsDoNotReplaceOtherFiles() throws Exception {
        Provider p = new Provider();
        p.put("Clip.mp4", FILE);
        p.createSuffix = ".bin";
        String part = ".openaver_0123456789abcdef0123456789abcdef.part";
        assertThrows(IOException.class, () -> p.downloadPart(part, false));
        assertArrayEquals(ORIGINAL, p.data.get(ROOT + "/Clip.mp4"));
        assertFalse(p.entries.containsKey(ROOT + "/" + part));
        assertEquals(1, p.deletes);
    }

    private File source() throws IOException {
        File file = temp.newFile();
        Files.write(file.toPath(), NEW);
        return file;
    }

    private static class Provider extends StorageBridge.Documents {
        final Map<String, Metadata> entries = new HashMap<>();
        final Map<String, byte[]> data = new HashMap<>();
        String queryError;
        String hidden;
        boolean listingError;
        boolean deleteError;
        boolean truncateTemp;
        boolean truncatePublished;
        boolean renameError;
        boolean concurrentTarget;
        boolean wrongType;
        String createSuffix = "";
        String renameSuffix = "";
        int corruptWrites;
        int creates, deletes, streams, writes, renames, moves;

        Provider() throws IOException {
            super(ROOT);
            entries.put(ROOT, new Metadata(ROOT, "Movies", MIME_TYPE_DIR, FLAG_DIR_SUPPORTS_CREATE));
        }

        void put(String path, String mime) throws IOException {
            String id = ROOT + "/" + path;
            entries.put(id, new Metadata(id, path.substring(path.lastIndexOf('/') + 1), mime,
                    FLAG_DIR_SUPPORTS_CREATE));
            if (!MIME_TYPE_DIR.equals(mime)) data.put(id, ORIGINAL);
        }

        @Override Metadata query(String id) throws IOException {
            if (id.equals(queryError)) throw new IOException("query failed");
            return id.equals(hidden) ? null : entries.get(id);
        }

        @Override boolean anyChild(String parent, BiPredicate<String, String> match) throws IOException {
            if (listingError) throw new IOException("directory_check_failed");
            for (Metadata entry : entries.values()) {
                if (entry.id.equals(parent + "/" + entry.name) && match.test(entry.id, entry.name)) return true;
            }
            return false;
        }

        @Override String create(String parent, String mime, String name) throws IOException {
            creates++;
            String id = parent + "/" + name + createSuffix;
            assertFalse("Unexpected replacement", entries.containsKey(id));
            put(id.substring(ROOT.length() + 1), wrongType ? MIME_TYPE_DIR : mime);
            return id;
        }

        @Override String rename(String id, String name) throws IOException {
            renames++;
            if (renameError) return null;
            String next = id.substring(0, id.lastIndexOf('/') + 1) + name + renameSuffix;
            renameSuffix = "";
            return relocate(id, next);
        }

        @Override String move(String id, String from, String to) throws IOException {
            moves++;
            assertEquals(from + "/" + entries.get(id).name, id);
            return relocate(id, to + "/" + entries.get(id).name);
        }

        String relocate(String id, String next) throws IOException {
            assertFalse("Unexpected replacement", entries.containsKey(next));
            Metadata old = entries.remove(id);
            put(next.substring(ROOT.length() + 1), old.directory ? MIME_TYPE_DIR : FILE);
            if (!old.directory) data.put(next, data.remove(id));
            return next;
        }

        @Override boolean remove(String id) {
            deletes++;
            if (deleteError) return false;
            data.remove(id);
            return entries.remove(id) != null;
        }

        @Override byte[] read(String id) { return data.get(id); }

        @Override void write(String id, byte[] value) {
            writes++;
            data.put(id, corruptWrites-- > 0 ? new byte[0] : value);
        }

        @Override long stream(File source, String id) throws IOException {
            streams++;
            assertTrue(id.contains("/.openaver_tmp_"));
            assertTrue(entries.containsKey(id));
            data.put(id, truncateTemp ? new byte[0] : Files.readAllBytes(source.toPath()));
            if (concurrentTarget) put("movie.mkv", FILE);
            return source.length(); // May differ from the amount actually stored.
        }

        @Override long size(String id) {
            return truncatePublished && renames > 0 ? 0 : data.get(id).length;
        }
    }

    @Test public void metadataAndListingFailuresNeverIssueDelete() throws Exception {
        Provider p = new Provider();
        p.put("dir", MIME_TYPE_DIR);
        p.put("dir/child", FILE);
        p.queryError = ROOT + "/dir";
        assertThrows(IOException.class, () -> p.delete("dir", false));
        assertThrows(IOException.class, () -> p.delete("dir", true));
        p.queryError = null;
        p.hidden = ROOT + "/dir";
        assertThrows(IOException.class, () -> p.delete("dir", false));
        assertThrows(IOException.class, () -> p.delete("dir", true));
        p.hidden = null;
        p.listingError = true;
        assertThrows(IOException.class, () -> p.delete("dir", true));
        assertThrows(IOException.class, () -> p.delete("absent", false));
        assertEquals(0, p.deletes);
    }

    @Test public void missingCursorOrFileNotFoundMustAgreeWithParentListing() throws Exception {
        Provider p = new Provider() {
            @Override Metadata query(String id) throws IOException {
                if (id.endsWith("/wrapped")) throw new RuntimeException(new FileNotFoundException());
                if (id.endsWith("/missing")) throw new FileNotFoundException();
                if (id.endsWith("/denied")) throw new SecurityException(new FileNotFoundException());
                return super.query(id);
            }
        };
        assertNull(p.delete("missing", false));
        assertNull(p.delete("wrapped", false));
        assertThrows(IOException.class, () -> p.delete("denied", false));
        p.put("missing", FILE);
        p.put("wrapped", FILE);
        assertThrows(IOException.class, () -> p.delete("missing", false));
        assertThrows(IOException.class, () -> p.writeBytes("wrapped", NEW, true));
        assertEquals(0, p.deletes + p.writes + p.creates);
    }

    @Test public void childCheckRequiresExactMissingErrorAndCompleteListing() throws Exception {
        Provider p = new Provider() {
            @Override Metadata query(String id) throws IOException {
                if (id.equals(ROOT)) return super.query(id);
                String prefix = "Failed to determine if " + id + " is child of " + ROOT + ": ";
                String missing = prefix + "java.io.FileNotFoundException: Can't find file for " + id;
                if (id.endsWith("/denied")) throw new SecurityException(missing);
                if (id.endsWith("/other")) throw new IllegalArgumentException(prefix + "java.io.IOException");
                if (id.endsWith("/unrelated")) throw new IllegalArgumentException("Bad path: java.io.FileNotFoundException");
                if (id.endsWith("/cause")) throw new IllegalArgumentException(missing, new SecurityException());
                throw new IllegalArgumentException(missing);
            }
        };
        assertNull(p.delete("absent", false));
        for (String path : new String[]{"denied", "other", "unrelated", "cause"}) {
            assertThrows(IOException.class, () -> p.delete(path, false));
        }
        p.put("present", FILE);
        assertThrows(IOException.class, () -> p.delete("present", false));
        p.listingError = true;
        assertThrows(IOException.class, () -> p.writeBytes("absent", NEW, true));
        assertEquals(0, p.deletes + p.writes + p.creates);
    }

    @Test public void incompleteMetadataIsNeverAFile() throws Exception {
        assertThrows(IOException.class, () -> new Metadata(null, "dir", FILE, 0));
        assertThrows(IOException.class, () -> new Metadata("id", "dir", null, 0));
        assertThrows(IOException.class, () -> new Metadata("id", "dir", "", 0));
        assertThrows(IOException.class, () -> new Metadata("id", "dir", "unknown", 0));
        assertThrows(IOException.class, () -> new Metadata("id", "dir", MIME_TYPE_DIR + " ", 0));
        assertTrue(new Metadata("id", "dir", "VND.ANDROID.DOCUMENT/DIRECTORY", 0).directory);
        Provider p = new Provider();
        p.entries.put(ROOT + "/dir", new Metadata("other", "dir", FILE, 0));
        assertThrows(IOException.class, () -> p.delete("dir", false));
        assertEquals(0, p.deletes);
    }

    @Test public void deletionRequiresCorrectKindAndEmptyDirectory() throws Exception {
        Provider p = new Provider();
        p.put("dir", MIME_TYPE_DIR);
        p.put("dir/file", FILE);
        assertEquals("cannot_delete_tree_root", p.delete("", true));
        assertEquals("not_a_directory", p.delete("dir/file", true));
        assertEquals("not_a_file", p.delete("dir", false));
        assertEquals("directory_not_empty", p.delete("dir", true));
        assertEquals(0, p.deletes);
        assertNull(p.delete("dir/file", false));
        assertEquals("not_a_file", p.delete("dir", false));
        assertNull(p.delete("dir", true));
        assertNull(p.delete("dir/file", false));
        assertNull(p.delete("dir", true));
        assertEquals(2, p.deletes);
        p.hidden = ROOT;
        assertThrows(IOException.class, () -> p.delete("dir", true));
    }

    @Test public void failedLookupCannotCreateOrTruncate() throws Exception {
        Provider p = new Provider();
        p.put("movie.nfo", FILE);
        p.queryError = ROOT + "/movie.nfo";
        assertThrows(IOException.class, () -> p.writeBytes("movie.nfo", NEW, true));
        p.queryError = null;
        p.hidden = ROOT + "/movie.nfo";
        assertThrows(IOException.class, () -> p.writeBytes("movie.nfo", NEW, true));
        assertThrows(IOException.class, () -> p.copy(source(), "movie.nfo", true));
        p.listingError = true;
        assertThrows(IOException.class, () -> p.directory("new", true));
        assertEquals(0, p.creates + p.writes + p.deletes);
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/movie.nfo"));
    }

    @Test public void rejectsUnexpectedNamesAndKindsBeforeWriting() throws Exception {
        Provider p = new Provider();
        p.createSuffix = " (1)";
        assertThrows(IOException.class, () -> p.directory("new", true));
        assertThrows(IOException.class, () -> p.writeBytes("poster.jpg", NEW, true));
        assertThrows(IOException.class, () -> p.copy(source(), "movie.mkv", true));
        assertEquals(3, p.deletes);
        assertEquals(1, p.entries.size());
        p.createSuffix = "";
        p.wrongType = true;
        assertThrows(IOException.class, () -> p.writeBytes("movie.nfo", NEW, true));
        assertEquals(3, p.deletes); // Never request recursive cleanup of a directory.
        p.put("file", FILE);
        assertThrows(IOException.class, () -> p.directory("file/sub", true));
        assertEquals(0, p.writes + p.streams);
    }

    @Test public void transferRejectsWrongSourceAndOccupiedTargetsBeforeMutation() throws Exception {
        Provider p = new Provider();
        p.put("old.mkv", FILE);
        p.put("OLD.MKV", FILE);
        assertEquals("target_exists", p.transfer("old.mkv", "OLD.MKV", false));
        assertEquals("cross_directory_not_supported", p.transfer("old.mkv", "sub/new.mkv", false));
        assertEquals("cannot_move_tree_root", p.transfer("", "new", true));
        p.put("new.mkv", FILE);
        assertThrows(IOException.class, () -> p.transfer("old.mkv", "new.mkv", true));
        p.hidden = ROOT + "/new.mkv";
        assertThrows(IOException.class, () -> p.transfer("old.mkv", "new.mkv", false));
        p.entries.put(ROOT + "/old.mkv", new Metadata(ROOT + "/old.mkv", "wrong", FILE, 0));
        assertEquals("document_name_mismatch", p.transfer("old.mkv", "other.mkv", false));
        assertEquals(0, p.moves + p.renames + p.deletes + p.creates);
    }

    @Test public void renameVerifiesEachCaseOnlyStepAndRestoresChosenNames() throws Exception {
        for (String target : new String[]{"new.mkv", "OLD.MKV"}) {
            Provider p = new Provider();
            p.put("old.mkv", FILE);
            p.renameSuffix = " (1)";
            assertThrows(IOException.class, () -> p.transfer("old.mkv", target, false));
            assertArrayEquals(ORIGINAL, p.read(ROOT + "/old.mkv"));
            assertEquals(2, p.entries.size());
            assertEquals(2, p.renames);
            assertNull(p.transfer("old.mkv", target, true));
            assertArrayEquals(ORIGINAL, p.read(ROOT + "/" + target));
        }
        Provider p = new Provider() {
            @Override String rename(String id, String name) throws IOException {
                return super.rename(id, name.equals("OLD.MKV") ? "OLD (1).MKV" : name);
            }
        };
        p.put("old.mkv", FILE);
        assertThrows(IOException.class, () -> p.transfer("old.mkv", "OLD.MKV", true));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/old.mkv"));
        assertEquals(3, p.renames);
        assertEquals(2, p.entries.size());
    }

    @Test public void crossDirectoryMovePreservesIntermediateNamesAndDirectories() throws Exception {
        Provider p = new Provider();
        p.put("old.mkv", FILE);
        p.put("sub", MIME_TYPE_DIR);
        p.put("sub/old.mkv", FILE);
        p.data.put(ROOT + "/sub/old.mkv", NEW);
        assertNull(p.transfer("old.mkv", "sub/new.mkv", true));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/sub/new.mkv"));
        assertArrayEquals(NEW, p.read(ROOT + "/sub/old.mkv"));
        assertNull(p.read(ROOT + "/old.mkv"));
        assertEquals(4, p.entries.size());
        p.put("dir", MIME_TYPE_DIR);
        assertNull(p.transfer("dir", "sub/dir", true));
        assertTrue(p.entries.get(ROOT + "/sub/dir").directory);
        assertEquals(0, p.deletes);
    }

    @Test public void moveAndFinalRenameBothRejectProviderCollisionSuffixes() throws Exception {
        for (boolean onMove : new boolean[]{true, false}) {
            Provider p = new Provider() {
                @Override String move(String id, String from, String to) throws IOException {
                    if (onMove && moves == 0) {
                        moves++;
                        return relocate(id, to + "/old (1).mkv");
                    }
                    return super.move(id, from, to);
                }
                @Override String rename(String id, String name) throws IOException {
                    return super.rename(id, name.equals("new.mkv") ? "new (1).mkv" : name);
                }
            };
            p.put("old.mkv", FILE);
            p.put("new (1).mkv", FILE);
            p.data.put(ROOT + "/new (1).mkv", NEW);
            String target = onMove ? "sub/old.mkv" : "sub/new.mkv";
            assertThrows(IOException.class, () -> p.transfer("old.mkv", target, true));
            assertArrayEquals(ORIGINAL, p.read(ROOT + "/old.mkv"));
            assertArrayEquals(NEW, p.read(ROOT + "/new (1).mkv"));
            assertEquals(4, p.entries.size());
            assertEquals(0, p.deletes);
        }
    }

    @Test public void failedFinalRenameRollsBackAndVerifiesTheReverseMove() throws Exception {
        Provider p = new Provider() {
            @Override String move(String id, String from, String to) throws IOException {
                if (moves == 3) return relocate(id, to + "/old (1).mkv");
                return super.move(id, from, to);
            }
        };
        p.put("old.mkv", FILE);
        p.renameError = true;
        IOException error = assertThrows(IOException.class, () -> p.transfer("old.mkv", "sub/new.mkv", true));
        assertEquals("rename_failed", error.getMessage());
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/old.mkv"));
        error = assertThrows(IOException.class, () -> p.transfer("old.mkv", "sub/new.mkv", true));
        assertTrue(error.getMessage().contains("restore_failed"));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/old (1).mkv"));
        assertEquals(0, p.deletes);
    }

    @Test public void rechecksTargetAfterMovingAndNeverOverwritesOnRestore() throws Exception {
        for (boolean occupied : new boolean[]{false, true}) {
            Provider p = new Provider() {
                @Override String move(String id, String from, String to) throws IOException {
                    String next = super.move(id, from, to);
                    if (moves == 1) {
                        put("sub/new.mkv", FILE);
                        if (occupied) put("old.mkv", FILE);
                    }
                    return next;
                }
            };
            p.put("old.mkv", FILE);
            p.data.put(ROOT + "/old.mkv", NEW);
            IOException error = assertThrows(IOException.class, () -> p.transfer("old.mkv", "sub/new.mkv", true));
            assertEquals(occupied, error.getMessage().contains("restore_failed"));
            assertArrayEquals(ORIGINAL, p.read(ROOT + "/sub/new.mkv"));
            assertArrayEquals(occupied ? ORIGINAL : NEW, p.read(ROOT + "/old.mkv"));
            assertArrayEquals(occupied ? NEW : null, p.read(ROOT + "/sub/old.mkv"));
            assertEquals(0, p.renames + p.deletes);
        }
    }

    @Test public void untrustedReturnOrMetadataNeverRedirectsRollbackToSibling() throws Exception {
        Provider p = new Provider() {
            @Override String rename(String id, String name) throws IOException {
                renames++;
                if (name.equals("new.mkv")) return ROOT + "/sibling.mkv";
                String result = relocate(id, ROOT + "/" + name);
                entries.put(result, new Metadata(result, "wrong.mkv", FILE, 0));
                return result;
            }
        };
        p.put("old.mkv", FILE);
        p.put("sibling.mkv", FILE);
        assertThrows(IOException.class, () -> p.transfer("old.mkv", "new.mkv", true));
        IOException error = assertThrows(IOException.class, () -> p.transfer("old.mkv", "other.mkv", true));
        assertTrue(error.getMessage().contains("restore_failed"));
        assertEquals(2, p.renames);
        assertEquals(0, p.deletes);
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/sibling.mkv"));
    }

    @Test public void failedCreateAndPublicationNeverCleanUpExistingSiblings() throws Exception {
        Provider p = new Provider() {
            @Override String create(String parent, String mime, String name) throws IOException {
                if (name.equals("new.jpg")) return ROOT + "/existing.jpg";
                if (name.equals("newdir")) return ROOT + "/existingdir";
                return super.create(parent, mime, name);
            }
            @Override String rename(String id, String name) {
                renames++;
                return ROOT + "/existing.jpg";
            }
        };
        p.put("existing.jpg", FILE);
        p.put("existingdir", MIME_TYPE_DIR);
        p.put("a.nfo.xml", FILE);
        assertThrows(IOException.class, () -> p.writeBytes("new.jpg", NEW, true));
        assertThrows(IOException.class, () -> p.directory("newdir", true));
        assertThrows(IOException.class, () -> p.writeBytes("a.nfo", NEW, true));
        assertEquals(0, p.deletes + p.writes);
        assertThrows(IOException.class, () -> p.copy(source(), "movie.mkv", true));
        assertEquals(1, p.deletes); // Only the staging file.
        assertEquals(2, p.renames);
        assertEquals(4, p.entries.size());
        assertTrue(p.entries.containsKey(ROOT + "/existingdir"));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/existing.jpg"));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/a.nfo.xml"));
    }

    @Test public void legacyNfoPrefersUnnumberedThenLowestNumber() throws Exception {
        Provider p = new Provider();
        p.put("a.nfo (3).xml", FILE);
        p.put("a.nfo (1).xml", FILE);
        p.put("a.nfo.xml", FILE);
        p.writeBytes("a.nfo", NEW, false);
        assertArrayEquals(NEW, p.read(ROOT + "/a.nfo"));
        assertNull(p.read(ROOT + "/a.nfo.xml"));
        assertNull(p.delete("a.nfo", false));
        assertThrows(IOException.class, () -> p.copy(source(), "a.nfo", true));
        p.writeBytes("a.nfo", NEW, true);
        assertNull(p.read(ROOT + "/a.nfo (1).xml"));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/a.nfo (3).xml"));
        assertEquals(0, p.creates);
    }

    @Test public void verifiesLegacyAliasRenameBeforeOpeningForWrite() throws Exception {
        Provider p = new Provider();
        p.put("MOVIE.NFO (32).XML", FILE);
        p.renameSuffix = " (1)";
        assertThrows(IOException.class, () -> p.writeBytes("movie.nfo", NEW, true));
        assertEquals(2, p.renames);
        assertEquals(0, p.writes + p.creates + p.deletes);
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/MOVIE.NFO (32).XML"));
        assertNull(p.read(ROOT + "/movie.nfo (1)"));
    }

    @Test public void failedAliasWriteRestoresOriginalNameAndBytes() throws Exception {
        Provider p = new Provider();
        p.put("a.nfo.xml", FILE);
        p.corruptWrites = 1;
        assertThrows(IOException.class, () -> p.writeBytes("a.nfo", NEW, true));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/a.nfo.xml"));
        assertNull(p.read(ROOT + "/a.nfo"));
        assertEquals(2, p.renames);
    }

    @Test public void verifiesRollbackAndReportsRestoreFailure() throws Exception {
        Provider p = new Provider();
        p.put("poster.jpg", FILE);
        p.corruptWrites = 1;
        assertThrows(IOException.class, () -> p.writeBytes("poster.jpg", NEW, false));
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/poster.jpg"));
        p.corruptWrites = 2;
        IOException failure = assertThrows(IOException.class, () -> p.writeBytes("poster.jpg", NEW, false));
        assertTrue(failure.getMessage().contains("restore_failed"));
        p.corruptWrites = 1;
        assertThrows(IOException.class, () -> p.writeBytes("new.png", NEW, true));
        assertFalse(p.entries.containsKey(ROOT + "/new.png"));
    }

    @Test public void copyPublishesOnlyAfterVerificationAndLeavesSource() throws Exception {
        File source = source();
        Provider p = new Provider();
        p.copy(source, "sub/movie.mkv", true);
        assertArrayEquals(NEW, p.read(ROOT + "/sub/movie.mkv"));
        assertArrayEquals(NEW, Files.readAllBytes(source.toPath()));
        assertEquals(1, p.streams);
        assertEquals(1, p.renames);
        assertEquals(3, p.entries.size());
    }

    @Test public void streamErrorOrFailedRecheckRemovesOnlyStagingFile() throws Exception {
        Provider p = new Provider() {
            @Override long stream(File source, String id) throws IOException {
                super.stream(source, id);
                if (streams == 1) throw new IOException("disk full");
                listingError = true;
                return source.length();
            }
        };
        File file = source();
        assertThrows(IOException.class, () -> p.copy(file, "movie.mkv", true));
        assertThrows(IOException.class, () -> p.copy(file, "movie.mkv", true));
        assertEquals(2, p.deletes);
        assertEquals(0, p.renames);
        assertEquals(1, p.entries.size());
        assertArrayEquals(NEW, Files.readAllBytes(file.toPath()));
    }

    @Test public void refusesExistingAndRacingTargets() throws Exception {
        Provider p = new Provider();
        p.concurrentTarget = true;
        assertThrows(IOException.class, () -> p.copy(source(), "movie.mkv", true));
        assertEquals(1, p.deletes);
        assertEquals(0, p.renames);
        assertThrows(IOException.class, () -> p.copy(source(), "movie.mkv", true));
        assertEquals(1, p.streams);
        assertArrayEquals(ORIGINAL, p.read(ROOT + "/movie.mkv"));
        assertEquals(2, p.entries.size());
    }

    @Test public void rejectsShortWritesRenameFailureAndWrongPublishedNameOrSize() throws Exception {
        File source = source();
        Provider p = new Provider();
        p.truncateTemp = true;
        assertThrows(IOException.class, () -> p.copy(source, "movie.mkv", true));
        assertEquals(0, p.renames);
        p.truncateTemp = false;
        p.renameError = true;
        assertThrows(IOException.class, () -> p.copy(source, "movie.mkv", true));
        p.renameError = false;
        p.renameSuffix = " (1)";
        assertThrows(IOException.class, () -> p.copy(source, "movie.mkv", true));
        p.renameSuffix = "";
        p.truncatePublished = true;
        assertThrows(IOException.class, () -> p.copy(source, "movie.mkv", true));
        assertEquals(4, p.deletes);
        assertEquals(1, p.entries.size());
        assertArrayEquals(NEW, Files.readAllBytes(source.toPath()));
        p.deleteError = true;
        IOException failure = assertThrows(IOException.class, () -> p.copy(source, "movie.mkv", true));
        assertTrue(failure.getMessage().contains("cleanup_failed"));
    }

    @Test public void requiresMountedReadablePathAndWritableCoveredDirectory() throws Exception {
        String missing = temp.getRoot().toPath().resolve("no-directory").toString();
        assertEquals("unavailable", StorageBridge.directoryAccess(java.util.List.of(missing)).get(missing));
        assertTrue(StorageBridge.directoryAccess(null).isEmpty());
        Provider p = new Provider();
        p.put("sub", MIME_TYPE_DIR);
        assertEquals("unavailable", StorageBridge.classifyAccess("unmounted", true, ROOT, LIBRARY, p));
        assertEquals("direct", StorageBridge.classifyAccess("mounted", true, null, LIBRARY, null));
        assertEquals("readonly", StorageBridge.classifyAccess("mounted_ro", true, ROOT, LIBRARY, p));
        assertEquals("saf", StorageBridge.classifyAccess("mounted", false, ROOT, LIBRARY + "/sub", p));
        assertEquals("outside", StorageBridge.classifyAccess("mounted", false, ROOT, LIBRARY + "2", p));
        assertEquals("outside", StorageBridge.classifyAccess("mounted", false, ROOT, "/storage/5555-FFFF/Movies", p));
        assertEquals("readonly", StorageBridge.classifyAccess("mounted", false, ROOT, LIBRARY, null));
        p.entries.put(ROOT, new Metadata(ROOT, "Movies", MIME_TYPE_DIR, 0));
        assertEquals("readonly", StorageBridge.classifyAccess("mounted", false, ROOT, LIBRARY, p));
        p.queryError = ROOT;
        assertEquals("readonly", StorageBridge.classifyAccess("mounted", false, ROOT, LIBRARY, p));
        assertEquals(0, p.creates + p.deletes + p.writes + p.streams + p.renames);
    }
}
