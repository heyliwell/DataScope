<div align="center">

# DataScope

[![Release v0.4.0](https://img.shields.io/badge/release-v0.4.0-007f79)](https://github.com/heyliwell/DataScope/releases/tag/v0.4.0) [![Python 3.13](https://img.shields.io/badge/Python-3.13-245681)](#start) [![MIT License](https://img.shields.io/badge/license-MIT-445066)](LICENSE)

**图文数据质量审计与训练集、测试集重叠检测**

在本地检查图片和标签，逐条核对疑点，保留原件并导出可追溯的清洗副本。

**Windows · Python 3.13 · 中文桌面界面 · 可选离线 CLIP**

[快速启动](#start)　·　[体验两个案例](#examples)　·　[导入与导出](#io)　·　[图文语义](#clip)　·　[开发与测试](#dev)

</div>

![质量概览显示 200 行合成数据中的 8 行异常，按规则和图像大小汇总](docs/overview.png)

## 同一张图，换个尺寸还能认出来吗？

下图左侧是训练集第 21 行，右侧是测试集第 6 行。图片由 240 × 160 缩小到 156 × 104，文件内容已经改变，但图案几乎一致。若同一张图同时出现在训练和测试中，评估结果就可能偏高。

![训练集与测试集的缩放图片并排核对，指纹相差 0 位](docs/pair.png)

DataScope 先核对图片文件的 SHA-256 摘要，再用亮度指纹、宽高比和颜色差筛选近似图。你可以放大查看两侧图片、标签和源行号。**跨集比对只提供线索，是否调整数据划分由你决定。**

<a id="start"></a>
## 快速启动

下载并解压完整仓库，使用带 Tcl/Tk 的 64 位 Python 3.13。在包含 `pyproject.toml` 的目录打开 PowerShell，依次运行：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m datascope
```

首次安装依赖需要网络。以后双击 `Start-DataScope.cmd` 即可启动。请保留源码目录和 `demo` 的相对位置，使用上面的可编辑安装方式。基础检查、相似图比对和导出无需模型、GPU 或 API 密钥。

<a id="examples"></a>
## 体验两个案例

### 1　复核一份有问题的图文表

1. 打开「示例中心」，载入「综合修复练习」，在「质量分析」查看概览。默认检查范围下，200 行中有 8 行异常。
2. 点击「重复图片」，对照第 5、9 行。选择第 9 行，勾选「排除」，填入理由并保存。其余记录先保持待定。
3. 进入「导出中心」，核对预计保留 **199 行**，选择一个可写目录。打开 HTML 报告，核对排除理由和副本行数。

想检查漏报时，可在「数据画廊」筛选正常记录。修改编号、文字或替换图片后，系统生成新的检查版本。重启后可从「检查历史」恢复。

### 2　验证训练集和测试集的重叠

在「泄漏检测」点击「一键体验样例」。60 张训练图与 24 张测试图共形成 1,440 对。双击测试第 6 行可复现上面的对比图。

| 植入方式 | 测试集源行 | 训练集源行 |
| --- | --- | --- |
| 原图复制 | 2、21 | 5、54 |
| JPEG 重新压缩 | 4、11 | 10、32 |
| 缩小尺寸 | 6、16 | 21、40 |

这里的 25% 表示 24 张测试图中有 6 张待核对。它只描述这份[人为构造的样例](demo/leakage-truth.json)，不能用作真实数据集的检测准确率。大幅裁剪、旋转或复杂编辑都可能漏检。

<a id="io"></a>
## 导入与导出

| 手头的数据 | 操作 |
| --- | --- |
| 标准 Parquet | 直接导入。三列依次为字符串 `id`、`text`、`image_base64`，图片内容为 Base64 编码。 |
| CSV、JSONL 或其他列名的 Parquet | 从「导入向导」映射字段。示例 [labels.csv](demo/formats/labels.csv) 分别选择 `key`、`caption`、`photo`。相对图片路径应位于数据目录内。 |
| 按类别分目录的图片 | 选择包含类别子目录的根目录，例如 `images/apple/01.jpg`。支持 JPG、JPEG 和 PNG。 |

每份工作文件限 1～1,000 行、25 MiB，单图限 2 MiB、400 万像素。常规清洗导出包含 **Parquet 副本、JSON 审计清单、HTML 对比报告**。跨集检查可单独保存 HTML。源行号从 1 开始，即使编号重复也可分别处理。待定记录仍会保留，只有保存为排除的行才会移出副本。

<a id="clip"></a>
## 可选的图文语义检查

安装附加依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[semantic]"
New-Item -ItemType Directory -Force .runtime\clip
```

从 [Xenova / CLIP ViT-B/32](https://huggingface.co/Xenova/clip-vit-base-patch32) 获取 [tokenizer.json](https://huggingface.co/Xenova/clip-vit-base-patch32/blob/main/tokenizer.json)、[text_model_quantized.onnx](https://huggingface.co/Xenova/clip-vit-base-patch32/blob/main/onnx/text_model_quantized.onnx) 和 [vision_model_quantized.onnx](https://huggingface.co/Xenova/clip-vit-base-patch32/blob/main/onnx/vision_model_quantized.onnx)。三个文件直接放到 `.runtime/clip/` 下。已有本地模型时，也可在启动前设置环境变量 `DATASCOPE_CLIP_DIR` 指向包含这三个文件的目录。

重启后在「图文语义」载入错配练习。24 张苹果和汽车插画中，第 3、9、18、24 行调换了标签。CLIP 会将图片与当前表中已有的候选文字比较。最高分与原标签相差至少 0.02 时提供建议，缺失标签单独列出。**分数不是概率，采纳前请检查原图。** 至少需要两种有效英文标签，双语标签可写成「苹果 · apple」。模型不会补出候选集合以外的新类别。

<a id="dev"></a>
## 开发与测试

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe tests\run_isolated.py
```

Windows 桌面测试会打开临时窗口。未配置 CLIP 时，依赖模型的用例会跳过。只运行非桌面测试可用 `python -m pytest -m "not desktop"`，请使用虚拟环境解释器。

- [检测引擎](src/datascope/check_engine.py) 处理文本、图片和编号规则，可独立于 Tkinter 调用。
- [跨集检测](src/datascope/leakage.py) 与[相似度计算](src/datascope/similarity.py) 区分字节相同和视觉近似。
- [图文核对](src/datascope/semantics.py) 负责候选编码、排序和建议筛选。
- [导出服务](src/datascope/export_service.py) 负责清洗副本、清单和报告的成组发布。
- [样例生成器](tools/build_demo.py) 在本地绘制全部样例。运行会重新写入 `demo/` 下的同名文件。

## 数据与授权

本项目采用 [MIT 许可证](LICENSE)。分发软件或其主要部分时，请保留版权声明和许可声明。第三方依赖、模型和分词器适用各自的许可条款。

检查结果、原始快照、复核决定和日志保存在 `%LOCALAPPDATA%\DataScopePublic`。程序不会主动上传数据。请勿把私人数据放进 `demo/`，分享报告前检查文件名、图片、标签和人工理由。详见[资源来源与授权说明](docs/NOTICE.md)。
