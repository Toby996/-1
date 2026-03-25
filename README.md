# d_video

多平台桌面视频下载工具（PySide6）。

## 已实现能力
- 支持解析平台：Twitter(X) / Bilibili / Douyin / 直接 M3U8
- 可扩展 `parsers/` 解析器架构（新增平台仅需加 parser）
- 统一来源注册层：`app/core/source_registry.py`（来源识别、任务来源标注、解析器装配）
- M3U8 下载与 AES-128 解密（Python 分片下载 + 解密 + 合并）
- 任务管理：队列、并发限制、暂停/继续/取消、失败自动重试、去重
- 下载历史、完成任务操作（播放/打开位置/重新下载）
- 设置页：下载路径、默认清晰度、并发参数、重试参数、自动合并
- 剪贴板自动识别链接、批量链接解析、自动命名（作者_视频ID_清晰度）
- 日志输出：`logs/download.log`

## 目录结构
```text
app/
  core/        # 任务管理、配置、解析调度、数据模型
  parsers/     # 平台解析器
  executors/   # 下载执行器 (yt-dlp / m3u8)
  gui/pages/   # 首页 / 任务进度 / 设置
  utils/       # ffmpeg 相关
```

## 扩展新下载源
1. 在 `app/core/source_registry.py` 新增一个 `SourceSpec`（来源标识、域名规则、任务名前缀）。
2. 提供对应 parser（继承 `BaseParser` 或 `YtDlpParser`），并把 `parser_factory` 绑定到 `SourceSpec`。
3. 运行 `python -m pytest -q` 做回归验证。

## Codex Skill
- 仓库技能模板：`skills/video-downloader-maintenance/`
- 本机可用技能：`C:\Users\98789\.codex\skills\video-downloader-maintenance`

## 运行
```powershell
python -m pip install -r requirements.txt
python -m app.main
```

## 打包 EXE
```powershell
.\build_exe.ps1
```

打包脚本会自动尝试把 `ffmpeg/ffprobe` 一起打进单文件 EXE（若本机 PATH 可找到 ffmpeg）。

## 产物目录约定
- 根目录：`video_downloader.exe`（最终给用户使用）
- `artifacts/pyinstaller/`：PyInstaller 中间产物（build/dist/spec）
- `artifacts/selfcheck/`：本地自检下载文件
