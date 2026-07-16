#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
免费音乐MCP服务器 (增强版 v2.0)
适用于小智AI音响的音乐控制服务

基于 YouTube yt-dlp 搜索，返回真实可播放的 m4a 音频流 URL。
LLM 拿到 URL 后调用设备上的 self.music.play_url 播放。
"""

import asyncio
import json
import sys
import logging
from functools import partial
from typing import Any, Dict, List

import yt_dlp

# ── 日志 ───────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("music-mcp")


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
        info = ydl.extract_info(
            f'ytsearch{max_results}:{query}', download=False)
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
            audio_formats.sort(
                key=lambda f: f.get('abr', 0) or 0, reverse=True)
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


# ── MCP 服务器实现 ─────────────────────────────────────────────────────
class MCPServer:
    def __init__(self, name: str):
        self.name = name
        self.tools = []
        self.resources = []

    def add_tool(self, name: str, description: str, schema: dict, handler):
        self.tools.append({
            'name': name,
            'description': description,
            'schema': schema,
            'handler': handler
        })

    def add_resource(self, uri: str, name: str, description: str):
        self.resources.append({
            'uri': uri,
            'name': name,
            'description': description
        })

    async def handle_request(self, request: dict) -> dict:
        method = request.get('method')
        params = request.get('params', {})

        if method == 'tools/list':
            return {
                'tools': [{
                    'name': t['name'],
                    'description': t['description'],
                    'inputSchema': t['schema']
                } for t in self.tools]
            }
        elif method == 'tools/call':
            tool_name = params.get('name')
            arguments = params.get('arguments', {})
            for tool in self.tools:
                if tool['name'] == tool_name:
                    try:
                        result = await tool['handler'](arguments)
                    except Exception as e:
                        logger.exception(f"Tool {tool_name} error")
                        return {'content': [{
                            'type': 'text',
                            'text': f'工具执行出错: {e}'
                        }]}
                    return {'content': [{'type': 'text', 'text': result}]}
            return {'error': f'Unknown tool: {tool_name}'}
        elif method == 'resources/list':
            return {'resources': self.resources}
        else:
            return {'error': f'Unknown method: {method}'}

    async def run_stdio(self):
        while True:
            try:
                line = await asyncio.get_event_loop().run_in_executor(
                    None, sys.stdin.readline)
                if not line:
                    break
                request = json.loads(line.strip())
                response = await self.handle_request(request)
                print(json.dumps(response, ensure_ascii=False))
                sys.stdout.flush()
            except Exception as e:
                error_response = {'error': str(e)}
                print(json.dumps(error_response, ensure_ascii=False))
                sys.stdout.flush()


# ── 全局状态 ───────────────────────────────────────────────────────────
server = MCPServer("music-mcp-server")

playback_state = {
    "current_song": None,
    "playlist": [],
    "is_playing": False,
    "volume": 50,
    "position": 0,
}

server.add_resource("music://playlist", "当前播放列表",
                     "显示当前的音乐播放列表")
server.add_resource("music://current", "当前播放",
                     "显示当前正在播放的歌曲信息")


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
            f"   音频URL: {song['audio_url'][:100]}...\n"
            f"   格式: {song['audio_format']} "
            f"({song['audio_bitrate_kbps']}kbps)\n\n"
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


async def main():
    logger.info("启动免费音乐MCP服务器 (YouTube 增强版 v2.0)...")

    server.add_tool("music_play", "搜索并播放音乐（一步到位，返回音频URL）", {
        "type": "object",
        "properties": {
            "song": {
                "type": "string",
                "description": "歌曲名或歌手名，例如 '周杰伦 晴天'"
            }
        },
        "required": ["song"]
    }, music_play_handler)

    server.add_tool("search_music", "搜索音乐，返回结果列表（含音频URL）", {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
            "limit": {"type": "integer", "description": "返回结果数量",
                      "default": 5}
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
            "volume": {"type": "integer", "description": "音量百分比 (0-100)",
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

    await server.run_stdio()


if __name__ == "__main__":
    asyncio.run(main())