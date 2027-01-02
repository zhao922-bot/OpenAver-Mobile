class AppStrings {
  AppStrings(this.locale);

  final String locale;

  static const List<String> supportedLocales = [
    'zh-CN',
    'zh-TW',
    'ja',
    'en',
    'ko',
  ];

  // Display language names in their own language regardless of the current locale.
  String get languageShortName => tr(zhCn: '简体', zhTw: '繁體', ja: '日本語', en: 'EN', ko: '한국어');
  String get languageName => tr(zhCn: '简体中文', zhTw: '繁體中文', ja: '日本語', en: 'English', ko: '한국어');

  bool get _isZhTw => locale == 'zh-TW';
  bool get _isJa => locale == 'ja';
  bool get _isEn => locale == 'en';
  bool get _isKo => locale == 'ko';

  String tr({
    required String zhCn,
    String? zhTw,
    String? ja,
    String? en,
    String? ko,
  }) {
    if (_isZhTw) return zhTw ?? zhCn;
    if (_isJa) return ja ?? en ?? zhCn;
    if (_isEn) return en ?? zhCn;
    if (_isKo) return ko ?? en ?? zhCn;
    return zhCn;
  }

  // Navigation tabs
  String get tabShowcase => tr(zhCn: '浏览', zhTw: '瀏覽', ja: 'ブラウズ', en: 'Showcase', ko: '라이브러리');
  String get tabSearch => tr(zhCn: '搜索', zhTw: '搜尋', ja: '検索', en: 'Search', ko: '검색');
  String get tabScanner => tr(zhCn: '片库', zhTw: '片庫', ja: '管理', en: 'Scanner', ko: '스캔');
  String get tabInsights => tr(zhCn: '分析', zhTw: '分析', ja: '分析', en: 'Insights', ko: '분석');
  String get tabSettings => tr(zhCn: '设置', zhTw: '設定', ja: '設定', en: 'Settings', ko: '설정');

  // Common actions & states
  String get confirm => tr(zhCn: '确认', zhTw: '確認', ja: '確認', en: 'Confirm', ko: '확인');
  String get cancel => tr(zhCn: '取消', zhTw: '取消', ja: 'キャンセル', en: 'Cancel', ko: '취소');
  String get save => tr(zhCn: '保存', zhTw: '儲存', ja: '保存', en: 'Save', ko: '저장');
  String get saving => tr(zhCn: '保存中…', zhTw: '儲存中…', ja: '保存中…', en: 'Saving…', ko: '저장 중…');
  String get saved => tr(zhCn: '已保存', zhTw: '已儲存', ja: '保存しました', en: 'Saved', ko: '저장됨');
  String get saveFailed => tr(zhCn: '保存失败', zhTw: '儲存失敗', ja: '保存に失敗しました', en: 'Save failed', ko: '저장 실패');
  String get edit => tr(zhCn: '编辑', zhTw: '編輯', ja: '編集', en: 'Edit', ko: '편집');
  String get refresh => tr(zhCn: '刷新', zhTw: '重新整理', ja: '更新', en: 'Refresh', ko: '새로고침');
  String get delete => tr(zhCn: '删除', zhTw: '刪除', ja: '削除', en: 'Delete', ko: '삭제');
  String get close => tr(zhCn: '关闭', zhTw: '關閉', ja: '閉じる', en: 'Close', ko: '닫기');
  String get retry => tr(zhCn: '重试', zhTw: '重試', ja: '再試行', en: 'Retry', ko: '재시도');
  String get apply => tr(zhCn: '应用', zhTw: '套用', ja: '適用', en: 'Apply', ko: '적용');
  String get clear => tr(zhCn: '清空', zhTw: '清空', ja: 'クリア', en: 'Clear', ko: '비우기');
  String get add => tr(zhCn: '添加', zhTw: '新增', ja: '追加', en: 'Add', ko: '추가');
  String get loading => tr(zhCn: '加载中…', zhTw: '載入中…', ja: '読み込み中…', en: 'Loading…', ko: '불러오는 중…');
  String get requesting => tr(zhCn: '请求中…', zhTw: '請求中…', ja: 'リクエスト中…', en: 'Requesting…', ko: '요청 중…');
  String get starting => tr(zhCn: '正在启动…', zhTw: '正在啟動…', ja: '起動中…', en: 'Starting…', ko: '시작 중…');
  String get startingServer => tr(zhCn: '正在连接本地服务…', zhTw: '正在連接本機服務…', ja: 'ローカルサーバー起動中…', en: 'Starting local server…', ko: '로컬 서버 시작 중…');
  String get autoLabel => tr(zhCn: '自动', zhTw: '自動', ja: '自動', en: 'Auto', ko: '자동');
  String get exitHint => tr(
        zhCn: '再按一次返回退出应用',
        zhTw: '再按一次返回退出應用程式',
        ja: 'もう一度戻ると終了します',
        en: 'Press back again to exit',
        ko: '뒤로 가기를 한 번 더 누르면 종료됩니다',
      );
  String requestFailed(String err) => tr(
        zhCn: '操作失败: $err',
        zhTw: '操作失敗: $err',
        ja: '操作失敗: $err',
        en: 'Action failed: $err',
        ko: '작업 실패: $err',
      );

  String get playbackFailed => tr(
        zhCn: '无法播放此视频',
        zhTw: '無法播放此影片',
        ja: '動画を再生できません',
        en: 'Unable to play this video',
        ko: '동영상을 재생할 수 없습니다',
      );

  // Showcase & Actress Wall
  String get continueWatching => tr(zhCn: '继续观看', zhTw: '繼續觀看', ja: '続きを見る', en: 'Continue Watching', ko: '이어보기');
  String get removeContinueWatching => tr(zhCn: '从继续观看中移除', zhTw: '從繼續觀看中移除', ja: '「続きを見る」から削除', en: 'Remove from Continue Watching', ko: '이어보기에서 삭제');
  String playbackPart(int n) => tr(zhCn: '第 $n 段', zhTw: '第 $n 段', ja: 'パート $n', en: 'Part $n', ko: '파트 $n');
  String get searchLibraryHint => tr(
        zhCn: '搜索番号、标题、演员、片商、标签…',
        zhTw: '搜尋番號、標題、演員、片商、標籤…',
        ja: '品番・タイトル・女優・メーカー・タグを検索…',
        en: 'Search number, title, actress, maker, tag…',
        ko: '품번, 제목, 배우, 제작사, 태그 검색…',
      );
  String get allVideos => tr(zhCn: '全部', zhTw: '全部', ja: 'すべて', en: 'All', ko: '전체');
  String get favoritesOnly => tr(zhCn: '精选', zhTw: '精選', ja: 'お気に入り', en: 'Favorites', ko: '즐겨찾기');
  String get actresses => tr(zhCn: '女优', zhTw: '女優', ja: '女優', en: 'Actresses', ko: '배우');
  String get sortAndDisplay => tr(zhCn: '排序与显示', zhTw: '排序與顯示', ja: '並び替えと表示', en: 'Sort & Display', ko: '정렬 및 표시');
  String get sortDesc => tr(zhCn: '降序', zhTw: '降冪', ja: '降順', en: 'Desc', ko: '내림차순');
  String get sortAsc => tr(zhCn: '升序', zhTw: '升冪', ja: '昇順', en: 'Asc', ko: '오름차순');
  String get sortDate => tr(zhCn: '发行日期', zhTw: '發行日期', ja: '発売日', en: 'Release Date', ko: '발매일');
  String get sortAdded => tr(zhCn: '入库时间', zhTw: '入庫時間', ja: '追加日時', en: 'Date Added', ko: '추가일');
  String get sortNumber => tr(zhCn: '番号', zhTw: '番號', ja: '品番', en: 'Number', ko: '품번');
  String get sortTitle => tr(zhCn: '标题', zhTw: '標題', ja: 'タイトル', en: 'Title', ko: '제목');
  String get sortActor => tr(zhCn: '女优', zhTw: '女優', ja: '女優', en: 'Actress', ko: '배우');
  String get sortMaker => tr(zhCn: '片商', zhTw: '片商', ja: 'メーカー', en: 'Maker', ko: '제작사');
  String get sortSize => tr(zhCn: '文件大小', zhTw: '檔案大小', ja: 'サイズ', en: 'File Size', ko: '크기');
  String get sortRandom => tr(zhCn: '随机顺序', zhTw: '隨機順序', ja: 'ランダム', en: 'Random', ko: '무작위');
  String get columnsPerRow => tr(zhCn: '每行列数', zhTw: '每行列數', ja: '列数', en: 'Columns', ko: '열 수');
  String columnsCount(int n) => tr(zhCn: '$n 列', zhTw: '$n 列', ja: '$n列', en: '${n}x', ko: '$n열');
  String get viewMode => tr(zhCn: '视图模式', zhTw: '檢視模式', ja: '表示モード', en: 'View Mode', ko: '보기 모드');
  String get viewGrid => tr(zhCn: '网格', zhTw: '網格', ja: 'グリッド', en: 'Grid', ko: '그리드');
  String get viewList => tr(zhCn: '列表', zhTw: '清單', ja: 'リスト', en: 'List', ko: '목록');
  String get emptyVideos => tr(
        zhCn: '暂无匹配的影片记录',
        zhTw: '暫無符合的影片記錄',
        ja: '一致する動画がありません',
        en: 'No matching videos',
        ko: '일치하는 동영상이 없습니다',
      );
  String get emptyActresses => tr(
        zhCn: '暂无女优数据',
        zhTw: '暫無女優資料',
        ja: '女優データがありません',
        en: 'No actress data',
        ko: '배우 데이터가 없습니다',
      );
  String get loadLibraryFailed => tr(
        zhCn: '加载片库失败',
        zhTw: '載入片庫失敗',
        ja: 'ライブラリの読み込みに失敗しました',
        en: 'Failed to load library',
        ko: '라이브러리 로드 실패',
      );
  String videosUnit(int n) => tr(zhCn: '$n 部', zhTw: '$n 部', ja: '$n本', en: n == 1 ? '1 video' : '$n videos', ko: '$n편');
  String get prevPage => tr(zhCn: '上一页', zhTw: '上一頁', ja: '前へ', en: 'Prev', ko: '이전');
  String get nextPage => tr(zhCn: '下一页', zhTw: '下一頁', ja: '次へ', en: 'Next', ko: '다음');
  String get loadingMore => tr(zhCn: '加载更多…', zhTw: '載入更多…', ja: '読み込み中…', en: 'Loading more…', ko: '더 불러오는 중…');
  String get allLoaded => tr(zhCn: '已加载全部内容', zhTw: '已載入全部內容', ja: 'すべて読み込みました', en: 'All loaded', ko: '모두 불러왔습니다');

  // Actress detail & photo picker
  String get actressDetail => tr(zhCn: '女优资料', zhTw: '女優資料', ja: '女優プロフィール', en: 'Actress Profile', ko: '배우 프로필');
  String get favoriteActress => tr(zhCn: '精选女优', zhTw: '精選女優', ja: 'お気に入り登録', en: 'Favorite', ko: '즐겨찾기 추가');
  String get unfavoriteActress => tr(zhCn: '已精选', zhTw: '已精選', ja: 'お気に入り済み', en: 'Favorited', ko: '즐겨찾기됨');
  String get confirmUnfavoriteVideo => tr(
        zhCn: '要将这部影片移出精选吗？影片和资料都会保留。',
        zhTw: '要將這部影片移出精選嗎？影片和資料都會保留。',
        ja: 'この作品をお気に入りから外しますか？動画と作品情報は残ります。',
        en: 'Remove this video from favorites? The video and its metadata will be kept.',
        ko: '이 영상을 즐겨찾기에서 제거할까요? 영상과 정보는 유지됩니다.',
      );
  String get confirmUnfavoriteActress => tr(
        zhCn: '取消精选后，资料和照片会保留。要继续吗？',
        zhTw: '取消精選後，資料和照片會保留。要繼續嗎？',
        ja: 'お気に入りから外しますか？プロフィールと写真は残ります。',
        en: 'Remove from favorites? The profile and photo will be kept.',
        ko: '즐겨찾기에서 제거할까요? 프로필과 사진은 유지됩니다.',
      );
  String get addFavoriteActress => tr(zhCn: '添加精选女优', zhTw: '新增精選女優', ja: '女優を追加', en: 'Add Favorite Actress', ko: '즐겨찾기 배우 추가');
  String get actressNameHint => tr(zhCn: '输入女优名字', zhTw: '輸入女優名字', ja: '女優名を入力', en: 'Enter actress name', ko: '배우 이름 입력');
  String get actressAdded => tr(zhCn: '已加入精选女优', zhTw: '已加入精選女優', ja: 'お気に入りに追加しました', en: 'Added to favorites', ko: '즐겨찾기에 추가됨');
  String get actressAlreadyExists => tr(zhCn: '该女优已在精选列表', zhTw: '該女優已在精選列表', ja: 'すでにお気に入り登録済みです', en: 'Already in favorites', ko: '이미 즐겨찾기에 있습니다');
  String get actressRemoved => tr(zhCn: '已移出精选列表', zhTw: '已移出精選列表', ja: 'お気に入りから削除しました', en: 'Removed from favorites', ko: '즐겨찾기에서 제거됨');
  String get changeCoverPhoto => tr(zhCn: '更换封面照片', zhTw: '更換封面照片', ja: '写真を選択', en: 'Change Photo', ko: '사진 변경');
  String get uploadLocalPhoto => tr(zhCn: '上传本地照片', zhTw: '上傳本機照片', ja: 'ローカル画像をアップロード', en: 'Upload Photo', ko: '로컬 사진 업로드');
  String get nextPhotoBatch => tr(zhCn: '加载更多', zhTw: '載入更多', ja: 'さらに表示', en: 'Load more', ko: '더 보기');
  String get viewActressVideos => tr(zhCn: '查看全部影片', zhTw: '查看全部影片', ja: '出演作を見る', en: 'View Videos', ko: '출연작 보기');
  String get photoCandidatesTitle => tr(zhCn: '选择封面照片', zhTw: '選擇封面照片', ja: '写真候補を選択', en: 'Choose Cover Photo', ko: '커버 사진 선택');
  String get photoCandidatesEmpty => tr(
        zhCn: '此来源没有匹配的照片。可切换来源或上传本地照片。',
        zhTw: '此來源沒有符合的相片。可切換來源或上傳本機相片。',
        ja: '候補が見つかりません。「他の候補」やアップロードをお試しください',
        en: 'No matching photos. Try another source or upload a photo.',
        ko: '후보가 없습니다. 다른 후보 또는 업로드를 시도하세요.',
      );
  String get photoReplaced => tr(zhCn: '照片已更换', zhTw: '照片已更換', ja: '写真を変更しました', en: 'Photo updated', ko: '사진이 변경됨');
  String get detectFocal => tr(
        zhCn: '人脸 / 裁切对焦',
        zhTw: '人臉 / 裁切對焦',
        ja: '顔・トリミング',
        en: 'Face / Crop Focus',
        ko: '얼굴 / 크롭 초점',
      );
  String get focalUpdated => tr(zhCn: '对焦位置已更新', zhTw: '對焦位置已更新', ja: 'フォーカスを更新しました', en: 'Focus updated', ko: '초점 업데이트됨');
  String get focalNoFace => tr(zhCn: '未检测到人脸，保留默认构图', zhTw: '未偵測到人臉，保留預設構圖', ja: '顔が検出されませんでした', en: 'No face detected', ko: '얼굴이 감지되지 않음');
  String get focalCropTitle => tr(zhCn: '封面裁剪对焦', zhTw: '封面裁剪對焦', ja: 'カバーフォーカス調整', en: 'Cover Focal Crop', ko: '커버 초점 크롭');
  String get focalDetectLocalBtn => tr(zhCn: '检测人脸位置', zhTw: '偵測人臉位置', ja: '顔位置を検出', en: 'Detect Face', ko: '얼굴 위치 감지');
  String get focalResetBtn => tr(zhCn: '默认右裁', zhTw: '預設右裁', ja: 'デフォルト', en: 'Reset Default', ko: '기본값');
  String get focalSaveBtn => tr(zhCn: '保存焦点', zhTw: '儲存焦點', ja: '保存', en: 'Save Focus', ko: '초점 저장');
  String get focalDragHint => tr(
        zhCn: '在封面上拖动选框或滑块手动微调，也可点“检测人脸位置”自动定位（本地 Python 检测 / 远端 AI）。',
        zhTw: '在封面上拖動選框或滑塊手動微調，也可點「偵測人臉位置」自動定位（本機 Python 偵測 / 遠端 AI）。',
        ja: 'カバー上で枠をドラッグするか「顔位置を検出」で自動位置合わせできます。',
        en: 'Drag the frame on the cover or run Detect Face (local Python or configured AI).',
        ko: '커버에서 프레임을 드래그하거나 얼굴 감지로 자동 위치를 잡으세요.',
      );
  String get focalSavedMsg => tr(zhCn: '封面焦点已保存', zhTw: '封面焦點已儲存', ja: 'カバーフォーカスを保存しました', en: 'Cover focus saved', ko: '커버 초점 저장됨');
  String get focalDisabledHint => tr(
        zhCn: '自动人脸检测已在设置中禁用，请手动拖动调整位置。',
        zhTw: '自動人臉偵測已在設定中停用，請手動拖動調整位置。',
        ja: '自動顔検出は無効になっています。手動で調整してください。',
        en: 'Auto face detection is disabled in Settings; adjust manually.',
        ko: '자동 얼굴 감지가 비활성화되어 있습니다. 수동으로 조정하세요.',
      );
  String get focalStillDetectingHint => tr(
        zhCn: '检测耗时较长仍在后台运行，请稍后重试或手动拖动。',
        zhTw: '偵測耗時較長仍在背景執行，請稍後重試或手動拖動。',
        ja: '検出がタイムアウトしました。しばらくしてから再試行するか手動で調整してください。',
        en: 'Detection timed out; retry shortly or adjust manually.',
        ko: '감지 시간이 초과되었습니다. 수동으로 조정하거나 다시 시도하세요.',
      );
  String get aliases => tr(zhCn: '别名', zhTw: '別名', ja: '別名', en: 'Aliases', ko: '별명');
  String get birthLabel => tr(zhCn: '生日', zhTw: '生日', ja: '生年月日', en: 'Birth', ko: '생년월일');
  String get heightLabel => tr(zhCn: '身高', zhTw: '身高', ja: '身長', en: 'Height', ko: '신장');
  String get cupLabel => tr(zhCn: '罩杯', zhTw: '罩杯', ja: 'カップ', en: 'Cup', ko: '컵');
  String get measurementsLabel => tr(zhCn: '三围', zhTw: '三圍', ja: 'スリーサイズ', en: 'B/W/H', ko: '신체 사이즈');
  String get hometownLabel => tr(zhCn: '出身地', zhTw: '出身地', ja: '出身地', en: 'Hometown', ko: '출신');
  String get hobbyLabel => tr(zhCn: '兴趣', zhTw: '興趣', ja: '趣味', en: 'Hobby', ko: '취미');

  // Video detail & metadata
  String get numberLabel => tr(zhCn: '番号', zhTw: '番號', ja: '品番', en: 'Number', ko: '품번');
  String get releaseLabel => tr(zhCn: '发行', zhTw: '發行', ja: '発売日', en: 'Released', ko: '발매일');
  String get durationLabel => tr(zhCn: '时长', zhTw: '時長', ja: '収録時間', en: 'Duration', ko: '재생 시간');
  String get makerLabel => tr(zhCn: '片商', zhTw: '片商', ja: 'メーカー', en: 'Maker', ko: '제작사');
  String get directorLabel => tr(zhCn: '导演', zhTw: '導演', ja: '監督', en: 'Director', ko: '감독');
  String get seriesLabel => tr(zhCn: '系列', zhTw: '系列', ja: 'シリーズ', en: 'Series', ko: '시리즈');
  String get labelLabel => tr(zhCn: '厂牌', zhTw: '廠牌', ja: 'レーベル', en: 'Label', ko: '레이블');
  String get sizeLabel => tr(zhCn: '大小', zhTw: '大小', ja: 'サイズ', en: 'Size', ko: '용량');
  String get partsLabel => tr(zhCn: '分段', zhTw: '分段', ja: 'パート', en: 'Parts', ko: '파트');
  String get tagsLabel => tr(zhCn: '标签', zhTw: '標籤', ja: 'タグ', en: 'Tags', ko: '태그');
  String get plot => tr(zhCn: '简介', zhTw: '簡介', ja: 'あらすじ', en: 'Synopsis', ko: '줄거리');
  String get emptyPlot => tr(zhCn: '暂无简介', zhTw: '暫無簡介', ja: 'あらすじはありません', en: 'No synopsis', ko: '줄거리 없음');
  String get addPlotManually => tr(zhCn: '手动添加简介', zhTw: '手動新增簡介', ja: 'あらすじを入力', en: 'Add synopsis', ko: '줄거리 직접 입력');
  String get plotInputHint => tr(zhCn: '输入简介内容…', zhTw: '輸入簡介內容…', ja: 'あらすじを入力…', en: 'Enter synopsis…', ko: '줄거리 입력…');
  String get editTitleLabel => tr(zhCn: '编辑标题', zhTw: '編輯標題', ja: 'タイトル編集', en: 'Edit Title', ko: '제목 편집');
  String get refetchPlot => tr(zhCn: '重新获取', zhTw: '重新取得', ja: '再取得', en: 'Refetch', ko: '다시 가져오기');
  String refetchPlotSuccess(String src) => src.isNotEmpty
      ? tr(zhCn: '已从 $src 重新获取简介', zhTw: '已從 $src 重新取得簡介', ja: '$src から再取得しました', en: 'Fetched synopsis from $src', ko: '$src에서 줄거리를 가져옴')
      : tr(zhCn: '已重新获取简介', zhTw: '已重新取得簡介', ja: 'あらすじを再取得しました', en: 'Synopsis refetched', ko: '줄거리를 다시 가져옴');
  String get refetchPlotEmpty => tr(zhCn: '未获取到简介', zhTw: '未取得到簡介', ja: 'あらすじが見つかりません', en: 'No synopsis found', ko: '줄거리를 찾지 못했습니다');
  String get retranslateTitleAi => tr(
    zhCn: 'AI 重新翻译', zhTw: 'AI 重新翻譯', ja: 'AI で再翻訳', en: 'Retranslate with AI', ko: 'AI로 다시 번역',
  );
  String get titleTranslationUnchanged => tr(
    zhCn: '本次译文与当前标题相同。', zhTw: '本次譯文與目前標題相同。', ja: '翻訳結果は現在のタイトルと同じです。',
    en: 'The title translation is unchanged.', ko: '번역 결과가 현재 제목과 같습니다.',
  );
  String get translateAi => tr(zhCn: 'AI 翻译', zhTw: 'AI 翻譯', ja: 'AI 翻訳', en: 'AI Translate', ko: 'AI 번역');
  String get translationSourceChanged => tr(
    zhCn: '翻译期间原文已更改，已保留新内容。', zhTw: '翻譯期間原文已變更，已保留新內容。',
    ja: '翻訳中に原文が変更されたため、新しい内容を保持しました。',
    en: 'The text changed during translation. Your changes were kept.',
    ko: '번역 중 원문이 변경되어 새 내용을 유지했습니다.',
  );
  String translationFailures(int count) => tr(
    zhCn: '查看翻译失败明细（$count）', zhTw: '查看翻譯失敗明細（$count）',
    ja: '翻訳失敗の詳細（$count）', en: 'View translation failures ($count)',
    ko: '번역 실패 내역 보기 ($count)',
  );
  String get translateFailed => tr(zhCn: '翻译失败', zhTw: '翻譯失敗', ja: '翻訳失敗', en: 'Translation failed', ko: '번역 실패');
  String get aiAutoTag => tr(zhCn: 'AI 打标签', zhTw: 'AI 標籤', ja: 'AI タグ付け', en: 'AI Tags', ko: 'AI 태그');
  String get sampleImages => tr(zhCn: '剧照', zhTw: '劇照', ja: 'サンプル画像', en: 'Samples', ko: '샘플 이미지');
  String get fetchSamples => tr(zhCn: '补抓剧照', zhTw: '補抓劇照', ja: 'サンプル取得', en: 'Fetch Samples', ko: '샘플 가져오기');
  String get samplesFetched => tr(zhCn: '剧照已更新', zhTw: '劇照已更新', ja: 'サンプル画像を更新しました', en: 'Samples updated', ko: '샘플 이미지 업데이트됨');
  String get showOriginal => tr(zhCn: '显示原文', zhTw: '顯示原文', ja: '原文を表示', en: 'Original', ko: '원문 보기');
  String get showTranslated => tr(zhCn: '显示译文', zhTw: '顯示譯文', ja: '訳文を表示', en: 'Translated', ko: '번역 보기');
  String get similarVideos => tr(zhCn: '相似推荐', zhTw: '相似推薦', ja: '類似作品', en: 'Similar', ko: '비슷한 작품');
  String get videoNotInLibrary => tr(zhCn: '该视频当前未在可见片库目录内', zhTw: '該影片目前不在可見片庫目錄內', ja: 'この動画はライブラリ内に見つかりません', en: 'Video is not in current library', ko: '현재 라이브러리에 없는 동영상입니다');
  String get playVideo => tr(zhCn: '播放影片', zhTw: '播放影片', ja: '再生', en: 'Play', ko: '재생');
  String get builtinPlayer => tr(zhCn: '内置播放器', zhTw: '內建播放器', ja: '内蔵プレーヤー', en: 'Built-in Player', ko: '내장 플레이어');
  String get externalPlayer => tr(zhCn: '外部播放器', zhTw: '外部播放器', ja: '外部プレーヤー', en: 'External Player', ko: '외부 플레이어');
  String get externalPlayerUnavailable => tr(
        zhCn: '无法打开外部播放器或未找到应用',
        zhTw: '無法開啟外部播放器或找不到應用程式',
        ja: '外部プレーヤーを開けないかアプリが見つかりません',
        en: 'Unable to open an external player',
        ko: '외부 플레이어를 열 수 없거나 앱을 찾을 수 없습니다',
      );
  String get rescrape => tr(zhCn: '重刮元数据', zhTw: '重刮中繼資料', ja: '再スクレイプ', en: 'Rescrape', ko: '재스크랩');
  String rescrapeFieldsHint(String video) => tr(
        zhCn: '只替换「$video」中选了来源的项目，跳过的项目保留原值。',
        zhTw: '只取代「$video」中選了來源的項目，略過的項目保留原值。',
        ja: '「$video」で取得元を選んだ項目だけを置き換えます。スキップした項目は保持されます。',
        en: 'Replace only the fields you select for “$video”. Skipped fields keep their current values.',
        ko: '“$video”에서 소스를 선택한 항목만 교체합니다. 건너뛴 항목은 기존 값을 유지합니다.',
      );
  String get replaceSelectedFields => tr(zhCn: '替换所选项', zhTw: '取代所選項目', ja: '選択した項目を置き換える', en: 'Replace Selected Fields', ko: '선택한 항목 교체');
  String rescrapeSummary(int replaced, int failed, int skipped) => tr(
        zhCn: '已更新 $replaced 项，失败 $failed 项，跳过 $skipped 项',
        zhTw: '已更新 $replaced 項，失敗 $failed 項，略過 $skipped 項',
        ja: '更新 $replaced 件、失敗 $failed 件、スキップ $skipped 件',
        en: '$replaced updated, $failed failed, $skipped skipped',
        ko: '$replaced개 업데이트, $failed개 실패, $skipped개 건너뜀',
      );
  String get addTag => tr(zhCn: '添加标签', zhTw: '新增標籤', ja: 'タグ追加', en: 'Add tag', ko: '태그 추가');
  String get addUserTagTitle => tr(zhCn: '添加个人标签', zhTw: '新增個人標籤', ja: 'カスタムタグを追加', en: 'Add Personal Tag', ko: '개인 태그 추가');
  String get tagNameHint => tr(zhCn: '输入标签名称', zhTw: '輸入標籤名稱', ja: 'タグ名を入力', en: 'Enter tag name', ko: '태그 이름 입력');
  String get tagsSavedToNfo => tr(
        zhCn: '个人标签已同步到 NFO', zhTw: '個人標籤已同步到 NFO',
        ja: '個人タグを NFO に保存しました', en: 'Personal tags saved to NFO',
        ko: '개인 태그가 NFO에 저장되었습니다',
      );
  String get tagsSavedLocal => tr(
        zhCn: '个人标签仅保存在本机', zhTw: '個人標籤僅儲存在本機',
        ja: '個人タグは端末のみに保存しました', en: 'Personal tags saved on this device only',
        ko: '개인 태그가 이 기기에만 저장되었습니다',
      );
  String get tagsSharedNfo => tr(
        zhCn: '分段共用 NFO，本段个人标签仅保存在本机',
        zhTw: '分段共用 NFO，本段個人標籤僅儲存在本機',
        ja: '共有 NFO のため、このパートのタグは端末のみに保存しました',
        en: 'Shared NFO. Tags for this part were saved on this device only.',
        ko: '공유 NFO입니다. 이 파트의 태그는 기기에만 저장했습니다.',
      );
  String get tagsNfoConflict => tr(
        zhCn: 'NFO 番号冲突，个人标签仅保存在本机',
        zhTw: 'NFO 番號衝突，個人標籤僅儲存在本機',
        ja: 'NFO の品番が一致しないため、タグは端末のみに保存しました',
        en: 'NFO number conflict. Tags saved on this device only.',
        ko: 'NFO 품번 불일치로 태그를 이 기기에만 저장했습니다.',
      );
  String get tagsSavedReadOnlyNfo => tr(
        zhCn: '标签已保存到片库数据库。只读来源的 NFO 未更新。',
        zhTw: '標籤已儲存到片庫資料庫。唯讀來源的 NFO 未更新。',
        ja: 'タグをライブラリのデータベースに保存しました。読み取り専用ソースの NFO は更新できませんでした。',
        en: 'Tags were saved to the library database. The NFO for this read-only source could not be updated.',
        ko: '태그를 라이브러리 데이터베이스에 저장했습니다. 읽기 전용 소스의 NFO를 업데이트하지 못했습니다.',
      );
  String get tagsSavedNfoWriteBlocked => tr(
        zhCn: '标签已保存到片库数据库。NFO 写入失败。',
        zhTw: '標籤已儲存到片庫資料庫。NFO 寫入失敗。',
        ja: 'タグをライブラリのデータベースに保存しました。NFO への書き込みに失敗しました。',
        en: 'Tags were saved to the library database. Writing the NFO failed.',
        ko: '태그를 라이브러리 데이터베이스에 저장했습니다. NFO 쓰기에 실패했습니다.',
      );
  String get removeFromDb => tr(zhCn: '移出片库索引', zhTw: '移出片庫索引', ja: 'ライブラリから削除', en: 'Remove from library', ko: '라이브러리에서 제거');
  String get removeFromDbConfirm => tr(
        zhCn: '仅从本地索引数据库中移除此记录，不会删除视频和封面文件。',
        zhTw: '僅從本機索引資料庫移除此記錄，不會刪除影片與封面檔案。',
        ja: 'ローカルインデックスから削除します。動画・画像ファイルは削除されません。',
        en: 'Removes entry from local database only. Video and image files remain on disk.',
        ko: '로컬 인덱스에서만 제거되며 동영상 및 커버 파일은 삭제되지 않습니다.',
      );
  String get confirmRemove => tr(zhCn: '确认移出', zhTw: '確認移出', ja: '削除する', en: 'Remove', ko: '제거');

  // Search
  String get searchQueryHint => tr(
        zhCn: '搜索番号、女优或关键字…',
        zhTw: '搜尋番號、女優或關鍵字…',
        ja: '品番・女優・キーワードを検索…',
        en: 'Search number, actress, or keyword…',
        ko: '품번, 배우 또는 키워드 검색…',
      );
  String get backToSearchHome => tr(
        zhCn: '返回搜索主页',
        zhTw: '返回搜尋主頁',
        ja: '検索トップへ',
        en: 'Back to Search Home',
        ko: '검색 홈으로',
      );
  String get batchSearch => tr(zhCn: '批量搜番', zhTw: '批次搜番', ja: '一括検索', en: 'Batch Search', ko: '일괄 검색');
  String get batchSearchHint => tr(
        zhCn: '每行或用逗号/空格输入多个番号（最多 50 个）',
        zhTw: '每行或用逗號/空格輸入多個番號（最多 50 個）',
        ja: '複数の品番を改行またはコンマ区切りで入力（最大50件）',
        en: 'Enter up to 50 numbers separated by spaces, commas, or newlines',
        ko: '쉼표/줄바꿈으로 최대 50개 품번 입력',
      );
  String batchSearchSummary(int found, int missing, int failed) => tr(
        zhCn: '找到 $found · 未找到 $missing · 失败 $failed',
        zhTw: '找到 $found · 未找到 $missing · 失敗 $failed',
        ja: '一致 $found · 該当なし $missing · 失敗 $failed',
        en: 'Found $found · No match $missing · Failed $failed',
        ko: '발견 $found · 결과 없음 $missing · 실패 $failed',
      );
  String get batchNoMatch => tr(zhCn: '未找到', zhTw: '未找到', ja: '該当なし', en: 'No match', ko: '결과 없음');
  String get batchFailed => tr(zhCn: '查询失败', zhTw: '查詢失敗', ja: '検索失敗', en: 'Search failed', ko: '검색 실패');
  String get startBatchSearch => tr(zhCn: '开始批量搜索', zhTw: '開始批次搜尋', ja: '一括検索開始', en: 'Search All', ko: '일괄 검색 시작');
  String get imageSearch => tr(zhCn: '以图搜番', zhTw: '以圖搜番', ja: '画像検索', en: 'Image Search', ko: '이미지 검색');
  String get imageSearching => tr(zhCn: '正在以图搜番…', zhTw: '正在以圖搜番…', ja: '画像で検索中…', en: 'Searching by image…', ko: '이미지로 검색 중…');
  String get imageSearchCandidates => tr(zhCn: '以图搜番候选结果', zhTw: '以圖搜番候選結果', ja: '画像検索候補', en: 'Image Search Matches', ko: '이미지 검색 후보');
  String get imageSearchNoMatch => tr(zhCn: '未识别到匹配番号', zhTw: '未辨識到符合番號', ja: '一致する品番が見つかりません', en: 'No matching number found', ko: '일치하는 품번이 없습니다');
  String matchConfidence(String pct, bool inLib) => inLib
      ? tr(zhCn: '匹配度 $pct% · 已入库', zhTw: '符合度 $pct% · 已入庫', ja: '一致度 $pct% · ライブラリ済', en: '$pct% match · In Library', ko: '일치율 $pct% · 보유 중')
      : tr(zhCn: '匹配度 $pct%', zhTw: '符合度 $pct%', ja: '一致度 $pct%', en: '$pct% match', ko: '일치율 $pct%');
  String wishlistCount(int n) => tr(zhCn: '待看书签 ($n)', zhTw: '待看書籤 ($n)', ja: 'ブックマーク ($n)', en: 'Wishlist ($n)', ko: '북마크 ($n)');
  String get emptyWishlist => tr(zhCn: '书签列表为空', zhTw: '書籤清單為空', ja: 'ブックマークは空です', en: 'Wishlist is empty', ko: '북마크가 비어 있습니다');
  String get inLibraryBadge => tr(zhCn: '已入库', zhTw: '已入庫', ja: 'ライブラリ済', en: 'In Library', ko: '보유 중');
  String get playLabel => tr(zhCn: '播放', zhTw: '播放', ja: '再生', en: 'Play', ko: '재생');
  String get wishlisted => tr(zhCn: '已收藏', zhTw: '已收藏', ja: '登録済み', en: 'Saved', ko: '저장됨');
  String get addWishlist => tr(zhCn: '加入书签', zhTw: '加入書籤', ja: 'ブックマーク', en: 'Wishlist', ko: '북마크 추가');
  String get alreadyOwnedHint => tr(zhCn: '本地片库已有此影片', zhTw: '本機片庫已有此影片', ja: 'すでにライブラリに存在します', en: 'Already in local library', ko: '이미 로컬 라이브러리에 있음');
  String get viewInLibrary => tr(zhCn: '在片库查看详情', zhTw: '在片庫查看詳情', ja: 'ライブラリで詳細を見る', en: 'Open in Library', ko: '라이브러리에서 보기');
  String get openOriginalUrl => tr(zhCn: '打开原站页面', zhTw: '開啟原站頁面', ja: '元ページを開く', en: 'Open Source Page', ko: '원본 페이지 열기');
  String get makerCapsulesTitle => tr(zhCn: '片商新作速览', zhTw: '片商新作速覽', ja: 'メーカー新作', en: 'Maker Releases', ko: '제작사 신작');
  String get recentActressesLabel => tr(zhCn: '常收女优新作', zhTw: '常收女優新作', ja: 'お気に入り女優の新作', en: 'Recent Favorite Actresses', ko: '즐겨찾기 배우 신작');
  String favoriteFilesTitle(int n) => tr(zhCn: '待整理文件 ($n)', zhTw: '待整理檔案 ($n)', ja: '未整理ファイル ($n)', en: 'Pending Files ($n)', ko: '정리 대기 파일 ($n)');
  String get noFavoriteFiles => tr(
        zhCn: '暂无待整理文件（可在设置中配置待整理文件夹）',
        zhTw: '暫無待整理檔案（可在設定中設定待整理資料夾）',
        ja: '未整理ファイルはありません（設定でフォルダを指定できます）',
        en: 'No pending files (configure folder in Settings)',
        ko: '대기 파일 없음 (설정에서 폴더 지정 가능)',
      );
  String guessedNumber(String num) => tr(zhCn: '推测番号: $num', zhTw: '推測番號: $num', ja: '推測品番: $num', en: 'Detected: $num', ko: '추정 품번: $num');
  String get organizeBtn => tr(zhCn: '整理', zhTw: '整理', ja: '整理', en: 'Organize', ko: '정리');
  String get scrapeOrganizeTitle => tr(zhCn: '刮削整理文件', zhTw: '刮削整理檔案', ja: 'メタデータ整理', en: 'Scrape & Organize', ko: '스크랩 및 정리');
  String get detectedNumberField => tr(zhCn: '识别番号', zhTw: '辨識番號', ja: '品番', en: 'Number', ko: '품번');
  String get startOrganize => tr(zhCn: '开始整理', zhTw: '開始整理', ja: '整理開始', en: 'Organize', ko: '정리 시작');
  String get organizeCompleted => tr(zhCn: '整理完成', zhTw: '整理完成', ja: '整理完了', en: 'Organized', ko: '정리 완료');
  String get emptySearchResults => tr(zhCn: '未找到相关结果', zhTw: '未找到相關結果', ja: '結果が見つかりません', en: 'No search results', ko: '검색 결과가 없습니다');
  String searchResultDetailTitle(int idx, int total) => tr(
        zhCn: '搜索结果 ($idx / $total)',
        zhTw: '搜尋結果 ($idx / $total)',
        ja: '検索結果 ($idx / $total)',
        en: 'Result ($idx / $total)',
        ko: '검색 결과 ($idx / $total)',
      );

  // Scanner
  String libraryTotalHeader(int n) => tr(
        zhCn: '当前片库 $n 部影片',
        zhTw: '目前片庫 $n 部影片',
        ja: 'ライブラリ合計 $n 本',
        en: 'Library: $n videos',
        ko: '라이브러리 총 $n편',
      );
  String get scanLibrary => tr(zhCn: '扫描片库', zhTw: '掃描片庫', ja: 'スキャン開始', en: 'Scan Library', ko: '라이브러리 스캔');
  String get stopTask => tr(zhCn: '停止任务', zhTw: '停止任務', ja: 'タスク停止', en: 'Stop Task', ko: '작업 중지');
  String get saveChoicesOnly => tr(zhCn: '仅保存选择', zhTw: '僅儲存選擇', ja: '選択のみ保存', en: 'Save choices only', ko: '선택만 저장');
  String get metadataBackfill => tr(zhCn: '元数据补全', zhTw: '中繼資料補全', ja: 'メタデータ補完', en: 'Metadata Backfill', ko: '메타데이터 채우기');
  String get metadataFieldsDescription => tr(zhCn: '封面、简介、剧照和标签', zhTw: '封面、簡介、劇照和標籤', ja: 'カバー、あらすじ、サンプル画像、タグ', en: 'Cover, synopsis, samples and tags', ko: '커버, 줄거리, 샘플 이미지, 태그');
  String get metadataBackfillHint => tr(
        zhCn: '只补缺失项，“跳过”保留原值。NFO 缺少标签时，从所选片源获取，忽略入库缓存。已有 NFO 标签保留。',
        zhTw: '只補缺漏項目，「略過」會保留原值。NFO 缺少標籤時從所選來源取得，忽略入庫快取。已有的 NFO 標籤會保留。',
        ja: '空欄のみ補完します。スキップした項目は保持します。NFO にタグがない場合は登録時のキャッシュを使わず、選択した取得元から取得します。',
        en: 'Only missing fields are filled. Skip keeps existing values. Missing NFO tags come from the selected source, even if the library has cached tags.',
        ko: '빈 항목만 채우며 건너뛴 항목은 유지합니다. NFO에 태그가 없으면 등록 시 저장된 캐시 대신 선택한 소스에서 가져옵니다.',
      );
  String get runMetadataBackfill => tr(zhCn: '一键补全', zhTw: '一鍵補全', ja: '一括補完', en: 'Fill Missing Fields', ko: '누락 항목 채우기');
  String get coverLabel => tr(zhCn: '封面', zhTw: '封面', ja: 'カバー', en: 'Cover', ko: '커버');
  String get skipField => tr(zhCn: '跳过', zhTw: '略過', ja: 'スキップ', en: 'Skip', ko: '건너뛰기');
  String get invalidSourceList => tr(zhCn: '来源列表无效', zhTw: '來源清單無效', ja: '取得元の一覧が無効です', en: 'Invalid source list', ko: '소스 목록이 올바르지 않습니다');
  String get noMetadataSources => tr(zhCn: '当前设置中没有可用来源', zhTw: '目前設定中沒有可用來源', ja: '現在の設定で利用できる取得元がありません', en: 'No sources are available with the current settings', ko: '현재 설정에서 사용할 수 있는 소스가 없습니다');
  String get noPendingPlots => tr(
    zhCn: '没有待翻译的日文简介', zhTw: '沒有待翻譯的日文簡介',
    ja: '翻訳待ちの日本語のあらすじはありません', en: 'No Japanese synopses need translation',
    ko: '번역할 일본어 줄거리가 없습니다',
  );
  String get translatePendingPlots => tr(
    zhCn: '翻译日文简介', zhTw: '翻譯日文簡介', ja: '日本語のあらすじを翻訳',
    en: 'Translate Japanese synopses', ko: '일본어 줄거리 번역',
  );
  String get libraryTitlesHint => tr(
    zhCn: '查找尚未译为当前应用语言的标题', zhTw: '尋找尚未譯為目前應用程式語言的標題',
    ja: 'アプリの言語に未翻訳のタイトルを検索', en: 'Find titles not yet in the app language',
    ko: '현재 앱 언어로 번역되지 않은 제목 찾기',
  );
  String get libraryTitlesConfirm => tr(
    zhCn: '用 AI 将标题翻译为当前应用语言。原名保留在片库和 NFO 中，缺少 NFO 时会创建。分段影片按一部计算。',
    zhTw: '用 AI 將標題翻譯為目前的應用程式語言。原名保留在片庫和 NFO 中，缺少 NFO 時會建立。分段影片以一部計算。',
    ja: 'AI でタイトルをアプリの言語に翻訳します。原題はライブラリと NFO に残し、NFO がなければ作成します。分割動画は 1 作品と数えます。',
    en: 'AI translates titles into the app language. Originals stay in the library and NFO. Missing NFOs are created. Each multipart film counts once.',
    ko: 'AI가 제목을 앱 언어로 번역합니다. 원제는 라이브러리와 NFO에 보관하고 NFO가 없으면 만듭니다. 분할 영상은 한 작품으로 계산합니다.',
  );
  String titleScanSummary(int matched, int empty, int multipart) => tr(
    zhCn: '已是当前语言 $matched · 无标题 $empty${multipart > 0 ? '\n待译中含分段影片 $multipart 部' : ''}',
    zhTw: '已是目前語言 $matched · 無標題 $empty${multipart > 0 ? '\n待譯中含分段影片 $multipart 部' : ''}',
    ja: 'アプリの言語 $matched 件 · タイトルなし $empty 件${multipart > 0 ? '\n翻訳対象に分割動画 $multipart 作品を含む' : ''}',
    en: '$matched already in the app language · $empty empty${multipart > 0 ? '\nIncludes $multipart multipart film${multipart == 1 ? '' : 's'}' : ''}',
    ko: '앱 언어와 일치 $matched · 제목 없음 $empty${multipart > 0 ? '\n번역 대상 중 분할 영상 $multipart편' : ''}',
  );
  String get noPendingTitles => tr(
    zhCn: '没有待翻译的标题', zhTw: '沒有待翻譯的標題', ja: '翻訳待ちのタイトルはありません',
    en: 'No titles need translation', ko: '번역할 제목이 없습니다',
  );
  String translateAllTitles(int count) => tr(
    zhCn: '翻译全部（$count 部）', zhTw: '翻譯全部（$count 部）', ja: 'すべて翻訳（$count 作品）',
    en: 'Translate all ($count)', ko: '모두 번역 ($count편)',
  );
  String get libraryPlotsHint => tr(
    zhCn: '查找整个片库中尚未翻译的日文简介', zhTw: '尋找整個片庫中尚未翻譯的日文簡介',
    ja: 'ライブラリ全体から未翻訳の日本語のあらすじを検索します',
    en: 'Find untranslated Japanese synopses across the library',
    ko: '전체 라이브러리에서 번역하지 않은 일본어 줄거리 찾기',
  );
  String get libraryPlotsConfirm => tr(
    zhCn: '用 AI 翻译为当前应用语言，原文保留在 NFO 中。已翻译或与原文不同的简介会跳过。',
    zhTw: '用 AI 翻譯為目前的應用程式語言，原文保留在 NFO 中。已翻譯或與原文不同的簡介會略過。',
    ja: 'AI でアプリの言語に翻訳し、原文は NFO に残します。翻訳済みのものや原文と異なるものはスキップします。',
    en: 'AI translates into the app language and keeps the original in the NFO. Translations and edits are skipped.',
    ko: 'AI가 앱 언어로 번역하고 원문은 NFO에 보관합니다. 이미 번역했거나 원문과 다른 줄거리는 건너뜁니다.',
  );
  String translateAllPlots(int count) => tr(
    zhCn: '翻译全部（$count 篇）', zhTw: '翻譯全部（$count 篇）', ja: 'すべて翻訳（$count 件）',
    en: 'Translate all ($count)', ko: '모두 번역 ($count개)',
  );
  String get libraryPlotsEmpty => tr(
    zhCn: '只检查 NFO 里已有的简介。缺少简介时，可先使用「元数据补全」。',
    zhTw: '只檢查 NFO 中已有的簡介。若缺少簡介，可先使用「中繼資料補全」。',
    ja: 'NFO にあるあらすじだけを確認します。空のものは先にメタデータを補完できます。',
    en: 'Only existing NFO synopses are checked. Use Metadata Backfill for missing ones.',
    ko: 'NFO에 있는 줄거리만 확인합니다. 줄거리가 없으면 먼저 메타데이터를 채워 주세요.',
  );
  String numberOnlyTitles(int count) => tr(
    zhCn: '仅有番号 $count 部，补齐片名后可翻译',
    zhTw: '僅有番號 $count 部，補齊片名後可翻譯',
    en: '$count with only an ID. Add titles before translating.',
    ja: '品番のみ $count 件。タイトルを追加してから翻訳してください。',
    ko: '품번만 있는 작품 $count개. 제목을 추가한 뒤 번역하세요.',
  );
  String translationReview(int count) => tr(
    zhCn: '已跳过 $count 条疑似拒译或异常回复。请在影片详情页核对原文后重译。',
    zhTw: '已略過 $count 筆疑似拒譯或異常回覆。請在影片詳情頁核對原文後重譯。',
    en: 'Skipped $count possible refusals or errors. Check originals in video details and retry.',
    ja: '拒否や不正な翻訳の可能性がある $count 件を除外しました。作品の詳細で原文を確認して再翻訳してください。',
    ko: '번역 거부 또는 오류로 의심되는 항목 $count개를 건너뛰었습니다. 영상 상세에서 원문을 확인한 후 다시 번역하세요.',
  );
  String shortPlotHint(int count) => tr(
    zhCn: '$count 部影片的简介明显短于原文', zhTw: '$count 部影片的簡介明顯短於原文',
    en: '$count films have much shorter synopses', ja: '$count 作品のあらすじが原文より大幅に短くなっています',
    ko: '영상 $count개의 줄거리가 원문보다 훨씬 짧습니다',
  );
  String get shortPlotNote => tr(
    zhCn: '这些简介可能经过手动精简，已保留。可在详情页核对是否漏译。',
    zhTw: '這些簡介可能經過手動精簡，已保留。可在詳情頁核對是否漏譯。',
    en: 'These may be manual edits. They are preserved. Check video details for omissions.',
    ja: '手動で短くした可能性があるため変更しません。作品の詳細で訳抜けを確認できます。',
    ko: '직접 줄인 내용일 수 있어 그대로 유지합니다. 상세 페이지에서 누락 여부를 확인하세요.',
  );
  String get plotCountNote => tr(
    zhCn: '跳过项按 NFO 统计。分段影片的相同原文只翻译一次。',
    zhTw: '略過項目按 NFO 統計。分段影片的相同原文只翻譯一次。',
    en: 'Skipped entries are counted by NFO. Identical text across parts is translated once.',
    ja: '除外数は NFO 単位です。分割作品の同じ原文は一度だけ翻訳します。',
    ko: '건너뛴 항목은 NFO 단위입니다. 분할 영상에서 같은 원문은 한 번만 번역합니다.',
  );
  String plotScanSkipped(int protected, int other, int empty, int unavailable) => tr(
    zhCn: '与原文不同 $protected · 其他语言或无法识别 $other\n无简介 $empty · 未找到或无法读取 NFO $unavailable',
    zhTw: '與原文不同 $protected · 其他語言或無法辨識 $other\n無簡介 $empty · 找不到或無法讀取 NFO $unavailable',
    ja: '原文と異なる $protected 件 · 他の言語または判定不能 $other 件\nあらすじなし $empty 件 · NFO 不明または読取不可 $unavailable 件',
    en: '$protected differ from the original · $other other or uncertain languages\n$empty empty · $unavailable missing or unreadable NFOs',
    ko: '원문과 다름 $protected개 · 다른 언어 또는 언어 미확인 $other개\n줄거리 없음 $empty개 · NFO 없거나 읽기 불가 $unavailable개',
  );
  String get backfillTitles => tr(zhCn: '翻译标题', zhTw: '翻譯標題', ja: 'タイトル翻訳', en: 'Translate Titles', ko: '제목 번역');
  String get backfillJellyfin => tr(zhCn: '补齐 Jellyfin 封面', zhTw: '補齊 Jellyfin 封面', ja: 'Jellyfin 画像補完', en: 'Jellyfin Art', ko: 'Jellyfin 이미지');
  String get backfillJellyfinDesc => tr(zhCn: '生成 -poster / -fanart 媒体服务器图像', zhTw: '產生 -poster / -fanart 媒體伺服器圖像', ja: 'poster / fanart 画像を生成', en: 'Generate -poster / -fanart media art', ko: '미디어 서버용 poster/fanart 생성');
  String get advancedMaintenance => tr(zhCn: '高级维护与别名管理', zhTw: '進階維護與別名管理', ja: 'メンテナンスと別名管理', en: 'Maintenance & Aliases', ko: '유지보수 및 별명 관리');
  String get renameNormalize => tr(zhCn: '文件命名整理', zhTw: '檔案命名整理', ja: 'リネーム整理', en: 'Normalize Names', ko: '파일명 정리');
  String get renameNormalizeDesc => tr(zhCn: '预览并规范化视频文件命名', zhTw: '預覽並規範化影片檔案命名', ja: 'ファイル名を一括正規化', en: 'Preview and standardize filenames', ko: '파일명 일괄 정규화');
  String renamePreviewTitle(int n) => tr(zhCn: '文件名整理预览 ($n 项待修改)', zhTw: '檔名整理預覽 ($n 項待修改)', ja: 'リネームプレビュー ($n 件)', en: 'Rename Preview ($n items)', ko: '이름 변경 미리보기 ($n건)');
  String renameConflictsBlocked(int n) => tr(zhCn: '发现 $n 项冲突，请先解决冲突后再执行', zhTw: '發現 $n 項衝突，請先解決衝突後再執行', ja: '$n 件の競合があります。解決してから実行してください', en: '$n conflicts found; resolve them before executing', ko: '$n건의 충돌이 있어 해결 후 실행할 수 있습니다');
  String get renameAllClean => tr(zhCn: '所有文件命名均已规范', zhTw: '所有檔案命名均已規範', ja: 'すべて正規化されています', en: 'All filenames are already normalized', ko: '모든 파일명이 정규화되어 있습니다');
  String get renameExecute => tr(zhCn: '确认执行重命名', zhTw: '確認執行重新命名', ja: 'リネームを実行', en: 'Execute Rename', ko: '이름 변경 실행');
  String get renameCompleted => tr(zhCn: '批量命名整理完成', zhTw: '批次命名整理完成', ja: 'リネーム完了', en: 'Batch rename completed', ko: '일괄 이름 변경 완료');
  String get collectionAnalysis => tr(zhCn: '片库健康分析与番号修复', zhTw: '片庫健康分析與番號修復', ja: 'コレクション分析・品番修正', en: 'Library Health & Number Fix', ko: '컬렉션 분석 및 품번 복구');
  String get actressAliasesManage => tr(zhCn: '女优别名管理', zhTw: '女優別名管理', ja: '女優別名管理', en: 'Actress Aliases', ko: '배우 별명 관리');
  String get tagAliasesManage => tr(zhCn: '标签别名管理', zhTw: '標籤別名管理', ja: 'タグ別名管理', en: 'Tag Aliases', ko: '태그 별명 관리');
  String get clearCache => tr(zhCn: '清空片库索引', zhTw: '清空片庫索引', ja: 'インデックス消去', en: 'Clear Index', ko: '인덱스 비우기');
  String get clearCacheDesc => tr(
    zhCn: '保留收藏、手改演员、个人标签和手动封面焦点', zhTw: '保留收藏、手改演員、個人標籤和手動封面焦點',
    ja: 'お気に入り、出演者編集、個人タグ、手動焦点を維持', en: 'Keep favorites, cast edits, personal tags and cover focus',
    ko: '즐겨찾기, 출연진 수정, 개인 태그 및 표지 초점 유지',
  );
  String get clearCacheConfirm => tr(
    zhCn: '仅清理索引和缩略图。视频与 NFO 保留。重新扫描后，同一路径且身份匹配的影片会恢复个人资料。',
    zhTw: '僅清理索引和縮圖。影片與 NFO 保留。重新掃描後，同一路徑且身分相符的影片會還原個人資料。',
    ja: 'インデックスとサムネイルのみ消去します。動画と NFO は保持され、再スキャンで同じパスの同一作品に編集を復元します。',
    en: 'Clears the index and thumbnails. Video and NFO files stay intact. Rescan to restore edits for matching videos at the same paths.',
    ko: '색인과 미리보기만 삭제합니다. 동영상과 NFO는 유지되며 다시 검색하면 같은 경로의 동일 작품에 편집 내용이 복원됩니다.',
  );
  String get taskDone => tr(zhCn: '任务完成', zhTw: '任務完成', ja: 'タスク完了', en: 'Task completed', ko: '작업 완료');
  String get taskFailed => tr(zhCn: '执行失败', zhTw: '執行失敗', ja: '実行失敗', en: 'Task failed', ko: '실행 실패');
  String get taskAborted => tr(zhCn: '■ 用户已请求中止任务', zhTw: '■ 使用者已請求中止任務', ja: '■ ユーザーにより中止されました', en: '■ Cancelled by user', ko: '■ 사용자에 의해 중지됨');
  String get taskCancelled => tr(
    zhCn: '任务已取消',
    zhTw: '任務已取消',
    ja: 'タスクはキャンセルされました',
    en: 'Task cancelled',
    ko: '작업이 취소되었습니다',
  );
  String get taskStreamInterrupted => tr(
    zhCn: '任务结束前连接已断开',
    zhTw: '任務結束前連線已中斷',
    ja: 'タスクの終了前に接続が切断されました',
    en: 'Connection closed before the task reported a result',
    ko: '작업 결과를 받기 전에 연결이 끊겼습니다',
  );

  // Insights
  String get insightsVideos => tr(zhCn: '影片', zhTw: '影片', ja: '動画', en: 'Videos', ko: '동영상');
  String get insightsYears => tr(zhCn: '年份', zhTw: '年份', ja: '年', en: 'Years', ko: '연도');
  String get insightsActresses => tr(zhCn: '女优', zhTw: '女優', ja: '女優', en: 'Actresses', ko: '배우');
  String get insightsMakers => tr(zhCn: '片商', zhTw: '片商', ja: 'メーカー', en: 'Makers', ko: '제작사');
  String get insightsYearDistribution => tr(zhCn: '发行年份分布', zhTw: '發行年份分布', ja: '発売年分布', en: 'Release Year Distribution', ko: '발매 연도 분포');
  String get insightsMakerTop => tr(zhCn: '片商分布 Top 8', zhTw: '片商分布 Top 8', ja: 'メーカー分布 Top 8', en: 'Top 8 Makers', ko: '상위 8 제작사');
  String get insightsActressBoard => tr(zhCn: '女优作品榜 (点击跳转片库)', zhTw: '女優作品榜 (點擊跳轉片庫)', ja: '女優ランキング (タップで絞り込み)', en: 'Top Actresses (Tap to Filter)', ko: '배우 랭킹 (탭하여 이동)');
  String insightsTagsTop(int n) => tr(zhCn: '高频标签 Top $n (点击筛选)', zhTw: '高頻標籤 Top $n (點擊篩選)', ja: '頻出タグ Top $n', en: 'Top $n Tags (Tap to Filter)', ko: '인기 태그 Top $n');
  String get insightsEmpty => tr(zhCn: '暂无可分析的片库数据', zhTw: '暫無可分析的片庫資料', ja: '分析可能なデータがありません', en: 'No library records yet', ko: '분석할 데이터가 없습니다');

  // Browse directory picker
  String timeLeft(String time) => tr(zhCn: '剩余 $time', zhTw: '剩餘 $time', ja: '残り $time', en: '$time left', ko: '$time 남음');
  String get firstLibraryFolder => tr(zhCn: '选择片库文件夹', zhTw: '選擇片庫資料夾', ja: 'ライブラリフォルダを選択', en: 'Choose library folder', ko: '라이브러리 폴더 선택');
  String get forceScan => tr(zhCn: '重新检查全部文件', zhTw: '重新檢查全部檔案', ja: 'すべてのファイルを再確認', en: 'Recheck all files', ko: '모든 파일 다시 확인');
  String get forceScanHelp => tr(
        zhCn: '忽略扫描缓存，重新读取普通目录的本地资料和图片。大容量片库需要更长时间。',
        zhTw: '忽略掃描快取，重新讀取一般目錄的本機資料和圖片。大型片庫需要較長時間。',
        en: 'Skip the scan cache for local metadata and images in regular folders. Large libraries take longer.',
        ja: '通常フォルダのローカル情報と画像をキャッシュを使わず再確認します。大規模なライブラリでは時間がかかります。',
        ko: '일반 폴더의 정보와 이미지를 캐시 없이 다시 확인합니다. 큰 라이브러리는 시간이 더 걸립니다.',
      );
  String blockedTitles(int count) => tr(
        zhCn: '无法安全写入 $count 部，已跳过。请核对 NFO 和目录权限。',
        zhTw: '無法安全寫入 $count 部，已略過。請核對 NFO 與目錄權限。',
        en: '$count skipped. Check the NFO files and folder access before saving.',
        ja: '安全に保存できない $count 件を除外しました。NFO と権限を確認してください。',
        ko: '안전하게 저장할 수 없는 $count편을 제외했습니다. NFO와 폴더 권한을 확인하세요.',
      );
  String get scanNow => tr(zhCn: '立即扫描', zhTw: '立即掃描', ja: '今すぐスキャン', en: 'Scan now', ko: '지금 스캔');
  String get grantFolderAccess => tr(zhCn: '请先授予存储权限，然后再选择片库文件夹。', zhTw: '請先授予儲存權限，再選擇片庫資料夾。', ja: 'ストレージへのアクセスを許可してフォルダを選択してください。', en: 'Allow storage access, then choose a library folder.', ko: '저장소 권한을 허용한 후 폴더를 선택하세요.');
  String get chooseFolder => tr(zhCn: '选择目录', zhTw: '選擇目錄', ja: 'フォルダ選択', en: 'Select Folder', ko: '폴더 선택');
  String get parentFolder => tr(zhCn: '上一层', zhTw: '上一層', ja: '上の階層', en: 'Up', ko: '상위 폴더');
  String get backToRoot => tr(zhCn: '返回根目录', zhTw: '返回根目錄', ja: 'ルートへ戻る', en: 'Back to Root', ko: '루트로');
  String get selectCurrentFolder => tr(zhCn: '选择当前目录', zhTw: '選擇目前目錄', ja: 'このフォルダを選択', en: 'Select Current Folder', ko: '현재 폴더 선택');

  // Settings sections & fields
  String get secAppearance => tr(zhCn: '外观与通用', zhTw: '外觀與通用', ja: '外観と一般', en: 'Appearance & General', ko: '외관 및 일반');
  String get secGallery => tr(zhCn: '片库目录与展示', zhTw: '片庫目錄與展示', ja: 'ライブラリと表示', en: 'Library & Display', ko: '라이브러리 및 표시');
  String get secScraper => tr(zhCn: '刮削与文件命名', zhTw: '刮削與檔案命名', ja: 'スクレイプと命名規則', en: 'Scraping & Naming', ko: '스크랩 및 파일명 규칙');
  String get secSearchSources => tr(zhCn: '搜索、代理与来源', zhTw: '搜尋、代理與來源', ja: '検索・プロキシ・ソース', en: 'Search, Proxy & Sources', ko: '검색, 프록시 및 소스');
  String get secAiServices => tr(zhCn: 'AI 服务与人脸识别', zhTw: 'AI 服務與人臉識別', ja: 'AI サービスと顔認識', en: 'AI Services & Face Focus', ko: 'AI 서비스 및 얼굴 인식');
  String get secBackupAbout => tr(zhCn: '备份、重置与关于', zhTw: '備份、重置與關於', ja: 'バックアップと情報', en: 'Backup, Reset & About', ko: '백업, 초기화 및 정보');

  String get accentTitle => tr(zhCn: '主题色', zhTw: '主題色', ja: 'アクセントカラー', en: 'Accent color', ko: '테마 색상');
  String get accentCustom => tr(zhCn: '自定义颜色', zhTw: '自訂顏色', ja: '色を選択', en: 'Custom color', ko: '사용자 색상');
  String get accentDefault => tr(zhCn: '默认橙色', zhTw: '預設橙色', ja: '既定のオレンジ', en: 'Default orange', ko: '기본 주황색');
  String get accentHue => tr(zhCn: '色相', zhTw: '色相', ja: '色相', en: 'Hue', ko: '색상');
  String get accentTone => tr(zhCn: '饱和度与明度', zhTw: '飽和度與明度', ja: '彩度と明度', en: 'Saturation and brightness', ko: '채도와 명도');
  String get accentInvalid => tr(zhCn: '请输入 6 位十六进制色值', zhTw: '請輸入 6 位十六進位色碼', ja: '6 桁のカラーコードを入力', en: 'Enter a six-digit hex color', ko: '6자리 16진수 색상을 입력하세요');
  String get themeTitle => tr(zhCn: '界面主题', zhTw: '介面主題', ja: 'テーマ', en: 'Theme', ko: '테마');
  String get themeDim => tr(zhCn: '影院灰', zhTw: '影院灰', ja: 'ディム', en: 'Dim', ko: '딤');
  String get themeDark => tr(zhCn: '纯黑', zhTw: '純黑', ja: 'ダーク', en: 'Dark', ko: '다크');
  String get themeLight => tr(zhCn: '浅色', zhTw: '淺色', ja: 'ライト', en: 'Light', ko: '라이트');
  String get languageTitle => tr(zhCn: '界面语言', zhTw: '介面語言', ja: '言語', en: 'Language', ko: '언어');
  String get fontSizeTitle => tr(zhCn: '字体大小', zhTw: '字體大小', ja: '文字サイズ', en: 'Font Size', ko: '글꼴 크기');
  String get defaultPageTitle => tr(zhCn: '默认启动页', zhTw: '預設啟動頁', ja: '起動ページ', en: 'Default Startup Page', ko: '기본 시작 페이지');
  String get autoCheckUpdateTitle => tr(zhCn: '启动时检查更新', zhTw: '啟動時檢查更新', ja: '起動時に更新を確認', en: 'Check Updates on Startup', ko: '시작 시 업데이트 확인');

  String get storagePermissionTitle => tr(zhCn: '系统存储权限', zhTw: '系統儲存權限', ja: 'ストレージ権限', en: 'System storage permission', ko: '시스템 저장소 권한');
  String get granted => tr(zhCn: '已授权', zhTw: '已授權', ja: '許可済み', en: 'Granted', ko: '허용됨');
  String get notGranted => tr(zhCn: '未授权', zhTw: '未授權', ja: '未許可', en: 'Not granted', ko: '허용되지 않음');
  String get safTreeTitle => tr(zhCn: 'SAF 目录授权 (SD 卡)', zhTw: 'SAF 目錄授權 (SD 卡)', ja: 'SAF フォルダー権限 (SD カード)', en: 'SAF folder permission (SD card)', ko: 'SAF 폴더 권한 (SD 카드)');
  String get safNotConfigured => tr(zhCn: '未配置（仅 SD 卡写回时需要）', zhTw: '未設定（僅 SD 卡寫回時需要）', ja: '未設定（SDカード書き込み時のみ必要）', en: 'Not configured (only needed for SD card writes)', ko: '미설정 (SD 카드 쓰기 시에만 필요)');
  String get authorize => tr(zhCn: '授权', zhTw: '授權', ja: '許可', en: 'Authorize', ko: '권한 부여');
  String get readonlySource => tr(zhCn: '只读来源 (Media Server 模式)', zhTw: '唯讀來源 (Media Server 模式)', ja: '読み取り専用 (Media Server)', en: 'Read-only source', ko: '읽기 전용 소스');
  String get writableSource => tr(zhCn: '只读模式已关闭', zhTw: '唯讀模式已關閉', ja: '読み取り専用モードはオフ', en: 'Read-only mode off', ko: '읽기 전용 모드 꺼짐');
  String get checkingAccess => tr(zhCn: '正在检查访问权限…', zhTw: '正在檢查存取權限…', ja: 'アクセス権を確認中…', en: 'Checking access…', ko: '접근 권한 확인 중…');
  String folderAccess(String? access) => switch (access) {
    'direct' => tr(zhCn: '可直接读写', zhTw: '可直接讀寫', ja: '直接読み書き可能', en: 'Direct read and write access', ko: '직접 읽기 및 쓰기 가능'),
    'saf' => tr(zhCn: '可直接读取，SAF 授权覆盖写入', zhTw: '可直接讀取，SAF 授權涵蓋寫入', ja: '直接読み取り、SAF 経由で書き込み可能', en: 'Direct read access, writes via SAF', ko: '직접 읽기 및 SAF로 쓰기 가능'),
    'readonly' => tr(zhCn: '仅可读取，无法写入', zhTw: '僅可讀取，無法寫入', ja: '読み取りのみ可能', en: 'Read access only', ko: '읽기만 가능'),
    'outside' => tr(zhCn: '仅可读取，目录不在 SAF 授权范围内', zhTw: '僅可讀取，目錄不在 SAF 授權範圍內', ja: '読み取り専用。SAF 許可範囲外です', en: 'Read-only, outside the authorized SAF folder', ko: '읽기 전용, SAF 허용 폴더 외부'),
    'unavailable' => tr(zhCn: '无法扫描，请检查存储挂载和读取权限', zhTw: '無法掃描，請檢查儲存裝置掛載和讀取權限', ja: 'スキャン不可。マウントと読み取り権限を確認してください', en: 'Cannot scan. Check the volume and read permission.', ko: '스캔 불가. 저장 장치와 읽기 권한을 확인하세요.'),
    _ => tr(zhCn: '无法确认访问权限', zhTw: '無法確認存取權限', ja: 'アクセス権を確認できません', en: 'Could not verify access', ko: '접근 권한 확인 실패'),
  };
  String get addScanDir => tr(zhCn: '添加扫描目录', zhTw: '新增掃描目錄', ja: 'スキャンフォルダを追加', en: 'Add Library Folder', ko: '스캔 폴더 추가');
  String get outputDirTitle => tr(zhCn: '整理输出目录', zhTw: '整理輸出目錄', ja: '整理先フォルダ', en: 'Output Directory', ko: '정리 출력 폴더');
  String get outputDirHelp => tr(
        zhCn: '留空时使用默认数据目录',
        zhTw: '留空時使用預設資料目錄',
        ja: '空欄の場合は既定のデータフォルダを使用します',
        en: 'Leave blank to use the default data directory',
        ko: '비워 두면 기본 데이터 폴더를 사용합니다',
      );
  String get thumbCacheTitle => tr(zhCn: '本地 WebP 缩略图缓存', zhTw: '本機 WebP 縮圖快取', ja: 'ローカル WebP サムネイルキャッシュ', en: 'Local WebP Thumbnail Cache', ko: '로컬 WebP 썸네일 캐시');
  String get thumbCacheSub => tr(zhCn: '加速封面墙滑动帧率', zhTw: '加速封面牆滑動幀率', ja: 'スクロール性能を向上', en: 'Speeds up grid scrolling', ko: '그리드 스크롤 속도 향상');
  String get coverBadgesTitle => tr(zhCn: '显示封面角标 (字幕 / 分段)', zhTw: '顯示封面角標 (字幕 / 分段)', ja: 'カバーバッジを表示', en: 'Show Cover Badges', ko: '커버 배지 표시');
  String get minVideoSizeTitle => tr(zhCn: '最小视频大小过滤 (MB)', zhTw: '最小影片大小過濾 (MB)', ja: '最小動画サイズ (MB)', en: 'Minimum Video Size (MB)', ko: '최소 동영상 크기 (MB)');
  String get clearThumbCache => tr(zhCn: '清空缩略图缓存', zhTw: '清空縮圖快取', ja: 'サムネイルキャッシュ削除', en: 'Clear Thumbnail Cache', ko: '썸네일 캐시 삭제');
  String get thumbCacheCleared => tr(zhCn: '缩略图缓存已清空', zhTw: '縮圖快取已清空', ja: 'サムネイルキャッシュを削除しました', en: 'Thumbnail cache cleared', ko: '썸네일 캐시가 삭제됨');

  String get createFolderTitle => tr(zhCn: '整理时创建独立文件夹', zhTw: '整理時建立獨立資料夾', ja: '整理時に個別フォルダ作成', en: 'Create Subfolder on Organize', ko: '정리 시 하위 폴더 생성');
  String get folderFormatTitle => tr(zhCn: '目录命名格式', zhTw: '目錄命名格式', ja: 'フォルダ名形式', en: 'Folder Format', ko: '폴더 형식');
  String get folderFormatHelp => tr(zhCn: '例如 {actor}', zhTw: '例如 {actor}', ja: '例 {actor}', en: 'Example {actor}', ko: '예시 {actor}');
  String get filenameFormatTitle => tr(zhCn: '文件命名格式', zhTw: '檔案命名格式', ja: 'ファイル名形式', en: 'Filename Format', ko: '파일명 형식');
  String get filenameFormatHelp => tr(zhCn: '例如 {num} {title}', zhTw: '例如 {num} {title}', ja: '例 {num} {title}', en: 'Example {num} {title}', ko: '예시 {num} {title}');
  String get nfoTitleFormatTitle => tr(zhCn: 'NFO 标题格式', zhTw: 'NFO 標題格式', ja: 'NFO タイトル形式', en: 'NFO Title Format', ko: 'NFO 제목 형식');
  String get coverFilenameTitle => tr(zhCn: '封面文件名', zhTw: '封面檔案名稱', ja: 'カバーファイル名', en: 'Cover Filename', ko: '커버 파일명');
  String get downloadCoverTitle => tr(zhCn: '下载封面图片', zhTw: '下載封面圖片', ja: 'カバー画像をダウンロード', en: 'Download Cover', ko: '커버 다운로드');
  String get createNfoTitle => tr(zhCn: '生成 NFO 元数据文件', zhTw: '產生 NFO 中繼資料檔案', ja: 'NFO ファイルを作成', en: 'Create NFO Metadata', ko: 'NFO 파일 생성');
  String get downloadSamplesTitle => tr(zhCn: '同时下载剧照', zhTw: '同時下載劇照', ja: 'サンプル画像もダウンロード', en: 'Download Sample Images', ko: '샘플 이미지도 다운로드');
  String get externalManagerTitle => tr(zhCn: '外部媒体服务器模式', zhTw: '外部媒體伺服器模式', ja: '外部メディアサーバー', en: 'External Media Manager', ko: '외부 미디어 관리자');
  String get maxTitleLengthTitle => tr(zhCn: '标题最大长度', zhTw: '標題最大長度', ja: 'タイトル最大文字数', en: 'Max Title Length', ko: '최대 제목 길이');
  String get maxFilenameLengthTitle => tr(zhCn: '文件名最大长度', zhTw: '檔名最大長度', ja: 'ファイル名最大文字数', en: 'Max Filename Length', ko: '최대 파일명 길이');
  String get videoExtensionsTitle => tr(zhCn: '视频扩展名', zhTw: '影片副檔名', ja: '対象拡張子', en: 'Video Extensions', ko: '동영상 확장자');
  String get suffixKeywordsTitle => tr(zhCn: '分段 / 版本后缀', zhTw: '分段 / 版本後綴', ja: 'サフィックスキーワード', en: 'Suffix Keywords', ko: '접미사 키워드');
  String get commaSeparatedHelp => tr(zhCn: '多项用逗号分隔', zhTw: '多個項目以逗號分隔', ja: '複数の項目はカンマ区切り', en: 'Separate multiple entries with commas', ko: '여러 항목은 쉼표로 구분');

  String get uncensoredModeTitle => tr(zhCn: '无码优先模式', zhTw: '無碼優先模式', ja: '無修正優先モード', en: 'Uncensored Priority Mode', ko: '노모 우선 모드');
  String get proxyUrlTitle => tr(zhCn: 'HTTP / SOCKS5 代理地址', zhTw: 'HTTP / SOCKS5 代理位址', ja: 'HTTP / SOCKS5 プロキシ URL', en: 'Proxy URL', ko: '프록시 URL');
  String get proxyScopeTitle => tr(zhCn: '代理作用域', zhTw: '代理作用域', ja: 'プロキシ適用範囲', en: 'Proxy Scope', ko: '프록시 범위');
  String get favoriteFolderTitle => tr(zhCn: '待整理收藏文件夹', zhTw: '待整理收藏資料夾', ja: '整理待ちフォルダ', en: 'Pending Scrape Folder', ko: '정리 대기 폴더');
  String get testSources => tr(zhCn: '测试连通性', zhTw: '測試連線', ja: '接続テスト', en: 'Test Sources', ko: '소스 연결 테스트');
  String get retestSources => tr(zhCn: '重新测试来源', zhTw: '重新測試來源', ja: 'ソースを再テスト', en: 'Retest sources', ko: '소스 다시 테스트');
  String get probeHint => tr(zhCn: '仅测试已启用的来源。站点可达不代表能获取指定影片的字段或图片。', zhTw: '僅測試已啟用的來源。網站可連線不代表能取得指定影片的欄位或圖片。', ja: '有効なソースのみテストします。接続できても作品の情報や画像を取得できない場合があります。', en: 'Tests enabled sources only. A reachable site may lack details or images for a particular video.', ko: '활성 소스만 테스트합니다. 사이트에 연결되어도 특정 영상의 정보나 이미지를 가져오지 못할 수 있습니다.');
  String get apiVerified => tr(zhCn: 'API 响应已验证', zhTw: 'API 回應已驗證', ja: 'API 応答を確認済み', en: 'API response verified', ko: 'API 응답 확인됨');
  String get siteReachable => tr(zhCn: '站点可达', zhTw: '網站可連線', ja: 'サイトに接続可能', en: 'Site reachable', ko: '사이트 연결 가능');
  String get responseUnverified => tr(zhCn: '未验证（响应被截断）', zhTw: '未驗證（回應被截斷）', ja: '未検証（応答が途中で切れました）', en: 'Unverified (truncated response)', ko: '미확인 (응답 잘림)');
  String get manualNotTested => tr(zhCn: '未测速，可在「片源验证」检查', zhTw: '未測速，可在「來源驗證」檢查', ja: '未テスト。「サイト認証」で確認できます', en: 'Not tested. Check in Site verification.', ko: '미테스트. 사이트 인증에서 확인하세요.');
  String get sourceNotTested => tr(zhCn: '未测试', zhTw: '未測試', ja: '未テスト', en: 'Not tested', ko: '테스트하지 않음');
  String get metatubeSeparateTest => tr(zhCn: '未测试，请在 MetaTube 下重新探测', zhTw: '未測試，請在 MetaTube 下重新探測', ja: '未テスト。MetaTube で再テストしてください', en: 'Not tested here. Use Retest under MetaTube.', ko: '미테스트. MetaTube에서 다시 테스트하세요.');
  String get customSeparateTest => tr(zhCn: '未测试（自定义来源需单独验证）', zhTw: '未測試（自訂來源需個別驗證）', ja: '未テスト（カスタムソースは個別に確認）', en: 'Not tested (verify custom sources separately)', ko: '미테스트 (사용자 지정 소스는 별도 확인 필요)');
  String get sourceBlocked => tr(zhCn: '请求被拒绝', zhTw: '請求遭拒', ja: 'リクエスト拒否', en: 'Request rejected', ko: '요청 거부됨');
  String? sourceErrorReason(String reason) => switch (reason) {
    'cf_challenge' => tr(zhCn: '需要站点验证', zhTw: '需要網站驗證', ja: 'サイトの認証が必要', en: 'Site verification required', ko: '사이트 인증 필요'),
    'app_rejected' => tr(zhCn: 'API 响应无效', zhTw: 'API 回應無效', ja: '無効な API 応答', en: 'Invalid API response', ko: '잘못된 API 응답'),
    'timeout' => tr(zhCn: '连接超时', zhTw: '連線逾時', ja: 'タイムアウト', en: 'Timeout', ko: '시간 초과'),
    'proxy' => tr(zhCn: '代理错误', zhTw: '代理錯誤', ja: 'プロキシエラー', en: 'Proxy error', ko: '프록시 오류'),
    'network' => tr(zhCn: '网络错误', zhTw: '網路錯誤', ja: 'ネットワークエラー', en: 'Network error', ko: '네트워크 오류'),
    'dns' || 'tls' => reason.toUpperCase(),
    _ => null,
  };
  String get sourceUnreachable => tr(zhCn: '无法连接', zhTw: '無法連線', ja: '接続できません', en: 'Unreachable', ko: '연결할 수 없음');
  String get probeFailed => tr(zhCn: '未获得测试结果，请重试', zhTw: '未取得測試結果，請重試', ja: 'テスト結果を取得できません。再試行してください', en: 'No test result. Try again.', ko: '테스트 결과가 없습니다. 다시 시도하세요.');
  String get lastSourceTest => tr(zhCn: '最近测试', zhTw: '最近測試', ja: '前回のテスト', en: 'Last test', ko: '최근 테스트');
  String get lastDetailParsed => tr(zhCn: '最近成功解析在线字段', zhTw: '最近成功解析線上欄位', ja: 'オンライン情報の最終解析成功', en: 'Last online details parsed', ko: '마지막 온라인 정보 분석 성공');
  String get lastImageSaved => tr(zhCn: '最近成功保存图片', zhTw: '最近成功儲存圖片', ja: '画像の最終保存成功', en: 'Last image saved', ko: '마지막 이미지 저장 성공');
  String get sourceCapHint => tr(zhCn: '长按拖动排序，常规启用来源上限 10 个', zhTw: '長按拖動排序，常規啟用來源上限 10 個', ja: '長押しで並替、通常有効ソース上限 10 件', en: 'Drag to reorder (max 10 non-manual sources)', ko: '길게 눌러 정렬 (최대 10개)');
  String get metatubeSectionTitle => tr(zhCn: 'Metatube 远端服务', zhTw: 'Metatube 遠端服務', ja: 'Metatube サーバー', en: 'Metatube Server', ko: 'Metatube 서버');
  String get sourceLinksTitle => tr(zhCn: '外链来源显示开关', zhTw: '外鏈來源顯示開關', ja: '外部リンク表示', en: 'Source External Links', ko: '외부 링크 표시');

  String get enableAiTranslateTitle => tr(zhCn: '启用 AI 翻译标题 / 简介', zhTw: '啟用 AI 翻譯標題 / 簡介', ja: 'AI 翻訳を有効にする', en: 'Enable AI Translation', ko: 'AI 번역 사용');
  String get translateProviderTitle => tr(zhCn: '翻译提供方', zhTw: '翻譯提供方', ja: '翻訳プロバイダー', en: 'Provider', ko: '번역 제공자');
  String get serviceUrlLabel => tr(zhCn: '服务地址', zhTw: '服務位址', ja: 'サービス URL', en: 'Service URL', ko: '서비스 URL');
  String get baseUrlLabel => tr(zhCn: 'API 基础地址', zhTw: 'API 基礎位址', ja: 'API ベース URL', en: 'API Base URL', ko: 'API 기본 URL');
  String get apiKeyLabel => tr(zhCn: 'API 密钥', zhTw: 'API 金鑰', ja: 'API キー', en: 'API Key', ko: 'API 키');
  String get accessTokenLabel => tr(zhCn: '访问令牌', zhTw: '存取權杖', ja: 'アクセストークン', en: 'Access Token', ko: '액세스 토큰');
  String get modelLabel => tr(zhCn: '模型', zhTw: '模型', ja: 'モデル', en: 'Model', ko: '모델');
  String get testConnection => tr(zhCn: '测试连接', zhTw: '測試連線', ja: '接続テスト', en: 'Test Connection', ko: '연결 테스트');
  String get testTranslateBtn => tr(zhCn: '测试翻译', zhTw: '測試翻譯', ja: '翻訳テスト', en: 'Test Translate', ko: '번역 테스트');
  String get fetchModelsBtn => tr(zhCn: '获取模型', zhTw: '取得模型', ja: 'モデル取得', en: 'Fetch Models', ko: '모델 가져오기');
  String get presetsLabel => tr(zhCn: '供应商快速预设', zhTw: '供應商快速預設', ja: 'プロバイダプリセット', en: 'Quick Presets', ko: '빠른 프리셋');
  String get quickModelSelectLabel => tr(zhCn: '可用模型快速选取', zhTw: '可用模型快速選取', ja: 'モデルクイック選択', en: 'Available Models', ko: '모델 빠른 선택');
  String modelsLoadedCount(int count) => tr(
        zhCn: '已获取 $count 个模型（点击下方即可填入）',
        zhTw: '已取得 $count 個模型（點擊下方即可填入）',
        ja: '$count 件のモデルを取得しました（タップして選択）',
        en: 'Loaded $count models (tap below to select)',
        ko: '$count개 모델 로드됨 (탭하여 선택)',
      );
  String get modelsFetchFailed => tr(zhCn: '连接或获取模型失败', zhTw: '連線或取得模型失敗', ja: 'モデル取得に失敗しました', en: 'Failed to fetch models', ko: '모델 가져오기 실패');
  String get connectSuccess => tr(zhCn: '连接成功', zhTw: '連線成功', ja: '接続成功', en: 'Connection succeeded', ko: '연결 성공');
  String get connectFailed => tr(zhCn: '连接失败', zhTw: '連線失敗', ja: '接続失敗', en: 'Connection failed', ko: '연결 실패');
  String get serviceTypeLabel => tr(zhCn: '服务类型', zhTw: '服務類型', ja: 'サービス種別', en: 'Service Type', ko: '서비스 유형');
  String get legacyEndpointType => tr(zhCn: '标准接口 (/v1/...)', zhTw: '標準介面 (/v1/...)', ja: '標準エンドポイント', en: 'Standard Endpoint', ko: '표준 엔드포인트');
  String get qwenEmbeddingType => tr(zhCn: '阿里云百炼 (Qwen Embedding)', zhTw: '阿里雲百煉 (Qwen Embedding)', ja: 'Alibaba Cloud Qwen Embedding', en: 'Alibaba Qwen Embedding', ko: 'Alibaba Qwen Embedding');
  String get openaiVisionType => tr(zhCn: 'OpenAI 兼容视觉模型 (Vision)', zhTw: 'OpenAI 相容視覺模型 (Vision)', ja: 'OpenAI互換 Vision VLM', en: 'OpenAI-Compatible Vision VLM', ko: 'OpenAI 호환 Vision VLM');
  String get providerPlaceholder => tr(zhCn: '请选择提供方', zhTw: '請選擇提供方', ja: 'プロバイダーを選択', en: 'Select provider', ko: '제공자 선택');
  String get focalAutoEnabledTitle => tr(zhCn: '禁用自动人脸对焦检测', zhTw: '停用自動人臉對焦偵測', ja: '自動顔検出を無効化', en: 'Disable Auto Face Focus', ko: '자동 얼굴 초점 끄기');
  String get aiImageSimilarTitle => tr(zhCn: 'AI 封面相似度服务', zhTw: 'AI 封面相似度服務', ja: 'AI 類似画像サービス', en: 'AI Image Similarity', ko: 'AI 이미지 유사도');
  String get aiFacesTitle => tr(zhCn: 'AI 远端人脸识别', zhTw: 'AI 遠端人臉識別', ja: 'AI 顔検出エンドポイント', en: 'AI Remote Face Detection', ko: 'AI 원격 얼굴 인식');
  String get aiTagsTitle => tr(zhCn: 'AI 视觉自动标签', zhTw: 'AI 視覺自動標籤', ja: 'AI 自動タグ付け', en: 'AI Vision Tagging', ko: 'AI 자동 태깅');

  String get exportDbTitle => tr(zhCn: '导出数据库备份 (ZIP)', zhTw: '匯出資料庫備份 (ZIP)', ja: 'DB バックアップ出力 (ZIP)', en: 'Export Database Backup (ZIP)', ko: 'DB 백업 내보내기 (ZIP)');
  String get importDbTitle => tr(zhCn: '从备份恢复数据库', zhTw: '從備份還原資料庫', ja: 'バックアップから復元', en: 'Restore Database Backup', ko: '백업에서 DB 복원');
  String get resetFactoryTitle => tr(zhCn: '恢复默认设置', zhTw: '恢復預設設定', ja: '設定をリセット', en: 'Reset Settings to Defaults', ko: '설정 초기화');
  String get resetFactoryConfirm => tr(
        zhCn: '确定将 config.json 重置为默认配置吗？不会删除片库数据和视频。',
        zhTw: '確定將 config.json 重置為預設設定嗎？不會刪除片庫資料與影片。',
        ja: '設定を初期状態に戻しますか？ライブラリデータは削除されません。',
        en: 'Reset all settings to factory defaults? Library videos and database stay intact.',
        ko: '모든 설정을 기본값으로 초기화할까요? 동영상과 DB는 유지됩니다.',
      );
  String get switchClassicWebTitle => tr(zhCn: '切换到 Web 经典视图 (排错/备用)', zhTw: '切換到 Web 經典檢視 (排錯/備用)', ja: 'Web ビューに切替 (トラブルシュート)', en: 'Switch to Classic WebView (Troubleshooting)', ko: '클래식 웹 뷰로 전환');
  String get switchClassicWebSub => tr(
        zhCn: '打开原 WebView 界面进行交叉比对或排错',
        zhTw: '開啟原 WebView 介面進行交叉比對或排錯',
        ja: '従来の WebView UI を開く',
        en: 'Open original WebView shell if needed',
        ko: '기존 WebView UI 열기',
      );
  String get unsavedChanges => tr(zhCn: '有未保存的更改', zhTw: '有未儲存的變更', ja: '未保存の変更があります', en: 'Unsaved changes', ko: '저장되지 않은 변경사항');
  String get discardChanges => tr(zhCn: '放弃', zhTw: '放棄', ja: '破棄', en: 'Discard', ko: '취소');
  String get saveSettings => tr(zhCn: '保存设置', zhTw: '儲存設定', ja: '保存', en: 'Save Settings', ko: '설정 저장');
  String get exportDone => tr(zhCn: '已保存备份到下载目录', zhTw: '已儲存備份到下載目錄', ja: 'ダウンロードに保存しました', en: 'Backup saved to Downloads', ko: '다운로드 폴더에 백업 저장됨');
  String get restoreDone => tr(zhCn: '数据库恢复成功', zhTw: '資料庫還原成功', ja: 'データベースを復元しました', en: 'Database restored', ko: 'DB 복원 완료');

  // Alias manager & collection fix-numbers
  String get aliasPrimaryHint => tr(zhCn: '主名称', zhTw: '主名稱', ja: 'メイン名', en: 'Primary name', ko: '대표 이름');
  String get aliasValuesHint => tr(zhCn: '别名（逗号分隔）', zhTw: '別名（逗號分隔）', ja: '別名（カンマ区切り）', en: 'Aliases (comma-separated)', ko: '별명 (쉼표 구분)');
  String get addAliasGroup => tr(zhCn: '新增别名组', zhTw: '新增別名組', ja: 'グループ追加', en: 'Add Group', ko: '그룹 추가');
  String get addSingleAlias => tr(zhCn: '添加别名', zhTw: '新增別名', ja: '別名を追加', en: 'Add Alias', ko: '별명 추가');
  String get aliasSearchOnline => tr(zhCn: '在线查别名', zhTw: '線上查別名', ja: 'オンライン検索', en: 'Search Online', ko: '온라인 검색');
  String get aliasEmptyList => tr(zhCn: '暂无别名记录', zhTw: '暫無別名記錄', ja: '別名データがありません', en: 'No alias groups yet', ko: '별명 그룹 없음');
  String get fixNumbersBtn => tr(zhCn: '扫描并修复异常番号', zhTw: '掃描並修復異常番號', ja: '品番異常を検出・修復', en: 'Scan & Fix Corrupted Numbers', ko: '비정상 품번 검사 및 복구');
  String fixNumbersPreviewTitle(int count) => tr(
        zhCn: '发现 $count 项可修复番号',
        zhTw: '發現 $count 項可修復番號',
        ja: '$count 件の修復候補が見つかりました',
        en: 'Found $count numbers to fix',
        ko: '$count개의 복구 대상 발견',
      );
  String fixNumbersApplied(int updated, int failed) => tr(
        zhCn: '已修复 $updated 项（失败 $failed 项）',
        zhTw: '已修復 $updated 項（失敗 $failed 項）',
        ja: '$updated 件を修復しました（失敗 $failed 件）',
        en: 'Fixed $updated items ($failed failed)',
        ko: '$updated건 복구 완료 (실패 $failed건)',
      );

  // Metatube & AI Backfill controls
  String get metatubeTesting => tr(zhCn: '正在后台测试来源…', zhTw: '正在背景測試來源…', ja: 'バックグラウンドでテスト中…', en: 'Testing providers in the background…', ko: '백그라운드에서 제공자 테스트 중…');
  String get metatubeRetryable => tr(zhCn: '可重试，尚未验证成功', zhTw: '可重試，尚未驗證成功', ja: '再試行可能。成功は未確認', en: 'Retry allowed, success unconfirmed', ko: '다시 시도 가능, 성공 미확인');
  String get metatubePassed => tr(zhCn: '上次检测成功', zhTw: '上次檢測成功', ja: '前回の確認に成功', en: 'Last check passed', ko: '최근 확인 성공');
  String get metatubeFailed => tr(zhCn: '上次检测失败', zhTw: '上次檢測失敗', ja: '前回の確認に失敗', en: 'Last check failed', ko: '최근 확인 실패');
  String get metatubeUnavailable => tr(zhCn: '当前不可用', zhTw: '目前無法使用', ja: '現在利用できません', en: 'Currently unavailable', ko: '현재 사용 불가');
  String get metatubeReconnect => tr(zhCn: '请连接以测试当前配置', zhTw: '請連線以測試目前設定', ja: '現在の設定で接続してテストしてください', en: 'Connect to test the current settings.', ko: '현재 설정을 테스트하려면 연결하세요.');
  String get metatubeAllowLan => tr(zhCn: '允许局域网地址 (LAN)', zhTw: '允許區域網路位址 (LAN)', ja: 'LAN アドレスを許可', en: 'Allow LAN addresses', ko: 'LAN 주소 허용');
  String get metatubeConnect => tr(zhCn: '连接', zhTw: '連線', ja: '接続', en: 'Connect', ko: '연결');
  String get metatubeDisconnect => tr(zhCn: '断开', zhTw: '斷線', ja: '切断', en: 'Disconnect', ko: '연결 해제');
  String get metatubeRetest => tr(zhCn: '重新探测', zhTw: '重新探測', ja: '再テスト', en: 'Retest', ko: '다시 테스트');
  String metatubeConnectedCount(int count) => tr(
        zhCn: '已连接（$count 个源）',
        zhTw: '已連線（$count 個來源）',
        ja: '接続済み（$count ソース）',
        en: 'Connected ($count providers)',
        ko: '연결됨 ($count개 소스)',
      );
  String get metatubeDisconnected => tr(zhCn: '未连接', zhTw: '未連線', ja: '未接続', en: 'Disconnected', ko: '연결 안 됨');
  String get backfillStartBtn => tr(zhCn: '开始回填', zhTw: '開始回填', ja: 'バックフィル開始', en: 'Start Backfill', ko: '백필 시작');
  String get backfillStopBtn => tr(zhCn: '停止', zhTw: '停止', ja: '停止', en: 'Stop', ko: '중지');
  String get backfillRebuildBtn => tr(zhCn: '全部重建', zhTw: '全部重建', ja: 'すべて再構築', en: 'Rebuild All', ko: '전체 재구축');
  String get backfillRebuildConfirm => tr(
        zhCn: '确定清空已有结果并重新运行全库处理吗？',
        zhTw: '確定清空既有結果並重新執行全庫處理嗎？',
        ja: '既存データをクリアして全件再構築しますか？',
        en: 'Clear existing results and rebuild for the entire library?',
        ko: '기존 결과를 지우고 전체 라이브러리를 다시 처리할까요?',
      );
  String get backfillRefreshBtn => tr(zhCn: '刷新进度', zhTw: '重新整理進度', ja: '状態を更新', en: 'Refresh Status', ko: '상태 새로고침');
  String backfillRunningLabel(int done, int total) => tr(
        zhCn: '运行中：$done / $total',
        zhTw: '執行中：$done / $total',
        ja: '実行中：$done / $total',
        en: 'Running: $done / $total',
        ko: '진행 중: $done / $total',
      );
  String backfillPendingLabel(int pending) => tr(
        zhCn: '待处理：$pending 项',
        zhTw: '待處理：$pending 項',
        ja: '未処理：$pending 件',
        en: 'Pending: $pending',
        ko: '대기 중: $pending건',
      );

  // Collection health analysis & translation status
  String get analysisTotalVideos => tr(zhCn: '片库总影片数', zhTw: '片庫總影片數', ja: '総動画数', en: 'Total Videos', ko: '전체 동영상');
  String get analysisMissingNfo => tr(zhCn: '缺失 NFO 元数据', zhTw: '缺失 NFO 中繼資料', ja: 'NFO 未作成', en: 'Missing NFO', ko: 'NFO 누락');
  String get analysisCorruptedNumbers => tr(zhCn: '异常番号', zhTw: '異常番號', ja: '異常な品番', en: 'Corrupted Numbers', ko: '비정상 품번');
  String get analysisJapaneseTags => tr(zhCn: '含日文标签影片', zhTw: '含日文標籤影片', ja: '日本語タグあり', en: 'Videos with Japanese Tags', ko: '일본어 태그 포함');
  String get analysisEmptyActresses => tr(zhCn: '空女优列表', zhTw: '空女優列表', ja: '女優情報なし', en: 'Empty Actresses', ko: '배우 정보 없음');
  String get analysisEmptyTags => tr(zhCn: '空标签列表', zhTw: '空標籤列表', ja: 'タグなし', en: 'Empty Tags', ko: '태그 없음');
  String analysisMissingField(String field) => tr(
        zhCn: '缺失字段：$field',
        zhTw: '缺失欄位：$field',
        ja: '欠損フィールド：$field',
        en: 'Missing field: $field',
        ko: '누락 필드: $field',
      );
  String get alreadyTargetLanguage => tr(
        zhCn: '已是目标语言，无需翻译',
        zhTw: '已是目標語言，無需翻譯',
        ja: 'すでに対象言語のため翻訳不要です',
        en: 'Already in target language',
        ko: '이미 대상 언어입니다',
      );
  String get loadMoreResults => tr(
        zhCn: '加载更多结果',
        zhTw: '載入更多結果',
        ja: 'さらに読み込む',
        en: 'Load More Results',
        ko: '더 불러오기',
      );
  String scanFileSummary(int scanned, int cached, int parsed) => tr(
        zhCn: '$scanned 个文件 · 缓存命中 $cached · 重新解析 $parsed',
        zhTw: '$scanned 個檔案 · 快取命中 $cached · 重新解析 $parsed',
        ja: 'ファイル $scanned 件 · キャッシュ $cached · 解析 $parsed',
        en: '$scanned files · $cached cached · $parsed parsed',
        ko: '파일 $scanned개 · 캐시 $cached · 분석 $parsed',
      );

  String scanSkipped(int count) => tr(
        zhCn: '$count 项未完成，请查看上方提示',
        zhTw: '$count 項未完成，請查看上方提示',
        ja: '$count 件が未完了です。上のメッセージをご確認ください',
        en: '$count items incomplete. See the messages above.',
        ko: '$count개 미완료. 위의 안내를 확인하세요.',
      );

  String scanSummary(int total, int inserted, int updated, int deleted) => tr(
        zhCn: '共 $total 部（新增 $inserted / 更新 $updated / 移除 $deleted）',
        zhTw: '共 $total 部（新增 $inserted / 更新 $updated / 移除 $deleted）',
        ja: '合計 $total 件（新規 $inserted / 更新 $updated / 削除 $deleted）',
        en: '$total videos (+$inserted / ~$updated / -$deleted)',
        ko: '총 $total편 (추가 $inserted / 갱신 $updated / 삭제 $deleted)',
      );

  String tagSourceSummary(String source, int fetched, int kept, int failed) => tr(
        zhCn: '标签 · $source 获取 $fetched 部 · 保留本地 $kept 部 · 失败 $failed 部',
        zhTw: '標籤 · $source 取得 $fetched 部 · 保留本機 $kept 部 · 失敗 $failed 部',
        ja: 'タグ · $source から取得 $fetched 件 · 既存 $kept 件 · 失敗 $failed 件',
        en: 'Tags · $source $fetched · Local $kept · Failed $failed',
        ko: '태그 · $source 가져옴 $fetched개 · 기존 유지 $kept개 · 실패 $failed개',
      );

  String metadataSummary(int filled, int failed, int skipped) => tr(
        zhCn: '已补全 $filled 项，失败 $failed 项，跳过 $skipped 项',
        zhTw: '已補全 $filled 項，失敗 $failed 項，略過 $skipped 項',
        ja: '補完 $filled 件、失敗 $failed 件、スキップ $skipped 件',
        en: '$filled filled, $failed failed, $skipped skipped',
        ko: '$filled개 채움, $failed개 실패, $skipped개 건너뜀',
      );

  // Task Center
  String get taskCenterTitle => tr(
        zhCn: '任务中心', zhTw: '任務中心', ja: 'タスクセンター',
        en: 'Task Center', ko: '작업 센터',
      );
  String get taskCenterTab => tr(
        zhCn: '任务', zhTw: '任務', ja: 'タスク', en: 'Tasks', ko: '작업',
      );
  String taskCenterNotificationCount(int count) => tr(
        zhCn: '$count 个任务正在进行',
        zhTw: '$count 個任務正在進行',
        ja: '$count 件のタスクが実行中',
        en: count == 1 ? '1 active task' : '$count active tasks',
        ko: '진행 중인 작업 $count개',
      );
  String get taskCenterCurrent => tr(
        zhCn: '当前任务', zhTw: '目前任務', ja: '進行中のタスク',
        en: 'Current tasks', ko: '진행 중인 작업',
      );
  String get taskCenterRecent => tr(
        zhCn: '最近任务', zhTw: '最近的任務', ja: '最近のタスク',
        en: 'Recent tasks', ko: '최근 작업',
      );
  String get taskCenterEmpty => tr(
        zhCn: '暂无当前或最近的任务',
        zhTw: '目前沒有進行中或最近的任務',
        ja: '進行中または最近のタスクはありません',
        en: 'No current or recent tasks',
        ko: '진행 중이거나 최근에 실행한 작업이 없습니다',
      );
  String get taskCenterScan => tr(
        zhCn: '片库扫描', zhTw: '片庫掃描', ja: 'ライブラリのスキャン',
        en: 'Library scan', ko: '라이브러리 스캔',
      );
  String get taskCenterBatchTag => tr(
        zhCn: '批量更新标签', zhTw: '批次更新標籤', ja: 'タグの一括更新',
        en: 'Batch tag update', ko: '태그 일괄 업데이트',
      );
  String get taskCenterBatchTagPreview => tr(
        zhCn: '批量标签预览', zhTw: '批次標籤預覽', ja: 'タグ一括更新のプレビュー',
        en: 'Batch tag preview', ko: '태그 일괄 업데이트 미리보기',
      );
  String get taskCenterSimilar => tr(
        zhCn: 'AI 相似推荐索引', zhTw: 'AI 相似推薦索引', ja: 'AI 類似作品のインデックス作成',
        en: 'AI similarity indexing', ko: 'AI 유사 작품 색인',
      );
  String get taskCenterFaces => tr(
        zhCn: 'AI 人脸回填', zhTw: 'AI 人臉回填', ja: 'AI 顔検出のバックフィル',
        en: 'AI face detection backfill', ko: 'AI 얼굴 감지 백필',
      );
  String get taskCenterAiTags => tr(
        zhCn: 'AI 标签回填', zhTw: 'AI 標籤回填', ja: 'AI タグのバックフィル',
        en: 'AI tag backfill', ko: 'AI 태그 백필',
      );
  String get taskCenterRunning => tr(
        zhCn: '运行中', zhTw: '執行中', ja: '実行中', en: 'Running', ko: '실행 중',
      );
  String get taskCenterCancelling => tr(
        zhCn: '正在取消', zhTw: '正在取消', ja: 'キャンセル中',
        en: 'Cancelling', ko: '취소 중',
      );
  String get taskCenterCompletedWithFailures => tr(
        zhCn: '已完成，部分失败', zhTw: '已完成，部分失敗', ja: '一部失敗して完了',
        en: 'Completed with failures', ko: '완료됨 (일부 실패)',
      );
  String get taskCenterCancelled => tr(
        zhCn: '已取消', zhTw: '已取消', ja: 'キャンセル済み',
        en: 'Cancelled', ko: '취소됨',
      );
  String get taskCenterStopped => tr(
        zhCn: '已停止', zhTw: '已停止', ja: '停止済み', en: 'Stopped', ko: '중지됨',
      );
  String get taskCenterInterrupted => tr(
        zhCn: '已中断', zhTw: '已中斷', ja: '中断', en: 'Interrupted', ko: '중단됨',
      );
  String taskCenterProcessed(int count) => tr(
        zhCn: '已处理 $count 项', zhTw: '已處理 $count 項',
        ja: '$count 件処理済み', en: '$count processed', ko: '$count건 처리됨',
      );
  String taskCenterProgress(int current, int total) => tr(
        zhCn: '已处理 $current / $total 项', zhTw: '已處理 $current / $total 項',
        ja: '$current / $total 件処理済み', en: '$current of $total processed',
        ko: '$total건 중 $current건 처리됨',
      );
  String get taskCenterProgressUnknown => tr(
        zhCn: '等待进度信息', zhTw: '等待進度資訊', ja: '進捗情報を待機中',
        en: 'Waiting for progress', ko: '진행 정보 대기 중',
      );
  String taskCenterFailureCount(int count) => tr(
        zhCn: '$count 项失败', zhTw: '$count 項失敗', ja: '$count 件失敗',
        en: count == 1 ? '1 item failed' : '$count items failed',
        ko: '$count건 실패',
      );
  String taskCenterWarningCount(int count) => tr(
        zhCn: '$count 条警告', zhTw: '$count 則警告', ja: '警告 $count 件',
        en: count == 1 ? '1 warning' : '$count warnings', ko: '경고 $count건',
      );
  String get taskCenterWarningExamples => tr(
        zhCn: '警告示例', zhTw: '警告範例', ja: '警告の例',
        en: 'Sample warnings', ko: '경고 예시',
      );
  String get taskCenterFailureExamples => tr(
        zhCn: '错误示例', zhTw: '錯誤範例', ja: 'エラーの例',
        en: 'Sample errors', ko: '오류 예시',
      );
  String get taskCenterDetails => tr(
        zhCn: '任务详情', zhTw: '任務詳情', ja: 'タスクの詳細',
        en: 'Task details', ko: '작업 상세',
      );
  String taskCenterSource(String source) => tr(
        zhCn: '来源：$source', zhTw: '來源：$source', ja: '取得元：$source',
        en: 'Source: $source', ko: '출처: $source',
      );
  String taskCenterStarted(String time) => tr(
        zhCn: '开始于 $time', zhTw: '開始於 $time', ja: '開始時刻：$time',
        en: 'Started at $time', ko: '시작: $time',
      );
  String taskCenterFinished(String time) => tr(
        zhCn: '结束于 $time', zhTw: '結束於 $time', ja: '終了時刻：$time',
        en: 'Finished at $time', ko: '종료: $time',
      );
  String get taskCenterActionFailed => tr(
        zhCn: '无法执行此操作', zhTw: '無法執行此操作', ja: '操作を実行できませんでした',
        en: 'Unable to complete the action', ko: '작업을 완료할 수 없습니다',
      );
  String taskCenterReason(String reason) => switch (reason) {
        'disabled' || 'not_enabled' => tr(
            zhCn: '此功能已禁用', zhTw: '此功能已停用', ja: 'この機能は無効です',
            en: 'This feature is disabled', ko: '이 기능은 꺼져 있습니다',
          ),
        'request_failed' || 'test_failed' => taskCenterActionFailed,
        'error' => taskFailed,
        'model_changed' => tr(
            zhCn: '服务模型已更改', zhTw: '服務模型已變更', ja: 'サービスのモデルが変更されました',
            en: 'The service model changed', ko: '서비스 모델이 변경되었습니다',
          ),
        'nothing_pending' || 'nothing_to_do' => tr(
            zhCn: '没有待处理项目', zhTw: '沒有待處理項目', ja: '処理待ちの項目はありません',
            en: 'No pending items', ko: '처리할 항목이 없습니다',
          ),
        'no_target' => tr(
            zhCn: '尚未设定目标模型', zhTw: '尚未設定目標模型', ja: '対象モデルが未設定です',
            en: 'The target model is not configured', ko: '대상 모델이 설정되지 않았습니다',
          ),
        'connection_changed' => tr(
            zhCn: '服务连接已更改', zhTw: '服務連線已變更', ja: 'サービスの接続設定が変更されました',
            en: 'The service connection changed', ko: '서비스 연결이 변경되었습니다',
          ),
        'auth' => tr(
            zhCn: '服务身份验证失败', zhTw: '服務驗證失敗', ja: 'サービスの認証に失敗しました',
            en: 'Service authentication failed', ko: '서비스 인증에 실패했습니다',
          ),
        'contract' => tr(
            zhCn: '服务响应与预期不符', zhTw: '服務回應不符預期', ja: 'サービスの応答形式が想定と異なります',
            en: 'The service returned an incompatible response', ko: '서비스 응답 형식이 호환되지 않습니다',
          ),
        'unreachable' => tr(
            zhCn: '无法连接服务', zhTw: '無法連線至服務', ja: 'サービスに接続できません',
            en: 'The service could not be reached', ko: '서비스에 연결할 수 없습니다',
          ),
        'not_configured' => tr(
            zhCn: '尚未配置服务', zhTw: '尚未設定服務', ja: 'サービスが設定されていません',
            en: 'The service is not configured', ko: '서비스가 설정되지 않았습니다',
          ),
        'model_unsupported' => tr(
            zhCn: '当前模型不支持此任务', zhTw: '目前的模型不支援此任務', ja: '現在のモデルはこのタスクに対応していません',
            en: 'The current model does not support this task', ko: '현재 모델이 이 작업을 지원하지 않습니다',
          ),
        'quota' => tr(
            zhCn: '服务用量已达上限', zhTw: '服務用量已達上限', ja: 'サービスの利用上限に達しました',
            en: 'The service usage limit was reached', ko: '서비스 사용 한도에 도달했습니다',
          ),
        'user' => tr(
            zhCn: '用户请求停止', zhTw: '使用者要求停止', ja: 'ユーザーが停止を要求しました',
            en: 'Stopped by request', ko: '사용자 요청으로 중지되었습니다',
          ),
        _ => tr(
            zhCn: '原因：$reason', zhTw: '原因：$reason', ja: '理由：$reason',
            en: 'Reason: $reason', ko: '이유: $reason',
          ),
      };

  String get gradeGold => tr(zhCn: '金级', zhTw: '金級', ja: 'ゴールド', en: 'Gold', ko: '골드');
  String get gradeSilver => tr(zhCn: '银级', zhTw: '銀級', ja: 'シルバー', en: 'Silver', ko: '실버');
  String get gradeBronze => tr(zhCn: '铜级', zhTw: '銅級', ja: 'ブロンズ', en: 'Bronze', ko: '브론즈');
  String get gradeRemove => tr(zhCn: '取消精选', zhTw: '取消精選', ja: 'お気に入りを解除', en: 'Remove favorite', ko: '즐겨찾기 해제');
  String get gradeChoose => tr(zhCn: '收藏分级', zhTw: '收藏分級', ja: 'お気に入りのランク', en: 'Favorite grade', ko: '즐겨찾기 등급');
  String get gradeFilter => tr(zhCn: '按等级筛选', zhTw: '依等級篩選', ja: 'ランクで絞り込む', en: 'Filter by grade', ko: '등급별 필터');
  String get gradeEvery => tr(zhCn: '全部精选', zhTw: '全部精選', ja: 'すべてのお気に入り', en: 'All favorites', ko: '모든 즐겨찾기');
  String get gradeEq => tr(zhCn: '等于', zhTw: '等於', ja: '一致', en: 'Exactly', ko: '일치');
  String get gradeGte => tr(zhCn: '至少', zhTw: '至少', ja: '以上', en: 'At least', ko: '이상');
  String get gradeLte => tr(zhCn: '至多', zhTw: '至多', ja: '以下', en: 'At most', ko: '이하');
  String get gradeHint => tr(zhCn: '点爱心选择等级，长按已收藏的爱心可改级', zhTw: '點愛心選擇等級，長按已收藏的愛心可改級', ja: 'ハートでランクを選択、登録後は長押しで変更', en: 'Tap to choose a grade. Hold a saved heart to change it.', ko: '하트를 눌러 등급을 선택하고, 저장한 하트를 길게 눌러 변경하세요.');

  String get tagBlacklist => tr(zhCn: '标签黑名单', zhTw: '標籤黑名單', ja: '非表示タグ', en: 'Hidden tags', ko: '숨긴 태그');
  String get tagMaskAbout => tr(zhCn: '隐藏指定标签和同组别名，移出后恢复显示。保留原始资料和 NFO。', zhTw: '隱藏指定標籤和同組別名，移除後恢復顯示。保留原始資料和 NFO。', ja: 'タグと同じグループの別名を非表示にします。元のデータと NFO は保持されます。', en: 'Hide tags and their aliases. Remove them here to show them again. Original data and NFO files stay intact.', ko: '태그와 같은 그룹의 별칭을 숨깁니다. 원본 자료와 NFO는 유지됩니다.');
  String get hideTag => tr(zhCn: '隐藏标签', zhTw: '隱藏標籤', ja: 'タグを隠す', en: 'Hide tag', ko: '태그 숨기기');
  String get tagBatchHint => tr(zhCn: '多个标签用逗号或换行分隔', zhTw: '多個標籤以逗號或換行分隔', ja: 'カンマまたは改行で区切る', en: 'Separate tags with commas or new lines', ko: '쉼표 또는 줄바꿈으로 구분');
  String get tagShowAll => tr(zhCn: '恢复显示全部标签', zhTw: '恢復顯示全部標籤', ja: 'すべて再表示', en: 'Show all tags again', ko: '모든 태그 다시 표시');
  String get tagSuggestions => tr(zhCn: '常见标签', zhTw: '常見標籤', ja: 'よく使うタグ', en: 'Common tags', ko: '자주 쓰는 태그');
  String get tagEmptyMask => tr(zhCn: '还没有隐藏的标签', zhTw: '還沒有隱藏的標籤', ja: '非表示のタグはありません', en: 'No tags hidden', ko: '숨긴 태그가 없습니다');
  String get tagAlreadyHidden => tr(zhCn: '此标签已隐藏，请先在片库的标签黑名单中移除。', zhTw: '此標籤已隱藏，請先從標籤黑名單移除。', ja: '非表示タグの一覧から先に削除してください。', en: 'Remove this tag from Hidden tags first.', ko: '먼저 숨긴 태그 목록에서 삭제하세요.');
  String get tagBatchError => tr(zhCn: '一次最多 500 个标签，每个不超过 120 个字符。', zhTw: '一次最多 500 個標籤，每個不超過 120 個字元。', ja: '一度に500件、各120文字まで。', en: 'Up to 500 tags at a time, 120 characters per tag.', ko: '한 번에 최대 500개, 각각 120자까지.');

  String get profileEdit => tr(zhCn: '编辑资料', zhTw: '編輯資料', ja: 'プロフィールを編集', en: 'Edit profile', ko: '프로필 편집');
  String get profileLock => tr(zhCn: '锁定字段', zhTw: '鎖定欄位', ja: '項目をロック', en: 'Lock field', ko: '필드 잠금');
  String get profileUnlock => tr(zhCn: '解除锁定', zhTw: '解除鎖定', ja: 'ロックを解除', en: 'Unlock field', ko: '잠금 해제');
  String get profileHint => tr(zhCn: '锁定可防止后续刮削覆盖。改主名时，旧名字会保留为别名。', zhTw: '鎖定可防止後續刮削覆蓋。改主名時，舊名字會保留為別名。', ja: 'ロックした項目は自動更新されません。旧名は別名として残ります。', en: 'Locked fields survive refreshes. The previous name is kept as an alias.', ko: '잠근 항목은 자동으로 바뀌지 않습니다. 이전 이름은 별칭으로 유지됩니다.');
  String get profileMerge => tr(zhCn: '合并重复演员', zhTw: '合併重複演員', ja: '重複を統合', en: 'Merge duplicates', ko: '중복 배우 병합');
  String get profileCompare => tr(zhCn: '比对资料', zhTw: '比對資料', ja: 'プロフィール比較', en: 'Compare profiles', ko: '프로필 비교');
  String get profileKeep => tr(zhCn: '保留主名', zhTw: '保留主名', ja: '残す名前', en: 'Keep name', ko: '유지할 이름');
  String get profileMergeHint => tr(zhCn: '保留所选资料，另一张卡只补未锁定的空项。别名合并，影片文件和 NFO 保持原样。', zhTw: '保留所選資料，另一張卡只補未鎖定的空項。別名合併，影片檔案和 NFO 保持原樣。', ja: '選択した情報を優先し、未ロックの空欄のみ補完します。別名を統合し、動画と NFO は保持します。', en: 'The selected card wins. Only unlocked blank fields are filled. Aliases are combined. Videos and NFO files stay intact.', ko: '선택한 정보를 유지하고 잠기지 않은 빈 항목만 채웁니다. 별칭을 병합하고 동영상과 NFO는 유지합니다.');
  String get profileApply => tr(zhCn: '确认合并', zhTw: '確認合併', ja: '統合する', en: 'Confirm merge', ko: '병합 확인');
  String get profileAffected => tr(zhCn: '关联影片', zhTw: '關聯影片', ja: '対象作品', en: 'Affected videos', ko: '관련 영상');
  String get profileUndo => tr(zhCn: '撤销上次合并', zhTw: '撤銷上次合併', ja: '前回の統合を取り消す', en: 'Undo last merge', ko: '마지막 병합 취소');
  String get profileUndoHint => tr(zhCn: '将恢复合并前的两张资料卡和别名。', zhTw: '將恢復合併前的兩張資料卡和別名。', ja: '統合前の両方のカードと別名を復元します。', en: 'Restore both profiles and their aliases as they were before the merge.', ko: '병합 전의 두 프로필과 별칭을 복원합니다.');
  String get profileProtected => tr(zhCn: '合并后资料已更改，无法直接撤销，以免丢失新修改。', zhTw: '合併後資料已變更，無法直接撤銷，以免遺失新修改。', ja: '統合後に編集されたため、上書きを防ぐために取り消せません。', en: 'This card changed since the merge. Undo would overwrite newer edits.', ko: '병합 이후 정보가 변경되어 덮어쓰지 않도록 취소할 수 없습니다.');
  String get profileStale => tr(zhCn: '资料已变化，请重新打开后再操作。', zhTw: '資料已變更，請重新開啟後再操作。', ja: '情報が変わりました。開き直してください。', en: 'The profile changed. Reopen it before editing.', ko: '변경된 정보가 있습니다. 다시 열어 주세요.');
  String get profileConflict => tr(zhCn: '名字已被占用，请比对后合并。', zhTw: '名字已被占用，請比對後合併。', ja: 'この名前は登録済みです。比較して統合してください。', en: 'Name already in use. Compare the profiles to merge them.', ko: '이미 사용 중인 이름입니다. 비교 후 병합하세요.');
  String get profileInvalid => tr(zhCn: '请检查填写内容', zhTw: '請檢查填寫內容', ja: '入力を確認してください', en: 'Check this value', ko: '입력 내용을 확인해 주세요');
  String get profileDiscard => tr(zhCn: '放弃未保存的修改？', zhTw: '放棄未儲存的修改？', ja: '変更を破棄しますか？', en: 'Discard unsaved changes?', ko: '저장하지 않은 변경을 취소할까요?');
  String get profileSaveFirst => tr(zhCn: '请先保存修改再合并或撤销。', zhTw: '請先儲存修改再合併或撤銷。', ja: '変更を保存してから操作してください。', en: 'Save your edits before merging or undoing.', ko: '변경 사항을 먼저 저장하세요.');
  String get profileSaved => tr(zhCn: '资料已保存', zhTw: '資料已儲存', ja: '保存しました', en: 'Profile saved', ko: '정보를 저장했습니다');
  String get profileLatin => tr(zhCn: '英文名', zhTw: '英文名', ja: '英語名', en: 'English name', ko: '영문 이름');
  String get profileNick => tr(zhCn: '昵称', zhTw: '暱稱', ja: 'ニックネーム', en: 'Nickname', ko: '별명');
  String get profileAgency => tr(zhCn: '事务所', zhTw: '事務所', ja: '所属事務所', en: 'Agency', ko: '소속사');
  String get profileDebut => tr(zhCn: '出道作品', zhTw: '出道作品', ja: 'デビュー作', en: 'Debut work', ko: '데뷔작');
  String get profileSocial => tr(zhCn: '社交主页', zhTw: '社群頁面', ja: 'SNS', en: 'Social profile', ko: '소셜 미디어');
  String get profileWebsite => tr(zhCn: '官方网站', zhTw: '官方網站', ja: '公式サイト', en: 'Official website', ko: '공식 웹사이트');
  String get profileBust => tr(zhCn: '胸围', zhTw: '胸圍', ja: 'バスト', en: 'Bust', ko: '가슴');
  String get profileWaist => tr(zhCn: '腰围', zhTw: '腰圍', ja: 'ウエスト', en: 'Waist', ko: '허리');
  String get profileHip => tr(zhCn: '臀围', zhTw: '臀圍', ja: 'ヒップ', en: 'Hips', ko: '엉덩이');

  String get profileRemoveAliases => tr(zhCn: '移除这些别名？关联影片将按原名显示。', zhTw: '移除這些別名？關聯影片將按原名顯示。', ja: '別名を削除しますか？関連作品は元の名前に戻ります。', en: 'Remove these aliases? Linked videos will show their original names.', ko: '별칭을 삭제할까요? 관련 영상은 원래 이름으로 표시됩니다.');

  String get frameTitle => tr(zhCn: '截图识别', zhTw: '截圖辨識', ja: '動画の画像検索', en: 'Find by video frame', ko: '영상 장면 검색');
  String get frameSend => tr(zhCn: '发送此帧识别', zhTw: '送出此幀辨識', ja: 'この画像を送って検索', en: 'Send this frame', ko: '이 장면 전송');
  String get frameNotice => tr(zhCn: '预览仅在手机上生成。确认后会将上面这一张画面发给 avscan.cc 查询番号。', zhTw: '預覽只在手機上產生。確認後會將上方這一張畫面傳給 avscan.cc 查詢番號。', ja: 'プレビューは端末内のみ。送信すると表示中の1枚を avscan.cc で検索します。', en: 'Previews stay on this device. Sending shares only the displayed frame with avscan.cc for identification.', ko: '미리보기는 기기에서만 처리합니다. 전송 시 표시된 장면 한 장만 avscan.cc에서 검색합니다.');
  String get frameFail => tr(zhCn: '此处无法取帧，请换个位置或使用搜索页的以图搜番。', zhTw: '此處無法取幀，請換個位置或使用搜尋頁的以圖搜番。', ja: '他の位置を試すか、検索画面で画像を選択してください。', en: 'Try another position or choose a screenshot in Image Search.', ko: '다른 위치를 선택하거나 이미지 검색에서 스크린샷을 선택하세요.');
  String get frameCurrent => tr(zhCn: '当前画面', zhTw: '目前畫面', ja: '再生位置', en: 'Current frame', ko: '현재 장면');
  String get frameRetry => tr(zhCn: '无法识别，请稍后重试', zhTw: '無法辨識，請稍後重試', ja: '検索できませんでした。後でもう一度お試しください', en: 'Could not identify this frame. Try again later.', ko: '인식하지 못했습니다. 잠시 후 다시 시도하세요.');
  String get frameLocal => tr(zhCn: '本地预览', zhTw: '本機預覽', ja: '端末内プレビュー', en: 'Local preview', ko: '로컬 미리보기');
  String get framePart => tr(zhCn: '分段', zhTw: '分段', ja: 'パート', en: 'Part', ko: '파트');
}
