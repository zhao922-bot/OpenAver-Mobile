import 'l10n.dart';

extension TaskHistoryLabels on AppStrings {
  String get historyManage =>
      tr(zhCn: '记录管理', zhTw: '紀錄管理', en: 'History', ja: '履歴の管理', ko: '기록 관리');

  String get historyRemove => tr(
    zhCn: '移除此记录',
    zhTw: '移除此紀錄',
    en: 'Remove this entry',
    ja: 'この履歴を削除',
    ko: '이 기록 삭제',
  );

  String get historyMax => tr(
    zhCn: '最多保留（条）',
    zhTw: '最多保留（筆）',
    en: 'Maximum entries',
    ja: '保存件数の上限',
    ko: '최대 보관 건수',
  );

  String historyRange(int max) => tr(
    zhCn: '请输入 1–$max 的整数',
    zhTw: '請輸入 1–$max 的整數',
    en: 'Enter a whole number from 1 to $max',
    ja: '1～$max の整数を入力',
    ko: '1~$max 사이의 정수를 입력하세요',
  );

  String get historyExpiry => tr(
    zhCn: '按时间自动清理',
    zhTw: '按時間自動清理',
    en: 'Remove entries after',
    ja: '自動削除までの期間',
    ko: '자동 삭제 기간',
  );

  String historyDuration(int hours) {
    if (hours == 0) {
      return tr(zhCn: '关闭', zhTw: '關閉', en: 'Off', ja: 'オフ', ko: '끄기');
    }
    if (hours < 24) {
      return tr(
        zhCn: '$hours 小时',
        zhTw: '$hours 小時',
        en: hours == 1 ? '1 hour' : '$hours hours',
        ja: '$hours 時間',
        ko: '$hours시간',
      );
    }
    final days = hours ~/ 24;
    return tr(
      zhCn: '$days 天',
      zhTw: '$days 天',
      en: days == 1 ? '1 day' : '$days days',
      ja: '$days 日',
      ko: '$days일',
    );
  }

  String historyUsage(int used, int limit) => tr(
    zhCn: '已保留 $used 条，上限 $limit 条',
    zhTw: '已保留 $used 筆，上限 $limit 筆',
    ja: '上限 $limit 件のうち $used 件を保存中',
    en: '$used of $limit entries kept',
    ko: '최대 $limit건 중 $used건 보관 중',
  );

  String get historyExplanation => tr(
    zhCn: '从任务结束时开始计时。到期或超过条数上限时，移除最早的记录和对应的重试入口。',
    zhTw: '從任務結束時開始計時。到期或超過筆數上限時，移除最早的紀錄和對應的重試按鈕。',
    en: 'Keeps the most recent finished tasks. Entries and retry buttons are removed when the limit is exceeded or the time since completion runs out.',
    ja: '終了したタスクを新しい順に保存します。件数の上限を超えるか、終了から指定の期間が経つと履歴と再試行ボタンを削除します。',
    ko: '최근에 끝난 작업부터 보관합니다. 건수 한도를 넘거나 작업이 끝난 후 지정한 시간이 지나면 기록과 재시도 버튼이 삭제됩니다.',
  );

  String historySave(int count) => count == 0
      ? save
      : tr(
          zhCn: '保存并清理 $count 条',
          zhTw: '儲存並清理 $count 筆',
          en: count == 1
              ? 'Save and remove 1 entry'
              : 'Save and remove $count entries',
          ja: '保存して $count 件削除',
          ko: '저장 및 $count건 삭제',
        );

  String historyConfirm(int count) => tr(
    zhCn: '移除 $count 条任务记录？',
    zhTw: '移除 $count 筆任務紀錄？',
    en: count == 1 ? 'Remove 1 task entry?' : 'Remove $count task entries?',
    ja: 'タスク履歴を $count 件削除しますか？',
    ko: '작업 기록 $count건을 삭제할까요?',
  );

  String get historyConsequences => tr(
    zhCn: '仅移除已结束任务的记录和重试入口，无法撤销。进行中的任务、下载、片库和文件不受影响。',
    zhTw: '僅移除已結束任務的紀錄和重試按鈕，無法復原。進行中的任務、下載、片庫和檔案不受影響。',
    en: 'This permanently removes the entries and their retry buttons. Active tasks, downloads, your library and files are unaffected.',
    ja: '終了したタスクの履歴と再試行ボタンを削除します。元に戻せません。進行中のタスク、ダウンロード、ライブラリ、ファイルには影響しません。',
    ko: '완료된 기록과 재시도 버튼이 삭제되며 복구할 수 없습니다. 진행 중인 작업, 다운로드, 라이브러리, 파일은 영향을 받지 않습니다.',
  );

  String get historyError => tr(
    zhCn: '无法更新任务记录，请检查存储空间后重试。',
    zhTw: '無法更新任務紀錄，請檢查儲存空間後重試。',
    en: 'Could not update task history. Check available storage and try again.',
    ja: 'タスク履歴を更新できませんでした。空き容量を確認して再度お試しください。',
    ko: '작업 기록을 업데이트할 수 없습니다. 저장 공간을 확인한 후 다시 시도하세요.',
  );
}
