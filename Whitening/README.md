# 文档背景归一化与净白：离线基线

本模块直接处理应用保存的未增强采集图。核心仍独立于相机与界面；0.20 通过 app_bridge.py 和 Sources/DocumentWhitening.swift 接入单拍、预览、批量拍摄，随应用内置运行环境。
算法依据用户提供的 `mac_uvc_whitening_spec.txt`，不是小米 SDK 的移植。

## 运行

在本目录运行（项目已创建本地 `.venv`）：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest -v
.venv/bin/python run_whiten.py --input page.png --method estimated --tone off --output out/page-off
.venv/bin/python run_whiten.py --input page.png --method estimated --tone soft --output out/page-soft
.venv/bin/python run_whiten.py --input capture.png --method reference --reference white.png --roi 100,100,1800,2500 --tone off --output out/reference
```

以上文件名、ROI 是示例，须换成实际路径和纸内坐标。`--input` 支持单图或目录；目录仅处理直接子文件，按文件名排序。输出目录必须不存在或为空，避免覆盖原片或混用旧结果。

输入须为 8 位三通道 PNG/JPEG/TIFF/BMP。入口只执行一次 BGR→RGB，并转为 `[0,1]` float32。不会应用 EXIF 自动旋转；ROI 使用文件存储像素的左上角坐标。16 位、透明通道和灰度输入明确报错，避免静默改变格式。相机存下来的 JPEG 可以测试，但重新保存为 PNG 不能恢复 JPEG 之前已经丢失的信息。

## 两条互斥路径

- `estimated`：输入必须是完全在纸内的矩形。用 `--roi x,y,w,h` 手工限定，或提供已有正确裁切。长边最多 1024 的分析图用于闭运算（基准核 41）、5×5 中值和高斯平滑；只放大背景场，始终对原分辨率像素施加增益。程序不自动识别桌面，也不宣称能保护所有灰标题/照片。
- `reference`：只用同坐标的白纸参考。图像与参考原始尺寸、ROI 和已知采集设置必须一致，不允许 resize 适配、分别拉正、重复执行 estimated。使用固定白点 0.96、最大增益 2.0，逐 RGB 通道校正。

白参考应覆盖整个处理 ROI，不能有桌面、手影、污点或褶皱。正常纸面高度采集约 16 帧；将参考帧放入一个目录传给 `--reference`。程序用逐像素中位数和高斯平滑建立场，以磁盘映射与分块中位数限制多帧额外内存。单帧允许运行并标记。严重过暗拒绝；接近饱和、帧间亮度变化 >2% 会告警，不能据此证明曝光已锁定。

参考运行会生成 `reference.npz` 与 `reference.json`。下次可将 NPZ 传给 `--reference`；需提供相同 ROI 和参考平滑参数。缓存包含真正的浮点场、完整尺寸、坐标和元数据，不从 PNG 预览读回。

## 净白与颜色

- `--tone off`（默认）：不执行 tone，仅将归一化结果按统一编码裁限、量化。纸白约 245。
- `--tone soft`：固定曲线 alpha=0.5、a=0.92、b=0.98。接近纸白且局部标准差较小的区域才允许提升，膨胀后的暗笔画周边、增益触顶区域保持不变。
- `--tone strong`：alpha=1、a=0.86、b=0.95，显式强净白对照，可能削弱淡字与浅灰内容；不作为数学文档默认。
- `--color`：额外导出彩色。只支持 off/soft，soft 还排除非中性颜色，不能保证严格保持色相。estimated 使用统一亮度增益，不自动去黄；目前未实现手选中性区域白平衡。
- `--blank-mask` / `--protect-mask`：与原始输入同尺寸的 8 位单通道 PNG，白色分别表示允许提升/保护内容。相同 ROI 同步裁切；空白 mask 不解除笔画、触顶和彩色保护。

参数可用 `--target-white`、`--gain-max`、`--analysis-long-side`、`--close-kernel-base 31|41|61`、`--kernel-override`、`--alpha` 或 `--config params.json` 覆盖。配置 JSON 的键对应 `whiten_core.Params`，未知键和非法参数报错。`tone_a`、`tone_b` 必须一起配置。off 忽略 tone 参数。小 ROI 自动缩小默认闭运算核，过小而无合法核时拒绝；显式核不静默修改。

## 元数据与坐标校验

可在输入和每张参考旁提供 `image.png.json`（JPEG 对应 `image.jpg.json`）：

```json
{
  "camera_id": "实际设备标识",
  "timestamp": "实际采集时间",
  "frame_size": [3840, 2160],
  "rotation": 0,
  "mirror": false,
  "geometry": "untransformed",
  "capture_pixel_format": "unknown",
  "yuv_conversion": "unknown",
  "resolution_mode": "3840x2160",
  "exposure": "unknown",
  "white_balance": "unknown",
  "gain": "unknown"
}
```

不要从这份示例推断真实设备属性。程序记录实际解码尺寸、文件 SHA256、源路径和工具版本。未知字段保持 unknown；参考路径中已知字段冲突报错，缺失字段明确告警，绝不因为尺寸相同就声称对齐已得到验证。相机设置或机位改变后需重新标定。

## 诊断与验证

每张输出 input、background、gain、gain_capped、normalized_gray、whitened_gray、allowed_mask PNG，`fields.npz` 保存 float32 场与未截断结果，`params.json` 保存参数、元数据、触顶和裁限比例、分阶段耗时。彩色选项另输出 normalized_color、whitened_color、color_allowed_mask。参考准备、Python 导入初始化单独计时，PNG/NPZ 保存时间不冒充算法时间。

background 固定映射 `[0,1]`，gain 固定 `[0,2]`，不逐图拉伸。tone 前结果始终保留；`batch.json` 汇总批处理。图像、缓存、实验输出与本地 Python 环境被 Git 忽略，不能随源码上传个人文件。

已完成的 9 项测试覆盖：已知反射率、80% 灰标题、淡细线、小点；多帧参考与漂移告警；黑参考/NaN/尺寸错误；增益触顶保护；小 ROI 和原分辨率；soft 的笔画和彩色保护；参数和互斥路径；RGB/BGR 与可重复性；CLI 批处理、缓存、元数据冲突和禁止覆盖。

实拍时建议同时核对淡铅笔字、灰色标题和细线。白参考过曝会导致高光裁限，请在实际机位和照明条件下重新校准。

## 0.20 应用集成

构建应用会运行 `build_runtime.sh`，需要本地环境中的 `requirements-build.txt`。应用运行不依赖用户安装Python或项目文件夹。新算法与旧光照补偿/增强互斥，按当前拍摄设置输出灰度。强度0%关闭tone，保守/强净白均可设置0–100%。

reference在原始相机坐标中校正，之后再执行原有旋转、裁切与透视；使用单张白参考（单帧允许条件），保存相机ID、尺寸、可读取的画面设置和覆盖矩形，独立于旧A4校准。不会自动使用此前带过曝告警的实验参考。自动识别白纸时仅取内部安全矩形，之后的文件选区须完全落在校准覆盖范围；建议用手动框选明确范围。

estimated在纸内裁切后、纠偏/A4补边前运行。自由圈选对圈外采用最近的圈内像素延拓，仅用于背景估计，最终圈外仍填白。输出长宽遵循原有选框和A4锁定规则。原片先保存，失败不写伪装成功的增强图，并停止批量任务。

新增3项桥接测试：参考覆盖范围及范围外保持、圈外桌面排除、0%与强净白端点；加原有9项共12项通过。原生集成测试源在Tests/NativeIntegration.swift，可置于包含WhiteningRuntime的测试应用包中运行，验证实际Swift→打包Python→Swift调用、旋转裁切尺寸、自由圈选，以及相机设置变化拒绝。
