"""Agent：给模型四五个检索工具，让它自己查数据再回答。"""

from __future__ import annotations

import json
from typing import Any

import requests

from .config import AppConfig
from .ingest import Corpus

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_sources",
            "description": "列出已经载入的数据：有哪些视频报告、各多少段，声音记录多少行、时间范围",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": "按关键词在视频报告和声音转写里搜索，返回带时间标记的片段",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "关键词，可以多个，如「挥手 自拍」"},
                    "source": {
                        "type": "string",
                        "enum": ["all", "video", "sound"],
                        "description": "在哪个来源里搜，默认 all",
                    },
                    "top_k": {"type": "integer", "description": "返回几条，默认 12"},
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "video_timeline",
            "description": "取某个视频在指定秒数区间内的画面描述（用于「第几秒发生了什么」这类问题）",
            "parameters": {
                "type": "object",
                "properties": {
                    "video": {"type": "string", "description": "视频文件名，可用 list_sources 查到"},
                    "start": {"type": "number", "description": "起始秒"},
                    "end": {"type": "number", "description": "结束秒"},
                },
                "required": ["start", "end"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_video",
            "description": "按文件名读整个视频报告的全文（名字可以只写一部分）",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "limit": {"type": "integer", "description": "最多几段，默认 60"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sound_between",
            "description": "取某段时间范围内的声音记录，时间格式 2026-11-26_09:00:00",
            "parameters": {
                "type": "object",
                "properties": {
                    "from_ts": {"type": "string"},
                    "to_ts": {"type": "string"},
                },
                "required": ["from_ts", "to_ts"],
            },
        },
    },
]


def run_tool(name: str, args: dict[str, Any], corpus: Corpus) -> Any:
    """执行工具，返回可 JSON 序列化的结果。"""
    try:
        if name == "list_sources":
            return {
                "stats": corpus.stats(),
                "videos": corpus.video_names(),
                "sound_range": (
                    [corpus.sounds[0].raw_ts, corpus.sounds[-1].raw_ts] if corpus.sounds else []
                ),
                "overview": corpus.overview(),
            }
        if name == "search":
            hits = corpus.search(
                str(args.get("keyword", "")),
                source=str(args.get("source", "all")),
                top_k=int(args.get("top_k") or 12),
            )
            return {"keyword": args.get("keyword"), "count": len(hits), "hits": hits}
        if name == "video_timeline":
            hits = corpus.timeline(
                float(args.get("start", 0)),
                float(args.get("end", 1e9)),
                video=args.get("video") or None,
            )
            return {"count": len(hits), "hits": hits[:40]}
        if name == "read_video":
            text = corpus.read_video(str(args.get("name", "")), int(args.get("limit") or 60))
            return {"text": text} if text else {"error": "没有找到这个视频报告"}
        if name == "sound_between":
            hits = corpus.sound_between(str(args.get("from_ts", "")), str(args.get("to_ts", "")))
            return {"count": len(hits), "hits": hits[:60]}
        return {"error": f"未知工具 {name}"}
    except Exception as exc:  # 工具异常不应该打断对话
        return {"error": f"工具执行失败：{exc}"}


def _post(cfg: AppConfig, messages: list[dict], tools: list[dict]) -> dict:
    url = cfg.llm.base.rstrip("/") + "/chat/completions"
    body = {
        "model": cfg.llm.model,
        "messages": messages,
        "temperature": cfg.llm.temperature,
        "tools": tools,
        "tool_choice": "auto",
    }
    resp = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {cfg.llm.key}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=cfg.llm.timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"接口返回 {resp.status_code}：{resp.text[:200]}")
    data = resp.json()
    return data["choices"][0]["message"]


def ask(cfg: AppConfig, corpus: Corpus, question: str, debug: bool = False) -> str:
    """问一个问题，返回最终回答。"""
    if not cfg.llm.key:
        raise RuntimeError("没有配置 API Key：改 config.yaml 的 llm.key，或用 --key 传入")

    messages: list[dict] = [
        {"role": "system", "content": cfg.answer.system_prompt},
        {"role": "system", "content": corpus.overview()},
        {"role": "user", "content": question},
    ]

    for _ in range(max(1, cfg.llm.max_rounds)):
        msg = _post(cfg, messages, TOOLS)
        calls = msg.get("tool_calls") or []
        if not calls:
            return (msg.get("content") or "").strip()

        messages.append(
            {
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": calls,
            }
        )
        for call in calls:
            fn = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            result = run_tool(fn, args, corpus)
            if debug:
                preview = json.dumps(result, ensure_ascii=False)[:200]
                print(f"  🔧 {fn}({json.dumps(args, ensure_ascii=False)}) -> {preview}")
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    return "（工具调用轮数过多，先停一下）"
