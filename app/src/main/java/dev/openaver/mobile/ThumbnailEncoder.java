package dev.openaver.mobile;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Build;

import java.io.ByteArrayOutputStream;
import java.io.IOException;

/** Android WebP backend for Chaquopy builds of Pillow without libwebp. */
public final class ThumbnailEncoder {
    private ThumbnailEncoder() {}

    // Python owns the cache file, lock and two-worker limit. This class never writes to storage.
    public static byte[] encode(String path, int maxWidth, int quality) throws IOException {
        return encodeTimed(path, maxWidth, quality).payload;
    }

    public static final class Encoded {
        public final byte[] payload;
        public final long decodeMicros;
        public final long encodeMicros;

        Encoded(byte[] payload, long decodeMicros, long encodeMicros) {
            this.payload = payload;
            this.decodeMicros = decodeMicros;
            this.encodeMicros = encodeMicros;
        }
    }

    public static Encoded encodeTimed(String path, int maxWidth, int quality) throws IOException {
        long start = System.nanoTime();
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        BitmapFactory.decodeFile(path, options);
        int width = options.outWidth;
        int height = options.outHeight;
        if (width < 1 || height < 1 || maxWidth < 1 || quality < 0 || quality > 100) {
            throw new IOException("Invalid thumbnail input");
        }
        int outWidth = Math.min(width, maxWidth);
        int outHeight = Math.max(1, (int) Math.round((double) height * outWidth / width));
        int sample = 1;
        while (width / sample >= 2L * outWidth) {
            sample *= 2;
        }
        // Bound allocations even for corrupted or extremely tall sources.
        if (outHeight > 8192 || (long) width * height / sample / sample > 8_000_000L) {
            throw new IOException("Unsupported thumbnail dimensions");
        }
        options.inJustDecodeBounds = false;
        options.inSampleSize = sample;
        options.inScaled = false;
        Bitmap source = BitmapFactory.decodeFile(path, options);
        if (source == null) throw new IOException("Cannot decode cover");
        Bitmap scaled = null;
        try {
            scaled = Bitmap.createScaledBitmap(source, outWidth, outHeight, true);
            long encodeStart = System.nanoTime();
            ByteArrayOutputStream buffer = new ByteArrayOutputStream(32768);
            if (!scaled.compress(webpFormat(), quality, buffer) || buffer.size() == 0) {
                throw new IOException("Cannot encode thumbnail");
            }
            return new Encoded(buffer.toByteArray(), (encodeStart - start) / 1000,
                    (System.nanoTime() - encodeStart) / 1000);
        } finally {
            if (scaled != null && scaled != source) scaled.recycle();
            source.recycle();
        }
    }

    /** Decode only the working image. Python keeps the original WebP for storage. */
    public static byte[] decodeWebpPortrait(byte[] data, int maxPixels) throws IOException {
        if (data == null || data.length < 12 || data.length > 20 * 1024 * 1024) {
            throw new IOException("Invalid portrait input");
        }
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, options);
        int w = options.outWidth;
        int h = options.outHeight;
        if (w < 1 || h < 1 || !"image/webp".equals(options.outMimeType)) {
            throw new IOException("Invalid WebP portrait");
        }
        if ((long) w * h > Math.min(maxPixels, 50_000_000)) return new byte[0];
        options.inJustDecodeBounds = false;
        options.inScaled = false;
        options.inSampleSize = 1;
        while (Math.max(w, h) / options.inSampleSize > 1280) options.inSampleSize *= 2;
        Bitmap bitmap = BitmapFactory.decodeByteArray(data, 0, data.length, options);
        if (bitmap == null) throw new IOException("Cannot read WebP portrait");
        try {
            ByteArrayOutputStream preview = new ByteArrayOutputStream(32768);
            if (!bitmap.compress(Bitmap.CompressFormat.JPEG, 93, preview)) {
                throw new IOException("Cannot prepare portrait preview");
            }
            return preview.toByteArray();
        } finally {
            bitmap.recycle();
        }
    }

    @SuppressWarnings("deprecation")
    private static Bitmap.CompressFormat webpFormat() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            return Bitmap.CompressFormat.WEBP_LOSSY;
        }
        return Bitmap.CompressFormat.WEBP;
    }
}
