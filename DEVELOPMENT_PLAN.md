# Local OCR 开发计划

第 1–3 阶段完成环境与 OCR、单屏截图和独立识别进程；第 4 阶段接入离线英译简中与可选联网；第 5 阶段完成本地历史、扫描 PDF、导出和校对。多屏尚未实机验收，干净系统和正式分发仍待验证；公开验证范围见 [版本记录](CHANGELOG.md)。开发机的详细证据保存在本地 `PROGRESS.md`，不随仓库上传。

## 技术选型与版本

| 组件 | 首测版本与范围 | 决策依据 |
|---|---|---|
| Python | **CPython 3.12.14 x64** 为第 1 阶段验证基线；**3.11 x64** 有 wheel 但未实测 | 本机已有 3.12.14，关键 wheel 同时覆盖 3.11/3.12；不使用 PATH 默认 3.14，也不改变全局 Python |
| GUI | **PySide6-Essentials 6.12.1**，Qt Widgets / Qt Network；同版本绑定依赖随解析锁定 | 先用 Essentials，不引入 Qt WebEngine/Addons；[Qt 6.12 官方仍支持 Windows 10](https://doc.qt.io/qt-6/supported-platforms.html#windows)，也是最后一条支持 Windows 10 的 Qt 主版本系列；发布基线拟测 Win10 22H2 x64 与 Win11 x64 |
| OCR/PaddleX | **paddleocr==3.8.0、paddlex==3.8.0**；常规 OCR 最小依赖，接结构或 VL 时使用 **paddleocr[doc-parser]==3.8.0**；不装 all | OCR wheel 元数据要求 PaddleX ≥3.8.0 且 <3.9.0；同一套 API，分别固定实际管线的模型目录和版本 |
| Paddle CPU | **paddlepaddle==3.4.0**，官方 stable/cpu | CPU 产品路径及 GPU 对照；不同 worker 环境，不与 GPU wheel 混装 |
| Paddle GPU | **paddlepaddle-gpu==3.4.0**，官方 stable/cu129，Windows x64 | SM120 首选 CUDA 12.9 发布包；[Windows 安装页](https://www.paddlepaddle.org.cn/documentation/docs/zh/install/pip/windows-pip.html)示例为 3.3.0，[SM120 教程](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/PaddleOCR-VL-NVIDIA-Blackwell.html)示例为 3.2.1；首测 3.4.0 的依据是正式发行及 wheel 索引。若失败，先定位再报备使用 3.3.1 或 SM120 教程示例版本 3.2.1 做独立对照。首测不引入 TensorRT、HPI 或 Linux 专有加速服务 |
| 文字转换 | Unicode 标准库 + **OpenCC 1.4.2** 候选（简繁） | 全半角按字符映射，避免 NFKC 无意改写工程符号；简繁启用后锁词典与配置 |
| 截图、热键和数据 | Qt / 原生 Win32；SQLite、JSON、logging 标准库 | 无全局 hook、额外数据库服务或截图依赖；图像处理优先复用 OCR 依赖 |
| 翻译 | 首测 [MarianMT 英→中权重](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh)，**CTranslate2 4.9.2 + SentencePiece 0.2.3** CPU 运行；联网先用 Qt Network + OpenAI Compatible（不额外装 SDK） | [CTranslate2 模型转换指南](https://opennmt.net/CTranslate2/guides/transformers.html)；权重、转换工具链在独立工作环境跑，Torch/Transformers 不进入桌面运行时。语言识别先验证可用的语言范围与置信度，不用简单字符规则冒充通用检测；不足时再锁定轻量模型。[NLLB-200 示例权重](https://huggingface.co/facebook/nllb-200-distilled-600M)有非商业与应用限制，作为待审查候选，不随产品分发 |
| PDF / 文件导出 | 先验证复用 PaddleX 已解析的 PDF 后端；Excel **openpyxl 3.1.5**、Word **python-docx 1.2.0** 为 P1 候选，TXT 用标准库 | 已有稳定版本元数据不代表与 PaddleX 的全依赖已验证；先检查已有 DOCX 输出能否满足需求，无需重复实现 |
| 发布 | **PyInstaller 6.22.3** onedir + **Inno Setup 6.7.4** 候选 | 主程序一个入口 EXE，CPU worker 与可选 GPU worker 安装组件隔离；模型独立下载/导入。打包前验证 Qt/Paddle 及 NVIDIA DLL、许可证与模型再分发条件 |

上述版本是**首测精确候选**，不是全量锁文件。阶段 0 记录官方索引、实际 wheel 完整名称、哈希和解析的完整闭包；按 UI/CPU/GPU 分开。各模型还须记录发布名、文件列表、权重来源/快照、完整性、启用子模块、语言和最低环境。模型更新做可回滚的独立版本，不自动追随 latest。首次不装未用依赖。

## 架构和运行边界

1. **UI 与 Windows 集成。** 主窗口、托盘、设置与遮罩只管交互；Qt 编辑器、拖拽、剪贴板；RegisterHotKey 注册并热替换全局命令，Esc 用局部动作。单实例用 Qt 本地 IPC，用户级启动项由设置控制。截图先按屏抓帧再上遮罩；按各屏物理原点、矩形与 DPR 映射选区和合成，不用一个全局缩放比。窗口截图先验证对选定 HWND 的原生捕获语义、遮挡与最小化行为；不偷偷切成桌面裁剪。若 Qt/轻量 Win32 路径不足，再评估 [Windows Graphics Capture](https://learn.microsoft.com/en-us/uwp/api/windows.graphics.capture)，先呈报扩展影响；参考 [Qt 高 DPI 文档](https://doc.qt.io/qt-6/highdpi.html)。
2. **任务调度。** Qt 事件循环用 QProcess 管控唯一的 OCR 子进程，识别队列有限且顺序执行；PDF 批量后续接入。UTF-8 JSON Lines 传状态与响应，图像是请求头后附加有长度上限的 BGR 像素，不写临时截图文件。将每页结果关联到任务 ID，保留设备、状态、耗时、原文与可用表格。取消先使任务无效并结束独立 worker，晚到消息不进入界面或剪贴板。超时、崩溃或缺权重可报错并再次启动。预加载可选；空闲、取消或切换时结束 worker，不依赖 Python GC 释放资源。
3. **OCR。** 三个适配器用同一任务/结果结构，要求无网且可从固定本地路径启动；GPU worker 配独立运行目录。自动模式只在本机自检通过时选 GPU；在运行时故障且目标 CPU 模型已验证时显式回退一次，失败如实呈现。手动 GPU 请求不改设备。标准 OCR 比较 medium/tiny 的质量与速度；Structure 只开需要的子管线；VL 按页且单任务，验证排版与误补写，不在主 UI 设备上并发多个 OCR 模型。
4. **翻译、剪贴板和提交。** 翻译请求携带 OCR 文本快照/编辑版本和目标语种；本地模型隔离为独立可选进程，联网请求用 Qt 非阻塞网络与超时/取消；防抖后再次检查授权和版本。三项副作用（UI、历史、剪贴板）只从有效、成功的阶段结果提交；取消翻译不倒退此前有效 OCR。选区与全文分开；原文文本、可编辑文本、译文与结构数据独立保存。优先输出可验证的 text/plain 和表格 text/html/TSV，避免导出公式和不可预期的 HTML。
5. **模型与本地数据。** 模型 manifest 按引擎管理，下载/校验/原子启用，损坏可重下；模型源如无上游哈希，固定可信发布快照并记录本地校验值，不能将其冒充签名验证。运行用户目录用 Qt 标准路径（例如 %LOCALAPPDATA%\LocalOCR 下分 settings、history、models、logs、temp）；SQLite 只作本地存储，日志轮转，临时图用后删除，启动清理本应用旧任务文件。凭据只用 Windows Credential Manager。规划不引入常驻 HTTP、外部进程管理器或第三方插件系统。

## 目标目录（按阶段创建）

    LocalOCR/
    ├── README.md / AGENTS.md / REQUIREMENTS.md / DEVELOPMENT_PLAN.md / PROGRESS.md
    ├── main.py                    # 桌面入口
    ├── app/
    │   ├── ui/                    # 主窗口、设置界面、编辑器、主题
    │   ├── capture/               # 截图、遮罩、坐标、导入
    │   ├── hotkeys.py / system.py # Windows 快捷键、托盘、自启及单实例
    │   ├── workers/               # 任务状态、QProcess 协议和独立入口
    │   ├── ocr/                   # 通用、structure、VL 适配器
    │   ├── model_manager/         # 模型清单、下载、存储和设备能力
    │   ├── translator/           # local、API、语言检测
    │   ├── clipboard.py          # 读取图片及提交文本/表格
    │   ├── settings.py / history.py
    │   └── exporter/              # 后加：PDF/文档数据与导出
    ├── resources/                 # 图标与必要资源
    ├── requirements/              # ui、ocr-cpu、ocr-gpu；按需补充可选锁
    ├── tests/                     # 自动测试及许可清楚的样本/真值清单
    └── packaging/                 # onedir 配置、安装脚本、许可声明

## 阶段与通过条件

| 阶段 | 模块与产出 | 每阶段真实验证门槛 |
|---|---|---|
| **0 技术验证**（待指令） | 隔离创建 UI/CPU/GPU 环境，分开确认普通、Structure、VL 安装与权重；优先排除 SM120 风险，不做产品功能 | pip check、导入、GPU 设备/分配、Paddle run_check、显式 GPU 算子及 CPU 对照；逐个用真实本地样本做完整管线，并断网重跑。记录 DLL 来源/实际后端、峰值显存、输出准确率及每模型设备支持。验证最小 Qt 窗口和冻结包原型的动态库可加载。关键路径失败先解释，不进入 1 |
| **1 桌面骨架** | UI-01/SYS-01/DATA-01 的双栏、主题、托盘、设置与单实例；空状态真实标注 | 正常权限启动/退出、二次启动复用、主题即切/重启记忆、托盘关闭与退出区别、开机自启开关实际生效；不启动模型 |
| **2 截图与热键** | CAP-01/02、KEY-01、TASK-01 截图态；接通多屏、放大镜、区域调整、窗口/全屏、导入/剪贴板路径 | 真实显示器至少混合 100%/150%、负坐标跨屏、不同几何布局，与像素真值对照；测试键位冲突/即换、Esc、失败窗口、热插拔或换屏。不用单屏替代多屏；测响应 |
| **3 OCR 与设备** | 依次落地普通、PP-StructureV3、VL；OCR-01/02、EDIT-01 原始回退、TASK-01、CLIP-01；启用结果弹窗 | 逐引擎使用真图并验证离线；手动 CPU/GPU、自动回退、断网缺模型、坏权重/下载失败、预加载/切换/释放、OOM/worker 崩溃、相关阶段 Esc、连续追加、取消后剪贴板不变与 UI 不复弹；核证实际设备 |
| **4 翻译与编辑** | TR-01、完整 EDIT-01、TASK-01 翻译态、CLIP-01 译文与双语 | 真实离线译文及获授权的真实联网样本，测试选区/全文、源/目标语言、编辑与防抖、超时取消、返回乱序、凭据/日志和离线无网络访问。使用独立启用的供应商适配包；未通过的候选不冒充支持 |
| **5 存储与完善** | 5A（P0）：完成 DATA-01 历史并对齐全部 P0；5B（P1）：DOC-01、EXPORT-01、REVIEW-01 | 用真实识别会话测试 SQLite 的查询、关闭、删除、失败不入库和重启持久化。P1 用真实扫描 PDF/表格，对照阅读顺序、合并单元格、页错误、编辑显示和多格式打开结果；P1 未完成不阻塞 P0 发版 |
| **6 测试与发布** | Windows onedir + 用户级安装程序、报告、锁、使用说明 | 最低目标 Win10/Win11 干净机器（普通用户）验证 CPU 无开发环境可用；Win11 RTX 5080 验证 GPU 可选组件、重启、卸载、模型分离和断网。全量 P0 回归，记录 p50/p95、资源、准确率、取消/异常、安装体积；关键失败不发布 |
| **7 P2** | PLUS-01 每项独立实施 | 对照真实截图、词库/配置、实际更新与回滚分别验收 |

本轮授权范围仅为第 7 阶段的截图静默识别与工程专业词库。截图钉桌面、通用配置导入/导出和软件自动更新不在本轮。词库先采用可恢复的普通 OCR 精确规则和离线英译简中首选译法，不改结构化管线或联网协议。

阶段 0 的测量顺序：选有授权的真图并人工核对真值 → 框架 CPU/GPU 最小算子 → 普通中英/混排 → 表格/多栏 → VL 公式/复杂排版 → 离线再跑与冻结包。每个测试条件建议至少 30 次热态测量，冷态另计；记录屏幕尺寸、帧/页面大小、模型和进程内设备、驱动、延迟分项、真实输出、误差、异常归因及 WDDM 显存测量限制。质量以 CER 和结构/阅读顺序为基线，保留样本级证据再确认阈值。

### 第 6 阶段：候选包构建与复测

- 构建环境为 CPython 3.12.14 x64、UI 锁和 `requirements/packaging.lock.txt`。`packaging/build.py` 用 PyInstaller 6.22.3 生成 onedir，复用独立 CPU／离线翻译运行环境。`packaging/LocalOCR.iss` 通过 Inno Setup 6.7.4 生成当前用户安装包；不打包权重及 GPU 库，GPU 组件由用户明确同意后在安装目录单独准备。
- 本项目构建环境已备齐，从根目录执行（`work/tools/` 工具不随源码分发）：

  ```powershell
  .\work\pack\Scripts\python.exe .\packaging\build.py --pip .\work\tools\pip-25.3-py3-none-any.whl
  $payload = (Resolve-Path .\work\stage6\dist\LocalOCR).Path
  .\work\tools\inno\ISCC.exe "/DPayload=$payload" .\packaging\LocalOCR.iss
  .\work\pack\Scripts\python.exe .\packaging\smoke.py --wheelhouse .\work\stage6\wheelhouse
  ```

- Windows 开发机清理 PATH 的实测与一台未装开发依赖的 Win10/Win11 不是同一个验收项；正式发布仍核验干净系统、许可证分发清单、签名和全量性能/准确率基线。测试脚本拒绝覆盖已有用户安装。

### 若遇阻需确认的方案

- **Python：**优先 3.12.14 复用现状；若坚持 3.11，新增隔离解释器，不改系统默认。两者不当成运行等价，按门槛重跑。
- **VL 原生失败：**先区分 wheel/DLL、算子、显存和 PyInstaller 冻结问题。若原生完整管线仍无法达标，再提交可选官方 SM120 离线容器/WSL2 本地服务（仅回环、额外安装与资源开销、可能需要首次系统设置）或明确调整发布范围的方案，请用户选择。不要自行安装容器、换公共云、用其他模型冒充 VL，或把 CPU 成功写成 GPU 成功。
- **Windows 10 与可选能力：**干净机证据优先。Qt 或捕获 API 变更、最低系统版本提高、首版要求调整，均先提案后实施。
