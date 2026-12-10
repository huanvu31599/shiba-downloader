"""Mục "Tìm viral" của Shiba Downloader — CHỈ có trên máy của chủ app.

Mục này chỉ hiện khi máy có thư mục ~/DouyinDownloader/shiba-check-trung kèm môi trường Python của nó
(.venv). Máy khách không có thư mục đó → mục ẩn hoàn toàn, không ảnh hưởng gì.

App gọi tool tìm (shiba-check-trung/douyin.py) chạy nền bằng Python của tool, xong tự mở báo cáo
http://127.0.0.1:<cổng>/viral/bao_cao trên trình duyệt. Báo cáo gọi ngược về app để:
  - ghi kênh đã check (nút "Kênh trên YouTube") → lần tìm sau ẩn kênh đó
  - thêm video vào hàng tải, theo dõi kênh (dùng API sẵn có của app)
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

THU_MUC = Path.home() / "DouyinDownloader" / "shiba-check-trung"
PY = THU_MUC / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
LOG = THU_MUC / "cache" / "shiba_app_log.txt"
BAO_CAO = THU_MUC / "ket_qua" / "douyin_bao_cao.html"
DA_CHECK = THU_MUC / "kenh_da_check.json"
ANH = THU_MUC / "cache" / "anh"
HOST_ANH = ("douyinpic.com", "douyincdn.com", "byteimg.com", "bytecdn.cn", "douyinstatic.com")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

_P = {"proc": None, "bat_dau": 0.0, "tu_khoa": ""}
_khoa = threading.Lock()


def co() -> bool:
    return PY.exists() and (THU_MUC / "douyin.py").exists()


def trang_thai() -> dict:
    if not co():
        return {"co": False}
    p = _P["proc"]
    try:
        log = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
    except FileNotFoundError:
        log = []
    chay = bool(p and p.poll() is None)
    return {"co": True, "dang_chay": chay, "ma_thoat": None if not p or chay else p.returncode,
            "giay": int(time.time() - _P["bat_dau"]) if _P["bat_dau"] else 0, "log": log,
            "co_bao_cao": BAO_CAO.exists(),
            "bao_cao_luc": datetime.fromtimestamp(BAO_CAO.stat().st_mtime).strftime("%H:%M %d/%m") if BAO_CAO.exists() else "",
            "so_da_check": len(_doc_da_check())}


def chay(tu_khoa: str, port: int) -> dict:
    if not co():
        return {"ok": False, "message": "Máy này chưa có công cụ tìm viral."}
    with _khoa:
        p = _P["proc"]
        if p and p.poll() is None:
            return {"ok": False, "message": "Đang tìm, đợi xong đã."}
        LOG.parent.mkdir(parents=True, exist_ok=True)
        f = open(LOG, "w", encoding="utf-8")
        tu = " ".join(str(tu_khoa or "").split("\n")).strip()[:500]
        env = dict(os.environ, SHIBA_APP="1", PYTHONUNBUFFERED="1")
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)          # app đóng gói đặt biến này → không cho lẫn sang Python của tool
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
        _P.update(proc=subprocess.Popen([str(PY), "-u", "douyin.py", "--tu-khoa", tu], cwd=THU_MUC, stdout=f,
                                        stderr=subprocess.STDOUT, env=env, **kw),
                  bat_dau=time.time(), tu_khoa=tu)
        threading.Thread(target=_cho_xong, args=(_P["proc"], port), daemon=True).start()
        return {"ok": True}


def _cho_xong(p, port: int) -> None:
    if p.wait() == 0 and BAO_CAO.exists():
        try:
            webbrowser.open(f"http://127.0.0.1:{port}/viral/bao_cao")
        except Exception:
            pass


def dung() -> dict:
    p = _P["proc"]
    if p and p.poll() is None:
        p.terminate()
    return {"ok": True}


def _doc_da_check() -> dict:
    try:
        d = json.loads(DA_CHECK.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def da_check(body: dict) -> dict:
    uid = str(body.get("sec_uid") or "").strip()
    if not uid or not co():
        return {"ok": False}
    with _khoa:
        d = _doc_da_check()
        if body.get("bo"):
            d.pop(uid, None)
        else:
            d[uid] = {"ten": str(body.get("ten") or "")[:80], "luc": datetime.now().isoformat(timespec="minutes")}
        tmp = DA_CHECK.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(DA_CHECK)
    return {"ok": True, "so": len(d)}


def danh_sach_kenh(link: str, so: int) -> dict:
    """Video mới nhất của 1 kênh (ảnh bìa, tim, thời lượng) để chọn tải. Mở Chrome nên mất 15-60 giây."""
    if not co():
        return {"ok": False, "message": "Máy này chưa có công cụ tìm viral."}
    if "douyin.com" not in (link or ""):
        return {"ok": False, "message": "Link kênh không hợp lệ."}
    env = dict(os.environ, SHIBA_APP="1", PYTHONUNBUFFERED="1")
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        r = subprocess.run([str(PY), "-u", "douyin.py", "--kenh", link, "--so", str(max(1, min(int(so or 30), 200)))],
                           cwd=THU_MUC, env=env, capture_output=True, text=True, timeout=300, **kw)
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": "Quá lâu (Chrome đang bận tải video?). Thử lại sau."}
    for line in reversed((r.stdout or "").splitlines()):
        if line.startswith("JSON:"):
            try:
                return json.loads(line[5:])
            except Exception:
                break
    return {"ok": False, "message": "Không đọc được video của kênh. " + (r.stdout or r.stderr or "")[-300:]}


def bao_cao(token: str) -> bytes | None:
    if not BAO_CAO.exists():
        return None
    return BAO_CAO.read_text(encoding="utf-8").replace('"__TOKEN__"', json.dumps(token)).encode("utf-8")


def anh(u: str, ssl_ctx=None) -> tuple[bytes, str] | None:
    """Ảnh bìa Douyin: trình duyệt không tải thẳng được → app tải hộ (Referer douyin.com), lưu cache."""
    host = urllib.parse.urlparse(u).hostname or ""
    if not u.startswith("https://") or not host.endswith(HOST_ANH):
        return None
    ANH.mkdir(parents=True, exist_ok=True)
    f = ANH / hashlib.sha1(u.encode()).hexdigest()
    if f.exists() and f.stat().st_size:
        data = f.read_bytes()
    else:
        req = urllib.request.Request(u, headers={"User-Agent": UA, "Referer": "https://www.douyin.com/"})
        try:
            with urllib.request.urlopen(req, timeout=15, context=ssl_ctx) as r:
                data = r.read()
        except Exception:
            return None
        f.write_bytes(data)
    h = data[:12]
    typ = ("image/webp" if h[8:12] == b"WEBP" else "image/png" if h[:4] == b"\x89PNG"
           else "image/gif" if h[:3] == b"GIF" else "image/jpeg")
    return data, typ
