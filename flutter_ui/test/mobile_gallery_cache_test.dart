import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_ui/core/api_client.dart';
import 'package:flutter_ui/core/native_bridge.dart';
import 'package:flutter_ui/features/shared/openaver_image.dart';

void main() {
  test(
    'restart reuses the last scan, not cached files from an older gallery',
    () {
      final old = ApiClient(port: 8766, token: 'old');
      final next = ApiClient(port: 8766, token: 'new');
      addTearDown(old.dio.close);
      addTearDown(next.dio.close);
      final uri = old.resolveUrl('/api/gallery/thumb?path=item');
      final revision = OpenAverNetworkImage.refreshGallery(old);
      final key = OpenAverNetworkImage.cacheKeyFor(old, uri);
      final info = BootstrapInfo.fromMap({'galleryRevision': revision});
      expect(BootstrapInfo.fromMap({}).galleryRevision, 0);
      expect(
        BootstrapInfo.fromMap({'galleryRevision': 'invalid'}).galleryRevision,
        0,
      );
      OpenAverNetworkImage.restoreGalleryRevision(next, info.galleryRevision);
      expect(OpenAverNetworkImage.cacheKeyFor(next, uri), key);
      OpenAverNetworkImage.refreshGallery(next);
      OpenAverNetworkImage.restoreGalleryRevision(next, info.galleryRevision);
      expect(OpenAverNetworkImage.cacheKeyFor(next, uri), isNot(key));
    },
  );

  test(
    'a completed scan refreshes local artwork only for that API session',
    () {
      final api = ApiClient(port: 8889, token: '');
      final other = ApiClient(port: 8889, token: '');
      addTearDown(api.dio.close);
      addTearDown(other.dio.close);
      final thumb = api.resolveUrl('/api/gallery/thumb?path=item');
      final full = api.resolveUrl('/api/gallery/image?path=poster');
      expect(OpenAverNetworkImage.cacheKeyFor(api, thumb), isNull);
      OpenAverNetworkImage.refreshGallery(api);
      final key = OpenAverNetworkImage.cacheKeyFor(api, thumb);
      expect(key, isNotNull);
      expect(OpenAverNetworkImage.cacheKeyFor(api, full), isNotNull);
      expect(OpenAverNetworkImage.cacheKeyFor(other, thumb), isNull);
      for (final url in [
        api.resolveUrl('/api/actresses/photo/test'),
        'https://example.com/api/gallery/image',
      ]) {
        expect(OpenAverNetworkImage.cacheKeyFor(api, url), isNull);
      }
      OpenAverNetworkImage.refreshGallery(api);
      expect(OpenAverNetworkImage.cacheKeyFor(api, thumb), isNot(key));
    },
  );
}
