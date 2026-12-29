import 'l10n.dart';

extension ActorSourceText on AppStrings {
  String get lookupProfile => tr(
    zhCn: '查询资料', zhTw: '查詢資料', en: 'Look up profile', ja: '情報を検索', ko: '프로필 조회',
  );

  String get loadingProfile => tr(
    zhCn: '正在查询资料…', zhTw: '正在查詢資料…', en: 'Looking up profile…', ja: '情報を検索中…', ko: '프로필 조회 중…',
  );

  String get profileUnavailable => tr(
    zhCn: '暂未查到更多资料', zhTw: '暫未查到更多資料', en: 'No further details available', ja: '追加情報が見つかりません', ko: '추가 정보가 없습니다',
  );

  String albumTitle(String album) => switch (album) {
    'life' => tr(
      zhCn: '生活写真',
      zhTw: '生活寫真',
      en: 'Portraits',
      ja: '日常写真',
      ko: '일상 화보',
    ),
    'events' => tr(
      zhCn: '活动照',
      zhTw: '活動照',
      en: 'Events',
      ja: 'イベント',
      ko: '행사',
    ),
    'official' => tr(
      zhCn: '官方照',
      zhTw: '官方照',
      en: 'Official',
      ja: '公式',
      ko: '공식',
    ),
    'local' => tr(
      zhCn: '本地封面',
      zhTw: '本機封面',
      en: 'Library',
      ja: 'ライブラリ',
      ko: '라이브러리',
    ),
    _ => tr(zhCn: '推荐', zhTw: '推薦', en: 'Suggested', ja: 'おすすめ', ko: '추천'),
  };

  String get previewPhoto => tr(
    zhCn: '预览照片',
    zhTw: '預覽相片',
    en: 'Preview photo',
    ja: '写真を確認',
    ko: '사진 미리보기',
  );
  String get usePhoto => tr(
    zhCn: '设为封面',
    zhTw: '設為封面',
    en: 'Use photo',
    ja: '写真を設定',
    ko: '표지로 설정',
  );
  String get articleLink => tr(
    zhCn: '粘贴 fempass 专访链接',
    zhTw: '貼上 fempass 專訪連結',
    en: 'Paste fempass article link',
    ja: 'fempass の記事リンクを貼り付け',
    ko: 'fempass 기사 링크 붙여넣기',
  );
  String get articleHint => tr(
    zhCn: '仅支持标题与当前演员姓名或别名相符的单人专访。',
    zhTw: '僅支援標題與目前演員姓名或別名相符的單人專訪。',
    en: 'Use a solo feature whose headline matches the name or an alias.',
    ja: '本人または別名がタイトルにある単独記事に対応しています。',
    ko: '제목의 이름 또는 별칭이 일치하는 단독 기사만 지원합니다.',
  );

  static const _sites = {
    'graphis': 'Graphis',
    'gfriends': 'Gfriends',
    'xcity': 'XCity',
    'wiki': 'Wikipedia',
    'avbase': 'AVBase',
    'commons': 'Wikimedia Commons',
    'fempass': 'fempass',
    'tpowers': 'T-Powers',
    'cmore': 'C-more',
    'capsule': 'Capsule',
  };

  String photoSourceLabel(String source) =>
      source == 'local_crop' ? albumTitle('local') : _sites[source] ?? source;

  /// Show only our own site names and reason codes, never remote error text.
  List<String> actorSourceIssues(Object? statuses) {
    if (statuses is! Map || statuses.isEmpty) return const [];
    final reasons = {
      'not_found': tr(
        zhCn: '没有匹配',
        zhTw: '找不到符合項目',
        en: 'No match',
        ja: '該当なし',
        ko: '일치 항목 없음',
      ),
      'restricted': tr(
        zhCn: '访问受限',
        zhTw: '存取受限',
        en: 'Access restricted',
        ja: 'アクセス制限',
        ko: '접근 제한',
      ),
      'timeout': tr(
        zhCn: '请求超时',
        zhTw: '請求逾時',
        en: 'Timed out',
        ja: 'タイムアウト',
        ko: '시간 초과',
      ),
      'no_photo': tr(
        zhCn: '暂无新照片',
        zhTw: '暫無新相片',
        en: 'No new photo',
        ja: '新しい写真なし',
        ko: '새 사진 없음',
      ),
      'layout': tr(
        zhCn: '页面解析失败',
        zhTw: '頁面解析失敗',
        en: 'Could not read page',
        ja: 'ページ解析失敗',
        ko: '페이지 분석 실패',
      ),
      'unreachable': tr(
        zhCn: '暂时无法连接',
        zhTw: '暫時無法連線',
        en: 'Unavailable',
        ja: '接続できません',
        ko: '연결 불가',
      ),
    };
    final result = <String>[];
    for (final entry in _sites.entries) {
      final label = reasons[statuses[entry.key]];
      if (label != null) result.add('${entry.value} · $label');
    }
    return result;
  }
}
