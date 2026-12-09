"""HTTP 服务：路由分发、静态资源、会话校验、统一错误处理。

启动：python -m app.server            （默认 http://127.0.0.1:8080）
局域网访问：设置环境变量 EC_HOST=0.0.0.0 后再启动，并用本机内网 IP 访问。
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
import time
import traceback
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import (
    advisor, api, api_decision, auth, db, demo, file_store, harness,
    ops_loop, overhead, pdd_api, rag, roi_board,
)
from .pdd_api import PddError
from .sync import now_iso

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PORT = int(os.environ.get("EC_PORT", "8080"))
HOST = os.environ.get("EC_HOST", "127.0.0.1")

PUBLIC_PREFIXES = ("/assets/", "/oauth/callback")
PUBLIC_PATHS = {"/", "/index.html", "/login", "/favicon.ico", "/api/auth/login", "/api/health"}


class Route:
    def __init__(self, method: str, pattern: str, handler, admin_only: bool = False):
        self.method = method
        self.regex = re.compile("^" + pattern + "$")
        self.handler = handler
        self.admin_only = admin_only


def _settings_admin(body: dict, user: dict, q: dict) -> dict:
    return api.settings_save_app(body)


ROUTES: list[Route] = [
    Route("POST", r"/api/auth/login", lambda q, b, u: auth.login(
        b.get("username", ""), b.get("password", ""), q.get("_ip", ""), q.get("_ua", "")), ),
    Route("POST", r"/api/auth/logout", lambda q, b, u: {"ok": True}),
    Route("GET", r"/api/auth/me", lambda q, b, u: {"user": u}),
    Route("POST", r"/api/auth/password", lambda q, b, u: api_change_password(b, u)),
    Route("GET", r"/api/overview", lambda q, b, u: api.overview(q)),
    Route("GET", r"/api/roi-board", lambda q, b, u: roi_board.from_query(q)),
    Route("POST", r"/api/roi-board/advise",
          lambda q, b, u: advisor.from_query({**q, **(b or {})}), admin_only=True),
    # 顾问 Harness：固定开销 / 核算快照 / 一日工作流 / 交付件
    Route("GET", r"/api/overhead", lambda q, b, u: api_overhead_list(q)),
    Route("POST", r"/api/overhead", lambda q, b, u: api_overhead_upsert(b), admin_only=True),
    Route("DELETE", r"/api/overhead/(?P<id>\d+)",
          lambda q, b, u: api_overhead_delete(int(q["_id"])), admin_only=True),
    Route("GET", r"/api/accounting", lambda q, b, u: api_accounting(q)),
    Route("POST", r"/api/workflow/run",
          lambda q, b, u: harness.from_query({**q, **(b or {})}), admin_only=True),
    Route("POST", r"/api/ops/daily",
          lambda q, b, u: ops_loop.from_query({**q, **(b or {})}), admin_only=True),
    Route("GET", r"/api/ops/today", lambda q, b, u: ops_loop.today_actions(
        as_of=q.get("as_of") or None, shop_id=_shop_id_from_q(q))),
    Route("GET", r"/api/deliverable/latest", lambda q, b, u: api_deliverable_latest()),
    Route("GET", r"/api/report", lambda q, b, u: api.report(q)),
    Route("GET", r"/api/ad", lambda q, b, u: api.ad_review(q)),
    Route("GET", r"/api/goods", lambda q, b, u: api.goods_list(q)),
    Route("GET", r"/api/orders", lambda q, b, u: api.orders_list(q)),
    Route("GET", r"/api/competitors", lambda q, b, u: api.competitors(q)),
    Route("POST", r"/api/competitors", lambda q, b, u: api.competitors(q, b, "POST")),
    Route("PUT", r"/api/competitors/(?P<id>\d+)", lambda q, b, u: api.competitors(q, b, "PUT", int(q["_id"]))),
    Route("DELETE", r"/api/competitors/(?P<id>\d+)", lambda q, b, u: api.competitors(q, b, "DELETE", int(q["_id"]))),
    Route("GET", r"/api/settings", lambda q, b, u: api.settings_get()),
    Route("POST", r"/api/settings/app", lambda q, b, u: api.settings_save_app(b), admin_only=True),
    Route("POST", r"/api/settings/demo", lambda q, b, u: demo.seed_demo(force=True), admin_only=True),
    Route("POST", r"/api/settings/clear-demo", lambda q, b, u: (demo.clear_demo(), {"ok": True})[1], admin_only=True),
    Route("GET", r"/api/settings/auth-url", lambda q, b, u: api.auth_url(), admin_only=True),
    Route("GET", r"/api/sync/selftest", lambda q, b, u: pdd_api.selftest()),
    Route("POST", r"/api/sync/run", lambda q, b, u: api.run_sync_api(b), admin_only=True),
    # 决策中心
    Route("GET", r"/api/decision", lambda q, b, u: api_decision.decision_list(q)),
    Route("POST", r"/api/decision/generate",
          lambda q, b, u: api_decision.decision_generate(q, b, u), admin_only=True),
    Route("POST", r"/api/decision/approve",
          lambda q, b, u: api_decision.decision_approve(q, b, u), admin_only=True),
    Route("POST", r"/api/decision/reject",
          lambda q, b, u: api_decision.decision_reject(q, b, u), admin_only=True),
    Route("GET", r"/api/decision/preview", lambda q, b, u: api_decision.decision_preview(q)),
    Route("POST", r"/api/decision/execute",
          lambda q, b, u: api_decision.decision_execute(q, b, u), admin_only=True),
    Route("POST", r"/api/decision/rollback",
          lambda q, b, u: api_decision.decision_rollback(q, b, u), admin_only=True),
    Route("GET", r"/api/executions", lambda q, b, u: api_decision.executions_list(q)),
    # 成本与参数
    Route("GET", r"/api/costs", lambda q, b, u: api_decision.costs_list(q)),
    Route("POST", r"/api/costs/import",
          lambda q, b, u: api_decision.costs_import(q, b, u), admin_only=True),
    Route("POST", r"/api/costs/jst-sync",
          lambda q, b, u: api_decision.costs_jst_sync(q, b, u), admin_only=True),
    Route("GET", r"/api/params", lambda q, b, u: api_decision.params_get()),
    Route("POST", r"/api/params", lambda q, b, u: api_decision.params_save(q, b, u), admin_only=True),
    Route("GET", r"/api/llm/test", lambda q, b, u: api_decision.llm_test(q)),
    Route("POST", r"/api/llm/explain",
          lambda q, b, u: api_decision.llm_explain(q, b, u), admin_only=True),
    # 方法知识库 RAG
    Route("GET", r"/api/rag/status", lambda q, b, u: api_rag_status()),
    Route("GET", r"/api/rag/search", lambda q, b, u: api_rag_search(q)),
    Route("POST", r"/api/rag/reindex", lambda q, b, u: api_rag_reindex(b), admin_only=True),
    Route("POST", r"/api/rag/ingest-url", lambda q, b, u: api_rag_ingest_url(b), admin_only=True),
    # 账号文件夹数据源
    Route("GET", r"/api/files/status", lambda q, b, u: file_store.tree_status()),
    Route("POST", r"/api/files/refresh", lambda q, b, u: api_files_refresh(b), admin_only=True),
    Route("GET", r"/api/health", lambda q, b, u: {
        "ok": True, "time": now_iso(),
        "demo": demo.has_demo(), "pdd_configured": pdd_api.is_configured(),
        "shops": db.query_one("SELECT COUNT(*) AS n FROM shops")["n"],
        "rag": rag.stats(),
    }),
]


def api_rag_status() -> dict:
    rag.ensure_index()
    return {"ok": True, **rag.stats(), "docs": rag.list_docs()}


def api_rag_search(q: dict) -> dict:
    query = (q.get("q") or q.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "缺少 q", "hits": []}
    top_k = 6
    try:
        top_k = int(q.get("top") or 6)
    except (TypeError, ValueError):
        top_k = 6
    hits = rag.retrieve(query, top_k=top_k, tags=q.get("tags") or None)
    return {"ok": True, "query": query, "hits": hits}


def api_rag_reindex(body: dict | None) -> dict:
    body = body or {}
    force = bool(body.get("force", True))
    result = rag.ensure_index(force=force)
    return {"ok": True, **result, "stats": rag.stats()}


def api_rag_ingest_url(body: dict | None) -> dict:
    body = body or {}
    url = (body.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "请提供 http(s) 链接"}
    result = rag.ingest_url(url, save=bool(body.get("save", True)))
    result["stats"] = rag.stats()
    return result


def api_files_refresh(body: dict | None) -> dict:
    body = body or {}
    result = file_store.refresh(
        account=(body.get("account") or None),
        shop_name=(body.get("shop") or body.get("shop_name") or None),
    )
    result["tree"] = file_store.tree_status()
    return result


def api_change_password(body: dict, user: dict | None) -> dict:
    if not user:
        raise api.ApiError("未登录", 401, "unauthorized")
    ok, message = auth.change_password(user["id"], body.get("old") or "", body.get("new") or "")
    if not ok:
        raise api.ApiError(message)
    return {"ok": True, "message": message}


def _shop_id_from_q(q: dict) -> int | None:
    raw = q.get("shop")
    if raw in (None, "", "all", "0"):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise api.ApiError("shop 参数不正确")


def api_accounting(q: dict) -> dict:
    return harness.accounting_snapshot(as_of=q.get("as_of") or None, shop_id=_shop_id_from_q(q))


def api_overhead_list(q: dict) -> dict:
    shop_id = _shop_id_from_q(q)
    month = q.get("month") or None
    rows = overhead.list_overhead(shop_id=shop_id, month=month)
    return {
        "rows": rows,
        "month": month,
        "total_fen": sum(r.get("total") or 0 for r in rows),
    }


def api_overhead_upsert(body: dict) -> dict:
    body = body or {}
    try:
        shop_id = int(body.get("shop_id"))
    except (TypeError, ValueError):
        raise api.ApiError("shop_id 必填")
    month = (body.get("month") or "").strip()
    if len(month) < 7:
        raise api.ApiError("month 格式应为 YYYY-MM")
    row = overhead.upsert(
        shop_id, month,
        rent=body.get("rent") or 0,
        labor=body.get("labor") or 0,
        warehouse=body.get("warehouse") or 0,
        other=body.get("other") or 0,
        min_qty=body.get("min_qty") or 0,
        note=body.get("note") or "",
    )
    return {"ok": True, "row": row}


def api_overhead_delete(oid: int) -> dict:
    overhead.delete(oid)
    return {"ok": True}


def api_deliverable_latest() -> dict:
    latest_md = os.path.join(harness.DELIVER_DIR, "latest.md")
    latest_json = None
    if os.path.isdir(harness.DELIVER_DIR):
        jsons = sorted(
            (f for f in os.listdir(harness.DELIVER_DIR) if f.endswith(".json")),
            reverse=True,
        )
        if jsons:
            latest_json = os.path.join(harness.DELIVER_DIR, jsons[0])
    pack = None
    if latest_json and os.path.isfile(latest_json):
        with open(latest_json, encoding="utf-8") as fh:
            pack = json.load(fh)
    md = ""
    if os.path.isfile(latest_md):
        with open(latest_md, encoding="utf-8") as fh:
            md = fh.read()
    return {
        "exists": bool(md or pack),
        "md": md,
        "pack": pack,
        "paths": {
            "latest_md": latest_md if os.path.isfile(latest_md) else None,
            "latest_json": latest_json if latest_json and os.path.isfile(latest_json) else None,
        },
    }


class Server(ThreadingHTTPServer):
    # 不允许端口复用：否则旧进程还在时新进程会「看起来启动成功」，
    # 请求却随机落到旧代码上，非常难排查。
    allow_reuse_address = False
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    server_version = "ECConsole/1.0"
    protocol_version = "HTTP/1.1"

    # ---------- 基础 ----------
    def log_message(self, fmt: str, *args) -> None:  # 精简访问日志
        sys.stdout.write("[%s] %s\n" % (now_iso(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str, extra: list[tuple[str, str]] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in extra or []:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload, extra: list[tuple[str, str]] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (ValueError, UnicodeDecodeError):
            raise api.ApiError("请求体不是合法 JSON")

    def _cookie_token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:  # noqa: BLE001
            return None
        morsel = jar.get(auth.SESSION_COOKIE)
        return morsel.value if morsel else None

    # ---------- 分发 ----------
    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_HEAD(self) -> None:
        self._dispatch("GET")

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/") or path in {"/oauth/callback", "/dev/login"}:
                self._handle_api(method, path, parse_qs(parsed.query))
            else:
                self._handle_static(path)
        except api.ApiError as exc:
            self._json(exc.status, {"error": exc.message, "code": exc.code})
        except PddError as exc:
            self._json(502, {"error": str(exc), "code": exc.code})
        except BrokenPipeError:
            pass
        except Exception:  # noqa: BLE001
            tb = traceback.format_exc()
            os.makedirs(db.DATA_DIR, exist_ok=True)
            with open(os.path.join(db.DATA_DIR, "error.log"), "a", encoding="utf-8") as fh:
                fh.write(f"\n[{now_iso()}] {method} {path}\n{tb}\n")
            self._json(500, {"error": "服务器内部错误，详情见 data/error.log", "code": "internal"})

    # ---------- API ----------
    def _handle_api(self, method: str, path: str, qs: dict) -> None:
        q = {k: v[0] for k, v in qs.items()}
        token = self._cookie_token()
        user = auth.current_user(token)

        if method == "POST" and path == "/api/auth/login":
            body = self._body()
            result = auth.login(body.get("username", ""), body.get("password", ""),
                                self.client_address[0], self.headers.get("User-Agent", ""))
            if not result:
                self._json(401, {"error": "用户名或密码不正确", "code": "bad_credentials"})
                return
            cookie = (f"{auth.SESSION_COOKIE}={result['token']}; Path=/; HttpOnly; "
                      f"SameSite=Lax; Max-Age={auth.SESSION_DAYS * 86400}")
            self._json(200, result, [("Set-Cookie", cookie)])
            return

        if method == "POST" and path == "/api/auth/logout":
            auth.logout(token)
            cookie = f"{auth.SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
            self._json(200, {"ok": True}, [("Set-Cookie", cookie)])
            return

        # 本地调试用：需显式设置环境变量 EC_DEV_LOGIN=1 才生效，默认关闭
        if method == "GET" and path == "/dev/login":
            if os.environ.get("EC_DEV_LOGIN") != "1":
                self._json(404, {"error": "not found"})
                return
            user = db.query_one("SELECT * FROM users ORDER BY id LIMIT 1")
            if not user:
                self._json(400, {"error": "还没有账号"})
                return
            sess = auth.create_session(user["id"], "dev", "dev-login")
            cookie = (f"{auth.SESSION_COOKIE}={sess['token']}; Path=/; HttpOnly; "
                      f"SameSite=Lax; Max-Age={auth.SESSION_DAYS * 86400}")
            self._send(302, b"", "text/plain; charset=utf-8",
                       [("Set-Cookie", cookie), ("Location", "/")])
            return

        if path == "/oauth/callback":
            code, state = q.get("code", ""), q.get("state", "")
            if not code:
                self._json(400, {"error": "授权回调缺少 code"})
                return
            result = api.oauth_callback(code, state)
            page = ("<html><meta charset='utf-8'><body style='font-family:system-ui;padding:40px'>"
                    f"<h2>授权成功</h2><p>店铺：{result.get('mall_name','')}</p>"
                    "<p>可以关闭此页，回到中台点击「同步数据」。</p>"
                    "<p><a href='/'>返回中台</a></p></body></html>")
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            return

        if path == "/api/health":
            self._json(200, {
                "ok": True, "time": now_iso(),
                "demo": demo.has_demo(), "pdd_configured": pdd_api.is_configured(),
                "shops": db.query_one("SELECT COUNT(*) AS n FROM shops")["n"],
            })
            return

        if not user:
            self._json(401, {"error": "登录已过期，请重新登录", "code": "unauthorized"})
            return

        if user.get("must_change") and path not in {"/api/auth/me", "/api/auth/password", "/api/auth/logout"}:
            self._json(403, {"error": "请先修改初始密码", "code": "must_change_password"})
            return

        # 文件下载类接口（不参与 JSON 路由）
        if method == "GET" and path == "/api/export/daily.csv":
            filename, blob = api.export_daily_csv(q)
            disposition = ('attachment; filename="daily.csv"; '
                           f"filename*=UTF-8''{quote(filename)}")
            self._send(200, blob, "text/csv; charset=utf-8", [("Content-Disposition", disposition)])
            return
        if method == "GET" and path == "/api/costs/template.csv":
            filename, blob = api_decision.costs_template()
            disposition = ('attachment; filename="cost_template.csv"; '
                           f"filename*=UTF-8''{quote(filename)}")
            self._send(200, blob, "text/csv; charset=utf-8", [("Content-Disposition", disposition)])
            return

        for route in ROUTES:
            if route.method != method:
                continue
            m = route.regex.match(path)
            if not m:
                continue
            if route.admin_only and user["role"] != "admin":
                self._json(403, {"error": "需要管理员权限"})
                return
            body = self._body() if method in {"POST", "PUT"} else {}
            q.update({"_id": m.groupdict().get("id", ""), "_ip": self.client_address[0],
                      "_ua": self.headers.get("User-Agent", "")})
            result = route.handler(q, body, user)
            self._json(200, result)
            return
        self._json(404, {"error": f"接口不存在：{method} {path}"})

    # ---------- 静态 ----------
    def _handle_static(self, path: str) -> None:
        if path == "/":
            path = "/index.html"
        safe = os.path.normpath(path).lstrip("\\/").replace("/", os.sep)
        full = os.path.join(STATIC_DIR, safe)
        if not os.path.abspath(full).startswith(os.path.abspath(STATIC_DIR)) or not os.path.isfile(full):
            # SPA 回退：未知路径一律返回 index.html，由前端路由处理
            full = os.path.join(STATIC_DIR, "index.html")
            if not os.path.isfile(full):
                self._send(404, b"not found", "text/plain")
                return
        ext = os.path.splitext(full)[1].lower()
        mime_map = {
            ".js": "application/javascript",
            ".mjs": "application/javascript",
            ".css": "text/css",
            ".html": "text/html",
            ".json": "application/json",
            ".svg": "image/svg+xml",
            ".map": "application/json",
        }
        ctype = mime_map.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in {"application/javascript", "application/json"}:
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            body = fh.read()
        # html/js 开发期禁缓存，否则改导航文案/看板后浏览器仍显示旧版
        cache = "no-store" if ext in {".html", ".js", ".mjs", ".css"} else "public, max-age=3600"
        self._send(200, body, ctype, [("Cache-Control", cache)])


def _listening_pids(port: int) -> list[int]:
    """查出占用指定 TCP 端口（LISTEN）的 PID。"""
    pids: set[int] = set()
    want = str(port)
    if sys.platform == "win32":
        try:
            out = subprocess.check_output(
                ["netstat", "-ano", "-p", "tcp"],
                text=True, encoding="utf-8", errors="ignore",
            )
        except (OSError, subprocess.CalledProcessError):
            return []
        for line in out.splitlines():
            if "LISTENING" not in line.upper():
                continue
            parts = line.split()
            if len(parts) < 5:
                continue
            local = parts[1]
            # 精确匹配端口，避免 8080 误伤 80801
            port_s = local.rsplit(":", 1)[-1]
            if port_s != want:
                continue
            try:
                pid = int(parts[-1])
            except ValueError:
                continue
            if pid > 0:
                pids.add(pid)
    else:
        try:
            out = subprocess.check_output(
                ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
                text=True, encoding="utf-8", errors="ignore",
            )
            for tok in out.split():
                try:
                    pid = int(tok)
                except ValueError:
                    continue
                if pid > 0:
                    pids.add(pid)
        except (OSError, subprocess.CalledProcessError):
            return []
    return sorted(pids)


def free_port(port: int) -> list[int]:
    """若端口被占用则强制结束占用进程，返回已杀掉的 PID。"""
    mine = os.getpid()
    killed: list[int] = []
    for pid in _listening_pids(port):
        if pid == mine:
            continue
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)],
                    capture_output=True, text=True, check=False,
                )
            else:
                os.kill(pid, 9)
            killed.append(pid)
        except OSError:
            continue
    if killed:
        # 等系统释放端口
        for _ in range(20):
            time.sleep(0.1)
            if not _listening_pids(port):
                break
    return killed


def bootstrap() -> None:
    db.init_db()
    auth.cleanup_sessions()
    created = auth.ensure_admin()
    if created:
        print(f"[初始化] 已创建管理员账号 {created[0]}，密码见 data/初始密码.txt")
    rag_stat = rag.ensure_index()
    if not rag_stat.get("skipped"):
        print(f"[初始化] 方法知识库：{rag_stat.get('docs', 0)} 篇 / {rag_stat.get('chunks', 0)} 块")
    file_shops = 0
    try:
        fs = file_store.maybe_autoload()
        if fs:
            file_shops = len(fs.get("shops") or [])
            print(f"[初始化] 账号文件夹：{file_shops} 店已刷新 "
                  f"（{fs.get('elapsed_ms', 0)} ms）")
            if fs.get("shared", {}).get("sample_formula"):
                pass
    except Exception as exc:  # noqa: BLE001
        print(f"[初始化] 账号文件夹刷新失败：{exc}")
    # 有真实文件夹数据时，绝不灌演示数据
    if file_shops == 0 and not demo.has_demo() and not db.query_one("SELECT COUNT(*) AS n FROM shops")["n"]:
        result = demo.seed_demo()
        print(f"[初始化] 已生成演示数据：{result.get('orders')} 条订单 / {result.get('ads')} 条推广日报")
        print("[初始化] 接入真实店铺后，在「设置 → 演示数据」中清空即可。")


def main() -> None:
    occupied = _listening_pids(PORT)
    if occupied:
        print(f"[初始化] 端口 {PORT} 被占用（PID {', '.join(map(str, occupied))}），正在结束旧进程…")
        killed = free_port(PORT)
        if killed:
            print(f"[初始化] 已结束旧进程：{', '.join(map(str, killed))}")
        left = _listening_pids(PORT)
        if left:
            print("=" * 56)
            print(f"  启动失败：端口 {PORT} 仍被占用（PID {', '.join(map(str, left))}）")
            print(f"  请手动结束，或换端口：set EC_PORT=8099 && python -m app.server")
            print("=" * 56)
            sys.exit(1)

    bootstrap()
    try:
        server = Server((HOST, PORT), Handler)
    except OSError as exc:
        # 启动窗口期又被抢了：再杀一次后重试一次
        print(f"[初始化] 绑定 {PORT} 失败，再清一次占用后重试…（{exc}）")
        free_port(PORT)
        try:
            server = Server((HOST, PORT), Handler)
        except OSError as exc2:
            print("=" * 56)
            print(f"  启动失败：端口 {PORT} 被占用（{exc2}）")
            print(f"  或换个端口：set EC_PORT=8099 && python -m app.server")
            print("=" * 56)
            sys.exit(1)
    shown = "127.0.0.1" if HOST in {"127.0.0.1", "0.0.0.0"} else HOST
    print("=" * 56)
    print(f"  电商运营中台已启动： http://{shown}:{PORT}")
    print(f"  数据目录： {db.DATA_DIR}")
    print("  按 Ctrl+C 停止")
    print("=" * 56)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        server.server_close()


if __name__ == "__main__":
    main()
