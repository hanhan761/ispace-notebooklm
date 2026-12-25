# iSpace → NotebookLM

把一学期的录播变成一节一个、带时间戳的 TXT，再把选定的讲稿或录音导入自己的 Google NotebookLM 笔记本。既是 [Codex Skill](skills/ispace-notebooklm/SKILL.md)，也可以直接运行 Python 脚本。

![流程总览：课程录播通过语音识别生成按课次整理的时间戳文稿，再导入 NotebookLM 进行检索和问答](docs/overview.png)

**录播入口**适配西安交通大学 iSpace，同一平台的不同课程不必改代码。**导入入口**不依赖学校，可直接处理其他课程的现成 TXT、MP3、M4A、WAV 等文件。与学校、阿里云和 Google 均无官方关联。

## 选择起点

| 手里已有 | 从哪里开始 | 会把什么发到哪里 |
| --- | --- | --- |
| iSpace 课程目录 HAR + 自己的 Cookie | [按节转写](#按节转写) | 学校登录信息仅用于校方接口；百炼收到有时效的录播链接，可读取原视频 |
| 已转好的逐课 TXT | [导入笔记本](#导入笔记本) | 仅选定目录内符合规则的文本上传到指定 NotebookLM |
| 自己有权使用的录音 | [音频模式](#音频模式) | 录音直接上传到 NotebookLM，无需百炼 |

只处理获准录制、转写和上传的内容。**不要把 HAR、Cookie、密钥、笔记本链接、课程内容或登录态提交到 GitHub 或发到 Issue。** 建议将这些文件放在仓库之外的独立目录。教学资料中的个人信息在分享前请先脱敏。

## 作为 Skill 安装

把下面这句话发给 Codex：

> 请用 $skill-installer 从 https://github.com/hanhan761/ispace-notebooklm 安装 skills/ispace-notebooklm 。

也可以将 [技能文件夹](skills/ispace-notebooklm) 复制到 `~/.codex/skills/` 下，保持目录名为 `ispace-notebooklm`。重启 Codex 后，按需选择提示词：

> 用 $ispace-notebooklm 读取我给出的 HAR 和 Cookie 文件，先列出课程和机位。用北京百炼 Paraformer-v2 试转一节，确认音轨后继续全课。按本课内容校正术语和公式，保留时间戳。先不上传。

> 用 $ispace-notebooklm 把指定目录内的逐课 TXT 导入我给出的 NotebookLM 笔记本。先核对本地清单，跳过同名来源，最后核对就绪数。

校订由智能体结合原文或讲义完成，不是语音 API 的自动保证。听不清的公式保留存疑提示，复习时请回听原课。

## 直接使用 Python

建议 Python 3.11–3.13，在激活的独立虚拟环境内运行。所有命令都从下面的技能目录执行。示例中的路径和笔记本 ID 请替换为自己的值。

```sh
git clone https://github.com/hanhan761/ispace-notebooklm.git
cd ispace-notebooklm/skills/ispace-notebooklm
```

### 按节转写

1. 登录自己的 iSpace，在浏览器开发者工具的 **Network / 网络** 面板中刷新课程录播目录，确认出现 `coursewares` 请求，导出 HAR。脚本只从中识别课程号，不重放请求。另将本人该站点的 Cookie 请求头值保存为单行文本，或使用 Netscape 格式。不要分享这些文件。
2. 在[阿里云百炼](https://bailian.console.aliyun.com/)准备北京地域的 API Key。支持控制台下载的两列键值 CSV（含 `workspaceId`、`apiKey`），也可配置环境变量 `DASHSCOPE_WORKSPACE_ID` 和 `DASHSCOPE_API_KEY` 并省略 `--keys`。**run 可能计费**，按实际媒体时长而非排课时长估算，[查看价格](https://help.aliyun.com/zh/model-studio/model-pricing)。
3. 先核对目录与机位。HAR 包含多门课时，按提示加 `--course 课程号`。以下用 `../../..` 代表仓库的上一级，请在该位置准备私有的 `course-data` 目录，或改成绝对路径。

```sh
python -m pip install -r requirements.txt
python scripts/lectures.py list --har "../../../course-data/course.har" --cookie "../../../course-data/cookie.txt"
python scripts/lectures.py tracks --har "../../../course-data/course.har" --cookie "../../../course-data/cookie.txt" --end 1
```

4. 先转第一节。若教师机位没有清晰讲话，核对其他机位，如 `ENCODER`。播放器的静音标记不能证明原始音轨没有声音。

```sh
python scripts/lectures.py run --har "../../../course-data/course.har" --cookie "../../../course-data/cookie.txt" --keys "../../../course-data/key.csv" --out "../../../course-data/results" --camera INSTRUCTOR --end 1
```

5. 抽查文本后，**删去命令末尾的 `--end 1` 再运行**即可处理全课。也可用 `--start 3 --end 8` 选区间。输出路径形如 `results/课程号/001 课程标题 [活动号].txt`。只按活动 ID 跳过已有文稿，不因切换机位自动重算。脚本不在本地保存整段音视频，不依赖本地 GPU。

**断点恢复：** 每次只处理一个课次。不要同时运行同一课程的两个实例。若轮询中断，保留 .task 并用同样参数续查。若显示 PENDING，先在百炼控制台确认是否受理，不盲目重投。遇到额度限制会停止，不自动开通付费或更换服务。[完整操作与异常说明](skills/ispace-notebooklm/SKILL.md) · [百炼接口文档](https://help.aliyun.com/zh/model-studio/paraformer-recorded-speech-recognition-restful-api)

### 导入笔记本

在 [NotebookLM](https://notebooklm.google.com/) 新建或打开本人可编辑的笔记本，复制完整地址。以下用 `NOTEBOOK_URL` 代替。**不带 `--upload` 只预览，不会访问 Google。** TXT 用 UTF-8，名称以课次数字及空格、点、连字符或下划线开头，例如 `01 绪论.txt`。请使用只含本次课程的目录。

```sh
python scripts/import_notebook.py --notebook "NOTEBOOK_URL" --folder "../../../course-data/results/课程号"
```

核对文件与目标后，二选一：

- **网页**：在 NotebookLM 点击「添加来源」并选取文件，无需安装额外客户端。
- **自动导入**：使用非官方 [notebooklm-py](https://github.com/teng-lin/notebooklm-py)，由本人在浏览器中登录。若网页接口变化或账号受限，请使用上面的网页方式。

```sh
python -m pip install -r notebooklm-requirements.txt
python -m playwright install chromium
notebooklm login
python scripts/import_notebook.py --notebook "NOTEBOOK_URL" --folder "../../../course-data/results/课程号" --upload
```

脚本按文件名跳过已就绪的同名来源，**不比较远端内容**；更新稿请使用新版本名。处理超时或来源数超限时先在网页核对。不会自动公开笔记本，也不会删除已有来源。[Google 支持的来源及限制](https://support.google.com/gemininotebook/answer/16215270?hl=zh-Hans)

### 音频模式

准备单独的录音目录（MP3、M4A、WAV、AAC、FLAC、OGG），把上面的导入命令改为：

```sh
python scripts/import_notebook.py --notebook "NOTEBOOK_URL" --folder "../../../course-data/audio" --kind audio
```

检查通过后在末尾加 `--upload`。导入录音由 NotebookLM 处理，不会另外生成本地 TXT。不要同时导入同一节课的两个版本，除非确实需要比对。

## 测试与许可

在仓库根目录安装转写依赖后运行 `python -m unittest discover -s tests -v`。测试使用模拟数据，不需要账号，不调用付费接口。当前已验证 iSpace 只读目录和媒体探测，NotebookLM 写入流程用模拟客户端测试，不保证不同账号的实际配额和权限。

[MIT License](LICENSE) 仅适用于本仓库，不授予任何课程内容的访问或传播许可。
