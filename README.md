# mkv-hub

批量 MKV 混流与字幕匹配桌面工具。

## 功能概览

- 文件夹与拖拽批量导入，按剧集自动分组与匹配
- 字幕编码、语言、双语与字体依赖识别
- 混流前轨道预览与手动覆盖（默认轨、强制轨、语言、名称、字体、保留策略）
- 批量混流队列、重名处理与预设管理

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

服务端口 `8080`，容器目录 `/config`、`/media`、`/output`。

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
