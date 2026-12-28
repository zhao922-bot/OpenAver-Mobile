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
