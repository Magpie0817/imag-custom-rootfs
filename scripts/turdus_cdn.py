#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
乌鸫降级 Turdus Merula (Windows) —— tether 模式本地 CDN

背景：
  turdusmerula.exe 的 tether 模式（-o）除了本地 IPSW，还需要从“当前仍在签名的最新版本”
  （iPhone9,1 目前是 15.8.8 / 19H422）取 RestoreSEP / Base 等组件。
  它会先访问 https://api.ipsw.me/v4/device/iPhone9,1 拿签名列表，再用 fragmentzip
  直接打开列表里的 Apple CDN 的 https 直链。Windows 上 libfragmentzip 的 HTTPS
  经常打不开，于是报错：  Could not open fragmentzip

本脚本在本地起两个服务绕过它：
  127.0.0.1:8765  —— 伪装 api.ipsw.me（/iPhone9,1），返回的固件 url 指向本机 8766
  127.0.0.1:8766  —— Range 服务器，路径 /15.8.8.ipsw：
                       * 如果本机找到 15.8.8 的 IPSW 文件 → 直接从磁盘读（最快，离线也可）
                       * 找不到 → 用 Python 的 urllib 代理转发到 Apple CDN（走系统证书）
  然后给 turdus 加参数  --api-url http://127.0.0.1:8765  即可。

用法（先装好 Python 3，本窗口保持打开）：
  python turdus_cdn.py
  python turdus_cdn.py D:\\路径\\iPhone_4.7_P3_15.8.8_19H422_Restore.ipsw   （指定本地 15.8.8 固件）
  可选：--proxy 强制走 CDN 代理（忽略本地文件）

注意：tether 恢复本身还需要
  1) 先运行 usbmuxd_lite.exe
  2) 环境变量 USBMUXD_SOCKET_ADDRESS=127.0.0.1:27016
  3) turdusmerula.exe 命令行加 --api-url http://127.0.0.1:8765
"""
import http.server
import json
import os
import re
import socketserver
import ssl
import sys
import threading
import urllib.error
import urllib.request

DEVICE = "iPhone9,1"
API_UPSTREAM = "https://api.ipsw.me/v4/device/" + DEVICE

API_PORT = 8765
FILE_PORT = 8766

STATE = {
    "api_json": b"{}",
    "size": 0,          # 15.8.8 ipsw 总大小
    "local_path": None,  # 本地文件路径（None 则走代理）
    "upstream": None,    # Apple CDN 直链
}

SSL_CTX = None


def make_ctx():
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx
    except Exception:
        return ssl._create_unverified_context()


def urlopen_retry(req, timeout=90):
    global SSL_CTX
    if SSL_CTX is None:
        SSL_CTX = make_ctx()
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX)
    except urllib.error.HTTPError:
        raise
    except Exception:
        # 证书链问题时的兜底：忽略校验（只用于访问 Apple CDN / api.ipsw.me 取数据）
        ctx = ssl._create_unverified_context()
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def log(msg):
    print(msg, flush=True)


def find_local_ipsw(size, hint_dir):
    """在常见目录（含它们的一层子目录）里找和签名版大小完全一致的 *.ipsw（防止错拿 12.0 之类）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    cwd = os.getcwd()
    roots = []
    for d in (cwd, here, hint_dir, os.path.dirname(cwd), os.path.dirname(here)):
        if d and d not in roots:
            roots.append(d)
    dirs = []
    for d in roots:
        if d not in dirs:
            dirs.append(d)
        try:
            for name in os.listdir(d):
                sub = os.path.join(d, name)
                try:
                    if os.path.isdir(sub) and sub not in dirs:
                        dirs.append(sub)
                except OSError:
                    pass
        except OSError:
            pass
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            if not n.lower().endswith(".ipsw"):
                continue
            p = os.path.join(d, n)
            try:
                if os.path.isfile(p) and os.path.getsize(p) == size:
                    return p
            except OSError:
                pass
    return None


