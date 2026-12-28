import 'l10n.dart';

extension LibraryMediaText on AppStrings {
  String audioLabel(int count) => count > 1
      ? tr(
          zhCn: '音轨 1/$count',
          zhTw: '音軌 1/$count',
          ja: '音声 1/$count',
          en: 'Audio 1/$count',
          ko: '오디오 1/$count',
        )
      : tr(zhCn: '音轨', zhTw: '音軌', ja: '音声', en: 'Audio', ko: '오디오');
  String get qualityFilter =>
      tr(zhCn: '画质', zhTw: '畫質', en: 'Quality', ja: '画質', ko: '화질');
  String get actualLength => tr(
    zhCn: '实际时长',
    zhTw: '實際時長',
    en: 'File length',
    ja: '実際の長さ',
    ko: '재생 시간',
  );
  String get mediaInfo => tr(
    zhCn: '视频规格',
    zhTw: '影片規格',
    en: 'Video format',
    ja: '映像情報',
    ko: '동영상 정보',
  );
  String get choice =>
      tr(zhCn: '播放版本', zhTw: '播放版本', en: 'Edition', ja: '再生バージョン', ko: '재생 버전');
  String get unmeasured =>
      tr(zhCn: '未识别', zhTw: '未辨識', en: 'Unknown', ja: '不明', ko: '미확인');
  String get subtitleEdition =>
      tr(zhCn: '中字', zhTw: '中字', en: 'CN subs', ja: '中国語字幕', ko: '중국어 자막');
  String get fileInfo => tr(
    zhCn: '本地影片信息',
    zhTw: '本機影片資訊',
    en: 'Local video details',
    ja: 'ローカル動画の情報',
    ko: '로컬 동영상 정보',
  );
  String get fileHint => tr(
    zhCn: '根据实际文件识别画质。后台读取不会改动视频或 NFO，播放时暂停。只读目录和外部播放列表默认跳过。',
    zhTw: '依實際檔案辨識畫質。背景讀取不會改動影片或 NFO，播放時暫停。預設略過唯讀目錄和外部播放清單。',
    en: 'Quality comes from local video tracks. Inspection pauses during playback and leaves files and NFOs untouched. Read-only folders and playlists are skipped.',
    ja: '画質は動画ファイルから取得します。再生時は一時停止し、ファイルや NFO は変更しません。読み取り専用のフォルダーとプレイリストは除外します。',
    ko: '파일에서 화질 정보를 확인합니다. 재생 중에는 정지하고 원본 파일과 NFO를 변경하지 않습니다. 읽기 전용 폴더와 재생 목록은 제외합니다.',
  );
  String get retryFailedFiles => tr(
    zhCn: '重试读取失败项',
    zhTw: '重試讀取失敗項目',
    en: 'Retry failed files',
    ja: '失敗分を再試行',
    ko: '실패한 파일 재시도',
  );
  String get editionChanged => tr(
    zhCn: '分段或版本已经变化，请刷新后重新确认。',
    zhTw: '分段或版本已經變更，請重新整理後再確認。',
    en: 'The edition or its parts changed. Refresh and confirm again.',
    ja: 'ファイルの構成が変わりました。更新してから再度確認してください。',
    ko: '버전 또는 분할 구성이 변경되었습니다. 새로 고친 후 다시 확인하세요.',
  );
  String get removeEdition => tr(
    zhCn: '只移除当前版本的片库记录，其他版本和原文件会保留。',
    zhTw: '只移除目前版本的片庫記錄，其他版本和原始檔案會保留。',
    en: 'Remove this edition from the library only. Other editions and all files are kept.',
    ja: 'このバージョンの登録だけを解除します。他のバージョンとファイルは残ります。',
    ko: '이 버전의 기록만 삭제합니다. 다른 버전과 원본 파일은 유지됩니다.',
  );
}

class LibraryReadStatus {
  const LibraryReadStatus({
    this.total = 0,
    this.ready = 0,
    this.failed = 0,
    this.pending = 0,
    this.skipped = 0,
  });
  final int total, ready, failed, pending, skipped;

  factory LibraryReadStatus.fromJson(dynamic raw) {
    if (raw is! Map) return const LibraryReadStatus();
    int n(String key) => (raw[key] as num?)?.toInt() ?? 0;
    return LibraryReadStatus(
      total: n('total'),
      ready: n('ready'),
      failed: n('failed'),
      pending: n('pending'),
      skipped: n('skipped'),
    );
  }

  String summary(AppStrings s) => s.tr(
    zhCn: '已识别 $ready / $total　失败 $failed　跳过 $skipped',
    zhTw: '已辨識 $ready / $total　失敗 $failed　略過 $skipped',
    en: '$ready/$total detected · $failed failed · $skipped skipped',
    ja: '取得済み $ready/$total　失敗 $failed　除外 $skipped',
    ko: '확인 $ready/$total　실패 $failed　제외 $skipped',
  );
}
