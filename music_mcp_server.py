#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
免费音乐MCP服务器 (网易云增强版 v2.1)
适用于小智AI音响的音乐控制服务 - stdio 传输

使用网易云音乐免费 API（cloudsearch + song/url）。
"""

import asyncio
import json
import sys
import logging
from functools import partial
from typing import Any, Dict, List

import aiohttp
import requests

# ── 日志 ───────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("music-mcp")

NETEASE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Referer': 'http://music.163.com/',
}


def _search_netease(query: str, max_results: int = 5) -> List[Dict[str, Any]]:
    """搜索网易云音乐，返回歌曲列表（含播放 URL）。"""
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
        duration = entry.get('dt', 0) // 1000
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
            'id': str(sid), 'name': name, 'artist': artists,
            'album': album, 'duration': duration,
            'audio_url': audio_url, 'audio_format': 'mp3',
            'audio_bitrate_kbps': 128,
        })
        if len(results) >= max_results:
            break
    return results


# ── MCP 服务器 ─────────────────────────────────────────────────────────
class MCPServer:
    def __init__(self, name: str):
        self.name = name
        self.tools = []
        self.resources = []

    def add_tool(self, name: str, description: str, schema: dict, handler):
        self.tools.append({
            'name': name, 'description': description,
            'schema': schema, 'handler': handler
        })

    def add_resource(self, uri: str, name: str, description: str):
        self.resources.append({'uri': uri, 'name': name,
                               'description': description})

    async def handle_request(self, request: dict) -> dict:
        method = request.get('method')
        params = request.get('params', {})
        if method == 'tools/list':
            return {'tools': [{
                'name': t['name'], 'description': t['description'],
                'inputSchema': t['schema']
            } for t in self.tools]}
        elif method == 'tools/call':
            tool_name = params.get('name')
            arguments = params.get('arguments', {})
            for tool in self.tools:
                if tool['name'] == tool_name:
                    try:
                        result = await tool['handler'](arguments)
                    except Exception as e:
                        return {'content': [{
                            'type': 'text', 'text': f'工具出错: {e}'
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
                print(json.dumps({'error': str(e)}, ensure_ascii=False))
                sys.stdout.flush()


# ── 全局状态 ───────────────────────────────────────────────────────────
server = MCPServer("music-mcp-server")
playback_state = {
    "current_song": None, "playlist": [],
    "is_playing": False, "volume": 50, "position": 0,
}
server.add_resource("music://playlist", "当前播放列表", "...")
server.add_resource("music://current", "当前播放", "...")


# ── 工具 ───────────────────────────────────────────────────────────────
def _song_str(song, idx=None):
    m, s = divmod(song['duration'], 60)
    pfx = f"{idx}. " if idx else ""
    lines = [f"{pfx}{song['name']} — {song['artist']}"]
    lines.append(f"   时长: {m}:{s:02d} | ID: {song['id']}")
    if song['audio_url']:
        lines.append(f"   ✅ 可播放 MP3 {song['audio_bitrate_kbps']}kbps")
        lines.append(f"   URL: {song['audio_url'][:100]}...")
    else:
        lines.append(f"   ⚠️ 版权限制，暂无免费流")
    return "\n".join(lines)


async def search_music_handler(a):
    q, lim = a["query"], a.get("limit", 5)
    loop = asyncio.get_event_loop()
    results = await loop.run_in_executor(
        None, partial(_search_netease, q, min(lim, 10)))
    if not results:
        return f'未找到「{q}」的结果'
    resp = f"搜索 '{q}'（网易云音乐）：\n\n"
    for i, s in enumerate(results, 1):
        resp += _song_str(s, i) + "\n\n"
    playable = [s for s in results if s['audio_url']]
    resp += (f"{len(playable)}/{len(results)} 首可播放。"
             if playable else "均受版权保护。试试「轻音乐」「钢琴曲」。")
    return resp


async def music_play_handler(a):
    song = a["song"]
    loop = asyncio.get_event_loop()
    results = await loop.run_in_executor(
        None, partial(_search_netease, song, 5))
    if not results:
        return f'未找到「{song}」'
    playable = [s for s in results if s['audio_url']]
    best = playable[0] if playable else results[0]
    if not best['audio_url']:
        return (f"找到: {best['name']} — {best['artist']}\n"
                f"⚠️ 版权限制，无免费流。")
    playback_state["current_song"] = {
        "id": best['id'], "name": best['name'],
        "artist": best['artist'], "audio_url": best['audio_url'],
    }
    playback_state["is_playing"] = True
    m, s = divmod(best['duration'], 60)
    return (f"找到: {best['name']} — {best['artist']}\n"
            f"时长: {m}:{s:02d} | MP3\n\n"
            f"请用 self.music.play_url 播放：\n"
            f"  url={best['audio_url']}\n"
            f"  title={best['name']}\n"
            f"  artist={best['artist']}")


async def play_music_handler(a):
    playback_state["current_song"] = {
        "id": a["song_id"], "name": a.get("song_name", "?"),
        "artist": a.get("artist", "?"), "audio_url": a.get("audio_url", ""),
    }
    playback_state["is_playing"] = True
    au = a.get("audio_url", "")
    return (f"播放: {a.get('song_name', '?')} - {a.get('artist', '?')}\n"
            f"请用 self.music.play_url: url={au}" if au
            else f"播放: {a.get('song_name', '?')}")


async def pause_music_handler(_):
    playback_state["is_playing"] = False
    return "已暂停"


async def resume_music_handler(_):
    playback_state["is_playing"] = True
    c = playback_state["current_song"]
    if c and c.get("audio_url"):
        return f"继续: {c['name']} | url={c['audio_url']}"
    return f"继续: {c['name']}" if c else "无可播放歌曲"


async def stop_music_handler(_):
    playback_state.update(is_playing=False, current_song=None, position=0)
    return "已停止"


async def set_volume_handler(a):
    playback_state["volume"] = a["volume"]
    return f"音量: {a['volume']}%"


async def add_to_playlist_handler(a):
    playback_state["playlist"].append({
        "id": a["song_id"], "name": a.get("song_name", "?"),
        "artist": a.get("artist", "?"), "audio_url": a.get("audio_url", ""),
    })
    return f"已添加: {a.get('song_name', '?')}"


async def get_playlist_handler(_):
    pl = playback_state["playlist"]
    return "播放列表为空" if not pl else "播放列表:\n" + "\n".join(
        f"{i}. {s['name']} - {s['artist']}" for i, s in enumerate(pl, 1))


async def clear_playlist_handler(_):
    playback_state["playlist"] = []
    return "已清空"


def _switch(d):
    pl, cur = playback_state["playlist"], playback_state["current_song"]
    lb = "下一首" if d == 1 else "上一首"
    if not pl:
        return f"列表为空"
    if cur:
        try:
            i = next(i for i, s in enumerate(pl) if s["id"] == cur["id"])
            ni = (i + d) % len(pl)
        except StopIteration:
            ni = (len(pl) - 1) if d == -1 else 0
    else:
        ni = (len(pl) - 1) if d == -1 else 0
    sg = pl[ni]
    playback_state.update(current_song=sg, is_playing=True)
    return (f"{lb}: {sg['name']} - {sg['artist']}\n"
            f"url={sg['audio_url']}" if sg.get("audio_url")
            else f"{lb}: {sg['name']} - {sg['artist']}")


async def next_song_handler(_): return _switch(1)
async def previous_song_handler(_): return _switch(-1)


async def main():
    logger.info("启动音乐MCP (网易云 v2.1)...")

    server.add_tool("music_play", "搜索并播放", {
        "type": "object",
        "properties": {
            "song": {"type": "string",
                     "description": "歌曲名/歌手/风格"}
        }, "required": ["song"]
    }, music_play_handler)

    server.add_tool("search_music", "搜索音乐（网易云）", {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "default": 5}
        }, "required": ["query"]
    }, search_music_handler)

    server.add_tool("play_music", "播放", {
        "type": "object",
        "properties": {
            "song_id": {"type": "string"}, "song_name": {"type": "string"},
            "artist": {"type": "string"}, "audio_url": {"type": "string"}
        }, "required": ["song_id"]
    }, play_music_handler)

    server.add_tool("pause_music", "暂停",
                    {"type": "object", "properties": {}}, pause_music_handler)
    server.add_tool("resume_music", "继续",
                    {"type": "object", "properties": {}}, resume_music_handler)
    server.add_tool("stop_music", "停止",
                    {"type": "object", "properties": {}}, stop_music_handler)
    server.add_tool("set_volume", "音量", {
        "type": "object",
        "properties": {"volume": {"type": "integer", "minimum": 0,
                                   "maximum": 100}},
        "required": ["volume"]
    }, set_volume_handler)
    server.add_tool("add_to_playlist", "加列表", {
        "type": "object",
        "properties": {
            "song_id": {"type": "string"}, "song_name": {"type": "string"},
            "artist": {"type": "string"}, "audio_url": {"type": "string"}
        }, "required": ["song_id"]
    }, add_to_playlist_handler)
    server.add_tool("get_playlist", "查看列表",
                    {"type": "object", "properties": {}}, get_playlist_handler)
    server.add_tool("clear_playlist", "清空列表",
                    {"type": "object", "properties": {}}, clear_playlist_handler)
    server.add_tool("next_song", "下一首",
                    {"type": "object", "properties": {}}, next_song_handler)
    server.add_tool("previous_song", "上一首",
                    {"type": "object", "properties": {}}, previous_song_handler)

    await server.run_stdio()


if __name__ == "__main__":
    asyncio.run(main())