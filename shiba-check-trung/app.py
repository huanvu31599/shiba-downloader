"""Shiba Viral — trang điều khiển chạy trên máy (localhost).

Chạy:  python3 app.py        → mở http://127.0.0.1:8765
Trang có nút chạy TÌM DOUYIN / TÌM YOUTUBE / CHECK TRÙNG, xem tiến trình, và xem kết quả mới nhất.
Cmd+R để tải lại kết quả. Chỉ nghe trên 127.0.0.1 (máy khác trong mạng không vào được).

Ảnh bìa Douyin: trình duyệt không tải thẳng được (Douyin chặn) → trang gọi /anh?u=... ,
app tải hộ với Referer douyin.com, lưu vào cache/anh/ để lần sau mở ngay.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import check_trung as ct

TOOL = Path(__file__).resolve().parent
OUT = TOOL / "ket_qua"
ANH = TOOL / "cache" / "anh"
LOG = TOOL / "cache" / "app_log.txt"
PORT = int(os.environ.get("SHIBA_PORT", "8767"))   # 8765 = ShibaSub, 8766 = Shiba Downloader
HOST_ANH = ("douyinpic.com", "douyincdn.com", "byteimg.com", "bytecdn.cn", "douyinstatic.com", "ytimg.com")
UA = ct.UA

viec_dang_chay = {"proc": None, "viec": "", "bat_dau": 0}
khoa = threading.Lock()


# ── chạy tool ──────────────────────────────────────────────────────────────

def _so(x, mac_dinh, lo, hi):
    try:
        return str(max(lo, min(hi, float(x))))
    except (TypeError, ValueError):
        return str(mac_dinh)


def lenh(viec: str, tham: dict) -> list[str] | None:
    py = sys.executable
    if viec == "douyin":
        args = [py, "-u", str(TOOL / "douyin.py"),
                "--max-phut", _so(tham.get("max_phut"), 3, 0.1, 60),
                "--ngay", str(int(float(_so(tham.get("ngay"), 30, 1, 365)))),
                "--min-tim", str(int(float(_so(tham.get("min_tim"), 1000, 0, 10**8)))),
                "--xep", "tim" if tham.get("xep") == "tim" else "tocdo",
                "--so-tu-khoa", str(int(float(_so(tham.get("so_tu_khoa"), 10, 0, 40)))),
                "--so-hot", str(int(float(_so(tham.get("so_hot"), 10, 0, 30)))),
                "--check-top", str(int(float(_so(tham.get("check_top"), 8, 0, 30))))]
        if tham.get("hien_chrome"):
            args.append("--hien-chrome")
        if tham.get("giu_ai"):
            args.append("--giu-ai")
        return args
    if viec == "youtube":
        return [py, "-u", str(TOOL / "youtube.py"), "--ngay", str(int(float(_so(tham.get("ngay"), 14, 1, 365))))]
    if viec == "check":
        link = str(tham.get("link") or "").strip()
        if not link.startswith("http") or "douyin" not in link:
            return None
        return [py, "-u", str(TOOL / "check_trung.py"), link, "--so-video",
                str(int(float(_so(tham.get("so_video"), 10, 1, 30))))]
    return None


def chay(viec: str, tham: dict) -> tuple[bool, str]:
    with khoa:
        p = viec_dang_chay["proc"]
        if p and p.poll() is None:
            return False, f"Đang chạy {viec_dang_chay['viec']}, đợi xong đã."
        args = lenh(viec, tham)
        if not args:
            return False, "Thiếu hoặc sai tham số (Check trùng cần link kênh Douyin)."
        LOG.parent.mkdir(parents=True, exist_ok=True)
        f = open(LOG, "w", encoding="utf-8")
        env = dict(os.environ, SHIBA_APP="1", PYTHONUNBUFFERED="1")
        viec_dang_chay.update(proc=subprocess.Popen(args, cwd=TOOL, stdout=f, stderr=subprocess.STDOUT, env=env),
                              viec=viec, bat_dau=time.time())
        return True, "Đã bắt đầu"


def trang_thai() -> dict:
    p = viec_dang_chay["proc"]
    try:
        log = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-60:]
    except FileNotFoundError:
        log = []
    return {"dang_chay": bool(p and p.poll() is None), "viec": viec_dang_chay["viec"],
            "ma_thoat": None if not p or p.poll() is None else p.returncode,
            "giay": int(time.time() - viec_dang_chay["bat_dau"]) if viec_dang_chay["bat_dau"] else 0, "log": log}


def dung() -> None:
    p = viec_dang_chay["proc"]
    if p and p.poll() is None:
        p.terminate()


# ── ảnh bìa qua localhost ──────────────────────────────────────────────────

def lay_anh(u: str) -> tuple[bytes, str] | None:
    host = urllib.parse.urlparse(u).hostname or ""
    if not u.startswith("https://") or not host.endswith(HOST_ANH):
        return None
    ANH.mkdir(parents=True, exist_ok=True)
    f = ANH / hashlib.sha1(u.encode()).hexdigest()
    if f.exists() and f.stat().st_size:
        data = f.read_bytes()
    else:
        ref = "https://www.youtube.com/" if host.endswith("ytimg.com") else "https://www.douyin.com/"
        req = urllib.request.Request(u, headers={"User-Agent": UA, "Referer": ref})
        try:
            with ct.mo_url(req, timeout=15) as r:
                data = r.read()
        except Exception:
            return None
        f.write_bytes(data)
    head = data[:12]
    typ = ("image/webp" if head[8:12] == b"WEBP" else "image/png" if head[:4] == b"\x89PNG"
           else "image/gif" if head[:3] == b"GIF" else "image/jpeg")
    return data, typ


# ── web ────────────────────────────────────────────────────────────────────

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # im lặng
        pass

    def _gui(self, code: int, body: bytes, typ: str, cache: bool = False) -> None:
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._gui(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        if url.path in ("/", "/index.html"):
            return self._gui(200, (TOOL / "app.html").read_bytes(), "text/html; charset=utf-8")
        if url.path in ("/api/douyin", "/api/youtube"):
            f = OUT / f"{url.path.rsplit('/', 1)[1]}_moi_nhat.json"
            return self._gui(200, f.read_bytes(), "application/json; charset=utf-8") if f.exists() else self._json({})
        if url.path == "/api/trangthai":
            return self._json(trang_thai())
        if url.path == "/api/cauhinh":
            return self._json({"ngach": ct.html.unescape("\n".join(_doc(TOOL / "ngach.txt"))),
                               "tu_khoa": "\n".join(_doc(TOOL / "tu_khoa_douyin.txt")),
                               "kenh_moi": "\n".join(_doc(TOOL / "kenh_moi.txt"))})
        if url.path == "/anh":
            r = lay_anh((q.get("u") or [""])[0])
            return self._gui(200, r[0], r[1], cache=True) if r else self._gui(404, b"", "text/plain")
        if url.path.startswith("/ketqua/"):
            ten = Path(urllib.parse.unquote(url.path[len("/ketqua/"):])).name
            f = OUT / ten
            if f.suffix == ".html" and f.exists():
                return self._gui(200, f.read_bytes(), "text/html; charset=utf-8")
        self._gui(404, "Không có".encode(), "text/plain; charset=utf-8")

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 100_000)) or b"{}")
        except Exception:
            body = {}
        if url.path == "/api/chay":
            ok, msg = chay(str(body.get("viec")), body)
            return self._json({"ok": ok, "msg": msg})
        if url.path == "/api/dung":
            dung()
            return self._json({"ok": True})
        if url.path == "/api/cauhinh":
            for key, ten in (("ngach", "ngach.txt"), ("tu_khoa", "tu_khoa_douyin.txt"), ("kenh_moi", "kenh_moi.txt")):
                if key in body:
                    _ghi(TOOL / ten, str(body[key]))
            return self._json({"ok": True})
        self._json({"ok": False}, 404)


def _doc(p: Path) -> list[str]:
    try:
        return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.strip().startswith("#")]
    except FileNotFoundError:
        return []


def _ghi(p: Path, text: str) -> None:
    """Ghi lại file cấu hình: giữ dòng chú thích # ở đầu file, thay phần nội dung."""
    try:
        head = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip().startswith("#")]
    except FileNotFoundError:
        head = []
    lines = [l.strip() for l in text.splitlines() if l.strip()][:200]
    p.write_text("\n".join(head + lines) + "\n", encoding="utf-8")


def main() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    url = f"http://127.0.0.1:{PORT}"
    print(f"Shiba Viral đang chạy: {url}\nĐể nguyên cửa sổ này. Đóng cửa sổ (hoặc Ctrl+C) để tắt.", flush=True)
    if sys.platform == "darwin" and not os.environ.get("SHIBA_KHONG_MO"):
        threading.Timer(0.8, lambda: os.system(f'open "{url}"')).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        dung()


if __name__ == "__main__":
    main()
