#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
免费音乐MCP WebSocket服务器 (网易云增强版 v2.1)
为小智AI音响提供音乐控制服务

使用网易云音乐免费 API：
  - cloudsearch: 搜索歌曲（无需登录）
  - song/url:    获取可播放的 MP3 URL（免费歌曲）
"""

import asyncio
import json
import logging
import os
from functools import partial
from typing import Dict, Any, List

import aiohttp
from aiohttp import web

# ── 日志 ───────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("music-mcp-ws")

# ── 网易云 API 基础配置 ───────────────────────────────────────────────
NETEASE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Referer': 'http://music.163.com/',
}


# ── 网易云音乐搜索 ────────────────────────────────────────────────────
def _search_netease(query: str, max_results: int = 5) -> List[Dict[str, Any]]:
    """搜索网易云音乐，返回歌曲列表（含播放 URL）。"""
    import requests

    # 1. 搜索
    search_url = "http://music.163.com/api/cloudsearch/pc"
    try:
        r = requests.post(search_url,
                          data={"s": query, "type": 1, "offset": 0,
                                "limit": max(10, max_results * 2)},
                          headers=NETEASE_HEADERS, timeout=10)
        data = r.json()
    except Exception:
        return []

    if data.get('code') != 200:
        return []

    songs = data.get('result', {}).get('songs', [])
    results = []

    for entry in songs:
        sid = entry['id']
        name = entry['name']
        artists = '/'.join(a['name'] for a in entry.get('ar', []))
        album = entry.get('al', {}).get('name', '')
        duration_ms = entry.get('dt', 0)
        duration = duration_ms // 1000

        # 2. 获取播放 URL
        url_url = "http://music.163.com/api/song/enhance/player/url"
        try:
            r2 = requests.post(url_url,
                               data={"id": str(sid), "ids": f"[{sid}]",
                                     "br": 128000},
                               headers=NETEASE_HEADERS, timeout=5)
            url_data = r2.json()
        except Exception:
            continue

        song_info = url_data.get('data', [{}])[0]
        audio_url = ''
        if song_info.get('code') == 200 and song_info.get('url'):
            audio_url = song_info['url']

        results.append({
            'id': str(sid),
            'name': name,
            'artist': artists,
            'album': album,
            'duration': duration,
            'audio_url': audio_url,
            'audio_format': 'mp3',
            'audio_bitrate_kbps': 128,
        })

        if len(results) >= max_results:
            break

    return results


async def _search_netease_async(query: str,
                                max_results: int = 5) -> List[Dict[str, Any]]:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, partial(_search_netease, query, max_results))


# ── 全局状态 ───────────────────────────────────────────────────────────
playback_state = {
    "is_playing": False,
    "current_song": None,
    "volume": 50,
    "position": 0,
    "playlist": []
}


# ── MCP WebSocket 服务器 ───────────────────────────────────────────────
class MCPWebSocketServer:
    def __init__(self):
        self.tools = {}
        self.resources = {}

    def add_tool(self, name: str, description: str,
                 input_schema: Dict[str, Any], handler):
        self.tools[name] = {
            "name": name, "description": description,
            "inputSchema": input_schema, "handler": handler
        }

    def add_resource(self, uri: str, name: str, description: str = ""):
        self.resources[uri] = {
            "uri": uri, "name": name, "description": description
        }

    async def handle_message(self, websocket, message: str):
        try:
            data = json.loads(message)
            method = data.get("method")
            msg_id = data.get("id")
            params = data.get("params", {})

            logger.info(f"收到: {method}")

            if method == "initialize":
                response = {
                    "jsonrpc": "2.0", "id": msg_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {
                            "tools": {"listChanged": True},
                            "resources": {"subscribe": True, "listChanged": True}
                        },
                        "serverInfo": {
                            "name": "music-mcp-server",
                            "version": "2.1.0"
                        }
                    }
                }
            elif method == "tools/list":
                tools_list = [{
                    "name": t["name"], "description": t["description"],
                    "inputSchema": t["inputSchema"]
                } for t in self.tools.values()]
                response = {
                    "jsonrpc": "2.0", "id": msg_id,
                    "result": {"tools": tools_list}
                }
            elif method == "tools/call":
                tool_name = params.get("name")
                arguments = params.get("arguments", {})
                if tool_name in self.tools:
                    try:
                        result = await self.tools[tool_name]["handler"](arguments)
                        response = {
                            "jsonrpc": "2.0", "id": msg_id,
                            "result": {
                                "content": [{"type": "text", "text": result}]
                            }
                        }
                    except Exception as e:
                        logger.error(f"工具错误: {e}")
                        response = {
                            "jsonrpc": "2.0", "id": msg_id,
                            "error": {"code": -32603,
                                      "message": f"执行错误: {str(e)}"}
                        }
                else:
                    response = {
                        "jsonrpc": "2.0", "id": msg_id,
                        "error": {"code": -32601,
                                  "message": f"未知工具: {tool_name}"}
                    }
            elif method == "resources/list":
                response = {
                    "jsonrpc": "2.0", "id": msg_id,
                    "result": {"resources": list(self.resources.values())}
                }
            elif method == "resources/read":
                uri = params.get("uri")
                if uri in self.resources:
                    content = await self.get_resource_content(uri)
                    response = {
                        "jsonrpc": "2.0", "id": msg_id,
                        "result": {"contents": [{
                            "uri": uri, "mimeType": "text/plain",
                            "text": content
                        }]}
                    }
                else:
                    response = {
                        "jsonrpc": "2.0", "id": msg_id,
                        "error": {"code": -32602,
                                  "message": f"未知资源: {uri}"}
                    }
            else:
                response = {
                    "jsonrpc": "2.0", "id": msg_id,
                    "error": {"code": -32601,
                              "message": f"未知方法: {method}"}
                }
            await websocket.send_str(json.dumps(response, ensure_ascii=False))
        except json.JSONDecodeError:
            await websocket.send_str(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": "JSON解析错误"}
            }))
        except Exception as e:
            logger.error(f"消息处理错误: {e}")

    async def get_resource_content(self, uri: str) -> str:
        if uri == "music://current_playlist":
            pl = playback_state["playlist"]
            if not pl:
                return "播放列表为空"
            return "当前播放列表:\n\n" + "\n".join(
                f"{i}. {s['name']} - {s['artist']}"
                for i, s in enumerate(pl, 1))
        elif uri == "music://current_playing":
            cur = playback_state["current_song"]
            if not cur:
                return "当前没有播放歌曲"
            st = "播放中" if playback_state["is_playing"] else "已暂停"
            return (f"当前播放: {cur['name']} - {cur['artist']}\n"
                    f"状态: {st}\n音量: {playback_state['volume']}%")
        return "未知资源"


# ── 工具处理函数 ───────────────────────────────────────────────────────

def _song_info_str(song, idx=None):
    """格式化单首歌曲信息。"""
    mins = song['duration'] // 60
    secs = song['duration'] % 60
    prefix = f"{idx}. " if idx else ""
    lines = [f"{prefix}{song['name']} — {song['artist']}"]
    lines.append(f"   时长: {mins}:{secs:02d} | ID: {song['id']}")
    if song['audio_url']:
        lines.append(f"   ✅ 可播放 (MP3 {song['audio_bitrate_kbps']}kbps)")
        lines.append(f"   URL: {song['audio_url'][:100]}...")
    else:
        lines.append(f"   ⚠️ 版权限制，暂无免费音频流")
    if song.get('album'):
        lines.append(f"   专辑: {song['album']}")
    return "\n".join(lines)


async def search_music_handler(args: Dict[str, Any]) -> str:
    query = args["query"]
    limit = args.get("limit", 5)
    results = await _search_netease_async(query, min(limit, 10))

    if not results:
        return f'未找到「{query}」的相关结果，请尝试其他关键词。'

    response = f"搜索 '{query}' 的结果（网易云音乐）：\n\n"
    for i, song in enumerate(results, 1):
        response += _song_info_str(song, i) + "\n\n"

    playable = [s for s in results if s['audio_url']]
    if playable:
        response += (f"共 {len(results)} 首，其中 {len(playable)} 首可播放。\n"
                     f"请用 self.music.play_url 播放。")
    else:
        response += "以上歌曲均受版权保护，暂无免费音频流。请尝试搜索「轻音乐」「钢琴曲」等。"
    return response


async def music_play_handler(args: Dict[str, Any]) -> str:
    song = args["song"]
    results = await _search_netease_async(song, max_results=5)

    if not results:
        return f'未找到歌曲「{song}」的相关结果'

    # 优先选可播放的
    playable = [s for s in results if s['audio_url']]
    best = playable[0] if playable else results[0]

    if not best['audio_url']:
        return (
            f"找到歌曲: {best['name']} — {best['artist']}\n"
            f"⚠️ 此歌曲受版权保护，暂无免费音频流。\n\n"
            f"可播放的搜索结果:\n"
            + "\n".join(_song_info_str(s, i)
                        for i, s in enumerate(playable, 1) if playable)
            + ("\n\n无可用歌曲" if not playable else "")
        )

    playback_state["current_song"] = {
        "id": best['id'], "name": best['name'],
        "artist": best['artist'], "audio_url": best['audio_url'],
    }
    playback_state["is_playing"] = True
    playback_state["position"] = 0

    mins = best['duration'] // 60
    secs = best['duration'] % 60
    return (
        f"找到歌曲: {best['name']} — {best['artist']}\n"
        f"时长: {mins}:{secs:02d} | MP3 {best['audio_bitrate_kbps']}kbps\n\n"
        f"请立即用 self.music.play_url 工具播放：\n"
        f"  url={best['audio_url']}\n"
        f"  title={best['name']}\n"
        f"  artist={best['artist']}"
    )


async def play_music_handler(args: Dict[str, Any]) -> str:
    sid = args["song_id"]
    sname = args.get("song_name", "未知歌曲")
    artist = args.get("artist", "未知歌手")
    aurl = args.get("audio_url", "")

    playback_state["current_song"] = {
        "id": sid, "name": sname, "artist": artist, "audio_url": aurl,
    }
    playback_state["is_playing"] = True
    playback_state["position"] = 0

    if aurl:
        return (f"正在播放: {sname} - {artist}\n"
                f"请用 self.music.play_url 播放: url={aurl}")
    return f"正在播放: {sname} - {artist}（无可用音频URL）"


async def pause_music_handler(args: Dict[str, Any]) -> str:
    playback_state["is_playing"] = False
    return "音乐已暂停"


async def resume_music_handler(args: Dict[str, Any]) -> str:
    playback_state["is_playing"] = True
    cur = playback_state["current_song"]
    if cur and cur.get("audio_url"):
        return (f"继续播放: {cur['name']} - {cur['artist']}\n"
                f"请用 self.music.play_url 播放: url={cur['audio_url']}")
    if cur:
        return f"继续播放: {cur['name']} - {cur['artist']}"
    return "没有可继续播放的歌曲"


async def stop_music_handler(args: Dict[str, Any]) -> str:
    playback_state["is_playing"] = False
    playback_state["current_song"] = None
    playback_state["position"] = 0
    return "音乐已停止"


async def set_volume_handler(args: Dict[str, Any]) -> str:
    playback_state["volume"] = args["volume"]
    return f"音量已设置为: {args['volume']}%"


async def add_to_playlist_handler(args: Dict[str, Any]) -> str:
    song = {
        "id": args["song_id"],
        "name": args.get("song_name", "未知歌曲"),
        "artist": args.get("artist", "未知歌手"),
        "audio_url": args.get("audio_url", ""),
    }
    playback_state["playlist"].append(song)
    return f"已添加到播放列表: {song['name']} - {song['artist']}"


async def get_playlist_handler(args: Dict[str, Any]) -> str:
    pl = playback_state["playlist"]
    if not pl:
        return "播放列表为空"
    return "当前播放列表:\n\n" + "\n".join(
        f"{i}. {s['name']} - {s['artist']}" for i, s in enumerate(pl, 1))


async def clear_playlist_handler(args: Dict[str, Any]) -> str:
    playback_state["playlist"] = []
    return "播放列表已清空"


def _switch_song(direction: int) -> str:
    pl = playback_state["playlist"]
    cur = playback_state["current_song"]
    label = "下一首" if direction == 1 else "上一首"
    if not pl:
        return f"播放列表为空，无法切换到{label}"
    if cur:
        try:
            idx = next(i for i, s in enumerate(pl) if s["id"] == cur["id"])
            new_idx = (idx + direction) % len(pl)
        except StopIteration:
            new_idx = (len(pl) - 1) if direction == -1 else 0
    else:
        new_idx = (len(pl) - 1) if direction == -1 else 0
    song = pl[new_idx]
    playback_state["current_song"] = song
    playback_state["is_playing"] = True
    if song.get("audio_url"):
        return (f"{label}: {song['name']} - {song['artist']}\n"
                f"请用 self.music.play_url 播放: url={song['audio_url']}")
    return f"{label}: {song['name']} - {song['artist']}"


async def next_song_handler(args: Dict[str, Any]) -> str:
    return _switch_song(1)


async def previous_song_handler(args: Dict[str, Any]) -> str:
    return _switch_song(-1)


# ── HTTP + WebSocket 服务器（aiohttp）────────────────────────────────


async def health_check(request):
    """Railway 健康检查端点"""
    return web.Response(text="OK", status=200)


async def ws_handler(request):
    """WebSocket 连接处理"""
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    logger.info(f"新WebSocket连接: {request.remote}")
    try:
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                await server.handle_message(ws, msg.data)
            elif msg.type == web.WSMsgType.ERROR:
                logger.error(f"WebSocket error: {ws.exception()}")
    except Exception as e:
        logger.error(f"连接错误: {e}")
    finally:
        logger.info(f"连接断开: {request.remote}")
    return ws


async def main():
    logger.info("启动音乐MCP WebSocket服务器 (网易云 v2.1)...")
    _register_tools()

    app = web.Application()
    app.router.add_get('/', health_check)
    app.router.add_get('/ws', ws_handler)

    host = os.getenv('HOST', '0.0.0.0')
    port = int(os.getenv('PORT', 8765))

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    logger.info(f"Server: http://{host}:{port} (health), ws://{host}:{port}/ws (MCP)")
    await asyncio.Future()


# ── 服务器实例 + 注册工具 ────────────────────────────────────────────
server = MCPWebSocketServer()


def _register_tools():
    server.add_resource("music://current_playlist", "当前播放列表",
                        "显示当前播放列表中的所有歌曲")
    server.add_resource("music://current_playing", "当前播放",
                        "显示当前正在播放的歌曲信息")

    server.add_tool("music_play",
                    "搜索并播放音乐（一步到位，返回免费音频URL）", {
        "type": "object",
        "properties": {
            "song": {"type": "string",
                     "description": "歌曲名/歌手/风格，如 '周杰伦' '轻音乐' '钢琴曲'"}
        },
        "required": ["song"]
    }, music_play_handler)

    server.add_tool("search_music", "搜索音乐（网易云音乐，含免费播放URL）", {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
            "limit": {"type": "integer", "description": "返回数量",
                      "default": 5, "minimum": 1, "maximum": 10}
        },
        "required": ["query"]
    }, search_music_handler)

    server.add_tool("play_music", "播放指定歌曲", {
        "type": "object",
        "properties": {
            "song_id": {"type": "string"},
            "song_name": {"type": "string"},
            "artist": {"type": "string"},
            "audio_url": {"type": "string"}
        },
        "required": ["song_id"]
    }, play_music_handler)

    server.add_tool("pause_music", "暂停音乐",
                    {"type": "object", "properties": {}}, pause_music_handler)
    server.add_tool("resume_music", "继续播放",
                    {"type": "object", "properties": {}}, resume_music_handler)
    server.add_tool("stop_music", "停止音乐",
                    {"type": "object", "properties": {}}, stop_music_handler)

    server.add_tool("set_volume", "设置音量", {
        "type": "object",
        "properties": {
            "volume": {"type": "integer", "minimum": 0, "maximum": 100}
        },
        "required": ["volume"]
    }, set_volume_handler)

    server.add_tool("add_to_playlist", "添加到播放列表", {
        "type": "object",
        "properties": {
            "song_id": {"type": "string"},
            "song_name": {"type": "string"},
            "artist": {"type": "string"},
            "audio_url": {"type": "string"}
        },
        "required": ["song_id"]
    }, add_to_playlist_handler)

    server.add_tool("get_playlist", "获取播放列表",
                    {"type": "object", "properties": {}}, get_playlist_handler)
    server.add_tool("clear_playlist", "清空播放列表",
                    {"type": "object", "properties": {}}, clear_playlist_handler)
    server.add_tool("next_song", "下一首歌",
                    {"type": "object", "properties": {}}, next_song_handler)
    server.add_tool("previous_song", "上一首歌",
                    {"type": "object", "properties": {}}, previous_song_handler)


if __name__ == "__main__":
    asyncio.run(main())