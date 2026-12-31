#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打开浙大统一身份认证（CAS）并抓取浙大体艺登录凭证到 config.json。

两种模式：
  1. 有 Playwright（推荐，自动抓取）：
       pip install playwright
       python3 -m playwright install chromium
       python3 zdty_login.py --config config.json
  2. 没有 Playwright / --manual：
       python3 zdty_login.py --config config.json --manual
     脚本会打开系统浏览器，你完成 CAS 登录后把页面源码中的 jwtToken
     （或 getUserName 那一行的整段）粘贴回来。

本脚本不依赖浙大体艺 App；统一认证页面由浏览器正常完成（密码/验证码都由你输入）。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import tempfile
import time
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAS_URL = (
    "https://zjuam.zju.edu.cn/cas/login"
    "?service=http://www.tyys.zju.edu.cn/cgapp-server/cas/appLogin"
)
DEFAULT_CONFIG = HERE / "config.json"


def parse_login_blob(blob: str, current_xh: str | None = None):
    """从登录成功页 HTML 或 token 字符串中解析 (xh, token, secret, exp)。"""
    blob = blob.strip()
    token = None
    user = None
    m = re.search(r"jwtToken['\"]?\s*[:=]\s*['\"]([^'\"]+)['\"]", blob)
    if m:
        token = m.group(1)
    if not token:
        m = re.search(r"getUserName\(\s*['\"]?([^,'\"\s\)]+)['\"]?\s*,\s*['\"]?([^'\"\s\)]+)['\"]?\s*\)", blob)
        if m:
            user, token = m.group(1), m.group(2)
    if not token:
        # raw token pasted directly (JWT 3 parts + secret + timestamp)
        cand = blob.strip()
        if cand.count(".") >= 4 and cand.rsplit(".", 1)[-1].isdigit() and cand.split(".")[-2].startswith("AAAA"):
            token = cand
    if not token:
        raise ValueError("未找到 jwtToken / getUserName 凭据")
    parts = token.split(".")
    if len(parts) < 5 or not parts[-1].isdigit():
        raise ValueError("token 格式不符（应为 JWT.secret.timestamp 共 5 段）")
    cg = ".".join(parts[:-2])
    secret = parts[-2]
    exp = parts[-1]
    if not secret.startswith("AAAA"):
        raise ValueError("secret 段不以 AAAA 开头，可能复制不完整")
    if not user:
        m = re.search(r"['\"]username['\"]\s*:\s*['\"]([^'\"]+)['\"]", blob)
        user = m.group(1) if m else None
    if not user:
        try:
            payload = cg.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            user = json.loads(base64.urlsafe_b64decode(payload)).get("sub")
        except Exception:
            pass
    user = user or current_xh or ""
    return user, cg, secret, exp