def prepare(local_override=None, force_proxy=False):
    req = urllib.request.Request(API_UPSTREAM, headers={"User-Agent": "curl/8.8.0"})
    with urlopen_retry(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))

    fws = [f for f in data.get("firmwares", []) if f.get("signed")]
    if not fws:
        raise RuntimeError("api.ipsw.me 没返回任何仍在签名的固件")
    latest = fws[0]  # api.ipsw.me 按版本倒序，第一个就是当前签名的最新版
    size = int(latest.get("filesize") or 0)
    upstream = latest.get("url")
    if not upstream:
        raise RuntimeError("签名固件缺少 url 字段: %r" % (latest,))

    local_path = None
    if local_override:
        local_path = local_override if os.path.isfile(local_override) else None
        if local_override and not local_path:
            log("[!] 指定的本地 IPSW 不存在: %s" % local_override)
    if not local_path and not force_proxy:
        local_path = find_local_ipsw(size, os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else None)

    STATE["size"] = size
    STATE["upstream"] = upstream
    STATE["local_path"] = local_path

    out = dict(data)
    one = dict(latest)
    one["url"] = "http://127.0.0.1:%d/15.8.8.ipsw" % FILE_PORT
    out["firmwares"] = [one]
    STATE["api_json"] = json.dumps(out).encode("utf-8")

    log("=" * 66)
    log(" 乌鸫 tether 本地 CDN 已启动（请保持此窗口打开）")
    log("=" * 66)
    log(" 签名固件版本 : %s (build %s), %d bytes" % (latest.get("version"), latest.get("buildid"), size))
    log(" API 服务     : http://127.0.0.1:%d/%s" % (API_PORT, DEVICE))
    if local_path:
        log(" 文件服务     : http://127.0.0.1:%d/15.8.8.ipsw  <- 本地文件 %s" % (FILE_PORT, local_path))
    else:
        log(" 文件服务     : http://127.0.0.1:%d/15.8.8.ipsw  <- Apple CDN 代理" % FILE_PORT)
        log("                %s" % upstream)
    log("-" * 66)
    log(" 给 turdusmerula.exe 加参数：  --api-url http://127.0.0.1:%d" % API_PORT)
    log(" 还需要：先运行 usbmuxd_lite.exe，并设置环境变量")
    log("         USBMUXD_SOCKET_ADDRESS=127.0.0.1:27016")
    log("=" * 66)


# ---------------- 8765: 伪装 api.ipsw.me ----------------
class ApiHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _reply(self, with_body):
        body = STATE["api_json"]
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if with_body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

    def do_GET(self):
        self._reply(True)

    def do_HEAD(self):
        self._reply(False)


# ---------------- 8766: Range 文件 / CDN 代理 ----------------
class FileHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ---- 本地文件 ----
    def _serve_local(self, head, path, size):
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        status = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
            if m:
                if m.group(1) == "" and m.group(2) != "":
                    start = max(0, size - int(m.group(2)))
                else:
                    start = int(m.group(1) or 0)
                    if m.group(2) != "":
                        end = min(int(m.group(2)), size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Connection", "close")
        self.end_headers()
        if head:
            return
        remain = end - start + 1
        with open(path, "rb") as f:
            f.seek(start)
            while remain > 0:
                chunk = f.read(min(1 << 20, remain))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    return
                remain -= len(chunk)

    # ---- CDN 代理 ----
    def _serve_proxy(self, head, method):
        headers = {"User-Agent": "curl/8.8.0", "Accept": "*/*"}
        rng = self.headers.get("Range")
        if rng:
            headers["Range"] = rng
        req = urllib.request.Request(STATE["upstream"], headers=headers, method=method)
        try:
            resp = urlopen_retry(req, timeout=90)
        except urllib.error.HTTPError as e:
            self.send_response(e.code)
            for h in ("Content-Range", "Content-Length", "Accept-Ranges"):
                v = e.headers.get(h)
                if v:
                    self.send_header(h, v)
            self.send_header("Connection", "close")
            self.end_headers()
            return
        except Exception as e:
            body = ("proxy error: %r" % (e,)).encode("utf-8", "replace")
            self.send_response(502)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass
            return
        try:
            self.send_response(resp.status)
            for h in ("Content-Type", "Content-Range", "Accept-Ranges", "Content-Length", "Last-Modified", "ETag"):
                v = resp.headers.get(h)
                if v:
                    self.send_header(h, v)
            self.send_header("Connection", "close")
            self.end_headers()
            if head:
                return
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    return
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def _serve(self, head, method):
        local = STATE["local_path"]
        if local:
            self._serve_local(head, local, STATE["size"])
        else:
            self._serve_proxy(head, method)

    def do_GET(self):
        self._serve(False, "GET")

    def do_HEAD(self):
        self._serve(True, "HEAD")


class ThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main(argv):
    global API_PORT, FILE_PORT
    local = None
    force_proxy = False
    a = argv[1:]
    i = 0
    while i < len(a):
        if a[i] == "--proxy":
            force_proxy = True
        elif a[i] == "--api-port" and i + 1 < len(a):
            API_PORT = int(a[i + 1]); i += 1
        elif a[i] == "--file-port" and i + 1 < len(a):
            FILE_PORT = int(a[i + 1]); i += 1
        elif not a[i].startswith("--"):
            local = a[i]
        else:
            log("未知参数: %s" % a[i])
            return 2
        i += 1

    try:
        prepare(local, force_proxy)
    except Exception as e:
        log("[x] 准备失败: %r" % (e,))
        log("    请检查网络（需要能访问 api.ipsw.me / Apple CDN）")
        return 1

    api_srv = ThreadingServer(("127.0.0.1", API_PORT), ApiHandler)
    file_srv = ThreadingServer(("127.0.0.1", FILE_PORT), FileHandler)
    threading.Thread(target=api_srv.serve_forever, daemon=True).start()
    threading.Thread(target=file_srv.serve_forever, daemon=True).start()
    try:
        while True:
            threading.Event().wait(3600)
    except KeyboardInterrupt:
        log("已退出")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main(sys.argv))
