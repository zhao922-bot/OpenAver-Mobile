import 'l10n.dart';

extension RatingAuditStrings on AppStrings {
  String ratingAuditText(String key) => switch (key) {
    'heading' => tr(
      zhCn: '历史评分检查',
      zhTw: '歷史評分檢查',
      en: 'Check past ratings',
      ja: '過去の評価を確認',
      ko: '기존 평점 확인',
    ),
    'hint' => tr(
      zhCn: '离线检查 NFO 站点评分，找出超过 10 分的记录',
      zhTw: '離線檢查 NFO 網站評分，找出超過 10 分的記錄',
      en: 'Find site ratings above 10 in local NFO files',
      ja: 'ローカルの NFO で 10 点を超えたサイト評価を探します',
      ko: '로컬 NFO에서 10점이 넘는 사이트 평점을 찾습니다',
    ),
    'scope' => tr(
      zhCn: '只检查本地片库及对应输出目录里的 NFO 站点评分。全程离线，不改文件或个人评分。',
      zhTw: '只檢查本機片庫和對應輸出資料夾的 NFO 網站評分。全程離線，不更動檔案或個人評分。',
      en: 'Checks site ratings in local library and output NFO files offline. Files and personal ratings stay unchanged.',
      ja: '端末のライブラリと出力先の NFO にあるサイト評価をオフラインで確認します。ファイルや個人評価は変更しません。',
      ko: '로컬 라이브러리와 출력 폴더의 NFO 사이트 평점만 오프라인으로 확인합니다. 파일과 개인 평점은 변경하지 않습니다.',
    ),
    'note' => tr(
      zhCn:
          '旧版可能把 JavLibrary 评分翻倍。0–10 分的记录无法仅按分数判断，只有明确标注该站或链接到其详情页的记录才列入待核对。',
      zhTw: '舊版可能將 JavLibrary 評分加倍。0–10 分的記錄無法只靠分數判斷，僅將明確標註該站或連到其詳情頁的記錄列入待核對。',
      en: 'Older versions may have doubled JavLibrary ratings. For scores of 0–10, the score alone cannot tell. Only records naming JavLibrary or linking to a title there appear for review.',
      ja: '旧版で JavLibrary の評価が 2 倍になった可能性があります。0～10 点は点数だけで判断できないため、同サイトの明記か作品リンクがある場合のみ確認候補にします。',
      ko: '이전 버전은 JavLibrary 평점을 두 배로 기록했을 수 있습니다. 0~10점은 점수만으로 판단할 수 없어 해당 사이트나 상세 링크가 명시된 경우에만 검토 대상으로 표시합니다.',
    ),
    'start' => tr(
      zhCn: '开始检查',
      zhTw: '開始檢查',
      en: 'Start check',
      ja: '確認を開始',
      ko: '확인 시작',
    ),
    'again' => tr(
      zhCn: '重新检查',
      zhTw: '重新檢查',
      en: 'Check again',
      ja: '再確認',
      ko: '다시 확인',
    ),
    'over_limit' => tr(
      zhCn: '超过 10 分',
      zhTw: '超過 10 分',
      en: 'Above 10',
      ja: '10 点超',
      ko: '10점 초과',
    ),
    'uncertain' => tr(
      zhCn: '待核对',
      zhTw: '待核對',
      en: 'For review',
      ja: '要確認',
      ko: '검토 필요',
    ),
    'empty' => tr(
      zhCn: '已检查的文件中没有需要列出的记录。',
      zhTw: '已檢查的檔案中沒有需列出的記錄。',
      en: 'No ratings to flag in the files checked.',
      ja: '確認したファイルに該当する評価はありません。',
      ko: '확인한 파일에서 검토할 평점이 발견되지 않았습니다.',
    ),
    'noFiles' => tr(
      zhCn: '没有可检查的 NFO 文件。',
      zhTw: '沒有可檢查的 NFO 檔案。',
      en: 'No readable NFO files to check.',
      ja: '確認できる NFO ファイルがありません。',
      ko: '확인할 수 있는 NFO 파일이 없습니다.',
    ),
    'skipped' => tr(
      zhCn: '文件系统链接、不可读的项目、过大的文件和评分格式不明确的记录会跳过。',
      zhTw: '檔案系統連結、無法讀取的項目、過大的檔案和評分格式不明的記錄會略過。',
      en: 'Unreadable items, linked files, oversized files and unclear rating formats are skipped.',
      ja: '読めない項目、リンク、大きすぎるファイル、評価形式が不明なものはスキップします。',
      ko: '읽을 수 없는 항목, 링크, 너무 큰 파일 및 평점 형식이 불분명한 항목은 건너뜁니다.',
    ),
    'noFolders' => tr(
      zhCn: '没有可读取的本地片库目录，请检查目录设置和访问权限。',
      zhTw: '沒有可讀取的本機片庫資料夾，請檢查資料夾設定與存取權限。',
      en: 'No readable local library folders. Check folder settings and permissions.',
      ja: '読み取れるローカルライブラリがありません。フォルダー設定と権限を確認してください。',
      ko: '읽을 수 있는 로컬 라이브러리 폴더가 없습니다. 설정과 접근 권한을 확인하세요.',
    ),
    'javlibrary' => tr(
      zhCn: '评分来源为 JavLibrary',
      zhTw: '評分來源為 JavLibrary',
      en: 'JavLibrary rating',
      ja: 'JavLibrary の評価',
      ko: 'JavLibrary 평점',
    ),
    'javlibrary_site' => tr(
      zhCn: 'NFO 链接到 JavLibrary',
      zhTw: 'NFO 連結到 JavLibrary',
      en: 'NFO links to JavLibrary',
      ja: 'NFO に JavLibrary リンクあり',
      ko: 'NFO에 JavLibrary 링크 있음',
    ),
    'other' => tr(
      zhCn: '评分来自其他站点',
      zhTw: '評分來自其他網站',
      en: 'Rating from another site',
      ja: '別サイトの評価',
      ko: '다른 사이트 평점',
    ),
    'other_site' => tr(
      zhCn: 'NFO 链接到其他站点',
      zhTw: 'NFO 連結到其他網站',
      en: 'NFO links to another site',
      ja: 'NFO に別サイトのリンクあり',
      ko: 'NFO에 다른 사이트 링크 있음',
    ),
    _ => tr(
      zhCn: '来源未确认',
      zhTw: '來源未確認',
      en: 'Source unconfirmed',
      ja: '出典不明',
      ko: '출처 미확인',
    ),
  };

  String ratingAuditCount(int checked, int skipped) => tr(
    zhCn: '已检查 $checked 个 NFO · 跳过 $skipped 项',
    zhTw: '已檢查 $checked 個 NFO · 略過 $skipped 項',
    en: '$checked NFO files checked · $skipped skipped',
    ja: 'NFO $checked 件を確認 · $skipped 件をスキップ',
    ko: 'NFO $checked개 확인 · $skipped개 건너뜀',
  );
}
