# Scan Assistant · 高拍扫描助手

**Document Camera Scanner · Built with Rust + [NSH (Native Shell)](https://github.com/longbridge/nsh)**

**一道题，拍完就能粘贴给 AI。一本练习册，翻着页就能扫进电脑。** 高拍扫描助手连接 USB 高拍仪，在本机完成裁边、展平、净白和文字识别，支持 macOS，并提供 Windows 和 Linux 试用版。

Capture a homework problem with a USB document camera and paste the image into an AI chat. To digitize a workbook, turn the pages while Scan Assistant captures each spread, splits the pages and builds a searchable PDF. Image processing and OCR run locally.

<!-- downloads:start -->
## 直接下载 · Download [v0.36](https://github.com/qzzncom/scan-assistant/releases/tag/v0.36)

| 平台 · Platform | 系统要求 | 安装包 · Installer |
| --- | --- | --- |
| **Mac · Apple Silicon** | macOS 14+ | [下载 DMG](https://github.com/qzzncom/scan-assistant/releases/download/v0.36/Scan-Assistant-0.36-macOS-arm64.dmg) |
| **Windows · x64** | Windows 10 / 11 · 试用版 | [下载 EXE](https://github.com/qzzncom/scan-assistant/releases/download/v0.36/Scan-Assistant-0.36-Windows-x64-Setup.exe) |
| **Linux · amd64** | Ubuntu 24.04 / Debian 13 等 · 试用版 | [下载 DEB](https://github.com/qzzncom/scan-assistant/releases/download/v0.36/Scan-Assistant-0.36-Linux-amd64.deb) |
<!-- downloads:end -->

[版本说明与校验值 · Release notes](https://github.com/qzzncom/scan-assistant/releases/latest) · [开发者网站 · Developer website](https://qzzn.com/tools) · [智能整理](智能整理.md) · [MCP](MCP.md)

## 拍一道题，向 AI 提问

数学题里有分式、几何图或手写步骤时，把题目和自己的解题过程一起拍下来，就不用重新输入公式，也不用先把照片从手机传到电脑。

1. 选择「单拍」。拍整页用「自动裁边」，只问一道题用「手动框选」，把题干、配图和作答一起框进去。
2. 点「拍一张」，等图片处理完成。在支持粘贴图片的 AI 对话框里按 **⌘V**（Mac）或 **Ctrl+V**（Windows、Linux）。
3. 检查图片是否清楚，告诉 AI 你卡在哪一步、想要哪种帮助。

   > 请先检查我的解题步骤，指出第一处错误，给我一个提示，让我自己再试一次。等我追问时，再给出完整解析和答案。

单拍默认复制处理后的图片，可在「保存 → 复制到剪贴板」关闭。定时连拍和智能连扫不会改动剪贴板。扫描助手不会自动把作业发给 AI，发送前建议裁掉姓名、班级等个人信息。

> 从 v0.33 升级时，应用会保留已保存的开关状态。拍完没有自动复制时，请检查「保存 → 复制到剪贴板」。

## 把练习册扫进电脑

1. 将练习册摊开放在高拍仪下，让书脊和两侧纸边都入镜。选择「智能连扫」，点一次「开始智能连扫」。
2. 移开手，等页面出现绿色对勾再翻页。画面稳定后软件会自动拍摄、拆分左右页，并跳过已经收录的页面。铅笔字较浅时，建议选「灰度」或「原彩」。
3. 扫完暂停，核对底部缩略图。有漏页或模糊页可以补扫、重扫或调整顺序，再点「导出 PDF」，按阅读顺序保存为可搜索的多页 PDF。

如果习惯按固定节奏翻页，也可以选「定时连拍」，例如设为 5 秒。每张处理完成后开始下一轮倒计时，图片自动编号保存。需要自动判断翻页和去重时，选「智能连扫」。

## 桌面版

| 平台 | 启动 | 采集和识别 |
| --- | --- | --- |
| Apple 芯片 Mac | 高拍扫描助手.app | AVFoundation、UVC、Vision 和 PDFKit |
| Windows x64 试用版 | scanner-desktop.exe | OpenCV DirectShow 或 Media Foundation、RapidOCR |
| Linux x64 试用版 | ./scanner-desktop | OpenCV 默认视频后端、RapidOCR |

Mac 打开 DMG，将应用拖入「应用程序」。Windows 运行 EXE 安装程序。Linux 在下载目录用 `sudo apt install ./Scan-Assistant-*-Linux-amd64.deb` 安装。

Windows 和 Linux 可先用「打开图片」载入原片，或用「设置」下的 1 到 6 切换采集设备。桌面版请求 4K 15 FPS，实际画幅、对焦和参数控制由驱动决定。拍摄时通过画面运动和清晰度变化判断稳定。已在 Mac 上回放 4K 原片，两个 x64 版本完成交叉编译，目标系统的摄像头、窗口和剪贴板仍待实测。运行环境和自检方式见 [使用说明](desktop/使用说明.txt)。

首次使用请允许摄像头访问。默认启用自动裁边和智能展平。没有选过保存位置时，文件保存在用户主目录下的 `Pictures/Scan Assistant`。应用会记住上次选择的位置。以下快捷键和访达操作适用于 Mac 版。

## 选择拍摄方式

- **单拍**　按空格或点「拍一张」。「复制到剪贴板」开启时，拍完就能粘贴成片。「预览效果」只拍摄预览，不写文件。
- **定时连拍**　设定 2 到 120 秒的间隔，按空格开始或停止。上一张处理完成后重新倒计时。
- **智能连扫**　适合翻书、逐张换纸或同时摆放多张纸。拍全纸边，点「开始智能连扫」，移开手，等蓝色虚线变为绿色实线并显示页码和对勾后换页。按空格暂停或继续。

右上角可顺时针旋转画面（⌘R）或打开摄像头设置（⇧⌘,）。对焦、亮度、对比度、锐度和白平衡取决于摄像头支持情况。修改滑块后点「应用设置」。

## 单拍和定时连拍

两种模式共用取景、图像处理和保存设置。成片按顺序保存为 JPEG，完整照片保留在「原片」目录。勾选「同时保存单页 PDF」可另存同编号的图片 PDF。

### 取景

- 「自动裁边」适合拍全单张纸，预留少量桌面。也可以专门选「矩形检测」或「纸张外轮廓」。
- 「手动框选」可以拖动选框和四角。选「智能展平」时，在框内用智能连扫的网格校正弯曲，仅在某侧确认有纸外背景时裁去该侧。无法确认时保留选框。开启「锁定 A4 比例」后将成片拉伸铺满横版或竖版 A4，关闭时保留实际比例。点「设为默认框」可记下位置和大小，以后用「重置框」恢复。
- 「自由圈选」按轮廓的最小外接矩形输出，圈外填白。「完整画面」保留整个取景范围。

### 图像

单拍和定时连拍的「处理方式」可直接选择智能展平、背景估计、白纸参考、彩色增强、黑白扫描、自动亮度或保留原色。前三种可展开「高级选项」调节净白强度和笔迹处理。

| 算法 | 适合的情况 |
| --- | --- |
| 智能展平 | 搭配自动裁边或手动框选，用内置的 [Flattener](https://github.com/deveworld/flattener) 和 [ONNX 模型](https://huggingface.co/DevWorld/flattener/tree/1.1.0) 处理单页。可在高级选项里按文字行校正弯曲 |
| 背景估计 | 没有空白纸参考时，用纸张区域估计光照。选区内尽量避开桌面 |
| 白纸参考 | 固定机位和灯光下拍摄。先铺好白纸，点「白纸校准…」。后续选区应在校准范围内，换机位或调整灯光后重新校准 |

背景估计和白纸参考需要限定纸张范围。如果之前选择了完整画面，切换时会恢复上次的裁切方式。强度设为 0% 时保留光照归一化和启用的几何处理。铅笔字、浅色图线和数学符号建议先选「保留浅字」，按 ⇧⌘P 预览。非净白模式可在「高级选项」中单独校准 A4 光照补偿。

## 智能连扫与可搜索 PDF

1. 选「自动识别」「书本双页」「单页」或「多张纸」，再选原彩、灰度或黑白增强。扫书时要拍全书脊和两侧纸边，多张纸之间留出空隙。黑白增强可能减淡铅笔字。
2. 在底部选中缩略图，可查看大图、调序、移除或重扫。重扫前把目标页放回原位置，点「开始重扫」。被移除的页面会移入「已移除」。
3. 点「导出 PDF」（⌘E）会暂停连扫，等待在途页面处理完成，按当前页序生成可搜索 PDF。可以继续扫描后再次导出。退出或新建扫描前请导出最新版本。
4. 成片、原片、页序和 PDF 保存在单独的「连扫-…」文件夹。去重索引仅在本次会话有效。手指遮挡、强反光、书脊弯曲或近似版式可能影响判断，请检查缩略图。文字识别只添加隐形搜索层，无法识别的手写或公式仍保留图片。

## 界面语言与关于

在 Mac 上按 `⌘,` 打开设置，或点工具栏的摄像头设置。Windows 和 Linux 版点「设置」。在「界面语言」中手动选择后立即生效，重新打开仍保持选择。选回「跟随系统」即可恢复自动匹配。「关于」中可查看版本和开发者网站。

默认跟随系统，启动时按首选语言顺序选择简体中文、繁體中文、English、日本語、한국어、Français、Deutsch 或 Español。未匹配时使用英语。中文优先看 Hans / Hant 标记，未标记时按地区匹配，港澳台使用繁体。系统语言更改后，重新启动应用以重新匹配。

界面、相机提示、智能整理报告与 MCP 工具说明共用离线语言资源。原图、已有文件名、扫描内容、OCR 识别规则和 MCP 参数不随界面语言改变。macOS 也可在系统设置的「通用 → 语言与地区 → 应用程序」中单独指定语言。

开发调试时在跟随系统模式下可为单次启动设置 `SCANNER_LANG=fr-CA`。主程序在 `src/i18n.rs` 中解析语言并传给处理进程。简体中文是源文本，其他语言存放在 `Locales/`。新增文案后请运行 `python3 -m unittest discover -s Whitening -p test_locales.py` 检查键名和占位符。

## 智能整理

展开「保存」下的「智能整理」，对当前扫描或已有图片目录运行页码与画质检查、试卷归档、分章与书签、错题提取、净白对比和文档转换。详见 [智能整理](智能整理.md)。

Rust 的 `src/organizer.rs` 统一管理后台任务、目标来源和简报。`Whitening/organizer.py`、`organize_core.py` 和 `organize_export.py` 负责离线分析与文件输出。RapidOCR 和 [RapidLaTeXOCR 的模型](https://github.com/RapidAI/RapidLaTeXOCR/releases/tag/v0.0.0) 在 CPU 上推理。构建时按固定摘要校验公式模型，运行时不下载。

## 智能体控制

点击窗口上的「MCP」，按本次使用需要启用控制和图片权限。支持本机智能体调用 10 个工具。详细设置、权限、示例和命令见 [MCP.md](MCP.md)。

## 共用代码与系统适配

使用 [Longbridge Native Shell](https://github.com/longbridge/nsh) 0.10.0 的 Rust API。Windows 和 Linux 使用独立的 NSH 窗口，编译时无需 Swift。Mac 版用 apple-host 特性嵌入原生窗口，保留系统服务和既有配置。应用运行时无需安装 Rust、Node 或 NSH CLI。

| 代码 | 职责 |
| --- | --- |
| `desktop/main.rs`、`desktop/controller.rs`、`desktop/worker.rs` | 独立版窗口、设备与图片输入、会话、排序、缩略图、设置和后台任务 |
| `Whitening/desktop_worker.py` | OpenCV 采集、稳定帧选择、调用共用图像算法、RapidOCR 和 ReportLab 导出。通过子进程标准输入输出与 Rust 交换命令、预览和待编号的 JPEG |
| `src/geometry.rs` | 三个平台共用的矩形平移、旋转、四角缩放和 A4 约束 |
| `src/ui.rs`、`src/screen.rs` | NSH 负责主内容区、取景区域布局、设置分组、滚动、操作区、连扫状态与浅深色。原生控件由稳定的键标识 |
| `src/model.rs` | Rust 管理模式、参数、操作权限、倒计时及连扫命令。菜单与按钮共用状态检查。定时拍摄按单调时钟计时，等待上次处理完成 |
| `src/storage.rs` | Rust 创建编号原片并处理文件冲突 |
| `src/bridge.rs`、`Sources/Scanner.h`、`Sources/NativeShell.swift` | 通过 C ABI 嵌入 NSH。主线程传递事件、设置和设备状态，后台写原片时只在调用期间借用 JPEG 数据 |
| `Sources/App.swift`、`Sources/Camera.swift`、`Sources/BookSession.swift` | Swift 提供窗口与菜单、AVFoundation、摄像头参数、选框交互、缩略图、文件对话框和任务执行。保留已有偏好、目录书签与校准文件 |
| `Whitening/`、`Sources/ScanProcessing.swift`、`Sources/BookPDF.swift` | Mac 版文档处理、连扫、OCR 与 PDF。展平、净白、连扫和页面匹配算法在 Whitening 下共用 |

## 构建独立桌面版

在目标平台使用 Rust 1.97+、Python 3.12，Windows 需要 Visual Studio C++ 构建工具和 Windows SDK，Linux 需要 pkg-config 和 GTK 4.14+ 开发包。下列命令在项目根目录运行，python 指向已激活的 3.12 虚拟环境。RapidOCR 单独安装，避免重复安装两个提供 cv2 的包。

```sh
python -m pip install -r desktop/requirements.txt
python Whitening/fetch_math.py
python -m pip install --no-deps rapidocr-onnxruntime==1.4.4
cargo build --release --locked --bins
cargo run --release --locked --bin scanner-desktop
```

开发时可用 SCANNER_PYTHON 指定解释器绝对路径，用 SCANNER_ROOT 指向含 Whitening 的源码目录，SCANNER_HOME 指向独立的设置目录。指定 SCANNER_FIXTURE 为一张能识别出书页的 4K 原片绝对路径后，可执行 `cargo test --release --locked --bin scanner-desktop -- --ignored`，在临时目录测试原片和成片保存、单页 PDF、连扫、搜索层生成和移除。

分发时使用目标系统的可迁移 CPython 3.12（如 python-build-standalone 的 install_only_stripped），将上面两条 pip 命令改用该解释器并安装到其 site-packages。打包脚本要求输出目录尚不存在，并只复制指定的处理程序和模型。Linux 保留符号链接和可执行位。示例命令各自在相应系统执行。

```sh
python desktop/package.py --platform windows --binary target/release/scanner-desktop.exe --python runtime/python --out dist/Windows-x64
python desktop/package.py --platform linux --binary target/release/scanner-desktop --python runtime/python --out dist/Linux-x64
```

## 构建与验证 Mac 原生版

需要 Apple 芯片 Mac、macOS 14 或更新版本、Xcode 命令行工具、Rust 1.97 或更新的稳定版（aarch64-apple-darwin）和 Python 3.12。首次构建会安装打包依赖，安装好的应用可独立运行。

```sh
./build.sh
open "./高拍扫描助手.app"
source ./rust-env.sh
cargo test --release --locked
cargo clippy --release --locked --all-targets -- -D warnings
.build/py312/bin/python -m unittest discover -s Whitening
```

Rust 模块在 `src/`，macOS 原生组件在 `Sources/`，USB 摄像头调节工具在 `UVCTool/`。图像增强辅助程序及许可证在 `DocumentScan/`。净白算法、诊断输出及离线验证见 [Whitening/README.md](Whitening/README.md)。

`Tests/BookPDFTests.swift` 和 `Tests/BookPipeTests.swift` 用于验证 OCR 及摄像头帧回放。`python Tests/replay_book.py 应用路径 原始录屏.mp4 新建输出目录` 可回放指定的 720 × 1616 示例，录屏浮窗和动画可能影响识别。

## 第三方组件

- [Flattener](https://github.com/deveworld/flattener) 的[模型版本 1.1.0](https://huggingface.co/DevWorld/flattener/tree/1.1.0) 保存在 `Whitening/Models/`，用于页面检测、方向判断和展平。[Apache 2.0 许可证](ThirdParty/Flattener-LICENSE.txt)。
- [Native Shell 许可证](ThirdParty/NSH-LICENSE.txt)、[UVC 工具许可证](UVCTool/LICENSE) 和 [DocumentScan 依赖许可](DocumentScan/licenses/) 随源码提供。
