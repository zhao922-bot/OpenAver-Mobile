import 'l10n.dart';

extension MetadataLabels on AppStrings {
  String get verifyJableFirst => tr(
    zhCn: '本次先打开 Jable 验证页',
    zhTw: '這次先開啟 Jable 驗證頁',
    en: 'Open Jable verification first this time',
    ja: '今回は先に Jable の認証画面を開く',
    ko: '이번에는 Jable 인증 화면 먼저 열기',
  );

  String get jableCheckHint => tr(
    zhCn: '首次获取失败或没有弹出验证时可勾选。验证后自动继续当前影片。',
    zhTw: '首次取得失敗或未顯示驗證時可勾選。完成後自動繼續目前影片。',
    en: 'Use this if the first attempt failed or no prompt appeared. This movie will resume automatically.',
    ja: '初回の取得に失敗したり認証が表示されない場合に使います。認証後にこの作品の取得を再開します。',
    ko: '첫 시도에 실패했거나 인증 화면이 뜨지 않았다면 선택하세요. 인증 후 이 작품을 계속 처리합니다.',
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
