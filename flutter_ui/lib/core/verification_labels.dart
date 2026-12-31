import 'l10n.dart';

extension VerificationLabels on AppStrings {
  String get verificationTitle => tr(
    zhCn: '片源验证',
    zhTw: '來源驗證',
    ja: 'サイト認証',
    en: 'Site verification',
    ko: '사이트 인증',
  );
  String get verificationHint => tr(
    zhCn: '优先沿用上次验证。仅在网站要求时打开验证页，验证后自动继续。',
    zhTw: '優先沿用上次驗證。僅在網站要求時開啟驗證頁，驗證後自動繼續。',
    ja: '前回の認証を利用し、サイトが要求した場合のみ認証画面を開きます。認証後は自動で再開します。',
    en: 'The app reuses your session. Verification opens only when the site requests it. Your task then resumes.',
    ko: '이전 인증을 유지합니다. 사이트가 요청할 때만 인증 화면이 열리고 인증 후 작업이 재개됩니다.',
  );
  String get verifyAgain => tr(
    zhCn: '重新验证',
    zhTw: '重新驗證',
    ja: '再認証',
    en: 'Verify again',
    ko: '다시 인증',
  );
  String get checkVerification =>
      tr(zhCn: '检查', zhTw: '檢查', ja: '確認', en: 'Check', ko: '확인');
  String get verificationNote => tr(
    zhCn: '状态记录本次启动后的最近一次访问。检查只访问所选站点首页，不会更改你的片源选择。',
    zhTw: '狀態顯示本次啟動後最近一次存取的結果。檢查只造訪所選網站首頁，不會變更你的來源選擇。',
    ja: '状態は起動後、最後にアクセスしたときの結果です。確認はサイトのホームページだけにアクセスし、取得元の設定は変更しません。',
    en: 'Status shows the last visit since the app started. Checking opens only the site’s home page and leaves your source choices unchanged.',
    ko: '앱 시작 후 마지막 접속 결과를 표시합니다. 확인 시 해당 사이트 홈페이지만 방문하며 선택한 소스는 변경되지 않습니다.',
  );

  String verificationState(String state) => switch (state) {
    'denied' => '$sourceBlocked · HTTP 403',
    'ready' => tr(
      zhCn: '上次访问正常',
      zhTw: '上次存取正常',
      ja: '前回アクセス成功',
      en: 'Previously available',
      ko: '마지막 접속 성공',
    ),
    'required' => tr(
      zhCn: '需要验证',
      zhTw: '需要驗證',
      ja: '認証が必要です',
      en: 'Verification required',
      ko: '인증 필요',
    ),
    'verifying' => tr(
      zhCn: '等待验证',
      zhTw: '等待驗證',
      ja: '認証待ち',
      en: 'Waiting for verification',
      ko: '인증 대기 중',
    ),
    'queued' => tr(
      zhCn: '等待其他验证完成',
      zhTw: '等待其他驗證完成',
      ja: 'ほかの認証の完了待ち',
      en: 'Waiting for another site',
      ko: '다른 사이트 인증 대기 중',
    ),
    'checking' => tr(
      zhCn: '正在检查',
      zhTw: '正在檢查',
      ja: '確認中',
      en: 'Checking',
      ko: '확인 중',
    ),
    'closed' => tr(
      zhCn: '已关闭验证',
      zhTw: '已關閉驗證',
      ja: '認証を閉じました',
      en: 'Verification closed',
      ko: '인증 닫힘',
    ),
    'delivery_failed' => tr(
      zhCn: '未收到检查结果，请重试',
      zhTw: '未收到檢查結果，請重試',
      ja: '結果を受信できません。再試行してください',
      en: 'No result received. Try again.',
      ko: '결과를 받지 못했습니다. 다시 시도하세요.',
    ),
    'unavailable' => tr(
      zhCn: '上次检查未完成',
      zhTw: '上次檢查未完成',
      ja: '前回の確認は未完了です',
      en: 'Check incomplete',
      ko: '확인 미완료',
    ),
    'offline' => tr(
      zhCn: '验证服务暂不可用',
      zhTw: '驗證服務暫時無法使用',
      ja: '認証機能を利用できません',
      en: 'Verification unavailable',
      ko: '인증 기능 사용 불가',
    ),
    'limited' =>
      '${tr(zhCn: '请求过多，稍后再试', zhTw: '請求過多，請稍後再試', ja: '時間をおいて再試行してください', en: 'Too many requests. Retry later.', ko: '요청이 많습니다. 잠시 후 다시 시도하세요.')} · HTTP 429',
    'server_error' =>
      '${tr(zhCn: '站点暂不可用', zhTw: '網站暫時無法使用', ja: 'サイトは一時利用不可', en: 'Site temporarily unavailable', ko: '사이트를 일시적으로 이용할 수 없음')} · HTTP 503',
    'unknown' => tr(
      zhCn: '尚未检查',
      zhTw: '尚未檢查',
      ja: '未確認',
      en: 'Not checked',
      ko: '미확인',
    ),
    'timeout' => tr(
      zhCn: '检查超时',
      zhTw: '檢查逾時',
      ja: 'タイムアウト',
      en: 'Timed out',
      ko: '시간 초과',
    ),
    _ => probeFailed,
  };
}
