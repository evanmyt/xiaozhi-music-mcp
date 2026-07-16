# 小智AI 免费音乐MCP 部署指南 (YouTube 增强版 v2.0)

## 快速开始（本地测试）

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 启动 WebSocket 服务器
python music_mcp_websocket_server.py
# → ws://localhost:8765

# 3. 测试
python test_ws_quick.py
```

## 部署到 Railway

1. Fork 本仓库到你的 GitHub
2. 访问 [railway.app](https://railway.app)，用 GitHub 登录
3. 点击 "New Project" → "Deploy from GitHub repo"
4. 选择你的 fork
5. Railway 自动检测 Dockerfile 并部署
6. 拿到部署后的 URL：`wss://your-app.up.railway.app`

## 部署到 Render

1. Fork 本仓库到 GitHub
2. 访问 [render.com](https://render.com)
3. "New Web Service" → 连接 GitHub → 选择仓库
4. Render 自动读取 `render.yaml`
5. 拿到 URL：`wss://your-app.onrender.com`

## 在 xiaozhi.me 配置 MCP 接入点

登录 [xiaozhi.me](https://xiaozhi.me) → 你的智能体 → MCP 接入点 → 添加：

```json
{
  "name": "免费音乐MCP",
  "transport": "websocket",
  "endpoint_url": "wss://你的部署地址"
}
```

## 工作流程

```
用户说"播放周杰伦的晴天"
  → xiaozhi.me LLM 调用 music_play("周杰伦 晴天")
  → 云端 MCP 用 yt-dlp 搜 YouTube → 返回 m4a 音频 URL
  → LLM 调用设备上的 self.music.play_url(url, title, artist)
  → ESP32 下载 m4a 流 → AAC 解码 → 扬声器播放 ✅
```

## 可用工具（12个）

| 工具 | 说明 |
|------|------|
| `music_play` | 搜歌+返回URL，一步到位 |
| `search_music` | 搜索音乐，返回列表 |
| `play_music` | 播放指定歌曲 |
| `pause_music` | 暂停 |
| `resume_music` | 继续播放 |
| `stop_music` | 停止 |
| `set_volume` | 调音量 |
| `next_song` | 下一首 |
| `previous_song` | 上一首 |
| `add_to_playlist` | 加入播放列表 |
| `get_playlist` | 查看播放列表 |
| `clear_playlist` | 清空播放列表 |

## xiaozhi.me 智能体角色提示词

在智能体的"角色介绍"里添加：

```
当用户要求播放音乐时：
1. 先调用 music_play 工具搜索歌曲，拿到音频 URL
2. 立刻用 self.music.play_url 工具播放该 URL
3. 参数格式：url=返回的audio_url, title=歌名, artist=歌手

当用户要搜索歌曲时调用 search_music 工具。
当用户要切歌时调用 next_song / previous_song。
```

## 本地开发

```bash
# 搜索测试
python test_youtube_search.py

# WebSocket 集成测试
python test_ws_quick.py
```