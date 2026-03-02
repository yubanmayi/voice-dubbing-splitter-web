# 配音自动拆分（Web + CLI）

把一段长配音自动识别成逐句文本，并导出为“一句一个音频文件”，文件名使用识别文本。

## 功能

- 语音识别：`faster-whisper`
- 自动按句拆分（句号/问号/感叹号等标点）
- 导出格式：`wav` / `mp3` / `flac`
- 文件名示例：`0001_大家好今天开始.wav`
- 自动导出：
  - `segments.json`
  - `segments.csv`
  - `transcript.txt`
  - `summary.txt`

## 目录说明

- `web_app.py`：浏览器前端入口（推荐）
- `split_voice.py`：命令行拆分脚本
- `install.bat`：一键安装依赖（首次）
- `start.bat`：一键启动前端（日常）
- `run_split.bat`：拖拽音频到 bat 直接命令行切分

## 环境要求

- Windows 10/11
- Python 3.10+（建议 3.11/3.12）
- 可联网（首次会下载依赖和 Whisper 模型）

## 给别人本地搭建教程（从 GitHub 克隆开始）

1. 克隆项目

```powershell
git clone https://github.com/yubanmayi/voice-dubbing-splitter-web.git
cd voice-dubbing-splitter-web
```

2. 首次安装（只需一次）

```powershell
install.bat
```

3. 启动浏览器前端

```powershell
start.bat
```

4. 在浏览器访问

```text
http://127.0.0.1:7860
```

如果 `7860` 被占用，脚本会自动切换到下一个可用端口，并在终端打印 URL。

## 局域网访问（同一 Wi-Fi/网段）

`start.bat` 会以 `0.0.0.0` 监听，其他设备可通过：

```text
http://你的局域网IP:端口
```

如果无法访问，检查：

- Windows 防火墙是否放行 `python.exe` 或对应端口
- 访问设备和你的电脑是否在同一局域网

## 命令行用法（可选）

```powershell
python split_voice.py ^
  --input "D:\你的长配音.mp3" ^
  --output-dir "D:\配音拆分结果" ^
  --model medium ^
  --language zh ^
  --format wav ^
  --sample-rate 24000 ^
  --padding 0.05 ^
  --min-segment-seconds 0.35
```

常用参数：

- `--model`：`small / medium / large-v3`
- `--language`：`zh` / `en` / `ja` / `auto`
- `--no-vad`：关闭 VAD
- `--dry-run`：仅识别并导出元数据，不切音频

## 输出目录

- CLI 默认输出：`./output/<输入文件名>/`
- Web 默认输出：`./web_output/`

## 常见问题

1. 为什么首次启动比较慢？

首次会下载模型和依赖，后续会快很多。

2. 为什么启动时显示在安装依赖？

说明你还没完成首次安装。先跑一次 `install.bat`，之后只用 `start.bat`。
