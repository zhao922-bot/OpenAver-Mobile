import 'l10n.dart';

extension ActorSourceText on AppStrings {
  String get reviewDuplicates => tr(
    zhCn: '检查重复演员', zhTw: '檢查重複演員', en: 'Review duplicates', ja: '重複を確認', ko: '중복 확인',
  );
  String get duplicateHint => tr(
    zhCn: '只检查本机已有资料。请核对后选定主名，另一个名字将作为别名保留。', zhTw: '只檢查本機已有資料。請核對後選定主名，另一個名字將作為別名保留。', en: 'Uses local profiles only. Compare and choose a main name. The other name remains an alias.', ja: '端末内の情報のみ比較します。残す名前を選択すると、もう一方は別名になります。', ko: '기기의 정보만 비교합니다. 대표 이름을 선택하면 다른 이름은 별명으로 남습니다.',
  );
  String get noDuplicate => tr(
    zhCn: '暂未发现疑似重复的演员。查询资料后可以再次检查。', zhTw: '暫未發現疑似重複的演員。查詢資料後可再次檢查。', en: 'No matches yet. Check again after looking up profiles.', ja: '候補はありません。プロフィール取得後に再確認できます。', ko: '후보가 없습니다. 프로필 조회 후 다시 확인하세요.',
  );
  String get editCast => tr(
    zhCn: '修改演员', zhTw: '修改演員', en: 'Edit cast', ja: '出演者を編集', ko: '출연자 수정',
  );
  String castOrigin(String token) {
    final parts = token.split(':');
    final text = switch (parts.first) {
      'manual' => tr(zhCn: '手动修正', zhTw: '手動修正', en: 'Manual edit', ja: '手動修正', ko: '직접 수정'),
      'nfo' => tr(zhCn: '本地 NFO', zhTw: '本機 NFO', en: 'Local NFO', ja: 'ローカル NFO', ko: '로컬 NFO'),
      'search' => tr(zhCn: '搜索结果', zhTw: '搜尋結果', en: 'Search result', ja: '検索結果', ko: '검색 결과'),
      'scrape' => tr(zhCn: '元数据刮削', zhTw: '中繼資料擷取', en: 'Metadata lookup', ja: 'メタデータ取得', ko: '메타데이터 조회'),
      'mixed' => tr(zhCn: '各分段来源不同', zhTw: '各分段來源不同', en: 'Different sources by part', ja: 'パートごとに異なる', ko: '파트별 출처 다름'),
      _ => tr(zhCn: '来源未记录', zhTw: '來源未記錄', en: 'Source not recorded', ja: '出典の記録なし', ko: '출처 기록 없음'),
    };
    final title = tr(zhCn: '演员名单', zhTw: '演員名單', en: 'Cast', ja: '出演者', ko: '출연진');
    return [title, text, if (parts.length == 2 && parts.last.isNotEmpty) parts.last].join(' · ');
  }

