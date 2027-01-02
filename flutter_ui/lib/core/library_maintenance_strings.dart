import 'l10n.dart';

extension LibraryMaintenanceStrings on AppStrings {
  String fileTotals(int v, int f) => tr(
    zhCn: '$v 个版本 · $f 个文件',
    zhTw: '$v 個版本 · $f 個檔案',
    ja: '$v バージョン · $f ファイル',
    en: '$v versions · $f files',
    ko: '$v개 버전 · 파일 $f개',
  );

  String get resetIndex => tr(
    zhCn: '彻底重置影片索引',
    zhTw: '徹底重設影片索引',
    ja: '動画インデックスを完全に初期化',
    en: 'Reset video index and edits',
    ko: '동영상 색인과 편집 내용 초기화',
  );

  String get resetHint => tr(
    zhCn: '删除影片收藏和手动修改。先备份到下载目录，视频和 NFO 保留。',
    zhTw: '刪除影片收藏和手動修改。先備份到下載目錄，影片和 NFO 保留。',
    ja: 'お気に入りと手動編集を削除します。先にダウンロードにバックアップし、動画と NFO は残します。',
    en: 'Deletes video favorites and edits after saving a backup to Downloads. Video and NFO files stay intact.',
    ko: '다운로드 폴더에 백업 후 동영상 즐겨찾기와 수정 내용을 삭제합니다. 동영상과 NFO는 유지합니다.',
  );

  String get saveAndReset => tr(
    zhCn: '备份并重置',
    zhTw: '備份並重設',
    ja: 'バックアップ後に初期化',
    en: 'Back up and reset',
    ko: '백업 후 초기화',
  );

  String get resetStopped => tr(
    zhCn: '重置未完成，请检查备份、剩余空间和运行中的任务，再核对片库。',
    zhTw: '重設未完成，請檢查備份、剩餘空間和進行中的工作，再核對片庫。',
    ja: '初期化を確認できません。バックアップ、空き容量、実行中のタスクとライブラリを確認してください。',
    en: 'Reset not confirmed. Check the backup, free space, active tasks and library.',
    ko: '초기화를 확인하지 못했습니다. 백업, 여유 공간, 실행 중인 작업과 라이브러리를 확인하세요.',
  );

  String _impact(int f, int r, int a, int t, int c, int b) => tr(
    zhCn:
        '涉及 $f 个文件，以下按文件计数\n收藏 $r · 手改演员 $a · 个人标签 $t · 手动焦点 $c\n待恢复的编辑记录 $b 条',
    zhTw:
        '涉及 $f 個檔案，以下按檔案計數\n收藏 $r · 手改演員 $a · 個人標籤 $t · 手動焦點 $c\n待還原的編輯紀錄 $b 筆',
    ja: '対象ファイル $f 件\nお気に入り $r · 出演者編集 $a · 個人タグ $t · 手動焦点 $c\n復元待ちの編集 $b',
    en: '$f files affected. Counts by file\nFavorites $r · Cast edits $a · Personal tags $t · Manual crops $c\nArchived edits $b',
    ko: '대상 파일 $f개\n즐겨찾기 $r · 출연진 수정 $a · 개인 태그 $t · 수동 초점 $c\n저장된 편집 기록 $b건',
  );

  String resetImpact(Map values) {
    int n(String key) => (values[key] as num?)?.toInt() ?? 0;
    return _impact(
      n('files'),
      n('favorites'),
      n('cast'),
      n('tags'),
      n('crops'),
      n('archived'),
    );
  }

  String scopeSummary(Map scope) {
    int n(String key) => (scope[key] as num?)?.toInt() ?? 0;
    final ready = n('eligible_files'),
        filtered = n('filtered_files'),
        missing = n('media_missing');
    final offline = n('source_offline'),
        denied = n('storage_permission_required'),
        invalid = n('invalid_path');
    return [
      if (scope.containsKey('eligible_files'))
        tr(
          zhCn: '可检查 $ready 个文件',
          zhTw: '可檢查 $ready 個檔案',
          ja: '対象 $ready ファイル',
          en: '$ready files in scope',
          ko: '대상 파일 $ready개',
        ),
      if (filtered > 0)
        tr(
          zhCn: '已过滤 $filtered 个文件',
          zhTw: '已篩除 $filtered 個檔案',
          ja: '除外 $filtered ファイル',
          en: '$filtered files filtered out',
          ko: '제외된 파일 $filtered개',
        ),
      if (missing > 0)
        tr(
          zhCn: '视频缺失 $missing',
          zhTw: '影片缺失 $missing',
          ja: '動画なし $missing',
          en: 'Video missing $missing',
          ko: '동영상 없음 $missing',
        ),
      if (offline > 0)
        tr(
          zhCn: '目录离线 $offline',
          zhTw: '目錄離線 $offline',
          ja: 'オフライン $offline',
          en: 'Offline $offline',
          ko: '오프라인 $offline',
        ),
      if (denied > 0)
        tr(
          zhCn: '权限不足 $denied',
          zhTw: '權限不足 $denied',
          ja: '権限なし $denied',
          en: 'Access denied $denied',
          ko: '권한 없음 $denied',
        ),
      if (invalid > 0)
        tr(
          zhCn: '路径无效 $invalid',
          zhTw: '路徑無效 $invalid',
          ja: '無効なパス $invalid',
          en: 'Invalid path $invalid',
          ko: '잘못된 경로 $invalid',
        ),
    ].join(' · ');
  }
}
