# 剪映商品混剪 · Jianying Product Mix

把同一批商品实拍素材剪成多条竖屏口播视频。先在本地网页确认文案，再根据真实配音安排字幕和镜头。成片可以直接审看，剪映里则保留一个草稿，每条视频各有一条可编辑的时间线。

**Windows · 剪映专业版 · Python 3.11+ · FFmpeg**

[试跑文案审阅](#试跑文案审阅)　·　[批次配置](references/workflow.md)　·　[剪映草稿](references/native.md)　·　[技能入口](SKILL.md)

## 用 Codex 开始

将本仓库放到 `$CODEX_HOME/skills/jianying-product-mix`。未设置 `CODEX_HOME` 时，Windows 默认位置为 `%USERPROFILE%\.codex\skills\jianying-product-mix`。确认该目录下直接包含 `SKILL.md`。已安装同名技能时先保留原版本，避免覆盖本地修改。

在 Codex 中可以这样提出需求。

> 用 $jianying-product-mix 给这款双瓶礼盒做 5 条竖屏混剪。素材在 F:\产品素材\双瓶礼盒。活动以这次提供的清单为准。先给我看 5 条文案，确认后再剪到一个草稿的 5 条独立时间线里。

请按实际商品提供规格、可用素材和当次活动。一次只改片尾时，说明需要保留的版本、原音位置和新的引导语。

## 试跑文案审阅

这一段只用 Python 标准库。示例虚构了一个双瓶礼盒，用于检查四段式文案与单行字幕。命令在仓库根目录的 PowerShell 中执行，每次生成一个新的临时目录。

```powershell
$job = Join-Path $env:TEMP ("jianying-review-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $job | Out-Null
Copy-Item -LiteralPath .\examples\review\job.json -Destination $job
python -B -X utf8 .\scripts\mix.py review $job
```

打开输出的 `copy.html`，展开字幕预览。页面和命令行会显示同一个 16 位标识，方便确认具体版本。示例到此为止，不会生成音频、改写剪映项目或发布视频。

## 准备完整制作环境

在仓库根目录创建虚拟环境。提前把 `ffmpeg` 和 `ffprobe` 加入 PATH，确保 FFmpeg 支持 libass、loudnorm、libx264 和 AAC。在剪映中加载「字由简宋」，也可以在批次配置里指定已有字体的本地路径。

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -B -X utf8 .\scripts\mix.py doctor
```

- **配音**　`seed` 生成带停顿标点的文本工作稿，仍要在剪映里选择音色并执行朗读。也可以提供已有录音。
- **语音识别**　按需安装 `faster-whisper` 并指定本地模型目录，或选用 `openai-whisper`、兼容的 PyTorch 和本地 `.pt` 模型。若已有对齐好的 48 kHz WAV 和词级时间戳，可跳过识别。
- **画面与音乐**　`scan --thumbs` 提供抽帧预览，选镜和音效落点需要按实拍确认。音乐、音效和品牌素材由使用者核对适用范围。仓库附带本项目的无 Logo 饮酒警示角标，其他品类须在 `job.json` 中显式指定合适的透明 PNG。

## 从一个批次得到两种成品

| 阶段 | 命令 | 结果 |
| --- | --- | --- |
| 创建和送审 | `new`、`review`、`approve` | 按编号填写四段口播。只在确认原稿后登记对应标识 |
| 素材与录音 | `scan --thumbs`、`seed`、`voice` | 素材索引、朗读工作稿及录音匹配结果 |
| 对齐与选镜 | `captions`、`plan` | 按每句的起始帧填写 `shots`，生成统一字幕计划与 SRT |
| 交付 MP4 | `build --only 01`、`build`、`check` | 先做单条样片，再批量导出到 `exports/`。用 `review.html` 连听活动段或片尾 |
| 交付可编辑工程 | `draft`、`status` | 分轨保存镜头、口播、字幕、角标及已用配乐音效。单独检查首页登记 |

表中省略了批次目录参数。完整命令及字段见 [批次操作指南](references/workflow.md)。默认 `draft` 仅在批次内生成草稿。使用 `--install-root` 才会向指定的剪映草稿目录新增项目。安装后请在本机剪映核对兼容性，尤其是画面方向、字体和自由层级。

## 本项目的制作标准

| 项目 | 默认设置 |
| --- | --- |
| 画面 | 1080 × 1920，30 帧，单条 25 至 40 秒 |
| 口播 | 真人播客女，文案依次介绍产品、卖点、活动与引导 |
| 字幕 | 单行无标点，每屏至多 11 字。原稿标点只用于朗读 |
| 字体 | 字由简宋 10 号，白色，缩放 110%，X 0，Y −400 |
| 阴影 | 黑色，不透明度 90%，模糊 7%，距离 5，角度 −45° |
| 混音 | 口播优先，音乐随人声调整，母带目标约 −15.2 LUFS |
| 检查 | 核对成片时长、帧数、字幕显示、音频相关性与角标，人工复查实物和活动内容 |

## 文件与版本

每个批次使用一个独立目录，建议放在本仓库之外。保留原素材和录音。外部视频默认按路径引用，需复制进草稿时可配置 `"embed_videos": true`。已通过校验的成片可以断点续跑，换稿或改活动时另开版本。

仓库没有打包实拍视频、项目录音、剪映草稿、字体、音乐、语音模型或账号凭据。工具在本地处理素材，不会自动向抖音发布。

[文案与选镜](references/editorial.md) · [配音与改版](references/voice.md) · [混音与指定音效](references/audio.md) · [渲染与检查](references/render.md) · [多时间线工程](references/native.md)
