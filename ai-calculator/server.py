# -*- coding: utf-8 -*-
"""
赤石科技 · 人工智能计算器 —— 本地服务端（本地千问版）
- 只负责把算式原文转发给本地 Ollama 的 Qwen 小模型，并原样返回 AI 的答案
- 不做任何数学计算 / 不 eval / 不解析优先级
- 不读取、不调用任何云端 API key
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX = ROOT / "index.html"

# 本地 Ollama 配置：默认走 11435（避免打扰你原本的 11434 实例）
OLLAMA_HOST = os.environ.get("CHISHI_OLLAMA_HOST", "127.0.0.1:11435")
OLLAMA_BASE = os.environ.get("CHISHI_OLLAMA_BASE", "http://%s" % OLLAMA_HOST)
DEFAULT_MODEL = os.environ.get("CHISHI_MODEL", "qwen2.5:3b")
MODELS_DIR = os.environ.get("CHISHI_OLLAMA_MODELS") or os.environ.get("OLLAMA_MODELS") or ""
MAX_EXPR = 120

SYSTEM_PROMPT = (
    "你是「赤石科技·人工智能计算器」的算术核心。"
    "用户会给你一条算式或数学问题。你只负责计算并给出最终答案。\n"
    "输出规则（必须严格遵守）：\n"
    "1. 只输出最终答案本身：不要解释、不要步骤、不要推导、不要代码块、不要单位说明。\n"
    "2. 如果答案是整数，只输出整数（例如 2）；小数输出最简小数；分数用 a/b。\n"
    "3. 不要输出“答案是”“结果：”之类前缀，也不要用 Markdown。\n"
    "4. 如果有多种解释，按通常的数学运算优先级理解。\n"
    "5. 如果无法计算，只输出一句简短中文原因。"
)


def find_ollama():
    """找本机 ollama 可执行文件。"""
    for cand in (
        shutil.which("ollama"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
    ):
        if cand and Path(cand).exists():
            return str(cand)
    return ""


def ollama_up(timeout=1.5):
    try:
        with urllib.request.urlopen(OLLAMA_BASE + "/api/tags", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_ollama():
    """11435 没起来就自己拉起一个本地 Ollama（只加载 D:\\本地部署ai\\models）。"""
    if ollama_up():
        return True, "本地 Ollama 已在运行"
    exe = find_ollama()
    if not exe:
        return False, "没找到 ollama.exe"
    env = os.environ.copy()
    if MODELS_DIR:
        env["OLLAMA_MODELS"] = MODELS_DIR
    env["OLLAMA_HOST"] = OLLAMA_HOST
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            [exe, "serve"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except Exception as e:
        return False, "拉起本地 Ollama 失败：" + str(e)[:120]
    for _ in range(30):
        time.sleep(0.5)
        if ollama_up():
            return True, "已拉起本地 Ollama（%s）" % OLLAMA_HOST
    return False, "本地 Ollama 没在 20 秒内准备好"


def normalize_expression(text):
    """只做符号规范化与去空白，不做任何数学计算。"""
    text = str(text or "").strip()
    text = text.replace("×", "*").replace("÷", "/").replace("−", "-").replace("—", "-").replace("–", "-")
    text = text.replace("（", "(").replace("）", ")").replace(" ", "")
    return text[:MAX_EXPR]


def ask_local(expression):
    ok, msg = ensure_ollama()
    if not ok:
        return None, "本地千问没醒：" + msg
    payload = {
        "model": DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "算式：" + expression},
        ],
        "stream": False,
        "options": {"temperature": 0, "num_predict": 96, "num_ctx": 2048},
    }
    req = urllib.request.Request(
        OLLAMA_BASE + "/api/chat",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "Chishi-AI-Calculator/0.2-local"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        answer = str(data.get("message", {}).get("content", "")).strip()
        # 只清理代码围栏和首行前缀；不改变数学含义，不做计算
        answer = re.sub(r"^```[a-zA-Z]*\s*", "", answer)
        answer = re.sub(r"\s*```$", "", answer).strip()
        lines = [ln.strip() for ln in answer.splitlines() if ln.strip()]
        if not lines:
            return None, "本地千问交了白卷"
        answer = lines[0]
        answer = re.sub(r"^(最终答案|答案|结果|Answer)\s*[:：]\s*", "", answer, flags=re.I).strip()
        answer = answer[:100]
        return answer, None
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:260]
        except Exception:
            pass
        print("[chishi] Ollama HTTP", e.code, detail, file=sys.stderr, flush=True)
        return None, f"本地千问返回 {e.code}（{detail[:100] or '详情见终端'}）"
    except Exception as e:
        print("[chishi] Ollama error:", repr(e), file=sys.stderr, flush=True)
        return None, "本地千问连不上：" + str(e)[:100]


class Handler(BaseHTTPRequestHandler):
    server_version = "ChishiTech/0.2-local"

    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                html = INDEX.read_text(encoding="utf-8")
                self._send(200, html, "text/html; charset=utf-8")
            except Exception as e:
                self._send(500, "index.html 读取失败：" + str(e), "text/plain; charset=utf-8")
        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        elif path == "/api/health":
            self._send(200, json.dumps({
                "ok": True, "service": "chishi-ai-calculator", "mode": "local-qwen",
                "model": DEFAULT_MODEL, "ollama": ollama_up(), "endpoint": OLLAMA_BASE
            }, ensure_ascii=False))
        else:
            self._send(404, json.dumps({"ok": False, "error": "not found"}, ensure_ascii=False))

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/api/calc":
            self._send(404, json.dumps({"ok": False, "error": "not found"}, ensure_ascii=False))
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 4096:
                self._send(413, json.dumps({"ok": False, "error": "请求太大了"}, ensure_ascii=False))
                return
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            expression = normalize_expression(data.get("expression", ""))
            if not expression:
                self._send(400, json.dumps({"ok": False, "error": "算式是空的"}, ensure_ascii=False))
                return
            started = time.time()
            answer, err = ask_local(expression)
            ms = int((time.time() - started) * 1000)
            if err:
                self._send(502, json.dumps({"ok": False, "error": err}, ensure_ascii=False))
                return
            self._send(200, json.dumps({"ok": True, "expression": expression, "answer": answer, "model": DEFAULT_MODEL, "ms": ms}, ensure_ascii=False))
        except Exception as e:
            print("[chishi] handler error:", repr(e), file=sys.stderr, flush=True)
            try:
                self._send(500, json.dumps({"ok": False, "error": "服务端出了点问题：" + str(e)[:100]}, ensure_ascii=False))
            except Exception:
                pass

    def log_message(self, fmt, *args):
        print("[chishi] " + (fmt % args), flush=True)


def main():
    port = 8765
    open_browser = True
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--no-browser":
            open_browser = False
        elif a == "--port" and i + 1 < len(args):
            port = int(args[i + 1])
        elif a.startswith("--port="):
            port = int(a.split("=", 1)[1])

    ok, msg = ensure_ollama()
    server = None
    for candidate in range(port, port + 12):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    if server is None:
        print("端口都被占用了（%d-%d），请关掉旧实例或换 --port。" % (port, port + 11))
        return

    print("=" * 58)
    print("  赤石科技 · 人工智能计算器 v0.2 · 本地千问版")
    print("  本机不计算；算式交给本地 Qwen，算错不赔。")
    print("  地址：http://127.0.0.1:%d" % port)
    print("  模型：%s（%s）" % (DEFAULT_MODEL, "本地 Ollama" if ok else "未就绪"))
    print("  提示：%s" % msg)
    print("  不读取、不调用任何云端 API key。")
    print("=" * 58)
    print("  按 Ctrl+C 停止。")
    if open_browser:
        def _open():
            time.sleep(0.6)
            try:
                webbrowser.open("http://127.0.0.1:%d" % port)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n赤石科技下班了。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
