import 'l10n.dart';

String? subtitleLanguageCode(String? code) =>
    switch (code?.toLowerCase().replaceAll('_', '-')) {
      null || '' || 'und' => null,
      'chs' || 'zh-cn' || 'zh-sg' || 'zh-hans' || '简体' || '简中' => 'zh-Hans',
      'cht' || 'zh-tw' || 'zh-hk' || 'zh-hant' || '繁體' || '繁中' => 'zh-Hant',
      'chi' || 'zho' || 'chinese' || '中文' => 'zh',
      'jpn' || 'jp' || 'japanese' || '日本語' => 'ja',
      'eng' || 'english' => 'en',
      'kor' || 'kr' => 'ko',
      final language => language,
    };

// As in the locale picker, display each language in its own script.
String? subtitleLanguageName(String? code) => switch (code) {
  'zh-Hans' => AppStrings('zh-CN').languageName,
  'zh-Hant' => AppStrings('zh-TW').languageName,
  'zh' => '中文',
  'ja' || 'en' || 'ko' => AppStrings(code!).languageName,
  _ => code?.toUpperCase(),
};

extension PlayerText on AppStrings {
  String get playbackStalled => tr(
    zhCn: '播放长时间没有进展，请重试或使用外部播放器。',
    zhTw: '播放長時間沒有進展，請重試或使用外部播放器。',
    en: 'Playback stalled. Retry or open in an external player.',
    ja: '再生が止まっています。再試行するか、外部プレーヤーをお使いください。',
    ko: '재생이 멈췄습니다. 다시 시도하거나 외부 플레이어를 사용하세요.',
  );

  String get playbackSpeed => tr(
    zhCn: '播放速度',
    zhTw: '播放速度',
    ja: '再生速度',
    en: 'Playback speed',
    ko: '재생 속도',
  );

  String get rotatePlayer => tr(
    zhCn: '切换横屏',
    zhTw: '切換橫向顯示',
    ja: '横向きに切り替え',
    en: 'Switch to landscape',
    ko: '가로 모드로 전환',
  );

  String get leaveLandscape => tr(
    zhCn: '退出横屏',
    zhTw: '退出橫向顯示',
    ja: '横向きを終了',
    en: 'Exit landscape',
    ko: '가로 모드 종료',
  );

  String get subtitles =>
      tr(zhCn: '字幕', zhTw: '字幕', ja: '字幕', en: 'Subtitles', ko: '자막');

  String get subtitlesOff =>
      tr(zhCn: '关闭字幕', zhTw: '關閉字幕', ja: '字幕をオフにする', en: 'Off', ko: '자막 끄기');

  String get embeddedSubtitle =>
      tr(zhCn: '内嵌字幕', zhTw: '內嵌字幕', ja: '内蔵字幕', en: 'Embedded', ko: '내장 자막');

  String get defaultSubtitle => tr(
    zhCn: '同名字幕',
    zhTw: '同名字幕',
    ja: '動画と同名の字幕',
    en: 'Matching filename',
    ko: '같은 파일 이름',
  );

  String get noSubtitles => tr(
    zhCn: '本段没有可用字幕',
    zhTw: '本段沒有可用字幕',
    ja: 'このパートに字幕はありません',
    en: 'No subtitles for this part',
    ko: '이 파트에 자막이 없습니다',
  );

  String get subtitleUnavailable => tr(
    zhCn: '无法加载此字幕',
    zhTw: '無法載入此字幕',
    ja: '字幕を読み込めませんでした',
    en: 'Could not load these subtitles',
    ko: '자막을 불러올 수 없습니다',
  );
}
