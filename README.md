# claude-douyin

Claude Code Skill — 下载抖音视频，自动转录语音，智能提取关键帧，全面分析视频内容。

## 功能特性

- **自动音频分析** — 检测语音/静音，自动决定是否转录
- **多后端语音转录** — Groq / Claude / Gemini / OpenAI / Azure 自动回退
- **6 阶段智能帧提取** — 场景检测 → 自适应采样 → 信息密度评分 → 去重 → 文本加权 → 时间线均衡
- **全格式支持** — 短链接、完整链接、分享链接、图文帖子
- **缓存管理** — 处理完自动清理原始视频，保留转录文字和帧截图

## 安装

### 1. 安装依赖

```bash
pip install -r requirements.txt
playwright install chromium
```

确保系统已安装 `ffmpeg`（用于音频提取和帧截取）。

### 2. 复制 Skill 到 Claude Code

```bash
# 复制到个人 Skill 目录（所有项目可用）
cp -r SKILL.md scripts/ ~/.claude/skills/douyin/

# 或复制到项目目录（仅当前项目可用）
cp -r SKILL.md scripts/ .claude/skills/douyin/
```

### 3. 配置转录 API Key（推荐）

设置至少一个环境变量以启用语音转录：

```bash
# 推荐：Groq（免费、最快）
# 从 https://console.groq.com 获取 API Key
export GROQ_API_KEY="gsk_xxxxx"

# 或者其他后端
export GEMINI_API_KEY="xxxxx"
export ANTHROPIC_API_KEY="xxxxx"
export OPENAI_API_KEY="xxxxx"
export AZURE_SPEECH_KEY="xxxxx"
```

## 使用方法

在 Claude Code 中直接使用：

```
/douyin https://v.douyin.com/xxxxx/
/douyin https://www.douyin.com/video/1234567890
/douyin clean          # 清理所有缓存
/douyin clean <id>     # 清理指定视频缓存
```

## 转录后端对比

| 优先级 | 后端 | 环境变量 | 免费额度 | 速度 | 中文质量 |
|--------|------|----------|----------|------|----------|
| 1 | Groq Whisper | `GROQ_API_KEY` | 有（无需信用卡） | 最快 | 良好 |
| 2 | Claude API | `ANTHROPIC_API_KEY` | 无 | 快 | 很好 |
| 3 | Gemini API | `GEMINI_API_KEY` | 有（慷慨） | 快 | 很好 |
| 4 | OpenAI Whisper | `OPENAI_API_KEY` | $5 一次性 | 快 | 良好 |
| 5 | Azure Speech | `AZURE_SPEECH_KEY` | 5 小时/月 | 快 | 最好 |

**推荐**：设置 `GROQ_API_KEY`（免费、从 console.groq.com 获取）。

## 智能帧提取算法

脚本使用 6 阶段算法从视频中提取最有信息量的帧：

1. **场景边界检测** — ffmpeg `select` 滤镜检测场景切换（阈值 0.3）
2. **自适应候选帧提取** — 按场景复杂度调整采样密度
3. **信息密度评分** — 4 维评分：边缘密度 + 直方图方差 + 颜色多样性 + 文本区域检测
4. **去重** — 帧差法（相邻帧）+ 感知哈希（全局）
5. **文本帧加权** — 含字幕/代码/标题的帧获得加分
6. **时间线均衡选择** — 最多 30 帧，确保覆盖全视频时间线

## 自动决策引擎

脚本自动分析音频内容，选择最优策略：

| 音频类型 | 转录 | 帧密度 | 行为 |
|----------|------|--------|------|
| 有语音 | 是 | 正常 | 完整转录 + 智能帧提取 |
| 静音 | 否 | 密集 | 纯视觉分析，最大帧覆盖 |

## 项目结构

```
claude-douyin/
├── SKILL.md              # Claude Code Skill 定义
├── scripts/
│   └── douyin_reader.py  # 主脚本
├── requirements.txt      # Python 依赖
├── LICENSE               # MIT License
└── README.md             # 本文件
```

## 依赖

- Python 3.10+
- `playwright` — 无头浏览器加载抖音页面
- `requests` — HTTP 请求
- `numpy` + `Pillow` — 帧分析和评分
- `ffmpeg` — 音频提取和帧截取
- 转录后端（任选其一）：`openai`、`anthropic`、`google-genai`

## License

[MIT](LICENSE)
