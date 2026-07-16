#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
免费音乐MCP WebSocket服务器 (增强版 v2.0)
为小智AI音响提供音乐控制服务 - WebSocket版本

基于 YouTube yt-dlp 搜索，返回真实可播放的 m4a 音频流 URL。
LLM 拿到 URL 后调用设备上的 self.music.play_url 播放。
"""

import asyncio
import json
import logging
import os
from functools import partial
from typing import Dict, Any, List

import websockets
import yt_dlp

# ── 日志 ───────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("music-mcp-ws")


# ── YouTube 搜索 ───────────────────────────────────────────────────────
def _search_youtube_audio(query: str, max_results: int = 5) -> List[Dict[str, Any]]:
    """搜索 YouTube 并返回 m4a 音频流信息列表。"""
    import os as _os
    for k in ['https_proxy', 'http_proxy', 'HTTPS_PROXY', 'HTTP_PROXY']:
        _os.environ.pop(k, None)

    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'format': 'bestaudio[ext=m4a]',
        'default_search': f'ytsearch{max_results}',
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(f'ytsearch{max_results}:{query}', download=False)
        results = []
        for entry in info.get('entries', []):
            if entry is None:
                continue
            title = entry.get('title', '未知歌曲')
            artist = entry.get('uploader', '未知歌手') or '未知歌手'
            duration = entry.get('duration', 0)
            webpage_url = entry.get('webpage_url', '')

            formats = entry.get('formats', [])
            audio_formats = [f for f in formats
                             if f.get('vcodec') == 'none'
                             and f.get('acodec') != 'none'
                             and f.get('ext') == 'm4a']
            if not audio_formats:
                continue
            audio_formats.sort(key=lambda f: f.get('abr', 0) or 0, reverse=True)
            best = audio_formats[0]

            results.append({
                'id': f'yt_{len(results) + 1}',
                'name': title,
                'artist': artist,
                'album': '',
                'duration': duration,
                'audio_url': best['url'],
                'audio_format': 'm4a',
                'audio_bitrate_kbps': round(best.get('abr', 0), 0),
                'webpage_url': webpage_url,
            })
        return results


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
            "name": name,
            "description": description,
            "inputSchema": input_schema,
            "handler": handler
        }

    def add_resource(self, uri: str, name: str, description: str = ""):
        self.resources[uri] = {
            "uri": uri,
            "name": name,
            "description": description
        }

    async def handle_message(self, websocket, message: str):
        try:
            data = json.loads(message)
            method = data.get("method")
            msg_id = data.get("id")
            params = data.get("params", {})

            logger.info(f"收到消息: {method}")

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
                            "version": "2.0.0"
                        }
                    }
                }

            elif method == "tools/list":
                tools_list = [{
                    "name": t["name"],
                    "description": t["description"],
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
                        logger.error(f"工具调用错误: {e}")
                        response = {
                            "jsonrpc": "2.0", "id": msg_id,
                            "error": {
                                "code": -32603,
                                "message": f"工具执行错误: {str(e)}"
                            }
                        }
                else:
                    response = {
                        "jsonrpc": "2.0", "id": msg_id,
                        "error": {
                            "code": -32601,
                            "message": f"未知工具: {tool_name}"
                        }
                    }

            elif method == "resources/list":
                resources_list = list(self.resources.values())
                response = {
                    "jsonrpc": "2.0", "id": msg_id,
                    "result": {"resources": resources_list}
                }

            elif method == "resources/read":
                uri = params.get("uri")
                if uri in self.resources:
                    content = await self.get_resource_content(uri)
                    response = {
                        "jsonrpc": "2.0", "id": msg_id,
                        "result": {
                            "contents": [{
                                "uri": uri,
                                "mimeType": "text/plain",
                                "text": content
                            }]
                        }
                    }
                else:
                    response = {
                        "jsonrpc": "2.0", "id": msg_id,
                        "error": {
                            "code": -32602,
                            "message": f"未知资源: {uri}"
                        }
                    }
            else:
                response = {
                    "jsonrpc": "2.0", "id": msg_id,
                    "error": {
                        "code": -32601,
                        "message": f"未知方法: {method}"
                    }
                }

            await websocket.send(json.dumps(response, ensure_ascii=False))

        except json.JSONDecodeError as e:
            logger.error(f"JSON解析错误: {e}")
            await websocket.send(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": "JSON解析错误"}
            }))
        except Exception as e:
            logger.error(f"处理消息错误: {e}")
            await websocket.send(json.dumps({
                "jsonrpc": "2.0",
                "id": data.get("id") if 'data' in locals() else None,
                "error": {"code": -32603, "message": f"内部错误: {str(e)}"}
            }))

    async def get_resource_content(self, uri: str) -> str:
        if uri == "music://current_playlist":
            playlist = playback_state["playlist"]
            if not playlist:
                return "播放列表为空"
            content = "当前播放列表:\n\n"
            for i, song in enumerate(playlist, 1):
                content += f"{i}. {song['name']} - {song['artist']}\n"
            return content
        elif uri == "music://current_playing":
            current = playback_state["current_song"]
            if not current:
                return "当前没有播放歌曲"
            status = "播放中" if playback_state["is_playing"] else "已暂停"
            return (
                f"当前播放: {current['name']} - {current['artist']}\n"
                f"状态: {status}\n"
                f"音量: {playback_state['volume']}%"
            )
        return "未知资源"


# ── 工具处理函数 ───────────────────────────────────────────────────────
async def search_music_handler(arguments: Dict[str, Any]) -> str:
    query = arguments["query"]
    limit = arguments.get("limit", 5)
    max_results = min(limit, 10)

    loop = asyncio.get_event_loop()
    results = await loop.run_in_executor(
        None, partial(_search_youtube_audio, query, max_results))

    if not results:
        return f'未找到「{query}」的相关结果，请尝试其他关键词。'

    response = f"搜索 '{query}' 的结果：\n\n"
    for i, song in enumerate(results, 1):
        mins = song['duration'] // 60
        secs = song['duration'] % 60
        response += f"{i}. {song['name']} — {song['artist']}\n"
        response += f"   时长: {mins}:{secs:02d}\n"
        response += f"   ID: {song['id']}\n"
        response += (
            f"   音频URL: {song['audio_url'][:120]}...\n"
            f"   格式: {song['audio_format']} ({song['audio_bitrate_kbps']}kbps)\n\n"
        )
    response += "请用 self.music.play_url 工具播放选中的歌曲。"
    return response


async def music_play_handler(arguments: Dict[str, Any]) -> str:
    song = arguments["song"]
    loop = asyncio.get_event_loop()
    results = await loop.run_in_executor(
        None, partial(_search_youtube_audio, song, 3))

    if not results:
        return f'未找到歌曲「{song}」的相关结果'

    best = results[0]
    mins = best['duration'] // 60
    secs = best['duration'] % 60

    playback_state["current_song"] = {
        "id": best['id'],
        "name": best['name'],
        "artist": best['artist'],
        "audio_url": best['audio_url'],
    }
    playback_state["is_playing"] = True
    playback_state["position"] = 0

    return (
        f"找到歌曲: {best['name']} — {best['artist']}\n"
        f"时长: {mins}:{secs:02d}\n"
        f"格式: {best['audio_format']} ({best['audio_bitrate_kbps']}kbps)\n\n"
        f"请立即用 self.music.play_url 工具播放：\n"
        f"  url={best['audio_url']}\n"
        f"  title={best['name']}\n"
        f"  artist={best['artist']}"
    )


async def play_music_handler(arguments: Dict[str, Any]) -> str:
    song_id = arguments["song_id"]
    song_name = arguments.get("song_name", "未知歌曲")
    artist = arguments.get("artist", "未知歌手")
    audio_url = arguments.get("audio_url", "")

    playback_state["current_song"] = {
        "id": song_id,
        "name": song_name,
        "artist": artist,
        "audio_url": audio_url,
    }
    playback_state["is_playing"] = True
    playback_state["position"] = 0

    if audio_url:
        return (
            f"正在播放: {song_name} - {artist}\n"
            f"请用 self.music.play_url 播放: url={audio_url}"
        )
    return f"正在播放: {song_name} - {artist}"


async def pause_music_handler(arguments: Dict[str, Any]) -> str:
    playback_state["is_playing"] = False
    return "音乐已暂停"


async def resume_music_handler(arguments: Dict[str, Any]) -> str:
    playback_state["is_playing"] = True
    current = playback_state["current_song"]
    if current and current.get("audio_url"):
        return (
            f"继续播放: {current['name']} - {current['artist']}\n"
            f"请用 self.music.play_url 播放: url={current['audio_url']}"
        )
    if current:
        return f"继续播放: {current['name']} - {current['artist']}"
    return "没有可继续播放的歌曲"


async def stop_music_handler(arguments: Dict[str, Any]) -> str:
    playback_state["is_playing"] = False
    playback_state["current_song"] = None
    playback_state["position"] = 0
    return "音乐已停止"


async def set_volume_handler(arguments: Dict[str, Any]) -> str:
    volume = arguments["volume"]
    playback_state["volume"] = volume
    return f"音量已设置为: {volume}%"


async def add_to_playlist_handler(arguments: Dict[str, Any]) -> str:
    song_id = arguments["song_id"]
    song_name = arguments.get("song_name", "未知歌曲")
    artist = arguments.get("artist", "未知歌手")
    audio_url = arguments.get("audio_url", "")

    song = {
        "id": song_id,
        "name": song_name,
        "artist": artist,
        "audio_url": audio_url,
    }
    playback_state["playlist"].append(song)
    return f"已添加到播放列表: {song_name} - {artist}"


async def get_playlist_handler(arguments: Dict[str, Any]) -> str:
    playlist = playback_state["playlist"]
    if not playlist:
        return "播放列表为空"
    response = "当前播放列表:\n\n"
    for i, song in enumerate(playlist, 1):
        response += f"{i}. {song['name']} - {song['artist']}\n"
    return response


async def clear_playlist_handler(arguments: Dict[str, Any]) -> str:
    playback_state["playlist"] = []
    return "播放列表已清空"


async def next_song_handler(arguments: Dict[str, Any]) -> str:
    playlist = playback_state["playlist"]
    current = playback_state["current_song"]
    if not playlist:
        return "播放列表为空，无法切换到下一首"

    if current:
        try:
            current_index = next(
                i for i, song in enumerate(playlist)
                if song["id"] == current["id"])
            next_index = (current_index + 1) % len(playlist)
        except StopIteration:
            next_index = 0
    else:
        next_index = 0

    nxt = playlist[next_index]
    playback_state["current_song"] = nxt
    playback_state["is_playing"] = True

    if nxt.get("audio_url"):
        return (
            f"下一首: {nxt['name']} - {nxt['artist']}\n"
            f"请用 self.music.play_url 播放: url={nxt['audio_url']}"
        )
    return f"下一首: {nxt['name']} - {nxt['artist']}"


async def previous_song_handler(arguments: Dict[str, Any]) -> str:
    playlist = playback_state["playlist"]
    current = playback_state["current_song"]
    if not playlist:
        return "播放列表为空，无法切换到上一首"

    if current:
        try:
            current_index = next(
                i for i, song in enumerate(playlist)
                if song["id"] == current["id"])
            prev_index = (current_index - 1) % len(playlist)
        except StopIteration:
            prev_index = len(playlist) - 1
    else:
        prev_index = len(playlist) - 1

    prev = playlist[prev_index]
    playback_state["current_song"] = prev
    playback_state["is_playing"] = True

    if prev.get("audio_url"):
        return (
            f"上一首: {prev['name']} - {prev['artist']}\n"
            f"请用 self.music.play_url 播放: url={prev['audio_url']}"
        )
    return f"上一首: {prev['name']} - {prev['artist']}"


# ── WebSocket 连接处理 ─────────────────────────────────────────────────
async def handle_client(websocket):
    logger.info(f"新客户端连接: {websocket.remote_address}")
    try:
        async for message in websocket:
            await server.handle_message(websocket, message)
    except websockets.exceptions.ConnectionClosed:
        logger.info(f"客户端断开连接: {websocket.remote_address}")
    except Exception as e:
        logger.error(f"处理客户端错误: {e}")


# ── 创建服务器实例 ─────────────────────────────────────────────────────
server = MCPWebSocketServer()


async def main():
    logger.info("启动免费音乐MCP WebSocket服务器 (YouTube 增强版 v2.0)...")

    server.add_resource(
        "music://current_playlist", "当前播放列表",
        "显示当前播放列表中的所有歌曲")
    server.add_resource(
        "music://current_playing", "当前播放",
        "显示当前正在播放的歌曲信息")

    server.add_tool("music_play", "搜索并播放音乐（一步到位，返回音频URL供设备播放）", {
        "type": "object",
        "properties": {
            "song": {"type": "string",
                      "description": "歌曲名或歌手名，例如 '周杰伦 晴天'"}
        },
        "required": ["song"]
    }, music_play_handler)

    server.add_tool("search_music", "搜索音乐，返回结果列表（含音频URL）", {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
            "limit": {"type": "integer", "description": "返回结果数量",
                      "default": 5, "minimum": 1, "maximum": 10}
        },
        "required": ["query"]
    }, search_music_handler)

    server.add_tool("play_music", "播放指定歌曲", {
        "type": "object",
        "properties": {
            "song_id": {"type": "string", "description": "歌曲ID"},
            "song_name": {"type": "string", "description": "歌曲名称"},
            "artist": {"type": "string", "description": "歌手名称"},
            "audio_url": {"type": "string", "description": "音频播放URL"}
        },
        "required": ["song_id"]
    }, play_music_handler)

    server.add_tool("pause_music", "暂停音乐", {
        "type": "object", "properties": {}
    }, pause_music_handler)

    server.add_tool("resume_music", "继续播放音乐", {
        "type": "object", "properties": {}
    }, resume_music_handler)

    server.add_tool("stop_music", "停止音乐", {
        "type": "object", "properties": {}
    }, stop_music_handler)

    server.add_tool("set_volume", "设置音量", {
        "type": "object",
        "properties": {
            "volume": {"type": "integer", "description": "音量百分比",
                       "minimum": 0, "maximum": 100}
        },
        "required": ["volume"]
    }, set_volume_handler)

    server.add_tool("add_to_playlist", "添加到播放列表", {
        "type": "object",
        "properties": {
            "song_id": {"type": "string", "description": "歌曲ID"},
            "song_name": {"type": "string", "description": "歌曲名称"},
            "artist": {"type": "string", "description": "歌手名称"},
            "audio_url": {"type": "string", "description": "音频播放URL"}
        },
        "required": ["song_id"]
    }, add_to_playlist_handler)

    server.add_tool("get_playlist", "获取播放列表", {
        "type": "object", "properties": {}
    }, get_playlist_handler)

    server.add_tool("clear_playlist", "清空播放列表", {
        "type": "object", "properties": {}
    }, clear_playlist_handler)

    server.add_tool("next_song", "下一首歌", {
        "type": "object", "properties": {}
    }, next_song_handler)

    server.add_tool("previous_song", "上一首歌", {
        "type": "object", "properties": {}
    }, previous_song_handler)

    host = os.getenv('HOST', '0.0.0.0')
    port = int(os.getenv('PORT', 8765))

    start_server = websockets.serve(handle_client, host, port)
    logger.info(f"WebSocket服务器启动在 ws://{host}:{port}")

    await start_server
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())