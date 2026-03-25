# Task List (Current Project)

## A. 项目目标任务
- [x] A1 下载 Twitter(X) 视频
- [x] A2 设计可扩展平台架构（未来支持更多平台）
- [x] A3 支持 M3U8 下载
- [x] A4 支持 M3U8 AES-128 解密
- [x] A5 提供下载任务管理
- [x] A6 保持可打包 Windows EXE

## B. 架构与模块任务
- [x] B1 新增 `parsers/` 平台解析模块
  - [x] `twitter_parser.py`
  - [x] `bilibili_parser.py`
  - [x] `douyin_parser.py`
  - [x] `m3u8_parser.py`
- [x] B2 新增核心层 `core/`（模型、配置、任务管理、解析调度）
- [x] B3 新增执行层 `executors/`（yt-dlp 与 m3u8 执行器）
- [x] B4 新增日志系统输出到 `logs/download.log`

## C. GUI 页面任务
- [x] C1 左侧导航 + 右侧内容区
- [x] C2 首页（链接输入/批量解析/视频卡片/清晰度选择/下载）
- [x] C3 任务进度页
  - [x] 进行中 TAB（暂停/继续/取消、全部开始/全部暂停）
  - [x] 已完成 TAB（播放、打开位置、重新下载）
- [x] C4 设置页
  - [x] 下载路径
  - [x] 默认清晰度
  - [x] 最大下载线程数
  - [x] 最大并行任务数
  - [x] 失败重试次数
  - [x] 自动合并音视频

## D. 下载逻辑任务
- [x] D1 断点续传（yt-dlp continuedl + m3u8 分片跳过已下载）
- [x] D2 自动重试（默认 3 次，可配置）
- [x] D3 下载队列与并发控制
- [x] D4 多线程分片下载（m3u8）
- [x] D5 重复任务防护（平台+视频ID+格式）

## E. 增强任务
- [x] E1 剪贴板链接自动识别
- [x] E2 自动命名（作者_视频ID_清晰度）
- [x] E3 批量下载（多链接输入）
- [x] E4 下载历史记录（`data/history.json`）

## F. 打包与交付任务
- [x] F1 PyInstaller 单文件 EXE
- [x] F2 尝试内置 `ffmpeg/ffprobe` 到 EXE（构建时自动检测 PATH）

## G. 本轮自检任务
- [x] G1 单元测试（pytest）
- [x] G2 GUI 启动检查（offscreen）
- [x] G3 核心流程自检（解析 + 加入任务）
- [x] G4 EXE 构建与启动检查