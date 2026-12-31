import 'l10n.dart';

extension DownloadText on AppStrings {
  String dl(String key) => switch (key) {
    'wishlist' => tr(
      zhCn: '待看书签',
      zhTw: '待看書籤',
      ja: 'ブックマーク',
      en: 'Bookmarks',
      ko: '북마크',
    ),
    'limits' => tr(
      zhCn: '下载设置',
      zhTw: '下載設定',
      en: 'Download settings',
      ja: 'ダウンロード設定',
      ko: '다운로드 설정',
    ),
    'rate' => tr(
      zhCn: '总下载限速',
      zhTw: '總下載限速',
      en: 'Total speed limit',
      ja: '合計速度制限',
      ko: '전체 속도 제한',
    ),
    'unlimited' => tr(
      zhCn: '不限速',
      zhTw: '不限速',
      en: 'Unlimited',
      ja: '制限なし',
      ko: '무제한',
    ),
    'files' => tr(
      zhCn: '同时下载文件数',
      zhTw: '同時下載檔案數',
      en: 'Simultaneous files',
      ja: '同時ダウンロード数',
      ko: '동시 다운로드 수',
    ),
    'threads' => tr(
      zhCn: '每个文件的线程数',
      zhTw: '每個檔案的執行緒數',
      en: 'Threads per file',
      ja: 'ファイルごとのスレッド',
      ko: '파일당 스레드 수',
    ),
    'speedHint' => tr(
      zhCn: '所有任务共用，填 0 不限速',
      zhTw: '所有工作共用，填 0 不限速',
      en: 'Shared across files. Enter 0 for unlimited.',
      ja: '全ファイル共通。0 で制限なし',
      ko: '모든 작업에 적용됩니다. 0은 무제한입니다.',
    ),
    'badLimit' => tr(
      zhCn: '请输入 0 到 1048576 之间的整数',
      zhTw: '請輸入 0 到 1048576 之間的整數',
      en: 'Enter an integer between 0 and 1048576.',
      ja: '0～1048576 の整数を入力',
      ko: '0에서 1048576 사이의 정수를 입력하세요.',
    ),
    'limitHelp' => tr(
      zhCn: '限速立即生效。线程数是每个文件的上限，对新任务和续传生效。M3U8 遇到网络中断会降低并发，稳定后逐步恢复。',
      zhTw: '限速立即生效。降低同時下載數不會中斷目前的工作。執行緒數適用於新增或繼續的下載，小檔案或不支援分段的連結會自動減少執行緒。',
      en: 'The limit applies immediately. Lowering concurrency lets active files finish. New or resumed files use up to the chosen threads, fewer for small files or servers without range support.',
      ja: '速度制限はすぐに反映されます。同時数を減らしても実行中の転送は続きます。スレッド数は開始・再開時に適用され、小容量や分割非対応の場合は自動で減ります。',
      ko: '속도는 즉시 적용됩니다. 동시 다운로드 수를 줄여도 진행 중인 작업은 유지됩니다. 스레드는 시작 또는 재개할 때 적용되며 작은 파일이나 분할 미지원 서버에서는 자동으로 줄어듭니다.',
    ),
    'direct' => tr(
      zhCn: '直链下载',
      zhTw: '直連下載',
      en: 'Direct link',
      ja: '直リンク',
      ko: '직접 링크',
    ),
    'title' => tr(
      zhCn: '下载管理',
      zhTw: '下載管理',
      en: 'Downloads',
      ja: 'ダウンロード',
      ko: '다운로드',
    ),
    'singleLink' => tr(
      zhCn: '请将视频链接单独粘贴到「直链下载」，以免发送给搜索站点。',
      zhTw: '請將影片連結單獨貼到「直連下載」，避免傳送至搜尋網站。',
      en: 'Paste one URL at a time in Direct link to keep it out of search requests.',
      ja: 'URL は検索先へ送信せず、「直リンク」に 1 件ずつ貼り付けてください。',
      ko: '검색 사이트로 전송되지 않도록 URL을 직접 링크에 하나씩 붙여 넣으세요.',
    ),
    'newVideo' => tr(
      zhCn: '新建下载',
      zhTw: '新增下載',
      en: 'New download',
      ja: '新規ダウンロード',
      ko: '새 다운로드',
    ),
    'link' => tr(
      zhCn: '视频直链',
      zhTw: '影片直連',
      en: 'Direct video URL',
      ja: '動画の直リンク',
      ko: '동영상 직접 링크',
    ),
    'paste' => tr(zhCn: '粘贴', zhTw: '貼上', en: 'Paste', ja: '貼り付け', ko: '붙여넣기'),
    'pasteHint' => tr(
      zhCn: '粘贴 HTTP 或 HTTPS 视频文件链接',
      zhTw: '貼上 HTTP 或 HTTPS 影片檔案連結',
      en: 'Paste an HTTP or HTTPS video file URL',
      ja: 'HTTP または HTTPS の動画ファイルの URL',
      ko: 'HTTP 또는 HTTPS 동영상 파일 URL 붙여넣기',
    ),
    'diskHint' => tr(
      zhCn: '片库会保留完整标题。名称过长，请确认下方用于文件夹和视频的短名称。',
      zhTw: '片庫會保留完整標題。名稱過長，請確認下方的資料夾和影片短檔名。',
      en: 'The library keeps the full title. Confirm a shorter name for the folder and the video file.',
      ja: 'ライブラリには完全なタイトルを保存します。フォルダーと動画用の短い名前を確認してください。',
      ko: '전체 제목은 보관함에 저장됩니다. 폴더와 파일에 쓸 짧은 이름을 확인하세요.',
    ),
    'diskName' => tr(
      zhCn: '文件夹和视频名称', zhTw: '資料夾與影片檔名', en: 'Folder and file name',
      ja: 'フォルダーとファイル名', ko: '폴더와 파일 이름',
    ),
    'diskLong' => tr(
      zhCn: '请缩短到 242 字节以内，为封面和 NFO 留出空间', zhTw: '請縮短至 242 位元組以內，為封面和 NFO 預留空間',
      en: 'Use up to 242 bytes to leave room for covers and NFO files.',
      ja: '画像・NFO 用に 242 バイト以内にしてください', ko: '표지와 NFO 파일을 위해 242바이트 이하로 입력하세요.',
    ),
    'suggestName' => tr(
      zhCn: '重新生成短名称', zhTw: '重新產生短檔名', en: 'Suggest a short name',
      ja: '短い名前を再生成', ko: '짧은 이름 다시 만들기',
    ),
    'name' => tr(
      zhCn: '影片名称',
      zhTw: '影片名稱',
      en: 'Movie name',
      ja: '作品名',
      ko: '동영상 이름',
    ),
    'folder' => tr(
      zhCn: '保存到片库',
      zhTw: '儲存到片庫',
      en: 'Library folder',
      ja: 'ライブラリの保存先',
      ko: '라이브러리 위치',
    ),
    'begin' => tr(
      zhCn: '开始下载',
      zhTw: '開始下載',
      en: 'Start download',
      ja: 'ダウンロード開始',
      ko: '다운로드 시작',
    ),
    'savePreview' => tr(
      zhCn: '预计保存为以上文件。后缀会根据视频格式自动确定。',
      zhTw: '預計儲存為以上檔案。副檔名會依影片格式自動決定。',
      en: 'Expected output above. The file extension follows the video format.',
      ja: '保存予定のファイルです。拡張子は動画形式から自動判定します。',
      ko: '예상 저장 경로입니다. 영상 형식에 따라 확장자가 자동으로 결정됩니다.',
    ),
    'auto' => tr(
      zhCn: '自动创建同名文件夹并入库，无需填写后缀。',
      zhTw: '自動建立同名資料夾並加入片庫，不必填寫副檔名。',
      en: 'A matching folder is created. Finished movies are added to the library.',
      ja: '同名フォルダを作成し、完了後にライブラリに追加します。',
      ko: '같은 이름의 폴더를 만들고 다운로드 완료 후 라이브러리에 추가합니다.',
    ),
    'needsRoot' => tr(
      zhCn: '请先在设置中添加可写的片库目录。',
      zhTw: '請先在設定中新增可寫入的片庫目錄。',
      en: 'Add a writable library folder in Settings first.',
      ja: '設定で書き込み可能なフォルダを追加してください。',
      ko: '설정에서 쓰기 가능한 폴더를 추가하세요.',
    ),
    'authorize' => tr(
      zhCn: '授权此目录',
      zhTw: '授權此目錄',
      en: 'Grant folder access',
      ja: 'フォルダを許可',
      ko: '폴더 권한 부여',
    ),
    'invalid' => tr(
      zhCn: '请输入有效的 HTTP 或 HTTPS 直链。',
      zhTw: '請輸入有效的 HTTP 或 HTTPS 直連。',
      en: 'Enter a valid HTTP or HTTPS URL.',
      ja: '有効な HTTP または HTTPS URL を入力してください。',
      ko: '유효한 HTTP 또는 HTTPS 링크를 입력하세요.',
    ),
    'missingName' => tr(
      zhCn: '请填写有效的影片名称。',
      zhTw: '請填寫有效的影片名稱。',
      en: 'Enter a valid movie name.',
      ja: '作品名を入力してください。',
      ko: '올바른 이름을 입력하세요.',
    ),
    'permission' => tr(
      zhCn: '请选择对应的 SD 卡目录并允许写入。',
      zhTw: '請選擇對應的 SD 卡目錄並允許寫入。',
      en: 'Select the matching SD card folder and allow writing.',
      ja: '対応する SD カードのフォルダに書き込みを許可してください。',
      ko: '해당 SD 카드 폴더를 선택하고 쓰기를 허용하세요.',
    ),
    'directory' => tr(
      zhCn: '片库目录不可用，请检查设置和存储设备。',
      zhTw: '片庫目錄無法使用，請檢查設定和儲存裝置。',
      en: 'Check the library path and storage device.',
      ja: '保存先の設定とストレージを確認してください。',
      ko: '라이브러리 경로와 저장 장치를 확인하세요.',
    ),
    'check' => tr(
      zhCn: '检查链接',
      zhTw: '檢查連結',
      en: 'Check link',
      ja: 'リンクを確認',
      ko: '링크 확인',
    ),
    'checkOld' => tr(
      zhCn: '检查原链接',
      zhTw: '檢查原連結',
      en: 'Check original link',
      ja: '元のリンクを確認',
      ko: '원본 링크 확인',
    ),
    'replace' => tr(
      zhCn: '更换链接',
      zhTw: '更換連結',
      en: 'Change link',
      ja: 'リンクを変更',
      ko: '링크 변경',
    ),
    'replaceBegin' => tr(
      zhCn: '更换并重新下载',
      zhTw: '更換並重新下載',
      en: 'Replace and restart',
      ja: '変更して再ダウンロード',
      ko: '변경 후 다시 다운로드',
    ),
    'replaceNote' => tr(
      zhCn: '保留片名、目录和影片资料。更换链接后会从头下载。',
      zhTw: '保留片名、目錄和影片資料。更換連結後會重新下載。',
      en: 'Keeps the title, folder and metadata. A new link restarts from zero.',
      ja: '作品名、フォルダ、情報を保持し、先頭からダウンロードします。',
      ko: '제목, 폴더와 정보를 유지하고 처음부터 다시 다운로드합니다.',
    ),
    'forbidden' => tr(
      zhCn: '服务器拒绝访问（HTTP 403）。请更换为可直接访问的有效链接。',
      zhTw: '伺服器拒絕存取（HTTP 403）。請換成可直接存取的有效連結。',
      en: 'Access denied (HTTP 403). Use a valid direct link.',
      ja: 'アクセス拒否（HTTP 403）。有効な直リンクに変更してください。',
      ko: '접근 거부(HTTP 403). 유효한 직접 링크로 변경하세요.',
    ),
    'unauthorized' => tr(
      zhCn: '服务器要求登录（HTTP 401）。请使用无需登录的直链。',
      zhTw: '伺服器要求登入（HTTP 401）。請使用無需登入的直連。',
      en: 'Login required (HTTP 401). Use a direct link that needs no sign-in.',
      ja: 'ログインが必要です（HTTP 401）。ログイン不要のリンクを使用してください。',
      ko: '로그인이 필요합니다(HTTP 401). 로그인 없이 열 수 있는 링크를 사용하세요.',
    ),
    'too_many' => tr(
      zhCn: '服务器限制了请求频率（HTTP 429）。请稍后重试或减少线程数。',
      zhTw: '伺服器限制請求頻率（HTTP 429）。請稍後再試或減少執行緒。',
      en: 'Too many requests (HTTP 429). Retry later or reduce threads.',
      ja: 'リクエスト制限（HTTP 429）。時間をおくかスレッド数を減らしてください。',
      ko: '요청이 너무 많습니다(HTTP 429). 나중에 시도하거나 스레드를 줄이세요.',
    ),
    'live' => tr(
      zhCn: '列表尚未结束，可能是直播。请使用完整的 M3U8 点播链接。',
      zhTw: '清單尚未結束，可能為直播。請使用完整的 M3U8 隨選連結。',
      en: 'This playlist is still open. Use a complete on-demand M3U8.',
      ja: 'ライブ配信は非対応です。完結した M3U8 を使用してください。',
      ko: '라이브가 아닌 완전한 VOD M3U8을 사용하세요.',
    ),
    'protected' => tr(
      zhCn: '此列表使用不支持的加密或授权方式。',
      zhTw: '此清單使用不支援的加密或授權方式。',
      en: 'The playlist requires an unsupported encryption or licensing method.',
      ja: 'この暗号化またはライセンス方式には対応していません。',
      ko: '지원하지 않는 암호화 또는 라이선스 방식입니다.',
    ),
    'key_forbidden' => tr(
      zhCn: '播放列表可访问，但服务器拒绝提供分段密钥。请检查下载权限。',
      zhTw: '播放清單可存取，但伺服器拒絕提供分段金鑰。請檢查下載權限。',
      en: 'The playlist is available, but the server denied access to its key.',
      ja: 'プレイリストは取得できましたが、サーバーが鍵へのアクセスを拒否しました。',
      ko: '재생목록은 열렸지만 서버에서 키 접근을 거부했습니다.',
    ),
    'key_invalid' => tr(
      zhCn: '密钥或分段数据无效，已停止下载。',
      zhTw: '金鑰或分段資料無效，已停止下載。',
      en: 'Invalid key or segment data. Download stopped.',
      ja: '鍵またはセグメントが無効なためダウンロードを停止しました。',
      ko: '잘못된 키 또는 세그먼트 데이터로 다운로드를 중지했습니다.',
    ),
    'playlist' => tr(
      zhCn: '列表需要单独的音轨或特殊分段。请换成音画合一的点播链接。',
      zhTw: '此清單需獨立音軌或特殊分段。請改用音畫合一的連結。',
      en: 'Use a complete playlist with audio and video in one stream.',
      ja: '映像と音声が一体のプレイリストを指定してください。',
      ko: '오디오와 비디오가 함께 있는 재생 목록을 사용하세요.',
    ),
    'format' => tr(
      zhCn: '未识别出视频。请检查是否为网页、无效分段或不支持的格式。',
      zhTw: '無法辨識影片。請確認是否為網頁、無效片段或不支援的格式。',
      en: 'Expected a video, received a page or unsupported segment.',
      ja: '動画または対応するセグメントを取得できませんでした。',
      ko: '웹 페이지 또는 지원되지 않는 형식입니다.',
    ),
    'duplicate' => tr(
      zhCn: '已有同名文件或相同的下载任务。',
      zhTw: '已有同名檔案或相同的下載工作。',
      en: 'This file or download already exists.',
      ja: '同名のファイルまたはダウンロードが存在します。',
      ko: '같은 파일 또는 다운로드가 있습니다.',
    ),
    'space' => tr(
      zhCn: '存储空间不足。',
      zhTw: '儲存空間不足。',
      en: 'Not enough free space.',
      ja: '空き容量が不足しています。',
      ko: '저장 공간이 부족합니다.',
    ),
    'network' => tr(
      zhCn: '连接中断，请检查网络后重试。',
      zhTw: '連線中斷，請檢查網路後重試。',
      en: 'Connection interrupted. Check the network and try again.',
      ja: '接続が切れました。ネットワークを確認してください。',
      ko: '연결이 끊겼습니다. 네트워크를 확인하세요.',
    ),
    'expired' => tr(
      zhCn: '链接已失效或需要登录，请换用可直接访问的链接。',
      zhTw: '連結已失效或需要登入，請改用可直接存取的連結。',
      en: 'Link expired or login required. Use a fresh direct link.',
      ja: '期限切れ、またはログインが必要です。新しいリンクをお使いください。',
      ko: '링크가 만료되었거나 로그인이 필요합니다. 새 링크를 사용하세요.',
    ),
    'range' => tr(
      zhCn: '文件或续传位置有变化，请重新下载。',
      zhTw: '檔案或續傳位置有變，請重新下載。',
      en: 'The file or resume position changed. Start a new download.',
      ja: 'ファイルまたは再開位置が変わりました。新しく開始してください。',
      ko: '파일이나 이어받기 위치가 변경되었습니다. 새로 시작하세요.',
    ),
    'io' => tr(
      zhCn: '下载未完成，请检查目录权限后重试。',
      zhTw: '下載未完成，請檢查目錄權限後重試。',
      en: 'Download incomplete. Check storage permissions and retry.',
      ja: '保存できません。フォルダの権限を確認してください。',
      ko: '폴더 권한을 확인하고 다시 시도하세요.',
    ),
    'queued' => tr(
      zhCn: '等待下载',
      zhTw: '等待下載',
      en: 'Queued',
      ja: '待機中',
      ko: '대기 중',
    ),
    'running' => tr(
      zhCn: '下载中',
      zhTw: '下載中',
      en: 'Downloading',
      ja: 'ダウンロード中',
      ko: '다운로드 중',
    ),
    'paused' => tr(
      zhCn: '已暂停',
      zhTw: '已暫停',
      en: 'Paused',
      ja: '一時停止中',
      ko: '일시 정지됨',
    ),
    'pause' => tr(zhCn: '暂停', zhTw: '暫停', en: 'Pause', ja: '一時停止', ko: '일시 정지'),
    'resume' => tr(zhCn: '继续', zhTw: '繼續', en: 'Resume', ja: '再開', ko: '계속'),
    'restart' => tr(
      zhCn: '重新下载',
      zhTw: '重新下載',
      en: 'Restart',
      ja: '再ダウンロード',
      ko: '다시 다운로드',
    ),
    'pausing' => tr(
      zhCn: '正在暂停',
      zhTw: '正在暫停',
      en: 'Pausing',
      ja: '停止中',
      ko: '일시 정지 중',
    ),
    'removing' => tr(
      zhCn: '正在取消',
      zhTw: '正在取消',
      en: 'Cancelling',
      ja: 'キャンセル中',
      ko: '취소 중',
    ),
    'indexing' => tr(
      zhCn: '正在入库',
      zhTw: '正在入庫',
      en: 'Adding to library',
      ja: '追加中',
      ko: '추가 중',
    ),
    'done' => tr(
      zhCn: '已入库',
      zhTw: '已入庫',
      en: 'In library',
      ja: '追加済み',
      ko: '추가됨',
    ),
    'failed' => tr(
      zhCn: '下载失败',
      zhTw: '下載失敗',
      en: 'Download failed',
      ja: '失敗',
      ko: '다운로드 실패',
    ),
    'indexConflict' => tr(
      zhCn: '同一路径已有其他片库记录。请核对番号并重新扫描片库，文件已保留。',
      zhTw: '同一路徑已有其他片庫記錄。請核對番號並重新掃描片庫，檔案已保留。',
      en: 'This path has a different library record. Check the ID and rescan. The file was kept.',
      ja: '同じパスに別の登録があります。品番を確認して再スキャンしてください。ファイルは保存済みです。',
      ko: '이 경로에 다른 기록이 있습니다. 품번을 확인하고 다시 스캔하세요. 파일은 보존되었습니다.',
    ),
    'unindexed' => tr(
      zhCn: '文件已保存，入库失败',
      zhTw: '檔案已儲存，入庫失敗',
      en: 'Saved, indexing failed',
      ja: '保存済み、追加に失敗',
      ko: '저장됨, 라이브러리 추가 실패',
    ),
    'index' => tr(
      zhCn: '重新入库',
      zhTw: '重新入庫',
      en: 'Retry import',
      ja: '再追加',
      ko: '다시 추가',
    ),
    'remove' => tr(
      zhCn: '移除记录',
      zhTw: '移除紀錄',
      en: 'Clear record',
      ja: '履歴を消去',
      ko: '기록 삭제',
    ),
    'cancel' => tr(
      zhCn: '取消下载',
      zhTw: '取消下載',
      en: 'Cancel download',
      ja: 'ダウンロードを中止',
      ko: '다운로드 취소',
    ),
    'cancelAsk' => tr(
      zhCn: '同时清除本次未下载完的临时文件？',
      zhTw: '同時清除此工作未完成的暫存檔案？',
      en: 'Cancel and delete the partial download?',
      ja: 'ダウンロードを中止し、一時ファイルを削除しますか？',
      ko: '다운로드를 취소하고 임시 파일을 삭제할까요?',
    ),
    'removeAsk' => tr(
      zhCn: '只移除下载记录，已保存的视频会保留。',
      zhTw: '只移除下載紀錄，已儲存的影片會保留。',
      en: 'Clear this entry and keep the downloaded video?',
      ja: '動画は保持し、履歴を消去しますか？',
      ko: '동영상은 유지하고 기록을 지울까요?',
    ),
    'empty' => tr(
      zhCn: '暂无下载任务',
      zhTw: '暫無下載工作',
      en: 'No downloads yet',
      ja: 'ダウンロードはありません',
      ko: '다운로드가 없습니다',
    ),
    'more' => tr(
      zhCn: '查看下载',
      zhTw: '檢視下載',
      en: 'View downloads',
      ja: '履歴を見る',
      ko: '다운로드 보기',
    ),
    'search' => tr(
      zhCn: '搜索影片或粘贴直链',
      zhTw: '搜尋影片或貼上直連',
      en: 'Search or paste a video URL',
      ja: '検索または動画 URL を貼り付け',
      ko: '검색 또는 동영상 링크 붙여넣기',
    ),
    'completedFolder' => tr(
      zhCn: '影片目录',
      zhTw: '影片目錄',
      en: 'Movie folder',
      ja: '作品フォルダ',
      ko: '동영상 폴더',
    ),
    'output' => tr(
      zhCn: '保存格式',
      zhTw: '儲存格式',
      en: 'Save as',
      ja: '保存形式',
      ko: '저장 형식',
    ),
    'asSource' => tr(zhCn: '自动', zhTw: '自動', en: 'Auto', ja: '自動', ko: '자동'),
    'remuxHint' => tr(
      zhCn: '按需更换封装，不重新编码。请预留约一份视频的额外空间。',
      zhTw: '視需要重新封裝，不重新編碼。請多預留約一部影片的空間。',
      en: 'Streams are copied without re-encoding. Allow room for a second copy if the format changes.',
      ja: '再エンコードせずに変換します。必要に応じて動画約1本分の空き容量を確保してください。',
      ko: '재인코딩 없이 변환합니다. 변환 시 동영상 한 개 분량의 여유 공간이 필요합니다.',
    ),
    'nativeHint' => tr(
      zhCn: '保留原始封装，合并后直接入库。',
      zhTw: '保留原始封裝，合併後直接加入片庫。',
      en: 'Keep the original container and add the finished file to the library.',
      ja: '元の形式のまま結合してライブラリに追加します。',
      ko: '원본 형식으로 병합 후 라이브러리에 추가합니다.',
    ),
    'hlsFolder' => tr(
      zhCn: '自动创建同名文件夹，完成后入库。',
      zhTw: '自動建立同名資料夾，完成後加入片庫。',
      en: 'A matching folder is created. The finished file is added to the library.',
      ja: '同名のフォルダーを作成し、完了後にライブラリに追加します。',
      ko: '같은 이름의 폴더에 저장한 후 라이브러리에 추가합니다.',
    ),
    'saveOutput' => tr(
      zhCn: '保存选择',
      zhTw: '儲存選擇',
      en: 'Save format',
      ja: '形式を保存',
      ko: '형식 저장',
    ),
    'muxing' => tr(
      zhCn: '正在封装',
      zhTw: '正在封裝',
      en: 'Remuxing',
      ja: '形式変換中',
      ko: '변환 중',
    ),
    'localReady' => tr(
      zhCn: '视频已下载，可更改保存格式，无需重新下载。',
      zhTw: '影片已下載，可變更儲存格式，不必重新下載。',
      en: 'The source is ready. Change the format without downloading again.',
      ja: 'ダウンロード済みです。再取得せずに形式を変更できます。',
      ko: '다운로드가 완료되어 다시 받지 않고 형식을 변경할 수 있습니다.',
    ),
    'finishLocal' => tr(
      zhCn: '继续保存',
      zhTw: '繼續儲存',
      en: 'Finish saving',
      ja: '保存を続ける',
      ko: '저장 계속',
    ),
    'muxFailed' => tr(
      zhCn: '封装失败',
      zhTw: '封裝失敗',
      en: 'Remux failed',
      ja: '変換失敗',
      ko: '변환 실패',
    ),
    'saveFailed' => tr(
      zhCn: '保存失败',
      zhTw: '儲存失敗',
      en: 'Save failed',
      ja: '保存失敗',
      ko: '저장 실패',
    ),
    'awaitSave' => tr(
      zhCn: '等待保存',
      zhTw: '等待儲存',
      en: 'Ready to save',
      ja: '保存待ち',
      ko: '저장 대기',
    ),
    'deleteTemp' => tr(
      zhCn: '删除临时文件',
      zhTw: '刪除暫存檔',
      en: 'Delete temp file',
      ja: '一時ファイル削除',
      ko: '임시 파일 삭제',
    ),
    'deleteTempAsk' => tr(
      zhCn: '删除后将丢失已下载的完整视频，无法继续保存。确认删除吗？',
      zhTw: '刪除後將失去已下載的完整影片，無法繼續儲存。確定刪除嗎？',
      en: 'Delete the complete temporary video? You would need to download it again.',
      ja: 'ダウンロード済みの一時ファイルを削除しますか？再保存には再取得が必要です。',
      ko: '완전히 다운로드된 임시 파일을 삭제할까요? 저장하려면 다시 다운로드해야 합니다.',
    ),
    'remux' => tr(
      zhCn: '换个保存格式，或选择“自动”保留原格式，无需重新下载。',
      zhTw: '請更換儲存格式，或選擇「自動」保留原格式，不必重新下載。',
      en: 'Try another format or choose Auto to keep the source. No new download is needed.',
      ja: '他の形式または自動を選択してください。再ダウンロードは不要です。',
      ko: '다른 형식 또는 자동을 선택하세요. 다시 다운로드할 필요가 없습니다.',
    ),
    'badOutput' => tr(
      zhCn: '请选择可用的保存格式。',
      zhTw: '請選擇可用的儲存格式。',
      en: 'Choose an available format.',
      ja: '保存形式を選択してください。',
      ko: '사용 가능한 저장 형식을 선택하세요.',
    ),
    'idleHint' => tr(
      zhCn: '支持视频直链和 M3U8 点播。可选择保存格式，完成后自动入库。',
      zhTw: '支援影片直連與 M3U8 點播。可選擇儲存格式，完成後自動加入片庫。',
      en: 'Download direct video links and M3U8 VOD. Choose the output format for playlists and add finished videos to the library.',
      ja: '動画の直接リンクと M3U8 オンデマンドに対応。形式を選んでライブラリに追加できます。',
      ko: '동영상 직링크와 M3U8 VOD를 지원합니다. 저장 형식을 선택하면 완료 후 라이브러리에 추가됩니다.',
    ),
    'free' => tr(zhCn: "可用", zhTw: "可用", en: "Available", ja: "空き", ko: "여유"),
    'required' => tr(
      zhCn: "预计需要",
      zhTw: "預計需要",
      en: "Expected",
      ja: "必要容量の目安",
      ko: "예상 필요 용량",
    ),
    'staging' => tr(
      zhCn: "续传数据暂存于手机，保存后清理",
      zhTw: "續傳資料暫存於手機，儲存後清理",
      en: "Resume data stays on the phone until saved",
      ja: "再開用データは保存後に削除します",
      ko: "저장 후 기기의 임시 데이터를 삭제합니다",
    ),
    'unknownSpace' => tr(
      zhCn: "大小未知，下载时继续检查空间",
      zhTw: "大小未知，下載時繼續檢查空間",
      en: "Size unknown. Space is checked during download.",
      ja: "容量不明のためダウンロード中も確認します",
      ko: "크기를 알 수 없어 다운로드 중에도 확인합니다",
    ),
    'liveMux' => tr(
      zhCn: "同步封装 MP4",
      zhTw: "同步封裝 MP4",
      en: "Writing MP4 while downloading",
      ja: "MP4 に同時変換中",
      ko: "MP4로 동시 저장 중",
    ),
    'estimated' => tr(
      zhCn: "预计剩余",
      zhTw: "預計剩餘",
      en: "Time left",
      ja: "残り約",
      ko: "남은 시간",
    ),
    'retryCount' => tr(
      zhCn: "重试次数",
      zhTw: "重試次數",
      en: "Retries",
      ja: "再試行回数",
      ko: "재시도 횟수",
    ),
    'read_timeout' => tr(
      zhCn: "读取超时",
      zhTw: "讀取逾時",
      en: "Read timed out",
      ja: "読み込みタイムアウト",
      ko: "읽기 시간 초과",
    ),
    'connect_timeout' => tr(
      zhCn: "连接超时",
      zhTw: "連線逾時",
      en: "Connection timed out",
      ja: "接続タイムアウト",
      ko: "연결 시간 초과",
    ),
    'tls' => tr(
      zhCn: "安全连接失败",
      zhTw: "安全連線失敗",
      en: "Secure connection failed",
      ja: "安全な接続に失敗",
      ko: "보안 연결 실패",
    ),
    'dns' => tr(
      zhCn: "域名解析失败",
      zhTw: "網域解析失敗",
      en: "DNS lookup failed",
      ja: "名前解決に失敗",
      ko: "DNS 조회 실패",
    ),
    'truncated' => tr(
      zhCn: "数据传输不完整",
      zhTw: "資料傳輸不完整",
      en: "Incomplete response",
      ja: "受信データ不足",
      ko: "불완전한 응답",
    ),
    'reset' => tr(
      zhCn: "连接被重置",
      zhTw: "連線被重設",
      en: "Connection reset",
      ja: "接続がリセットされました",
      ko: "연결 재설정",
    ),
    'refused' => tr(
      zhCn: "连接被拒绝",
      zhTw: "連線遭拒",
      en: "Connection refused",
      ja: "接続が拒否されました",
      ko: "연결 거부",
    ),
    'serverBusy' => tr(
      zhCn: "服务器暂时不可用",
      zhTw: "伺服器暫時無法使用",
      en: "Server temporarily unavailable",
      ja: "サーバーが一時的に応答しません",
      ko: "서버 일시 중단",
    ),
    'interrupted' => tr(
      zhCn: "连接中断",
      zhTw: "連線中斷",
      en: "Connection interrupted",
      ja: "接続が中断されました",
      ko: "연결 끊김",
    ),
    _ => retry,
  };

