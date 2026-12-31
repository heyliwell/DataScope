# 资源来源与授权说明

## 仓库内的素材

- 演示数据、封面图和分类插画由 [build_demo.py](../tools/build_demo.py) 以几何绘制、JPEG 编码、重采样和可复现的随机取样生成。没有从第三方照片数据集抽取图片。
- 界面截图来自本程序运行合成样例时的窗口。预设异常和匹配关系仅供功能验证。
- 源码和文档的整理使用了 AI 辅助。本项目采用 [MIT 许可证](../LICENSE)。第三方资源的许可条款独立适用。

## 外部依赖

依赖由用户安装，第三方库和模型权重不随本仓库分发。使用或打包时请分别查阅上游项目的许可和署名条款。

| 组件 | 上游项目 |
| --- | --- |
| 运行环境 | [Python](https://www.python.org/)、[Tcl/Tk](https://www.tcl-lang.org/)、[SQLite](https://sqlite.org/) |
| 表格与图片 | [Apache Arrow](https://arrow.apache.org/)、[Pillow](https://python-pillow.org/) |
| 语义检查 | [ONNX Runtime](https://onnxruntime.ai/)、[Tokenizers](https://github.com/huggingface/tokenizers)、[NumPy](https://numpy.org/) |
| 可选权重与分词器 | [Xenova 转换版](https://huggingface.co/Xenova/clip-vit-base-patch32)、[OpenAI CLIP](https://github.com/openai/CLIP) |
| 构建与测试 | [setuptools](https://setuptools.pypa.io/)、[pytest](https://pytest.org/)、[coverage.py](https://coverage.readthedocs.io/) |

## 使用自己的数据

只处理获准使用的数据。本地工作区包含输入副本，卸载 Python 包不会清除它。请在关闭软件后按自己的保留策略处理工作区。提交问题时优先使用内置样例复现，避免上传个人数据、日志、绝对路径和模型文件。
