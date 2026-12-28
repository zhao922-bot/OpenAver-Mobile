package dev.openaver.mobile;

import static org.junit.Assert.*;
import java.io.ByteArrayOutputStream;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.junit.Test;

public class HlsSegmentDecoderTest {
    @Test public void roundTripsSyntheticSegmentsWithUnalignedReads() throws Exception {
        SecureRandom rand = new SecureRandom();
        for (int size : new int[]{564, 188*2000, 7200, 65537}) {
            byte[] plain = new byte[size], key = new byte[16], iv = new byte[16];
            rand.nextBytes(plain);
            rand.nextBytes(key);
            rand.nextBytes(iv);
            Cipher source = Cipher.getInstance("AES/CBC/PKCS5Padding");
            source.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key,"AES"),new IvParameterSpec(iv));
            byte[] sample = source.doFinal(plain);
            HlsSegmentDecoder reader = new HlsSegmentDecoder(key,iv);
            ByteArrayOutputStream sink = new ByteArrayOutputStream();
            for (int i = 0; i < sample.length; i += 763) {
                byte[] next = reader.update(Arrays.copyOfRange(sample,i,Math.min(i+763,sample.length)));
                if (next != null) sink.write(next);
            }
            sink.write(reader.finish());
            assertArrayEquals(plain,sink.toByteArray());
        }
    }

    @Test(expected = GeneralSecurityException.class)
    public void rejectsMissingMaterial() throws Exception {
        new HlsSegmentDecoder(new byte[0],new byte[16]);
    }

    @Test(expected = GeneralSecurityException.class)
    public void rejectsTruncatedMedia() throws Exception {
        HlsSegmentDecoder reader = new HlsSegmentDecoder(new byte[16],new byte[16]);
        reader.update(new byte[31]);
        reader.finish();
    }
}
