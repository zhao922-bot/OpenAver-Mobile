import 'l10n.dart';

extension MetadataLabels on AppStrings {
  String get sourceTemporarilySkipped => tr(
    zhCn: '上次选择的片源暂不可用，本次跳过，保留原选择。',
    zhTw: '上次選擇的來源暫時無法使用，本次略過，保留原選擇。',
    en: 'Your saved source is unavailable. This field will be skipped for now.',
    ja: '前回の取得元は現在利用できません。選択を保ったまま今回はスキップします。',
    ko: '선택한 소스를 사용할 수 없어 이번에는 건너뜁니다. 기존 선택은 유지됩니다.',
  );

  String get includeFilmDetails => tr(
    zhCn: '随简介补齐影片资料',
    zhTw: '隨簡介補齊影片資料',
    en: 'Fill missing film details with the synopsis',
    ja: 'あらすじと一緒に作品情報を補完',
    ko: '줄거리와 함께 누락된 작품 정보 채우기',
  );

  String get includeFilmDetailsHint => tr(
    zhCn: '只补缺失的演员、片商、导演、系列、厂牌、发行日期和片长。保留手动修改，标签单独选择。',
    zhTw: '僅補齊缺少的演員、片商、導演、系列、廠牌、發行日期與片長。保留手動修改，標籤另選。',
    en: 'Fill missing cast, studio, director, series, label, date and runtime. Manual edits are kept. Choose tags separately.',
    ja: '出演者、メーカー、監督、シリーズ、レーベル、発売日、収録時間の空欄だけを補います。手動編集は保持し、タグは別に選びます。',
    ko: '배우, 제작사, 감독, 시리즈, 레이블, 발매일, 상영 시간 중 빈 항목만 채웁니다. 직접 편집한 정보는 유지되며 태그는 별도로 선택합니다.',
  );

  String titleSuggestionCount(int count) => tr(
    zhCn: '找到 $count 条候选记录，需单独确认标题',
    zhTw: '找到 $count 筆候選記錄，需另外確認標題',
    en: 'Found $count title ${count == 1 ? "suggestion" : "suggestions"} for review',
    ja: '確認が必要なタイトル候補が $count 件あります',
    ko: '확인이 필요한 제목 후보 $count개를 찾았습니다',
  );

  String detailsFilled(int count) => tr(
    zhCn: '已补齐 $count 部影片的缺失资料',
    zhTw: '已補齊 $count 部影片的缺漏資料',
    en: 'Filled missing details for $count ${count == 1 ? "film" : "films"}',
    ja: '$count 本の作品情報を補完しました',
    ko: '작품 $count편의 누락된 정보 보완',
  );
}
