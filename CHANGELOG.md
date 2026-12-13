# Changelog

## [1.1.1] - 2026-12-13

- 修复 Windows PowerShell 5.1 环境下挂载蓝光 `ISO` 时的语法兼容与静默执行问题

## [1.1.0] - 2026-12-13

- 新增蓝光 `ISO` 原盘完整支持：支持未加密蓝光 `ISO` 扫描识别、播放列表排序与切换、`mkvmerge -J` 轨道探测、外挂字幕匹配、`BDInfo` 导入及批量混流输出（Docker/Linux 内置 `libudfread0`，Windows/macOS 支持原生只读挂载，并附带纯 Python ISO9660/Joliet/Rock Ridge 回退）
- 修复工作台轨道表格“顺序”列按钮被裁切挤占的问题

## [1.0.0] - 2026-12-09

- 正式版基线发布：支持蓝光 `BDMV` / `MPLS` 原盘与视频批量混流、外挂字幕智能匹配与编码转换、字体依赖分析与挂载
- 支持 MKVToolNix 原样语言标签读写、`BDInfo` 轨道信息导入及 MakeMKV 配置与高强度口令加密密钥管理
- 提供深色桌面工作台（可拖拽分栏与折叠面板）及手机端自适应卡片式触控 WebUI，支持 `linux/amd64` 与 `linux/arm64` 多架构容器部署