  String capacityText(String free, String? required) => [
    "${dl('free')} $free",
    if (required != null) "${dl('required')} $required",
  ].join('  ·  ');

  String transferEta(int seconds) {
    final time = Duration(seconds: seconds);
    String two(int n) => n.toString().padLeft(2, '0');
    final left = [
      if (time.inHours > 0) time.inHours,
      two(time.inMinutes % 60),
      two(time.inSeconds % 60),
    ].join(':');
    return "${dl('estimated')} $left";
  }

  String retryNotice(int n) => tr(
    zhCn: '$n 秒后重试',
    zhTw: '$n 秒後重試',
    en: 'Retry in $n s',
    ja: '$n 秒後に再試行',
    ko: '$n초 후 재시도',
  );
  String networkReason(String reason) => dl(switch (reason) {
    'read_timeout' ||
    'connect_timeout' ||
    'tls' ||
    'dns' ||
    'truncated' ||
    'reset' ||
    'refused' => reason,
    'http' => 'serverBusy',
    _ => 'interrupted',
  });

  String downloadCap(String rate) => tr(
    zhCn: '上限 $rate',
    zhTw: '上限 $rate',
    en: 'Limit $rate',
    ja: '上限 $rate',
    ko: '최대 $rate',
  );

  String downloadImportTags(int n) => tr(
    zhCn: '入库时导入搜索结果的标签（$n）',
    zhTw: '入庫時匯入搜尋結果的標籤（$n）',
    en: 'Import tags from search results ($n)',
    ja: '登録時に検索結果のタグを取り込む（$n）',
    ko: '추가할 때 검색 결과 태그 가져오기($n개)',
  );

