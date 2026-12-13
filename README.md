# mkv-hub

批量 MKV 混流与字幕匹配工具。

## 功能概览

- 文件夹与拖拽批量导入，支持 BDMV/MPLS 与未加密蓝光 ISO 原盘检索、播放列表切换与剧集自动分组匹配
- 字幕编码、语言、双语（`双语优先`）与字体依赖识别
- 混流前轨道预览与手动覆盖（默认开启 `保留原音轨` 与 `保留原字幕`，`挂载字体` 默认关闭按需开启，支持默认轨、强制轨、语言、轨道名与轨道顺序调整）
- BDInfo 轨道信息解析与 MakeMKV 配置/授权码管理
- 批量混流队列、重名处理与可选 Web 访问密码

## 运行要求

- Python 3.12+
- `mkvmerge`（MKVToolNix，需在 `PATH` 中或在设置中指定路径）
- 桌面端依赖：`pywebview`

## 运行方式

安装依赖并启动桌面端：

```bash
pip install -e ".[desktop]"
mkv-hub
```

或以网页模式启动：

```bash
python -m mkv_hub.ui_app.main --web
```

## Docker

```bash
docker run -d \
  --name mkv-hub \
  -p 8080:8080 \
  -v ./config:/config \
  -v ./media:/media \
  -v ./output:/output \
  -e TZ=Asia/Shanghai \
  bbplin/mkv-hub:latest
```

或使用 `docker compose`：

```bash
docker compose up -d
```

- 端口：`8080`
- 目录映射：
  - `/config`：应用配置与 MakeMKV 配置（自动初始化 `nocore.mmcp.xml` 与 `settings.conf`）
  - `/media`：固定检索目录（挂载 BDMV/ISO 原盘、剧集或视频片源）
  - `/output`：固定输出目录（混流产物输出目录）
- 可选环境变量：
  - `APP_PASSWORD`：Web 访问密码（未设置时首次访问可跳过密码设置）
  - `MAKEMKV_KEY`：启动时写入 `/config/settings.conf` 的 MakeMKV Key
  - `PUID` / `PGID`：容器进程运行 UID/GID

## 依赖管理与升级

- 外部依赖与基础镜像清单集中维护在 `dependencies.toml`，`Dockerfile` 通过 `--build-arg` 参数化构建（如 `PYTHON_IMAGE`、`MKVTOOLNIX_PKG`、`LIBUDFREAD_PKG`、`EXTRA_APT_PACKAGES`），可按需在 `docker build` 或 GitHub Actions `Docker Publish` 手动触发时覆写升级
- 可运行 `mkv-hub --check-deps` 输出当前环境外部依赖版本、能力协商与 ISO 读取后端诊断 JSON
- 运行时外部依赖路径支持环境变量覆写：`MKV_HUB_MKVMERGE_PATH`、`MKV_HUB_FFMPEG_PATH`、`MKV_HUB_UDFREAD_LIB`、`MKV_HUB_MAKEMKVCON_PATH`

## 测试与检查

```bash
python -m compileall src tests
PYTHONPATH=src python -m unittest discover -s tests -v
```

本地一键检查：

```bash
python scripts/check.py
```

或使用 PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
```
