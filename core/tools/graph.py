"""Graphify graph of the agent's workspace: update it and answer structural questions.

The agent should look at the graph before grepping its own scripts and libraries:
``graph update`` after adding files, then ``graph query`` / ``graph node`` /
``graph path`` / ``graph affected``.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .. import config
from ..util import clip
from . import A, I, S, Tool, ToolError, get_int, get_str, need

OUT_LIMIT = 8000


def graph_dir() -> Path:
    return config.WORKSPACE / "graphify-out"


def graph_file() -> Path:
    return graph_dir() / "graph.json"


def graphify() -> str:
    """Find the CLI without depending on the process PATH inherited by the core."""
    found = shutil.which("graphify")
    if found:
        return found
    home = Path.home()
    candidates = [home / ".local" / "bin" / ("graphify.exe" if sys.platform == "win32" else "graphify"),
                  home / "AppData" / "Roaming" / "uv" / "tools" / "graphifyy" / "Scripts" / "graphify.exe"]
    for path in candidates:
        if path.is_file():
            return str(path)
    raise ToolError("graphify не найден: установите Graphify или добавьте его в PATH")


def _run(args: list[str], timeout: float = 120) -> str:
    exe = graphify()
    graph_dir().mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        done = subprocess.run(  # noqa: S603 - fixed executable + user request
            [exe, *args], cwd=str(config.WORKSPACE), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"graphify не уложился в {int(timeout)} с") from exc
    except OSError as exc:
        raise ToolError(f"graphify не запустился: {exc}") from exc
    out = (done.stdout or "").strip()
    err = (done.stderr or "").strip()
    if done.returncode != 0:
        detail = clip(err or out or f"код {done.returncode}", 1200)
        raise ToolError(f"graphify: {detail}")
    return clip(out or "готово", OUT_LIMIT)


def _need_graph() -> Path:
    path = graph_file()
    if not path.is_file():
        raise ToolError("граф workspace ещё не построен — сначала вызовите graph action=update")
    return path


def run_sync(action: str, args: dict) -> str:
    if action == "status":
        path = graph_file()
        if not path.is_file():
            return f"граф workspace ещё не построен ({path})"
        stat = path.stat()
        return f"граф: {path}\nразмер: {stat.st_size} байт\nобновлён: {stat.st_mtime:.0f}"
    if action == "update":
        targets = [str(config.WORKSPACE)]
        out = _run(["update", *targets], timeout=180)
        return clip(out + f"\nграф: {graph_file()}", OUT_LIMIT)
    if action == "query":
        question = get_str(args, "query").strip()
        if not question:
            raise ToolError("для query нужен текст вопроса")
        path = _need_graph()
        cmd = ["query", question, "--graph", str(path)]
        depth = get_int(args, "depth", 0) or 0
        budget = get_int(args, "budget", 0) or 0
        if depth:
            cmd += ["--depth", str(max(1, min(6, depth)))]
        if budget:
            cmd += ["--budget", str(max(200, min(12000, budget)))]
        return _run(cmd, timeout=60)
    if action == "node":
        name = get_str(args, "name").strip()
        if not name:
            raise ToolError("для node нужно имя узла")
        return _run(["explain", name, "--graph", str(_need_graph())], timeout=45)
    if action == "path":
        source = get_str(args, "from").strip()
        target = get_str(args, "to").strip()
        if not source or not target:
            raise ToolError("для path нужны from и to")
        return _run(["path", source, target, "--graph", str(_need_graph())], timeout=45)
    if action == "god":
        return _run(["god-nodes", "--graph", str(_need_graph()), "--top", str(get_int(args, "top", 10) or 10)],
                    timeout=45)
    if action == "affected":
        name = get_str(args, "name").strip()
        if not name:
            raise ToolError("для affected нужно имя узла")
        cmd = ["affected", name, "--graph", str(_need_graph())]
        depth = get_int(args, "depth", 0) or 0
        if depth:
            cmd += ["--depth", str(max(1, min(6, depth)))]
        return _run(cmd, timeout=45)
    raise ToolError(f"неизвестное действие graph: {action}")


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args)


def register(reg: Any, app: Any) -> None:
    reg.add(Tool(
        "graph",
        "Граф workspace: структура скриптов, библиотек и проектов агента. "
        "Перед поиском по своим файлам — query/node/path; после добавления файлов — update.",
        {"status": A("Смотрю граф workspace", "read"), "update": A("Обновляю граф workspace"),
         "query": A("Ищу в графе: {query}", "read"), "node": A("Объясняю узел {name}", "read"),
         "path": A("Ищу путь {from} → {to}", "read"), "god": A("Смотрю главные узлы графа", "read"),
         "affected": A("Смотрю, что затронет {name}", "read")},
        {"query": S("вопрос к графу"), "name": S("имя узла"), "from": S("начальный узел"),
         "to": S("конечный узел"), "depth": I("глубина 1–6"), "budget": I("лимит вывода, токенов"),
         "top": I("сколько главных узлов")},
        handler, timeout=200))
