# Local OCR

Windows 10 / 11 x64 的简体中文本地 OCR、截图和翻译工具。目标工作流：全局快捷键 → 框选/截图 → 离线识别 → 编辑、复制或翻译。普通截图、结构化报告、复杂图文分别使用通用 OCR、PP-StructureV3、PaddleOCR-VL。OCR 不依赖云端，翻译可离线或显式选择联网服务。

**当前版本：0.7.6 预发布。** 离线及联网翻译保留识别到的数学公式，纯公式跳过翻译。结果与限制见 [版本记录](CHANGELOG.md)。

- [REQUIREMENTS.md](REQUIREMENTS.md)：产品需求和验收口径。
- [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md)：技术选型、架构、目录、分阶段测试。
- [AGENTS.md](AGENTS.md)：维护约束与交接规则。

## 下载安装

在 [v0.7.6 发布页](https://github.com/scorpion19961007/LocalOCR/releases/tag/v0.7.6) 下载 `LocalOCR-0.7.6-Windows-x64.zip`，解压后运行其中的 `LocalOCR-0.7.6-Windows-x64-Setup.exe`。同页提供 ZIP 的 SHA-256 校验文件，压缩包内附 EXE 的校验值和第三方许可说明。安装程序未签名；OCR 和离线翻译模型不内置，可在软件内按需下载。

## 从源码运行

在 Windows x64 上安装并使用 CPython 3.12 x64。在仓库根目录打开 PowerShell，先建立独立的 UI 和 OCR CPU 环境：

```powershell
py -3.12 -m venv work\ui
.\work\ui\Scripts\python.exe -m pip install --require-hashes -r requirements/ui.lock.txt
py -3.12 -m venv work\ocr-cpu
.\work\ocr-cpu\Scripts\python.exe -m pip install --require-hashes -r requirements/ocr-cpu.lock.txt
.\work\ui\Scripts\python.exe main.py --show
```

在「模型管理」下载或导入使用的 OCR 模型，再用「区域截图」框选。「模型管理」默认使用项目内的缓存，模型权重不随源码附带。NVIDIA GPU 用户可单独建立 `work\ocr-gpu`，用其 Python 安装 `requirements/ocr-gpu.lock.txt`，再在界面选择 NVIDIA GPU；不要将 CPU 和 GPU wheel 混在一个环境。仓库运行时使用 Qt 默认图标；如需自行打包，请先在 `resources/LocalOCR.ico` 放入有权使用的 ICO。

## 测试

部分集成测试需要预先下载的模型和样图，或真实 Windows 托盘。测试所需额外条件见脚本。

```powershell
.\work\ui\Scripts\python.exe main.py --show
.\work\ui\Scripts\python.exe -m tests.test_desktop
.\work\ui\Scripts\python.exe -m tests.test_capture
.\work\ui\Scripts\python.exe -m tests.test_ocr_app
.\work\ui\Scripts\python.exe -m tests.test_translation
.\work\ui\Scripts\python.exe -m tests.test_history
.\work\ui\Scripts\python.exe -m tests.test_documents
.\work\ui\Scripts\python.exe -m tests.test_review
.\work\ui\Scripts\python.exe -m tests.test_auto_copy
.\work\ui\Scripts\python.exe -m tests.test_silent_capture
.\work\ui\Scripts\python.exe -m tests.test_glossary
```

UI 默认使用 Windows 本地应用数据目录保存设置；开发测试可追加 `--settings work\dev-settings.json` 使用独立配置。窗口关闭后驻托盘；在托盘菜单选择「退出软件」才结束应用。若系统没有托盘，关闭窗口会退出。模型下拉框只切换选择，不自动重跑旧图片；可点击「识别当前图片」重跑。

截图默认按键：保持 `Ctrl+Alt+Shift`，再按 `F7` 区域、`F10` 全屏、`F11` 剪贴板图片、`F6` 呼出或 `F9` 截图并离线翻译。在「设置」点击相应输入框后可单按 F1–F11（如 F4）或按组合键；单按 Delete 或 Backspace 清空绑定。冲突时保留之前的配置。框选拖出有效区域后松手立即提交，默认自动识别，不按 Enter；需要先调整时，可勾选手动确认。确认的图片只保留在会话内存里。

- 默认截图确认或选取图片后自动识别，成功复制原文。新结果替换上一批；一次选中的多图或 PDF 页仍属于同一批。可在设置关闭自动识别或复制，也可选择保留表格格式。Esc 在识别时取消而不改原文和剪贴板，正在编辑的新文本不会被旧任务覆盖。
- 选择 NVIDIA GPU、CPU 或自动。自动优先本地 GPU，普通 OCR／Structure 的 GPU 后端异常可明确回退一次；VL 不自动落到 CPU。只保留当前一个 OCR worker。自动与手动指向同一实际设备时复用现有 worker；真正更换模型或设备仍需初始化，后台预加载可在设置关闭。正在框选时，如果模型已经加载而预热尚未开始，优先识别用户截图。
- 模型默认空闲 10 分钟才释放（托盘期间相同）；「设置 → 空闲后释放识别模型」可选 2 分钟、30 分钟或保持到手动释放／退出。保留更久会持续占用当前模型的内存或显存。重新打开主界面时，已释放的模型可开始后台加载。识别状态分别显示总时间和推理时间；总时间含实际识别任务内的初始化等待，不含截图框选和后续翻译。
- 模型管理支持自定义本地缓存、查看固定版本/大小、校验、明确确认后的官方固定版本下载/修复与删除。不会自动换成上游最新版本；版本升级需先更新并验证项目锁定清单。不向模型站点发送截图或文字。

## 静默识别和工程专业词库

- 勾选「设置 → 截图静默识别」，区域、全屏和「截图并离线翻译」在有系统托盘时不弹出主界面；仍按现有设置保存历史或复制结果。可用托盘「显示主界面」查看结果、检查失败原因或取消任务。手动导入、重新识别和 PDF 操作仍显示主界面。选择复制译文或双语时，仍需实际生成译文。
- 「设置 → 工程专业词库」每行填 `OCR 误读 | 标准词 | 简中译法`，首尾至少填一项。「填入常用术语」可从内置示例开始；词库默认空白，本机保存。普通 OCR 的匹配条目可校正或规范化，不做模糊猜词。「恢复原文」可看到未校正结果。结构化表格、公式不改写。
- 词库译法只用于离线英译简中，不随联网请求发送。翻译仍使用完整句子；如果模型没有完整保留术语位置，本次会回到普通离线译文并在状态栏提示。专业内容请核对原文、数字和单位。

## 翻译

- 默认使用本地 MarianMT 中英互译。选择「自动检测」后，中文原文→英文，英文原文→简体中文；同一段混排以主要语言决定方向，状态栏显示方向，也可手动指定原文语言。全文 `Ctrl+Enter`，也可按「翻译选中」。「设置 → 原文更新后自动离线翻译」新安装默认开启，停输入约 550 ms 才提交；旧译文不能覆盖新文本。
- 遇到 OCR 标注的公式块或可识别的 LaTeX（如 `$...$`、`$$...$$`、`\[...\]`），纯公式跳过翻译，文字与公式混排只提交文字；译文中公式代码原样保留。选择内容若只覆盖公式的一部分，也不会拿该部分翻译。界面仍显示 LaTeX 源码，不做数学排版。
- 联网翻译需在「联网设置」配置 OpenAI 兼容接口、模型名、密钥并勾选手动发送。公网仅 HTTPS，HTTP 仅用于本机数字回环地址；密钥按接口保存在 Windows 凭据管理器。截图并翻译、自动翻译永远使用离线模型。公网服务未在此阶段实测。
- 离线翻译需要独立环境：运行 `py -3.12 -m venv work\translate`，再运行 `.\work\translate\Scripts\python.exe -m pip install --require-hashes -r requirements/translation.lock.txt`。模型可在界面下载，或在仓库根目录运行 `.\work\translate\Scripts\python.exe -m app.translation.assets --download`。英译中使用 [OPUS-MT](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh) 的 [固定 CT2 int8 转换](https://huggingface.co/Zoowr/opus-mt-en-zh-ct2-int8/tree/ab1bacf09e2b2666025328d0dbf109503df2cf95)，由 `requirements/translation-model.json` 校验。
- 如果快捷键被占用，可换键，或直接用托盘菜单「截图并离线翻译」。
- 中译英使用 [Helsinki-NLP OPUS-MT zh-en](https://huggingface.co/Helsinki-NLP/opus-mt-zh-en) 的 [固定 CT2 转换](https://huggingface.co/crash-sv/scribe-translate-ct2/tree/366ea5f4bd2bc417a7430006408a0c6cd72a9f91/opus-mt-zh-en-ct2)，清单见 `requirements/translation-model-zh-en.json`；可在「准备离线翻译模型」选方向，或在项目根目录执行 `python -m app.translation.assets --direction zh-en --download` 下载到开发缓存。

## 历史、扫描 PDF 与导出

- 「历史」或托盘「识别历史」可搜索、重开、删除和清空。默认把成功 OCR 的文字、设备、时间和可用表格保存在配置旁的 SQLite；只有与同一原文快照匹配的完整译文才附入该记录。不保存原图。关闭设置中的本地历史会停止新增，已有记录需在历史窗口明确清除。
- 「扫描 PDF」使用当前 OCR 模型逐页识别，可一次选 1–10 份；单份最多 256 MiB、单批最多 200 页。表格文档建议选择 PP-StructureV3。Esc 或某页解析/推理失败会放弃本批，原编辑区和历史保留；失败提示包含文件和页码。此流程是扫描 OCR，不提取 PDF 的可选文字层，不保留栅格缓存。
- 「导出」支持 TXT、DOCX、XLSX，导出当前原文和译文。尚与 OCR 快照匹配时，DOCX/XLSX 另包含可用结构表格；手动改过原文后不混用旧表格。Excel 单元格使用字面文本而不是公式。写入失败不会替换同名旧文件。可在「设置」将自动复制改为原文、译文、双语或关闭。
- 原文的「文本工具」可查找/替换、调整字号、切换换行、整理空白、做简繁和 ASCII 全半角转换；红色只标实际提供的低置信度文字。结果可置顶；可选的扫描增强会尝试轻度纠偏、降噪和增强对比度，不改原图，默认关闭。

可用 PaddleOCR 官方教程的真实样图复测（先提供样图及已下载的模型缓存，测试脚本阻断 Python 网络连接）：

```powershell
.\work\ocr-gpu\Scripts\python.exe tests\ocr_probe.py ocr gpu work\samples\general_ocr_002.png work\bench\verify-ocr-gpu --cache work\model-cache --offline
.\work\ocr-cpu\Scripts\python.exe tests\ocr_probe.py structure cpu work\samples\table_recognition.jpg work\bench\verify-table-cpu --cache work\model-cache --offline --runs 1 --no-mkldnn
```

## 技术可行性（2026-12-06）

| 能力 | 上游版本与本项目路线 | 当前证据 |
|---|---|---|
| 常规 OCR | PaddleOCR **3.8.0**；本阶段实测 **PP-OCRv6_medium**，tiny 暂未对比；支持语言随权重版本 | [PyPI 发行包](https://pypi.org/project/paddleocr/3.8.0/) · [通用 OCR 文档](https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/OCR.html) |
| 表格与版面 | **PP-StructureV3** 是管线名，不单独发 pip 版本；随 PaddleOCR 3.8.0 使用 doc-parser 扩展 | [PP-StructureV3 官方教程](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/PP-StructureV3.html) |
| 复杂文档 | **PaddleOCR-VL-1.8-0.9B + PP-DocLayoutV4**，用 Windows 原生完整管线，未使用服务端 VLM | [发布说明](https://www.paddleocr.ai/main/en/update/update.html#paddleocr-380) · [SM120 教程](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/PaddleOCR-VL-NVIDIA-Blackwell.html) |
| GPU 推理 | **PaddlePaddle GPU 3.4.0 / 官方 cu129 / Windows x64**；CPU 对照使用独立的官方 CPU 3.4.0 环境 | [框架发布说明](https://github.com/PaddlePaddle/Paddle/releases/tag/v3.4.0) · [cu129 Windows wheel](https://www.paddlepaddle.org.cn/packages/stable/cu129/paddlepaddle-gpu/) · [CPU wheel](https://www.paddlepaddle.org.cn/packages/stable/cpu/paddlepaddle/) |

**RTX 5080 执行链路：**开发机通过实际 CUDA 内核执行与结果读回，并用 cu129 wheel 完成 OCR 推理。验证范围见 [版本记录](CHANGELOG.md)。

**本阶段验证基线：**复用本机 **CPython 3.12.14 x64**，只在本项目内建隔离环境。原需求中的 3.11 未在本机安装，不计为已验证。本阶段没有启用 Docker/WSL2 或远程推理。

## 运行与数据原则

主界面只负责交互，重型推理由可回收的独立进程执行；默认不启动时加载模型，最多常驻一个 OCR 管线。支持明确显示实际设备、冷/热启动及错误原因。模型与 EXE 分离，应用不要求日常操作提权。OCR 验收以断网且使用真实样本为准，资料不上传；仅启用并授权联网翻译时，才发送选中或全文的文字。所有耗时和准确率指标均为待测目标。
