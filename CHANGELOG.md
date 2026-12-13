# Changelog

## [1.2.0] - 2026-12-13

- 新增 `dependencies.toml` 统一依赖清单与 `Dockerfile` 构建参数化（`PYTHON_IMAGE` / `MKVTOOLNIX_PKG` / `LIBUDFREAD_PKG` 等），并配置 `.github/dependabot.yml` 周期检查及全套 Node 24 原生 GitHub Actions 升级
- 新增 `mkv_hub.toolchain` 工具链与能力协商层：集中处理 `mkvmerge` / `ffmpeg` / `makemkvcon` / `libudfread` 发现、`MKV_HUB_*` 路径环境变量覆写、`mkvmerge` 版本参数兼容适配及 `mkv-hub --check-deps` 依赖诊断入口
- 重构 `iso_reader` 为可扩展后端注册表（`IsoBackendProvider`）并支持 `MKV_HUB_UDFREAD_LIB` 覆写
- 统一 MakeMKV 默认配置与容器启动引导至 `mkv_hub.mux_core.makemkv --bootstrap`，消除 `entrypoint.sh` 配置漂移

## [1.1.2] - 2026-12-13

- 输出文件名输入框默认不再附带 `.mkv` 后缀，粘贴含或不含 `.mkv` 的文件名均自动规范化并正确输出 `.mkv`

## [1.1.1] - 2026-12-13

- 修复 Windows PowerShell 5.1 环境下挂载蓝光 `ISO` 时的语法兼容与静默执行问题

## [1.1.0] - 2026-12-13

- 新增蓝光 `ISO` 原盘完整支持：支持未加密蓝光 `ISO` 扫描识别、播放列表排序与切换、`mkvmerge -J` 轨道探测、外挂字幕匹配、`BDInfo` 导入及批量混流输出（Docker/Linux 内置 `libudfread0`，Windows/macOS 支持原生只读挂载，并附带纯 Python ISO9660/Joliet/Rock Ridge 回退）
- 修复工作台轨道表格“顺序”列按钮被裁切挤占的问题

## [1.0.0] - 2026-12-09

- 正式版基线发布：支持蓝光 `BDMV` / `MPLS` 原盘与视频批量混流、外挂字幕智能匹配与编码转换、字体依赖分析与挂载
- 支持 MKVToolNix 原样语言标签读写、`BDInfo` 轨道信息导入及 MakeMKV 配置与高强度口令加密密钥管理
- 提供深色桌面工作台（可拖拽分栏与折叠面板）及手机端自适应卡片式触控 WebUI，支持 `linux/amd64` 与 `linux/arm64` 多架构容器部署
