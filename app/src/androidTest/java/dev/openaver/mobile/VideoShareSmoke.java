package dev.openaver.mobile;

import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.MediaMetadataRetriever;
import android.net.Uri;
import android.os.ParcelFileDescriptor;

import java.io.File;
import java.io.IOException;

/** Exercises the fallback provider against the configured library and Android's media stack. */
public final class VideoShareSmoke {
    private VideoShareSmoke() {}

    public static boolean verify(Context context, File video) throws IOException {
        Uri uri = VideoShareProvider.createShare(context, Uri.fromFile(video).toString());
        if (uri == null) {
            throw new AssertionError("Could not share the unindexed library video");
        }
        try {
            ContentResolver resolver = context.getContentResolver();
            if (!"video/mp4".equals(resolver.getType(uri))) {
                throw new AssertionError("Unexpected MIME type for the shared MP4");
            }
            try (ParcelFileDescriptor descriptor = resolver.openFileDescriptor(uri, "r");
                 MediaMetadataRetriever metadata = new MediaMetadataRetriever()) {
                if (descriptor == null || descriptor.getStatSize() != video.length()) {
                    throw new AssertionError("Video share did not open the selected file");
                }
                metadata.setDataSource(descriptor.getFileDescriptor());
                if (!"yes".equals(metadata.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_VIDEO))) {
                    throw new AssertionError("Android could not read the shared video track");
                }
            }
            Intent view = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, "video/mp4");
            return context.getPackageManager().queryIntentActivities(view, PackageManager.MATCH_DEFAULT_ONLY)
                    .stream().anyMatch(handler -> handler.activityInfo != null
                            && handler.activityInfo.exported
                            && (handler.activityInfo.permission == null
                                || context.checkSelfPermission(handler.activityInfo.permission)
                                        == PackageManager.PERMISSION_GRANTED));
        } finally {
            VideoShareProvider.discardShare(context, uri);
        }
    }
}
