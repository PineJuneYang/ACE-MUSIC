# 泛音 Studio

基于 ACE-Step 1.5 的本地音乐工作台。前端使用原生 HTML、CSS 和 JavaScript，后端通过 FastAPI 调用 ACE-Step 推理代码。

支持文字和歌词创作、参考音频、重新编曲、片段重做、续写、裁剪，以及作品播放、收藏、归档、下载和删除。

## 启动

当前 Studio 使用 NVIDIA CUDA，默认加载 `acestep-v15-turbo` 和 `acestep-5Hz-lm-0.6B`。需要准备 ACE-Step Python 3.11–3.12 环境及 FFmpeg；底层模型的安装说明见 [ACE-Step 文档](acestep/README.md)。

Windows 下在项目根目录运行：

```bat
Start-ACE-Step.cmd
```

随后打开 <http://127.0.0.1:7860>。`Start-ACE-Step.cmd fast` 跳过语言模型加载；`Start-ACE-Step.cmd legacy` 启动原有 Gradio 界面。启动脚本优先使用 `.tools/ffmpeg`，也可以使用系统 `PATH` 中的 FFmpeg。

## 删除作品

在作品右侧的操作菜单选择“删除作品”，确认后移除作品记录和对应音频文件。收藏和归档中的作品同样可以删除。删除无法恢复；希望保留音频并暂时隐藏作品时，可使用“归档作品”。

排队或运行中的任务仍在使用某首作品作为源音频时，暂时无法删除它。取消排队任务或等待生成完成后可以再次删除。多个作品记录共用同一个音频文件时，删除最后一个记录才移除文件。

作品目录位于 `acestep/gradio_outputs/`，Studio 元数据位于其中的 `studio/catalog.json`。删除状态会持久保存，避免历史作品副本在重启后自动重新导入。

## 测试

在已安装项目依赖的 Python 环境中，从根目录运行：

```bash
python -m unittest discover -s studio -p "*_test.py" -v
```

测试使用临时音频和模拟模型，不加载 GPU 权重，也不修改用户作品。

## 目录

- `studio/server.py`：HTTP 接口和生成队列。
- `studio/catalog.py`：作品、任务和持久存储。
- `studio/engine.py`：模型加载及生成参数转换。
- `studio/web/`：创作界面、作品库和播放器。
- `acestep/`：ACE-Step 1.5 模型、推理及训练代码；其授权见 [LICENSE](acestep/LICENSE)。

模型权重、Python 环境、缓存、生成音频和本地凭据均通过 `.gitignore` 排除，不随源码提交。