  String get editCastHint => tr(
    zhCn: '只修改本片在片库中的演员名单。多个名字用逗号或换行分隔。保留原 NFO。', zhTw: '只修改本片在片庫中的演員名單。多個名字用逗號或換行分隔。保留原 NFO。', en: 'This edition only. Separate names with commas or new lines. The original NFO is preserved.', ja: 'この版のライブラリ内の出演者のみ変更します。改行かカンマで区切ってください。NFO は維持されます。', ko: '이 버전만 바꿉니다. 쉼표나 줄바꿈으로 구분하세요. NFO는 유지됩니다.',
  );
  String get castBefore => tr(
    zhCn: '手动修改前', zhTw: '手動修改前', en: 'Before manual edits', ja: '手動修正前', ko: '수동 변경 전',
  );
  String get castUnknownHint => tr(
    zhCn: '这条记录没有保存片源。无法根据现有演员名判断最初来源。', zhTw: '這筆記錄未儲存來源。無法從現有演員名判斷最初來源。', en: 'No source was recorded. Names alone cannot identify the original source.', ja: '出典の記録がありません。名前だけでは特定できません。', ko: '출처 기록이 없습니다. 이름만으로는 원래 출처를 알 수 없습니다.',
  );
  String get castReset => tr(
    zhCn: '恢复原演员名单', zhTw: '恢復原演員名單', en: 'Restore original cast', ja: '元の出演者に戻す', ko: '원래 출연자 복원',
  );
  String get castAliases => tr(
    zhCn: '管理主名与别名', zhTw: '管理主名與別名', en: 'Manage names & aliases', ja: '名前と別名の管理', ko: '대표 이름과 별명 관리',
  );
  String get castAliasesHint => tr(
    zhCn: '修改主名或合并同一人会影响片库中关联的全部影片。', zhTw: '修改主名或合併同一人會影響片庫中關聯的全部影片。', en: 'Renaming or merging an actor affects all related videos.', ja: '名前変更や統合は関連するすべての動画に反映されます。', ko: '이름 변경이나 병합은 연결된 모든 영상에 적용됩니다.',
  );
  String get castEmpty => tr(
    zhCn: '清空本片的演员名单？', zhTw: '清空本片的演員名單？', en: 'Clear this cast list?', ja: '出演者をすべて削除しますか？', ko: '이 작품의 출연자를 모두 지울까요?',
  );
  String get castInvalid => tr(
    zhCn: '请检查名字长度、分隔符和特殊字符。', zhTw: '請檢查名字長度、分隔符號與特殊字元。', en: 'Check the name length and separators.', ja: '名前の長さと区切りを確認してください。', ko: '이름 길이와 구분자를 확인하세요.',
  );
  String castParts(int n) => tr(
    zhCn: '将同时修改本版本的 $n 个分段', zhTw: '將同時修改本版本的 $n 個分段', en: 'Applies to all $n parts of this edition', ja: 'この版の全$nパートに適用', ko: '이 버전의 $n개 파트 모두에 적용',
  );
  String get castSuggested => tr(
    zhCn: '资料中的其他名字', zhTw: '資料中的其他名字', en: 'Other names found', ja: '資料の別名候補', ko: '다른 이름 후보',
  );
  String duplicateReason(String key) => switch(key) {
    'linked' => tr(zhCn:'关联到同一资料条目',zhTw:'關聯到同一資料條目',en:'Same linked profile',ja:'同じ人物ページ',ko:'같은 인물 문서'),
    'spelling' => tr(zhCn:'仅空格、全半角或大小写不同',zhTw:'僅空格、全半形或大小寫不同',en:'Spelling variant',ja:'文字幅・空白などの違い',ko:'표기 차이'),
    _ => tr(zhCn:'资料中提到的别名',zhTw:'資料中提到的別名',en:'Alias in profile',ja:'プロフィールの別名',ko:'프로필에 나온 별명'),
  };
  String get featuredVideos => tr(
    zhCn: '精选影片', zhTw: '精選影片', en: 'Favorite videos', ja: 'お気に入りの動画', ko: '즐겨찾는 영상',
  );
  String get featuredActresses => tr(
    zhCn: '精选女优', zhTw: '精選女優', en: 'Favorite actresses', ja: 'お気に入りの女優', ko: '즐겨찾는 배우',
  );
  String get actressSearchHint => tr(
    zhCn: '搜索姓名或别名', zhTw: '搜尋姓名或別名', en: 'Search names or aliases', ja: '名前・別名で検索', ko: '이름 또는 별명 검색',
  );
  String get actressDisplay => tr(
    zhCn: '女优排序与显示', zhTw: '女優排序與顯示', en: 'Actress sort & display', ja: '女優の並び替えと表示', ko: '배우 정렬 및 표시',
  );
  String get sortWithinGrade => tr(
    zhCn: '同等级内排序', zhTw: '同等級內排序', en: 'Sort within each grade', ja: 'ランク内の並び順', ko: '등급 내 정렬',
  );
  String get unstarred => tr(
    zhCn: '未收藏', zhTw: '未收藏', en: 'Others', ja: '未登録', ko: '미등록',
  );
  String get unknownLast => tr(
    zhCn: '缺失资料排在组末，同值时按作品数量、姓名排列。',
    zhTw: '缺少資料排在組末，同值時按作品數量、姓名排列。',
    en: 'Missing values go last in each group. Ties use video count, then name.',
    ja: '不明な項目は各ランクの末尾に、同じ場合は作品数・名前の順に並べます。',
    ko: '정보가 없는 경우 각 등급의 마지막에 표시합니다. 같은 값은 작품 수, 이름순으로 정렬합니다.',
  );
  String get workCount => tr(
    zhCn: '作品数量', zhTw: '作品數量', en: 'Video count', ja: '作品数', ko: '작품 수',
  );
  String get latestWork => tr(
    zhCn: '最近入库', zhTw: '最近入庫', en: 'Latest addition', ja: '最新の追加日', ko: '최근 추가',
  );
  String get actressAge => tr(
    zhCn: '年龄', zhTw: '年齡', en: 'Age', ja: '年齢', ko: '나이',
  );
  String ageInYears(int n) => tr(
    zhCn: '$n 岁', zhTw: '$n 歲', en: '$n yrs', ja: '$n歳', ko: '$n세',
  );
  String get actorName => tr(
    zhCn: '姓名', zhTw: '姓名', en: 'Name', ja: '名前', ko: '이름',
  );
  String get reshuffle => tr(
    zhCn: '重新随机排列', zhTw: '重新隨機排列', en: 'Shuffle again', ja: '再シャッフル', ko: '다시 섞기',
  );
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
  String reviewPhotos(int count) => tr(
    zhCn: '待确认 ($count)', zhTw: '待確認 ($count)', en: 'Review ($count)', ja: '要確認 ($count)', ko: '확인 필요 ($count)',
  );
  String get photoReviewHint => tr(
    zhCn: '未检测到单人脸，或缺少本人标注。可展开逐张预览。',
    zhTw: '未偵測到單人臉，或缺少本人標註。可展開逐張預覽。',
    en: 'No clear single face or subject label. Expand to review.',
    ja: '顔が一人と判定できないか、人物の明記がありません。開いて確認できます。',
    ko: '한 명의 얼굴 또는 인물 표시를 확인하지 못했습니다. 펼쳐서 확인하세요.',
  );
  String get thumbnailFailed => tr(
    zhCn: '部分缩略图加载失败', zhTw: '部分縮圖載入失敗', en: 'Some previews failed to load',
    ja: '一部の画像を読み込めません', ko: '일부 미리보기를 로드할 수 없습니다',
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
    'wiki_zh': 'Wikipedia (中文)',
    'wikidata': 'Wikidata',
    'avbase': 'AVBase',
    'commons': 'Wikimedia Commons',
    'fempass': 'fempass',
    'tpowers': 'T-Powers',
    'cmore': 'C-more',
    'capsule': 'Capsule',
    'agency': 'Gfriends',
    'studio': 'Gfriends',
    'mines': 'Mines',
    'light': 'LIGHT',
    'linx': 'LINX',
    'so': 'SO',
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
