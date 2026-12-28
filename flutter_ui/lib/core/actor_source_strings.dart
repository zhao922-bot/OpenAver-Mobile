import 'l10n.dart';

extension ActorSourceText on AppStrings {
  /// Show only our own site names and reason codes, never remote error text.
  List<String> actorSourceIssues(Object? statuses) {
    if (statuses is! Map || statuses.isEmpty) return const [];
    const sites = {
      'graphis': 'Graphis',
      'gfriends': 'Gfriends',
      'xcity': 'XCity',
      'wiki': 'Wikipedia',
      'avbase': 'AVBase',
    };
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
    for (final entry in sites.entries) {
      final label = reasons[statuses[entry.key]];
      if (label != null) result.add('${entry.value} · $label');
    }
    return result;
  }
}
