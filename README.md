<div align="center">

# OpenAver Mobile

**完全本地运行的 [OpenAver](https://github.com/slive777/OpenAver) Android 移植版**

原生 Flutter 界面 · 内嵌 Python 3.13 / FastAPI · 内置 MediaKit 播放器 · 无需电脑、NAS 或 Termux

[![Build APK](https://github.com/zhao922-bot/OpenAver-Mobile/actions/workflows/build.yml/badge.svg)](https://github.com/zhao922-bot/OpenAver-Mobile/actions/workflows/build.yml)
[![Latest Release](https://img.shields.io/github/v/release/zhao922-bot/OpenAver-Mobile?label=Release&color=ff8a4c)](https://github.com/zhao922-bot/OpenAver-Mobile/releases/latest)
![Android 10+](https://img.shields.io/badge/Android-10%2B%20(arm64--v8a)-3DDC84?logo=android&logoColor=white)
![Flutter 3.44](https://img.shields.io/badge/Flutter-3.44-02569B?logo=flutter&logoColor=white)
![Python 3.13](https://img.shields.io/badge/Python-3.13%20Embedded-3776AB?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[**下载最新 APK**](https://github.com/zhao922-bot/OpenAver-Mobile/releases/latest) ·
[**全部版本与更新日志**](https://github.com/zhao922-bot/OpenAver-Mobile/releases) ·
[**快速上手**](#-下载与安装) ·
[**本地构建**](#-本地构建与测试) ·
[**上游项目**](https://github.com/slive777/OpenAver)

</div>

---

## ✨ 为什么选择 OpenAver Mobile

在手机上扫描和浏览本地片库、播放视频、管理下载，也可以按需联网查询资料。扫描与原名校验不会移动视频。整理文件或修复 NFO 前，可先查看受影响的项目。

| 模块 | 核心能力 |
| :--- | :--- |
| **原生 Flutter 界面** | 支持影院灰、纯黑、浅色和自定义主题色，提供简中、繁中、日文、英文、韩文界面。保留经典 WebView 视图 |
| **片库与女优墙** | 按实际画质筛选，同片多版本与分段分开处理。未收藏也可查看演员资料和更换照片，可选生活写真、活动照、官方照和本地封面。支持原生 NDK 人脸检测与手动焦点裁剪 |
| **精选与偏好** | 精选影片按金、银、铜分组，同级沿用“全部”的排序。精选可切换影片或女优。女优墙按金、银、铜、未收藏分组，组内可按作品数、年龄、身高、三围等排序。自动恢复浏览筛选和布局，各元数据入口分别记住上次确认的来源 |
| **本地整理** | 支持隐藏标签和同组别名、编辑与锁定演员资料、预览合并重复演员并撤销。首次收藏时可选金、银、铜级。影片详情支持单独修正演员和恢复原名单。待看书签改为纯文字 |
| **下载与入库** | 从搜索页添加视频直链或 M3U8 点播链接。最多同时下载 6 个文件，每个文件最多 16 个线程，支持共享限速。下载阶段显示预计剩余时间，TS 或 fMP4 分片可在下载的同时封装到所选格式，遇到需完整源文件的情况会在本地重试。收尾时分开显示封装、写入、保存和入库进度。自动创建同名文件夹并在完成后入库。搜索结果中的标签默认不导入，可在每次下载时开启 |
| **截图识别** | 在影片详情或内置播放器中预览、切换画面，点“发送此帧识别”后将所选一帧交给 avscan.cc 查询番号 |
| **元数据补全与重刮** | r106 起，批量补全按 NFO 判断标签是否缺失。选择标签来源后，缺项从该来源获取，已有的 NFO 标签保留。“跳过”保留原值。要替换已有标签，可在详情页重刮时只选标签来源 |
| **原名与评分检查** | 对照文件名、目录和本地 NFO，按需选择联网来源。先预览差异，再决定是否改名或修复 NFO。历史评分检查只读 |
| **多源聚合搜索** | 流式搜索与翻页加载、片商与常收女优胶囊、批量搜番号、以图查番、愿望单书签；支持 Metatube 扩展。JavLibrary、FC2-javten 和 Jable 可复用有效的 WebView 验证，按网站要求弹窗。可在「设置 → 搜索、代理与来源 → 片源验证」查看最近状态 |
| **内置与外置播放** | 内置播放器支持独立版本进度、同名 SRT 字幕、分段续播、倍速记忆和本地 HTTP Range 拖动，也可调用外部播放器 |
| **片库维护与 AI** | 后台扫描、补齐 NFO 和剧照、规范文件名与目录、分析片库健康、修复异常番号。支持 Ollama / Gemini / Claude / OpenAI 批量翻译标题和简介，可在整个片库查找未翻译的日文简介。翻译前能核对疑似拒译和明显偏短的简介，已有译文保留。另有封面相似度、远端人脸和 AI 视觉标签功能 |
| **任务中心** | 查看任务进度和失败明细。最近任务可单条移除、清空或自动清理。上限可设为 1–200 条，默认 20 条。按时间清理可选 1 小时、6 小时、1 天、3 天、7 天或 30 天 |
| **收藏与分析** | 影片和女优首次收藏可选等级，点按已收藏项确认移除，长按调整等级。可查看收藏偏好、片库分布和待整理项目。年龄按参演人次统计，身高、罩杯和三围按人数统计 |
| **安全与存储兼容** | 仅监听 `127.0.0.1` 随机端口 + 进程内随机 Token 鉴权；支持 Android SAF 外置 SD 卡目录授权写回与数据库 ZIP 一键备份/恢复 |

---

## 📦 下载与安装

> 移动版沿用 `v0.18.17` 版本线。详见 [r119 更新说明](docs/releases/v0.18.17-android-r119.md)。请使用同一签名的 APK 覆盖升级。

| 项目 | 说明 |
| :--- | :--- |
| **直接下载** | [`openaver-v0.18.17-android-r119-arm64-v8a.apk`](https://github.com/zhao922-bot/OpenAver-Mobile/releases/download/v0.18.17-android-r119/openaver-v0.18.17-android-r119-arm64-v8a.apk) |
| **应用包名 / 版本** | `dev.openaver.mobile` · `0.18.17-r119` (`versionCode 18119`) |
| **系统与架构要求** | Android 10+ (API 29+) · 仅 `arm64-v8a` |
| **校验文件** | 见 Release 附件中的 `SHA256SUMS.txt` |

### 快速上手

1. **安装 APK**：在 64 位 Android 10+ 设备上允许“安装未知应用”并完成安装。
2. **授予存储权限**：
   - **Android 11+**：授予“所有文件访问权限”（如未自动弹出，可前往 `设置 → 应用 → OpenAver 移动版 → 权限`）。
   - **Android 10 / 外置 SD 卡写入**：在 **设置 → 片库目录与展示 → SAF 可写目录授权** 中选择与扫描目录一致的 SD 卡文件夹。
3. **添加目录并扫描**：进入 **设置** 添加视频目录（如 `/storage/emulated/0/...` 或 SD 卡目录；不想修改源目录可开启“只读来源”），随后在 **片库管理** 点击 **扫描片库** 即可开始浏览。

---

## 🧩 架构概览

```text
┌──────────────────────────────────────────────────────────┐
│  Flutter UI (Riverpod · Library · MediaKit Player)       │
│    ↕ HTTP/SSE (127.0.0.1 + Bearer Token)                 │
│    ↕ MethodChannel (SAF · 文件选择 · 外置播放 · 保活)      │
├──────────────────────────────────────────────────────────┤
│  Android Native Layer (Java · SAF Bridge · CF WebView)   │
├──────────────────────────────────────────────────────────┤
│  Embedded Python 3.13 (Chaquopy · FastAPI · Uvicorn)     │
│    ├─ SQLite 片库 / 书签 / 别名 / AI 索引                 │
│    └─ Android NDK arm64 原生人脸焦点检测 (.so)            │
└──────────────────────────────────────────────────────────┘
```

---

## ⚠️ 已知说明与限制

- **侧载分发**：Android 11+ 使用 `MANAGE_EXTERNAL_STORAGE` 读写本地片库，仅面向手动侧载，不面向 Google Play。
- **网络回退**：Android 无 `curl_cffi` 原生轮子，JavDB / AVBase 使用行为兼容的 `requests` 回退；自定义来源 `fetch: cf` 使用标准浏览器请求模式，不保证覆盖所有 Cloudflare 站点；Jable 站方不提供剧照图集。
- **人脸对焦策略**：自动对焦遵循上游规则（有码/普通厂牌默认标准右裁，可在影片详情页随时点击“人脸 / 封面焦点”手动检测或拖拽微调）。
- **无自动更新**：内置桌面更新检查已关闭，新版本请前往 [Releases](https://github.com/zhao922-bot/OpenAver-Mobile/releases) 下载覆盖安装。
- **下载范围** 仅使用有权保存的 HTTP(S) 文件或已结束的 HLS 点播列表。不支持直播录制和 DRM。选择重新封装时请预留源文件和输出文件所需的空间。暂停会保留完整分片。封装失败时可以从已下载的分片重新封装。文件名、搜索结果或 NFO 的番号冲突时，已下载的文件会保留，确认归属后再入库。
- **非官方声明**：本项目为社区非官方 Android 移植版，与 OpenAver 上游作者无隶属或背书关系。

---

## 🛠️ 本地构建与测试

### 环境要求

- **JDK 17** · **Flutter `3.44.0`** · **Python `3.13`** · **Node.js `18+`**
- **Android SDK `36`** · **Build Tools `36.0.0`** · **NDK `28.2.13676358`** · **CMake `3.22.1`**

### 构建与校验命令

```powershell
# 1. 安装前端按需构建依赖（首次 Release 构建需要）
npm ci --prefix tools/echarts-build

# 2. Flutter 静态检查与单元测试
cd flutter_ui && flutter pub get && flutter analyze && flutter test && cd ..

# 3. Python 后端回归测试
python -m pip install -r requirements-test.txt
python -m pytest tests/ -q

# 4. 构建 arm64-v8a Release APK（默认未签名）
$env:ANDROID_HOME = "C:\path\to\Android\Sdk"
$env:OPENAVER_BUILD_PYTHON = "C:\path\to\python.exe"
.\gradlew.bat assembleRelease -Pabi=arm64-v8a -Ptarget-platform=android-arm64
```

<details>
<summary><strong>展开查看：上游补丁同步、签名配置与 GitHub Actions 说明</strong></summary>

#### 上游补丁分层校验
`app/src/main/python/` 由锁定的上游 OpenAver 提交（记录于 [`patches/manifest.json`](patches/manifest.json)）叠加 `patches/*.patch` 生成。修改任何 Python 文件后必须同步更新补丁并通过校验：

```bash
python tools/verify_python_sync.py \
  --upstream-root /path/to/OpenAver \
  --source-root app/src/main/python
```

完整维护流程请参阅 [patches/README.md](patches/README.md)。

#### 签名与自动化发布
- **CI 检查**：向 `main` 推送或提交 PR 时，`Build APK` workflow 自动运行 Flutter 测试、上游补丁同步校验、pytest、JS 语法检查、Android JVM 单测并产出未签名 `arm64-v8a` APK。
- **模拟器测试** 同一次推送还会在 Android 15 的 x86_64 模拟器上用自制样片运行 `Android emulator smoke`。
- **正式发布**：推送 `v*` tag 会触发 `Publish Android Release`，需在仓库 Secrets 配置 `ANDROID_KEYSTORE_BASE64`、`KEYSTORE_PASSWORD`、`KEY_ALIAS`、`KEY_PASSWORD`；本地构建可通过环境变量 `ANDROID_KEYSTORE_PATH` 等传入签名信息。

</details>

---

## 📄 致谢与许可证

感谢 [slive777/OpenAver](https://github.com/slive777/OpenAver) 原项目及其贡献者。
OpenAver 项目代码采用 [MIT License](LICENSE)。随包分发的第三方组件沿用各自的许可证。HLS 重新封装组件使用 FFmpeg 9.1，详见 [构建与替换说明](app/remux/README.md)、[组件声明](app/src/main/assets/licenses/FFmpeg-NOTICE.txt) 和 [LGPL 2.1](app/src/main/assets/licenses/FFmpeg-LGPL-2.1.txt)。
