package dev.openaver.mobile;

import android.graphics.Bitmap;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.media.MediaMetadataRetriever;
import android.os.Process;
import android.net.Uri;
import android.util.LruCache;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.util.Locale;

/** Called by the private Chaquopy library worker. Never accepts a network URL. */
public final class AndroidMediaProbe {
    private AndroidMediaProbe() {}

    // Reuse the library probe when available. Never open a URL or run the
    // extractor on the UI thread. An incomplete track list is not proof of silence.
    private static final class AudioCache {
        static final LruCache<String, Boolean> values = new LruCache<>(128);
    }

    private static String audioKey(File file) {
        return file.getPath() + "\n" + file.length() + ":" + file.lastModified();
    }

    static Boolean playbackHasAudio(String uri) {
        if (uri == null) return null;
        try {
            Uri local = Uri.parse(uri);
            if (!"file".equals(local.getScheme()) || local.getPath() == null
                    || (local.getAuthority() != null && !local.getAuthority().isEmpty())) return null;
            File file = new File(local.getPath());
            if (!file.isAbsolute() || !file.isFile() || file.length() < 8
                    || !file.equals(file.getCanonicalFile())) return null;
            String key = audioKey(file);
            Boolean known = AudioCache.values.get(key);
            if (known != null) return known;
            try (FileInputStream input = new FileInputStream(file)) {
                MediaExtractor extractor = new MediaExtractor();
                try {
                    extractor.setDataSource(input.getFD());
                    int count = extractor.getTrackCount();
                    if (count <= 0 || count > 128) return null;
                    boolean video = false, audio = false;
                    for (int i = 0; i < count; i++) {
                        String mime = extractor.getTrackFormat(i).getString(MediaFormat.KEY_MIME);
                        if (mime == null) return null;
                        if (mime.startsWith("audio/")) audio = true;
                        if (mime.startsWith("video/")) video = true;
                    }
                    if (!video || !key.equals(audioKey(file))) return null;
                    AudioCache.values.put(key, audio);
                    return audio;
                } finally {
                    extractor.release();
                }
            }
        } catch (Exception ignored) {
            return null;
        }
    }

    private static double number(MediaFormat format, String key) {
        if (!format.containsKey(key)) return 0;
        try {
            Number value = format.getNumber(key);
            return value == null ? 0 : value.doubleValue();
        } catch (RuntimeException ignored) {
            return 0;
        }
    }

    private static long field(MediaMetadataRetriever reader, int key) {
        try {
            return Long.parseLong(reader.extractMetadata(key));
        } catch (RuntimeException ignored) {
            return 0;
        }
    }

    // Android's extractor can report caption tracks under application/*.
    static boolean isSubtitle(String mime) {
        if (mime == null) return false;
        if (mime.startsWith("text/")) return true;
        if (!mime.startsWith("application/")) return false;
        switch (mime.substring("application/".length())) {
            case "x-subrip":
            case "subrip":
            case "ttml+xml":
            case "x-quicktime-tx3g":
            case "x-mp4-vtt":
            case "x-mp4-cea-608":
            case "cea-608":
            case "cea-708":
            case "x-ssa":
            case "x-ass":
            case "vobsub":
            case "pgs":
            case "dvbsubs":
            case "x-matroska-subtitle":
                return true;
            default:
                return false;
        }
    }

    private static String label(String mime) {
        if (mime == null) return "";
        switch (mime) {
            case "video/avc": return "H.264";
            case "video/hevc": return "HEVC";
            case "video/av01": return "AV1";
            case "video/x-vnd.on2.vp9": return "VP9";
            case "video/x-vnd.on2.vp8": return "VP8";
            case "video/mp4v-es": return "MPEG-4";
            case "video/dolby-vision": return "Dolby Vision";
            case "audio/mp4a-latm": return "AAC";
            case "audio/mpeg": return "MP3";
            case "audio/raw": return "PCM";
            case "audio/ac3": return "AC-3";
            case "audio/eac3": return "E-AC-3";
            default:
                return mime.startsWith("video/") || mime.startsWith("audio/")
                        ? mime.substring(6).toUpperCase(Locale.ROOT) : "";
        }
    }

    /** One explicitly requested frame. A descriptor cannot redirect the decoder to a URL. */
    public static byte[] frame(String path, long atMs, int percent) {
        final byte[] none = new byte[0];
        if (path == null || !path.startsWith("/") || atMs < -1 || percent < 1 || percent > 99) {
            return none;
        }
        File file = new File(path);
        try {
            if (!file.isFile() || !file.getCanonicalPath().equals(path)) return none;
            try (FileInputStream input = new FileInputStream(file);
                 MediaMetadataRetriever reader = new MediaMetadataRetriever()) {
                reader.setDataSource(input.getFD());
                long duration = field(reader, MediaMetadataRetriever.METADATA_KEY_DURATION);
                long width = field(reader, MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH);
                long height = field(reader, MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT);
                if (duration <= 0 || duration > 604800000L || width <= 0 || height <= 0) return none;
                long point = atMs < 0 ? duration * percent / 100 : Math.min(atMs, duration - 1);
                double scale = Math.min(1.0, 1024.0 / Math.max(width, height));
                int w = Math.max(1, (int) Math.round(width * scale));
                int h = Math.max(1, (int) Math.round(height * scale));
                // Seek to keyframes for cheap previews. Use the exact position for
                // a paused player and short videos that can share a single keyframe.
                int exact = MediaMetadataRetriever.OPTION_CLOSEST;
                int key = MediaMetadataRetriever.OPTION_CLOSEST_SYNC;
                boolean fast = atMs < 0 && duration >= 60_000;
                Bitmap bitmap;
                try {
                    bitmap = reader.getScaledFrameAtTime(point * 1000, fast ? key : exact, w, h);
                } catch (RuntimeException unsupported) {
                    bitmap = null;
                }
                if (bitmap == null) {
                    bitmap = reader.getScaledFrameAtTime(point * 1000, fast ? exact : key, w, h);
                }
                if (bitmap == null) return none;
                try {
                    ByteArrayOutputStream bytes = new ByteArrayOutputStream(96 * 1024);
                    return bitmap.compress(Bitmap.CompressFormat.JPEG, 91, bytes)
                            ? bytes.toByteArray() : none;
                } finally {
                    bitmap.recycle();
                }
            }
        } catch (Exception | LinkageError | OutOfMemoryError unavailable) {
            return none;
        }
    }

