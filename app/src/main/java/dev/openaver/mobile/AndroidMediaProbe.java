package dev.openaver.mobile;

import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.media.MediaMetadataRetriever;
import android.os.Process;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.util.Locale;

/** Called by the private Chaquopy library worker. Never accepts a network URL. */
public final class AndroidMediaProbe {
    private AndroidMediaProbe() {}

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
                        if (mime == null || !mime.startsWith("video/")) continue;
                        long area = (long) number(candidate, MediaFormat.KEY_WIDTH)
                                * (long) number(candidate, MediaFormat.KEY_HEIGHT);
                        if (track == null || area > best) {
                            best = area;
                            track = candidate;
                        }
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
