# 一个工作目录对应一个版本

在技能根目录打开 PowerShell，或把 `$mix` 换成解压后脚本的绝对路径。运行产生的缓存、音轨、指标和成片都放在本批目录。建议和源素材分开存放，避免源目录递归扫描到自己的输出。

## 环境

Windows 本地剪映专业版，Python 3.11 以上。仅送审可用标准库。完整流程需带 libass、loudnorm、libx264 的 FFmpeg 和 FFprobe 在 PATH，Python 包为 numpy、scipy、soundfile、pyloudnorm、Pillow。自行识别再按本机模型选 faster-whisper 或 openai-whisper。所有命令均不在线拉取模型。技能没有打包剪映、录音、歌曲、模型或商用字体。字体从剪映本机缓存的资源 7503750223118847271 查找，或在清单指定真实的字由简宋文件。

```powershell
$py = 'python'
$mix = (Resolve-Path 'scripts/mix.py').Path
$job = 'D:/混剪/本次产品_01'
& $py -B -X utf8 $mix doctor
& $py -B -X utf8 $mix new $job --name '本次产品_01' --product '用户提供的品名' --offer '用户确认的活动原话' --count 3 --source 'F:/本批素材'
```

请先激活安装了项目依赖的 Python 环境，或将 $py 改为该环境解释器的完整路径。`--source` 可重复。也可以直接在新目录编写 `job.json`。目录必须可持久保存，剪映草稿可能引用其中的竖屏副本。配置路径相对于 JOB 解析，建议使用绝对路径和正斜杠，命令行的路径则相对于当前目录。

## 清单字段

| 位置 | 含义 |
|---|---|
| name、product、offer | 新草稿名、完整品名、该批活动事实，必填。若活动未定，明确写未定，不假设优惠 |
| facts、terms | 用户核实的产品事实数组，以及切字幕、识别时需保护的品牌和规格短语数组 |
| offer_required、forbid | 可选。每条活动段必须包含的原文短语和全稿禁用短语数组，逐字检查。金额、同义词及数量逻辑仍要人工核对 |
| voice_name、cta | 该批音色和结尾原文。新建时填入项目默认值，按当次需求修改 |
| sources、font、watermark | 供扫描的素材文件或目录列表、可选字体文件和透明 PNG。其他品牌显式指定对应角标 |
| items | 有序数组，顺序就是时间线顺序。id 用唯一的数字字符串，可以跳号。title 是简短的文件名，避免 Windows 保留字符 |
| items[].blocks | 四个带标点的口播字符串，依次为开头连产品介绍、卖点、活动、引导。不要把标题、投放人群、时间码写进正文 |
| items[].recording | 指定原始配音文件时使用。调用 voice 自动匹配目录时可省略 |
| items[].voice、asr | 已有最终录音和词级时间戳时同时指定，跳过 voice，详见 [配音](voice.md) |
| items[].shots | 按顺序给出每个镜头的起始字幕行号 line 或起始 frame，加素材 path 或索引 source、入点 in（秒）、可选 source_duration（秒）、role 和 note |
| items[].music、effects | 见 [音频配置](audio.md)，可选。不要把未使用的音乐或无对应画面的音效写进清单 |

## 顺序与复跑

运行 `new` 后先编辑清单写好文案。`review` 输出审稿网页、TXT 和 16 位内容标识。用户确认前不要运行 approve。原文或活动信息变化会让旧标识失效。已确认的文案用新 JOB 改版。录音、镜头和混音配置可在确认后补入。

```powershell
& $py -B -X utf8 $mix review $job
& $py -B -X utf8 $mix scan $job --thumbs
# 用户确认本版文案后
& $py -B -X utf8 $mix approve $job --digest $本批送审标识
# 按配音说明获取录音和时间戳后
& $py -B -X utf8 $mix captions $job
# 查看 alignment 目录，再把已核实的镜头、配乐和动作音效填入 job.json
& $py -B -X utf8 $mix plan $job
& $py -B -X utf8 $mix build $job --only 01
& $py -B -X utf8 $mix build $job
& $py -B -X utf8 $mix check $job
& $py -B -X utf8 $mix draft $job
```

- `scan` 只做索引和可选接触表。录音已经就绪时不必做 `seed`。直接指定镜头文件时可不生成索引。先抽查样片再批量处理。
- `captions` 生成带时间的行号表 `alignment/编号.txt`。`plan` 从原音重新计算并冻结剪辑计划，所以先检查字幕再写镜头。`build` 和 `draft` 会先复核计划，准备共用混音。各阶段遇到失败可先核实源文件，修复后复跑同一命令，避免从头重建。需要保留多版本时用不同 JOB。
- `build` 生成 `exports`、`srt`、`qc`、`review.html` 和 `delivery.json`。`--cpu` 可强制软件编码，`--workers 1` 可减少机器占用。`check` 对整批成片重核摘要、总帧数、字幕和母带并刷新审看页。`draft` 单独生成离线草稿，写入剪映首页路径见 [工程说明](native.md)。
- 在原工作区运行时使用 `work/subtitle_standard` 的共享样式并校验字幕脚本一致性。脱离该工作区后用技能中的等价副本。原工作区公共标准将来更新时，同步脚本及设置再验收，打包前去掉个人字体路径，重新验证角标摘要。
