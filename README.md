# MarkToTeX（AI LaTeX 论文审校工作台）

MarkToTeX 是一款本地优先的 LaTeX 论文审校工作台。它将 PDF 批注定位到 LaTeX 源码，由 AI 生成修订，并支持差异审阅、重新编译和版本回滚。

## 功能截图

### 导入与管理论文工程

从 ZIP、文件夹或本机路径导入 LaTeX 工程，在工程库查看编译状态和待处理批注。

![MarkToTeX 工程库，展示分类、LaTeX 导入菜单和示例论文详情](assets/screenshots/01-project-library.png)

### PDF 批注与源码定位

在 PDF 中圈选文字并添加修改意见。右侧显示批注对应的 `.tex` 文件和行号，可补充全局要求并选择应用前预览 Diff。

![PDF 中的两处高亮批注，以及右侧对应的 LaTeX 源码位置和修改要求](assets/screenshots/02-pdf-annotations.png)

### 修订对比与版本回滚

应用示例补丁后，可在「批注与修改 → 已应用」中展开对应批次、查看修订说明和完整 Diff，或回滚该批次。

![示例补丁的红绿增删对比和右侧已应用批次详情](assets/screenshots/03-revision-diff.png)

## 核心工作流

1. **导入 LaTeX 工程**：支持上传 `.zip` 压缩包、选择本地文件夹上传、直接填本机目录路径导入（支持修改后一键回写），或一键创建内置多章节示例论文。
2. **编译为 PDF**：自动检测本机 `xelatex` / `pdflatex` / `lualatex` / `latexmk` / `tectonic` 并开启 `-synctex=1` 双向定位；若本机尚未安装 TeX 发行版，自动启用内置 PyMuPDF 学术预览引擎（同样支持精确行号映射），随时可在「设置 -> 编译引擎」中切换或指定 TeX `bin` 目录。
3. **PDF 文字批注与 SyncTeX 定位**：在 PDF 页面中选中文字，点击「添加修改意见」记录批注；后台通过 SyncTeX / 模糊匹配定位到对应 `.tex` 文件和行号。
4. **后台汇总发送给 AI 并自动重编译**：一键将所有待修改批注连同 `.tex` 上下文汇总发送给 OpenAI 兼容大模型（支持从本机 Paper Lantern 一键导入已保存的 AI 接口与加密密钥），支持「预览 Diff」或「直接应用并自动重新编译 PDF」，每次修改自动生成快照支持一键回滚。

## 启动方式

在工程目录中运行：

```bash
python server.py
```

也可以双击工程目录中的 `start.bat`。启动后在浏览器访问 `http://127.0.0.1:8090/`。