  String downloadSegments(int n) => tr(
    zhCn: '$n 段',
    zhTw: '$n 段',
    en: '$n segments',
    ja: '$n セグメント',
    ko: '$n개 세그먼트',
  );

  String downloadThreads(int n) => tr(
    zhCn: '$n 线程',
    zhTw: '$n 執行緒',
    en: n == 1 ? '1 thread' : '$n threads',
    ja: '$n スレッド',
    ko: '스레드 $n개',
  );

  String downloadSummary(int n, int threads) => tr(
    zhCn: '同时 $n 个文件 · 每个最多 $threads 线程',
    zhTw: '同時 $n 個檔案 · 每個最多 $threads 執行緒',
    en: "${n == 1 ? '1 file' : '$n files'} · ${downloadThreads(threads)} max per file",
    ja: '同時 $n 件 · 各最大 $threads スレッド',
    ko: '동시 $n개 · 파일당 최대 $threads개 스레드',
  );

  String downloadError(String code, {String? cipher}) {
    if (code == 'protected' &&
        const {'AES-128', 'SAMPLE-AES', 'SAMPLE-AES-CTR'}.contains(cipher)) {
      return tr(
        zhCn: '已读取播放列表。当前不支持此 $cipher 加密或授权方式。',
        zhTw: '已讀取播放清單。目前不支援此 $cipher 加密或授權方式。',
        en: 'Playlist loaded. This $cipher protection method is not supported.',
        ja: 'プレイリストを取得しました。この $cipher 方式には未対応です。',
        ko: '재생목록을 읽었습니다. 이 $cipher 방식은 지원하지 않습니다.',
      );
    }
    return dl(switch (code) {
      'index_conflict' => 'indexConflict',
      'settings' => 'badLimit',
      'output' => 'badOutput',
      'remux' => 'remux',
      'url' => 'invalid',
      'name' => 'missingName',
      'name_length' => 'diskLong',
      'exists' || 'duplicate' => 'duplicate',
      'readonly' || 'directory' => 'directory',
      'range' || 'changed' => 'range',
      'network' || 'http' || 'incomplete' => 'network',
      'format' ||
      'expired' ||
      'space' ||
      'permission' ||
      'unauthorized' ||
      'forbidden' ||
      'too_many' ||
      'live' ||
      'protected' ||
      'key_forbidden' ||
      'key_invalid' ||
      'playlist' => code,
      _ => 'io',
    });
  }
}
