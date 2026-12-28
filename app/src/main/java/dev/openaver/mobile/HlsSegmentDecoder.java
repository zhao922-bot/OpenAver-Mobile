package dev.openaver.mobile;

import java.security.GeneralSecurityException;
import javax.crypto.Cipher;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** Streaming JCA adapter for an authorized HLS identity segment (RFC 8216 §4.3.2.4).
 * No URL handling, persistent material, key discovery or DRM support.
 */
public final class HlsSegmentDecoder {
    private final Cipher cipher;

    public HlsSegmentDecoder(byte[] key, byte[] iv) throws GeneralSecurityException {
        if (key == null || key.length != 16 || iv == null || iv.length != 16) {
            throw new GeneralSecurityException("Invalid HLS metadata");
        }
        cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new IvParameterSpec(iv));
    }

    public byte[] update(byte[] input) {
        return cipher.update(input);
    }

    public byte[] finish() throws GeneralSecurityException {
        return cipher.doFinal();
    }
}
