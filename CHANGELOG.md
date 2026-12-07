# 版本记录

## 0.7.6 · 预发布

- 纯公式跳过翻译；图文混排只翻译文字，保留 OCR 输出的 LaTeX。
- 支持离线中英互译、截图松手即识别、托盘静默识别、全局快捷键、历史、扫描 PDF 和导出。
- 原生 Windows 开发机上，三套 OCR 管线均有真实 CPU 与 RTX 5080 GPU 样本测试；复杂文档 CPU 测试仅覆盖小样本。0.7.6 使用 PaddleOCR-VL / GPU 识别混排图片，并用实际离线翻译模型验证公式原样保留。
- Windows x64 安装包作为 [Release 附件](https://github.com/scorpion19961007/LocalOCR/releases/tag/v0.7.6) 提供，未签名，不内置模型权重。干净系统和多屏尚未验收，不标为正式版。