def _load_existing_config(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            raw = None
        if not isinstance(raw, dict):
            raise ValueError("not a JSON object")
        return raw
    except Exception as e:
        backup = path.with_name(path.name + ".corrupt-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8])
        try:
            os.replace(path, backup)
            try:
                os.chmod(backup, 0o600)
            except OSError:
                pass
        except Exception:
            backup = None
        raise SystemExit(f"config 无法解析（{e}），已备份到 {backup}")


def _write_config_atomic(path: Path, cfg: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def update_config(path: Path, xh: str, token: str, secret: str, exp: str):
    cfg = _load_existing_config(path)
    cfg.update({
        "token": token,
        "secret": secret,
        "xh": xh or cfg.get("xh", ""),
        "exp": exp,
        "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    cfg.setdefault("phone_version", "")
    cfg.setdefault("athlete_name", "")
    _write_config_atomic(path, cfg)
    print("已写入", path)


def _manual(config: Path, current_xh: str | None):
    print("正在打开系统默认浏览器到浙大统一身份认证…")
    try:
        webbrowser.open(CAS_URL, new=1)
    except Exception as e:
        print("无法自动打开浏览器：", e)
    print("\n请完成登录；登录成功后页面会跳到 cgapp-server/cas/appLogin。")
    print("在该页面按 Ctrl+U (Windows) 或 Cmd+Option+U (Mac) 查看源码，")
    print("找到含 jwtToken 或 getUserName 的那一行，整行复制粘贴到下面，回车结束：\n")
    blob = sys.stdin.read()
    xh, token, secret, exp = parse_login_blob(blob, current_xh)
    update_config(config, xh, token, secret, exp)
    print("登录凭证已保存")


def _playwright(config: Path, current_xh: str | None, timeout: int) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("未安装 Playwright：", e)
        print("可执行: python3 -m pip install -r requirements.txt")
        print("或者运行: python3 zdty_login.py --manual")
        return 2

    state = {"result": None, "closed": False, "debug": False}

    def try_body(blob: str, tag: str = ""):
        if state["result"] or not blob:
            return
        try:
            state["result"] = parse_login_blob(blob, current_xh)
            print("捕获到登录凭证", tag, flush=True)
        except Exception:
            if "jwtToken" in blob or "getUserName" in blob:
                state["debug"] = True
                print("响应中出现了 jwtToken/getUserName，但格式未识别:", tag, "len=", len(blob), flush=True)

    def attach(page):
        def on_response(resp):
            try:
                url = resp.url
                if "appLogin" in url or "tyys.zju.edu.cn" in url or "zjuam" in url:
                    if resp.request.resource_type in ("document", "xhr", "fetch"):
                        body = resp.text()
                        try_body(body, f"response {resp.status} {url[:80]}")
            except Exception:
                pass
        def on_close(_):
            print("页面已关闭", flush=True)
        page.on("response", on_response)
        page.on("close", on_close)

    with sync_playwright() as p:
        browser = None
        last_err = None
        for kwargs in ({"channel": "chrome"}, {}, {"channel": "msedge"}):
            try:
                browser = p.chromium.launch(headless=False, args=["--start-maximized"], **kwargs)
                print("已启动浏览器:", kwargs.get("channel", "chromium"), flush=True)
                break
            except Exception as e:
                last_err = e
        if browser is None:
            print("无法启动浏览器：", last_err)
            return 2
        ctx = browser.new_context(viewport=None)
        ctx.on("page", attach)
        page = ctx.new_page()
        attach(page)
        # 参考 Autovisor：只等导航 commit，不等页面所有资源 domcontentloaded，
        # 否则 zjuam 某些静态资源慢时会一直转圈/超时。
        try:
            page.goto(CAS_URL, wait_until="commit", timeout=30000)
        except Exception as e:
            print("页面导航未完成，但仍会继续等待登录:", e, flush=True)
        print("浏览器已打开 CAS；请完成登录（学号/密码/验证码），脚本会自动抓取…", flush=True)
        deadline = time.time() + timeout
        while time.time() < deadline and not state["result"]:
            pages = [pg for pg in ctx.pages if not pg.is_closed()]
            if not pages:
                print("浏览器页面已全部关闭，停止等待", flush=True)
                break
            for pg in pages:
                try:
                    html = pg.content()
                    try_body(html, "page.content " + pg.url[:80])
                    if not state["result"]:
                        v = pg.evaluate("window.__zdty_login || null")
                        if v and v.get("token"):
                            try_body(v["token"], "window var")
                except Exception:
                    pass
            time.sleep(0.8)
        try:
            browser.close()
        except Exception:
            pass
        if not state["result"]:
            print("未捕获到登录凭证（浏览器关闭或超时）")
            return 3
        xh, token, secret, exp = state["result"]
        update_config(config, xh, token, secret, exp)
        print("登录成功，已保存到", config)
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="浙大体艺独立 CAS 登录助手（无 GUI 窗口，仅唤起浏览器）")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--manual", action="store_true", help="不用 Playwright，用默认浏览器+手动粘贴源码")
    ap.add_argument("--token-string", default=None, help="直接给 jwtToken 字符串/含 token 的 HTML，解析后保存退出")
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args(argv)
    config = Path(a.config)
    current_xh = None
    if config.exists():
        current_xh = _load_existing_config(config).get("xh")
    if a.token_string is not None:
        xh, token, secret, exp = parse_login_blob(a.token_string, current_xh)
        update_config(config, xh, token, secret, exp)
        print("已解析并保存登录凭证")
        return 0
    if a.manual:
        _manual(config, current_xh)
        return 0
    return _playwright(config, current_xh, a.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