    public static String inspect(String path) {
        if (path == null || !path.startsWith("/")) return "{}";
        File file = new File(path);
        try {
            if (!file.isFile() || !file.getCanonicalPath().equals(path) || file.length() < 8) {
                return "{}";
            }
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
            MediaFormat track = null;
            int audioTracks = 0, channels = 0;
            int subtitleTracks = 0;
            boolean inspectedTracks = false;
            String trackKey = audioKey(file);
            String audioCodec = "";
            long best = 0;
            try (FileInputStream input = new FileInputStream(file)) {
                MediaExtractor extractor = new MediaExtractor();
                try {
                    extractor.setDataSource(input.getFD());
                    int count = Math.min(128, extractor.getTrackCount());
                    for (int i = 0; i < count; i++) {
                        MediaFormat candidate = extractor.getTrackFormat(i);
                        String mime = candidate.getString(MediaFormat.KEY_MIME);
                        if (mime != null && mime.startsWith("audio/")) {
                            if (++audioTracks == 1) {
                                audioCodec = label(mime);
                                channels = (int) number(candidate, MediaFormat.KEY_CHANNEL_COUNT);
                            }
                            continue;
                        }
                        if (isSubtitle(mime)) {
                            subtitleTracks++;
                        }
                        if (mime == null || !mime.startsWith("video/")) continue;
                        long area = (long) number(candidate, MediaFormat.KEY_WIDTH)
                                * (long) number(candidate, MediaFormat.KEY_HEIGHT);
                        if (track == null || area > best) {
                            best = area;
                            track = candidate;
                        }
                    }
                    inspectedTracks = track != null && count == extractor.getTrackCount();
                    if (inspectedTracks && trackKey.equals(audioKey(file))) {
                        AudioCache.values.put(trackKey, audioTracks > 0);
                    }
                } finally {
                    extractor.release();
                }
            } catch (Exception ignored) {
                // Some containers expose more complete metadata through the retriever.
            }
            int width = 0, height = 0, rotation = 0;
            long duration = 0;
            String codec = "";
            double fps = 0;
            if (track != null) {
                width = (int) number(track, MediaFormat.KEY_WIDTH);
                height = (int) number(track, MediaFormat.KEY_HEIGHT);
                duration = (long) number(track, MediaFormat.KEY_DURATION) / 1000;
                rotation = (int) number(track, MediaFormat.KEY_ROTATION);
                codec = label(track.getString(MediaFormat.KEY_MIME));
                fps = number(track, MediaFormat.KEY_FRAME_RATE);
            }
            if (width <= 0 || height <= 0 || duration <= 0 || fps <= 0) {
                try (FileInputStream input = new FileInputStream(file)) {
                    MediaMetadataRetriever reader = new MediaMetadataRetriever();
                    try {
                        reader.setDataSource(input.getFD());
                        if (width <= 0 || height <= 0) {
                            width = (int) field(reader, MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH);
                            height = (int) field(reader, MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT);
                            rotation = (int) field(reader, MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION);
                        }
                        if (duration <= 0) duration = field(reader, MediaMetadataRetriever.METADATA_KEY_DURATION);
                        long frames = field(reader, MediaMetadataRetriever.METADATA_KEY_VIDEO_FRAME_COUNT);
                        if (fps <= 0 && duration > 0 && frames > 0) fps = 1000.0 * frames / duration;
                    } finally {
                        reader.release();
                    }
                } catch (Exception ignored) {
                    // Retain any usable stream information from the extractor.
                }
            }
            if (width <= 0 || height <= 0) return "{}";
            JSONObject data = new JSONObject();
            boolean rotated = rotation == 90 || rotation == 270;
            data.put("width", rotated ? height : width);
            data.put("height", rotated ? width : height);
            if (inspectedTracks) data.put("subtitle_tracks", subtitleTracks);
            if (!codec.isEmpty()) data.put("codec", codec);
            if (audioTracks > 0) {
                data.put("audio_tracks", audioTracks);
                if (!audioCodec.isEmpty()) data.put("audio_codec", audioCodec);
                if (channels > 0) data.put("audio_channels", channels);
            }
            if (fps > 0 && fps < 1000) data.put("fps", Math.round(fps * 100.0) / 100.0);
            if (duration > 0) {
                data.put("duration_ms", duration);
                data.put("bitrate", Math.round(file.length() * 8000.0 / duration));
            }
            return data.toString();
        } catch (Exception | LinkageError unreadable) {
            return "{}";
        }
    }
}
