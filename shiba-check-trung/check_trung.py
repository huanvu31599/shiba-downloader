"""Shiba Check Trùng — xem video của một kênh Douyin đã bị reup lên YouTube chưa.

Chạy:  python3 check_trung.py <link_kenh_douyin> [--so-video 10] [--khong-dich] [--hien-chrome]

Cách làm:
  1. Mở kênh Douyin bằng Chrome đã đăng nhập của Shiba Downloader → lấy 5-10 video gần nhất
     (caption, thời lượng, ảnh bìa, lượt thích/chia sẻ...).
  2. Tạo câu tìm: caption tiếng Trung, caption dịch tiếng Việt (Gemini), tên kênh.
  3. Tìm trên YouTube bằng yt-dlp (không tốn quota API).
  4. Chấm từng kết quả bằng chữ: tiêu đề giống caption / câu dịch >= 50% (bỏ bản lệch thời lượng quá xa).
  5. Xuất báo cáo HTML (tự mở) + lưu lịch sử vào lich_su.db.
"""
from __future__ import annotations

import argparse
import difflib
import html
import io
import json
import os
import random
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
DATA_DIR = Path.home() / "DouyinDownloader"                 # nơi có browser_profile đã đăng nhập
SHIBA_SRC = DATA_DIR / "shiba-downloader-src"               # dùng lại code mở Chrome của Shiba Downloader
SUB_SRC = DATA_DIR / "shibasubweb-src"                      # lấy Gemini key + model của ShibaSub
CACHE = TOOL_DIR / "cache"
OUT = TOOL_DIR / "ket_qua"
DB = TOOL_DIR / "lich_su.db"

SO_KET_QUA_TIM = 15          # mỗi câu tìm lấy 15 kết quả YouTube
NGHI_GIUA_LAN_TIM = (2, 5)   # giây, tránh bị YouTube chặn
NGUONG_TIEU_DE = 0.5
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def log(msg: str) -> None:
    print(msg, flush=True)


# ───────────────────────── 1. Douyin ─────────────────────────

def _first_url(obj) -> str:
    urls = (obj or {}).get("url_list") or []
    for u in urls:                      # ưu tiên jpeg/webp (PIL đọc được), tránh heic
        if ".jpeg" in u or ".jpg" in u or ".webp" in u:
            return u
    return urls[0] if urls else ""


def nap_shiba():
    """Nạp browser_worker của Shiba Downloader (Chrome đã đăng nhập Douyin)."""
    os.chdir(DATA_DIR)                                  # browser_worker tính browser_profile theo thư mục hiện tại
    if str(SHIBA_SRC) not in sys.path:
        sys.path.insert(0, str(SHIBA_SRC))
    import browser_worker as bw                         # noqa: E402
    return bw


_AI_CHU = re.compile(r"(?i)(?<![a-z])ai(?![a-z])|aigc|数字人|虚拟人|智能生成|ai生成|ai创作|ai绘画|ai动画|ai短剧|ai漫剧")
_AI_NHAN = ("ai生成", "由ai", "aigc", "ai创作", "人工智能生成", "疑似使用了ai", "ai合成")


def la_video_ai(a: dict) -> str:
    """Đoán video do AI tạo. Trả lý do (chuỗi rỗng = không phải AI).
    1. Nhãn của Douyin trong dữ liệu video (trường có chữ aigc / ai_generated… mang giá trị khác 0/rỗng,
       hoặc dòng khai báo kiểu "作者声明：内容由AI生成").
    2. Caption / hashtag / tên kênh có chữ AI đứng riêng, AIGC, 数字人 (người ảo)…"""
    def co_gia_tri(x) -> bool:
        if isinstance(x, dict):
            return any(co_gia_tri(y) for y in x.values())
        if isinstance(x, list):
            return any(co_gia_tri(y) for y in x)
        return bool(x) and x not in (0, "0", "false", "False")

    ly_do = []

    def di(o, sau=0):
        if sau > 6 or ly_do:
            return
        if isinstance(o, dict):
            for k, v in o.items():
                kl = str(k).lower()
                if ("aigc" in kl or "ai_generat" in kl or "ai_label" in kl or "is_ai" == kl) and co_gia_tri(v):
                    ly_do.append(f"nhãn Douyin ({k})")
                    return
                di(v, sau + 1)
        elif isinstance(o, list):
            for v in o[:50]:
                di(v, sau + 1)
        elif isinstance(o, str) and len(o) < 300:
            ol = o.lower()
            if any(n in ol for n in _AI_NHAN):
                ly_do.append(f"khai báo AI: {o[:40]}")

    di({k: v for k, v in a.items() if k not in ("desc", "video", "music")})
    if ly_do:
        return ly_do[0]
    desc = a.get("desc") or ""
    tags = " ".join(t.get("hashtag_name", "") for t in (a.get("text_extra") or []) if isinstance(t, dict))
    for nguon, text in (("caption", desc), ("hashtag", tags), ("tên kênh", (a.get("author") or {}).get("nickname") or "")):
        m = _AI_CHU.search(text)
        if m:
            return f"{nguon} có “{m.group(0)}”"
    return ""


def tach_video(ctx, bw, a: dict, tai_bia: bool = False) -> dict:
    """aweme (JSON Douyin) → dict video gọn; tải ảnh bìa vào cache."""
    aid = str(a["aweme_id"])
    v, st = a.get("video") or {}, a.get("statistics") or {}
    cover_url = _first_url(v.get("origin_cover")) or _first_url(v.get("cover"))
    (CACHE / "douyin").mkdir(parents=True, exist_ok=True)
    cover = CACHE / "douyin" / f"{aid}.jpg"
    if tai_bia and cover_url and not cover.exists():
        try:
            r = ctx.request.get(cover_url, headers={"Referer": "https://www.douyin.com/"}, timeout=20000)
            if r.ok:
                cover.write_bytes(r.body())
        except Exception:
            pass
    dur = v.get("duration") or a.get("duration") or 0
    au = a.get("author") or {}
    return {
        "id": aid,
        "desc": a.get("desc") or "",
        "caption": bw.caption_name(a.get("desc") or "", 200),
        "duration": round(dur / 1000, 1) if dur > 1000 else float(dur),
        "time": bw.post_time(a),
        "cover": str(cover) if cover.exists() else "",
        "cover_url": cover_url,
        "likes": st.get("digg_count", 0) or 0, "shares": st.get("share_count", 0) or 0,
        "saves": st.get("collect_count", 0) or 0, "comments": st.get("comment_count", 0) or 0,
        "is_top": bool(a.get("is_top")),
        "author": au.get("nickname") or "",
        "followers": au.get("follower_count") or 0,
        "sec_uid": au.get("sec_uid") or "",
        "ai": la_video_ai(a),
        "url": f"https://www.douyin.com/video/{aid}",
    }


def lay_kenh_douyin(link: str, so_video: int, hien_chrome: bool) -> dict:
    """Mở trang kênh bằng Chrome riêng của Shiba Downloader, bắt API danh sách video."""
    bw = nap_shiba()
    from playwright.sync_api import sync_playwright

    raw, state = {}, {"author": "", "has_more": True}

    def on_response(resp):
        if bw.POST_API not in resp.url:
            return
        try:
            data = resp.json()
        except Exception:
            return
        state["has_more"] = bool(data.get("has_more"))
        for a in data.get("aweme_list") or []:
            aid = str(a.get("aweme_id") or "")
            if aid and not a.get("images"):            # bỏ bài ảnh
                raw[aid] = a
                if not state["author"]:
                    state["author"] = (a.get("author") or {}).get("nickname") or ""

    can = so_video + 4          # lấy dư vài video vì video ghim đầu kênh có thể là video cũ
    lock = bw.acquire_lock()    # chờ nếu Shiba Downloader đang dùng Chrome
    try:
        with sync_playwright() as p:
            ctx = bw.open_browser(p, visible=hien_chrome or None)
            try:
                page = bw.new_page(ctx)
                page.on("response", on_response)
                log("• Đang mở kênh Douyin...")
                bw.open_url(page, link)
                for i in range(max(60, can * 2)):
                    if len(raw) >= can or (raw and not state["has_more"]):
                        break
                    if i % 6 == 5:
                        try:
                            page.evaluate(bw.SCROLL_JS)
                        except Exception:
                            pass
                    page.wait_for_timeout(500)
                if not raw:
                    page.screenshot(path=str(TOOL_DIR / "loi_douyin.png"))
                    raise RuntimeError("Không lấy được video của kênh. Kiểm tra: link có phải link KÊNH không, "
                                       "Shiba Downloader đã đăng nhập Douyin chưa. Thử thêm --hien-chrome để xem. "
                                       "Ảnh chụp lỗi: loi_douyin.png")

                items = sorted(raw.values(), key=bw.post_time, reverse=True)[:so_video]
                videos = [tach_video(ctx, bw, a) for a in items]
                return {"author": state["author"], "videos": videos}
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    finally:
        lock.close()


# ───────────────────────── 2. Câu tìm (Gemini dịch) ─────────────────────────

LOI: list[str] = []      # lỗi gặp trong lần chạy → hiện trong báo cáo


def ssl_ctx():
    """Python tải từ python.org trên Mac không có chứng chỉ SSL → dùng certifi (giống Shiba Downloader)."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def mo_url(req, timeout: int = 30):
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx())


def _gemini_models() -> list[str]:
    try:
        cfg = json.loads((SUB_SRC / "config.json").read_text(encoding="utf-8"))
        ms = [cfg.get("gemini_model")] + list(cfg.get("gemini_fallback_models") or [])
    except Exception:
        ms = []
    env = os.environ.get("GEMINI_MODEL")
    ms = ([env] if env else []) + [m for m in ms if m]
    if not ms:
        ms = ["gemini-2.5-flash"]          # chỉ dùng khi không đọc được cấu hình ShibaSub
    return list(dict.fromkeys(ms))


def _gemini_keys() -> list[str]:
    keys = [os.environ.get("GEMINI_API_KEY", "").strip()]
    for f in ("gemini_key.txt", "gemini_key_tra_phi.txt"):     # key miễn phí trước, hết lượt mới dùng key trả phí
        try:
            keys.append((SUB_SRC / f).read_text(encoding="utf-8").strip())
        except Exception:
            pass
    return list(dict.fromkeys(k for k in keys if k))


def goi_gemini_json(prompt: str):
    """Gọi Gemini, trả JSON đã parse. Thử lần lượt model (theo ShibaSub) và key (miễn phí → trả phí).
    Hỏng hết → None, lỗi được ghi vào LOI để hiện trong báo cáo."""
    keys = _gemini_keys()
    if not keys:
        LOI.append("Không thấy Gemini key (shibasubweb-src/gemini_key.txt)")
        log("  (không thấy Gemini key)")
        return None
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3}}).encode()
    loi_ds: list[str] = []
    for model in _gemini_models():
        for key in keys:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "x-goog-api-key": key})
            try:
                with mo_url(req, timeout=90) as r:
                    data = json.loads(r.read())
                return json.loads(data["candidates"][0]["content"]["parts"][0]["text"])
            except urllib.error.HTTPError as e:
                loi_ds.append(f"{model}: HTTP {e.code}")
                if e.code == 429:            # key hết lượt → thử key kế tiếp
                    continue
                break                         # model sai / lỗi khác → thử model kế tiếp
            except Exception as e:
                loi_ds.append(f"{model}: {str(e)[:150]}")
                if "CERTIFICATE" in str(e).upper():
                    loi_ds[-1] += " (thiếu chứng chỉ SSL — chạy lại TIM DOUYIN.command để tự cài certifi)"
                    break
    loi = " | ".join(dict.fromkeys(loi_ds))
    LOI.append(f"Gemini lỗi: {loi}")
    log(f"  (Gemini lỗi: {loi})")
    return None


def gemini_key_model() -> tuple[str, str]:
    ks = _gemini_keys()
    return (ks[0] if ks else ""), _gemini_models()[0]


def dich_tieng_viet(author: str, captions: list[str]) -> dict:
    """Dịch caption + tên kênh sang kiểu tiêu đề kênh reup Việt Nam. Lỗi → trả rỗng (bỏ qua câu tìm tiếng Việt)."""
    out = goi_gemini_json(
        "Bạn giúp tìm video Douyin bị reup lên YouTube Việt Nam. Với mỗi caption tiếng Trung dưới đây, "
        "viết 1 câu tìm kiếm tiếng Việt NGẮN (5-10 chữ) giống tiêu đề mà kênh YouTube Việt reup video đó "
        "hay đặt (giữ ý chính, nhân vật, tình huống; không hashtag, không emoji). Caption rỗng thì trả chuỗi rỗng. "
        "Dịch thêm tên kênh sang tiếng Việt (hoặc phiên âm Hán Việt nếu là tên riêng).\n"
        'Trả về JSON: {"ten_kenh": "...", "cau_tim": ["...", ...]} với cau_tim đúng thứ tự và đủ số lượng.\n\n'
        f"Tên kênh: {author}\nCaption:\n" + "\n".join(f"{i+1}. {c}" for i, c in enumerate(captions)))
    if not out:
        return {}
    cau = [c if isinstance(c, str) else "" for c in (out.get("cau_tim") or [])]
    cau += [""] * (len(captions) - len(cau))
    return {"ten_kenh": out.get("ten_kenh") or "", "cau_tim": cau[:len(captions)]}


# ───────────────────────── 3. Tìm YouTube ─────────────────────────

def tim_youtube(query: str, n: int = SO_KET_QUA_TIM) -> list[dict]:
    from yt_dlp import YoutubeDL
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
    except Exception as e:
        log(f"    ! lỗi tìm '{query[:30]}': {str(e)[:100]}")
        return []
    out = []
    for e in (info or {}).get("entries") or []:
        vid = e.get("id")
        if not vid or len(vid) != 11:
            continue
        out.append({"id": vid, "title": e.get("title") or "", "duration": e.get("duration"),
                    "channel": e.get("channel") or e.get("uploader") or "",
                    "channel_url": e.get("channel_url") or e.get("uploader_url") or "",
                    "views": e.get("view_count"),
                    "url": e.get("url") if "shorts" in (e.get("url") or "") else f"https://www.youtube.com/watch?v={vid}"})
    return out


def chi_tiet_youtube(vid: str) -> dict:
    """Ngày đăng + view chính xác (chỉ gọi cho video nghi trùng)."""
    from yt_dlp import YoutubeDL
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    try:
        with YoutubeDL(opts) as ydl:
            e = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False, process=False)
        return {"upload_date": e.get("upload_date") or "", "views": e.get("view_count"),
                "channel": e.get("channel") or e.get("uploader") or "",
                "channel_url": e.get("channel_url") or e.get("uploader_url") or "",
                "subs": e.get("channel_follower_count")}
    except Exception:
        return {}


# ───────────────────────── 4. So khớp ─────────────────────────

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "").lower()
    return re.sub(r"[^\w\s]", " ", s)


def _han(s: str) -> set:
    return {c for c in s or "" if "一" <= c <= "鿿"}


def giong_tieu_de(title: str, zh: str, vi: str) -> float:
    best = 0.0
    a, b = _han(title), _han(zh)
    if len(b) >= 4 and a:
        best = len(a & b) / len(b)
    if vi:
        tw, vw = _norm(title).split(), _norm(vi).split()
        if tw and vw:
            best = max(best, difflib.SequenceMatcher(None, tw, vw).ratio(),
                       len(set(tw) & set(vw)) / max(len(set(vw)), 1) * 0.9)
    return round(best, 2)


def cham_diem(dv: dict, c: dict, vi: str) -> dict:
    """Chỉ so bằng CHỮ: tiêu đề YouTube giống caption (tiếng Trung) hoặc câu dịch tiếng Việt.
    Thời lượng có sẵn trong kết quả tìm (không tốn gì thêm) → chỉ dùng để loại bản lệch quá xa."""
    res = {"dur_diff": None, "dur_ok": None, "tieu_de": giong_tieu_de(c["title"], dv["caption"], vi)}
    if dv["duration"] and c.get("duration"):
        diff = abs(dv["duration"] - c["duration"])
        res["dur_diff"] = round(diff, 1)
        res["dur_ok"] = diff <= max(3, dv["duration"] * 0.08)
    lech_xa = res["dur_diff"] is not None and res["dur_diff"] > max(15, dv["duration"] * 0.25)
    res["diem"] = res["tieu_de"]
    res["trung"] = bool(res["tieu_de"] >= NGUONG_TIEU_DE and not lech_xa)
    return res


# ───────────────────────── Giao diện báo cáo (vàng – đen) ─────────────────────────
CSS = """<style>
:root{--bg:#0a0a0a;--card:#161616;--line:#2a2a2a;--ink:#f5f5f5;--mute:#a3a3a3;--y:#ffd60a;--yd:#e6be00;
--ok:#4ade80;--warn:#ffd60a;--bad:#ff5c5c}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif;
 padding:0 max(3vw,12px) 40px;overflow-x:clip}
a{color:var(--y)}small,.mute{color:var(--mute);font-size:13px}
h1{font-size:clamp(24px,5vw,34px);line-height:1.1;margin:0}h2{font-size:20px;margin:0 0 10px}h3{font-size:17px;margin:14px 0 8px}
header.top{background:var(--y);color:#0a0a0a;margin:0 calc(-1*max(3vw,12px)) 16px;padding:18px max(3vw,12px)}
header.top small{color:#3a3200}
.box{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px;margin-bottom:16px}
.box.loi{border-color:var(--bad)}
.tag{display:inline-block;background:#262626;border:1px solid var(--line);border-radius:999px;padding:3px 10px;margin:3px 3px 0 0;font-size:13px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:0 16px;border-radius:12px;
 background:var(--y);color:#0a0a0a;font-weight:700;text-decoration:none;border:2px solid var(--y);font-size:15px}
.btn:hover{background:var(--yd)}.btn.phu{background:transparent;color:var(--y)}.btn.phu:hover{background:#2a2400}
.dk{position:sticky;top:0;z-index:5;background:var(--card);padding:10px 0 8px;border-bottom:1px solid var(--line);margin-bottom:12px}
.hang{display:flex;gap:8px;overflow-x:auto;padding:4px 0;align-items:center;scrollbar-width:none}
.nhan{flex:none;color:var(--mute);font-size:13px;width:5.6em}
.chip{flex:none;min-height:44px;padding:0 16px;border-radius:999px;border:2px solid #3a3a3a;background:#1c1c1c;
 color:var(--ink);font:600 15px inherit;cursor:pointer}
.chip:hover{border-color:var(--y)}.chip.on{background:var(--y);border-color:var(--y);color:#0a0a0a}
.chip:focus-visible,.btn:focus-visible{outline:3px solid #fff;outline-offset:2px}
.dem{font-size:13px;color:var(--mute);padding-top:4px}
.list{display:grid;gap:12px;grid-template-columns:minmax(0,1fr)}
@media(min-width:980px){.list{grid-template-columns:repeat(2,minmax(0,1fr))}}
.card{display:grid;grid-template-columns:96px minmax(0,1fr);gap:14px;background:var(--card);border:1px solid var(--line);
 border-radius:16px;padding:14px}
.card[hidden]{display:none}
.bia{position:relative;height:128px;border-radius:12px;background:linear-gradient(160deg,#2b2b2b,#111);overflow:hidden}
.bia img{width:100%;height:100%;object-fit:cover}
.dur{position:absolute;right:6px;bottom:6px;background:#000c;color:var(--y);font-weight:700;font-size:13px;padding:1px 7px;border-radius:6px}
.kenh{font-size:13px;color:var(--mute)}
.loai{display:inline-block;background:#2a2400;color:var(--y);border:1px solid #5c4d00;border-radius:999px;padding:0 8px;font-size:12px;font-weight:700;margin-left:4px}
.cap{display:block;color:var(--ink);font-weight:600;text-decoration:none;line-height:1.35;margin:2px 0}
.cap:hover{color:var(--y)}.vi{color:var(--mute);font-size:14px}
.so{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 4px}
.vel{background:var(--y);color:#0a0a0a;font-weight:800;border-radius:8px;padding:2px 9px;font-size:14px;white-space:nowrap}
.pill{background:#232323;border-radius:8px;padding:2px 8px;font-size:13px;white-space:nowrap}
.nguon{font-size:12px;color:var(--mute)}
.yt{margin-top:6px;font-weight:700;font-size:14px}.yt.ok{color:var(--ok)}.yt.warn{color:var(--warn)}.yt.bad{color:var(--bad)}.yt.chua{color:var(--mute)}
.nut{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}.nut .btn{flex:1 1 140px}
@media(max-width:520px){.card{grid-template-columns:76px minmax(0,1fr);gap:10px;padding:12px}.bia{height:104px}}
ul.ch{list-style:none;padding:0;margin:0}ul.ch li{padding:10px 0;border-bottom:1px solid var(--line)}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid var(--line);padding:9px 6px;vertical-align:top;text-align:left}
td img{width:120px;border-radius:10px}.x{font-weight:800;white-space:nowrap;color:var(--y)}
.m{display:flex;gap:10px;margin-bottom:10px}.m img{width:140px}
.tt{white-space:nowrap;font-weight:800}.xanh .tt{color:var(--ok)}.vang .tt{color:var(--warn)}.do .tt{color:var(--bad)}
.trong{color:var(--mute);padding:20px;text-align:center}
@media(max-width:600px){table.stack thead{display:none}table.stack tr{display:grid;padding:10px 0;border-bottom:1px solid var(--line)}
 table.stack td{border:0;padding:3px 0}}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
</style>"""


# ───────────────────────── 5. Lịch sử + báo cáo ─────────────────────────

def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS lan_check(id INTEGER PRIMARY KEY, kenh TEXT, link TEXT, ngay TEXT,
        so_video INT, so_bi_reup INT);
    CREATE TABLE IF NOT EXISTS video(lan INT, aweme_id TEXT, caption TEXT, so_ban INT);
    CREATE TABLE IF NOT EXISTS trung(lan INT, aweme_id TEXT, yt_id TEXT, yt_kenh TEXT, views INT, ngay_dang TEXT);
    CREATE TABLE IF NOT EXISTS doi_thu(url TEXT PRIMARY KEY, kenh TEXT, nguon TEXT, ngay TEXT);
    """)
    return con


def lan_truoc(con, aweme_id: str):
    r = con.execute("SELECT v.so_ban, l.ngay FROM video v JOIN lan_check l ON l.id=v.lan "
                    "WHERE v.aweme_id=? ORDER BY l.id DESC LIMIT 1", (aweme_id,)).fetchone()
    return r


def luu(con, link, kenh, videos) -> None:
    cur = con.execute("INSERT INTO lan_check(kenh, link, ngay, so_video, so_bi_reup) VALUES(?,?,?,?,?)",
                      (kenh, link, datetime.now().isoformat(timespec="minutes"), len(videos),
                       sum(1 for v in videos if v["matches"])))
    lan = cur.lastrowid
    for v in videos:
        con.execute("INSERT INTO video VALUES(?,?,?,?)", (lan, v["id"], v["caption"], len(v["matches"])))
        for m in v["matches"]:
            con.execute("INSERT INTO trung VALUES(?,?,?,?,?,?)",
                        (lan, v["id"], m["id"], m.get("channel"), m.get("views"), m.get("upload_date")))
    con.commit()


def _so(n) -> str:
    if n is None:
        return "?"
    n = int(n)
    return f"{n/1e6:.1f}M" if n >= 1e6 else f"{n/1e3:.0f}k" if n >= 1e3 else str(n)


def _ngay(s: str) -> str:
    return f"{s[6:8]}/{s[4:6]}/{s[:4]}" if s and len(s) == 8 else "?"


def trang_thai(n: int) -> tuple[str, str]:
    if n == 0:
        return "🟢 Chưa có", "xanh"
    if n <= 2:
        return f"🟡 {n} bản", "vang"
    return f"🔴 {n} bản", "do"


def bao_cao(link: str, author: str, vi_author: str, videos: list, doi_thu: list, chinh_chu: list) -> Path:
    OUT.mkdir(exist_ok=True)
    so_reup = sum(1 for v in videos if v["matches"])
    phu = so_reup / max(len(videos), 1)
    if phu <= 0.2:
        nhan = "Kênh nguồn còn SẠCH — nên ưu tiên khai thác"
    elif phu < 0.7:
        nhan = "Đã có người khai thác một phần — làm nhanh những video 🟢"
    else:
        nhan = "Đã bị reup gần hết — xem kênh đối thủ bên dưới, thêm vào danh sách kênh mồi"
    e = html.escape
    rows = []
    for v in videos:
        tt, cls = trang_thai(len(v["matches"]))
        cover = f'<img src="file://{e(v["cover"])}">' if v["cover"] else ""
        ms = "".join(
            f'<div class="m"><a href="{e(m["url"])}" target="_blank"><img src="https://i.ytimg.com/vi/{m["id"]}/mqdefault.jpg"></a>'
            f'<div><a href="{e(m["url"])}" target="_blank">{e(m["title"][:90])}</a><br>'
            f'<b>{e(m.get("channel") or "")}</b> · {_so(m.get("views"))} view · đăng {_ngay(m.get("upload_date", ""))}<br>'
            f'<small>giống chữ {m["cham"]["tieu_de"]:.0%} · lệch thời lượng {m["cham"]["dur_diff"]}s</small></div></div>'
            for m in v["matches"]) or "—"
        truoc = f'<br><small>lần trước ({v["truoc"][1][:10]}): {v["truoc"][0]} bản</small>' if v.get("truoc") else ""
        rows.append(
            f'<tr class="{cls}"><td>{cover}</td><td><a href="{v["url"]}" target="_blank">{e(v["caption"][:120] or "(không caption)")}</a>'
            f'<br><small>{e(v.get("vi") or "")}</small><br><small>{datetime.fromtimestamp(v["time"]).strftime("%d/%m/%Y") if v["time"] else ""}'
            f' · {v["duration"]:.0f}s · ❤ {_so(v["likes"])} · ↗ {_so(v["shares"])} · ★ {_so(v["saves"])}</small></td>'
            f'<td class="tt">{tt}{truoc}</td><td>{ms}</td></tr>')
    dt = "".join(f'<li><a href="{e(d["url"] or "#")}" target="_blank"><b>{e(d["channel"])}</b></a> — reup {d["so"]} video'
                 f' · tổng {_so(d["views"])} view{" · " + _so(d["subs"]) + " sub" if d.get("subs") else ""}</li>'
                 for d in doi_thu) or "<li>Chưa thấy kênh nào</li>"
    cc = ("".join(f'<li>⚠️ <a href="{e(c["url"] or "#")}" target="_blank">{e(c["channel"])}</a></li>' for c in chinh_chu))
    cc_html = f'<h3>Có thể là kênh YouTube chính chủ (rủi ro bản quyền)</h3><ul>{cc}</ul>' if cc else ""
    page = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Check trùng — {e(author)}</title>{CSS}
<header class="top"><h1>Check trùng YouTube — {e(author)}</h1><small>{e(vi_author)}</small></header>
<div class="box"><a href="{e(link)}" target="_blank">{e(link)}</a><br>
Check lúc {datetime.now().strftime("%H:%M %d/%m/%Y")} · {len(videos)} video gần nhất<br>
<h2>Độ phủ: {so_reup}/{len(videos)} video đã bị reup ({phu:.0%})</h2><b>{nhan}</b></div>
<div class="box"><h3>Kênh YouTube đang reup kênh này (đối thủ)</h3><ul>{dt}</ul>{cc_html}</div>
<div class="box"><table class="stack"><thead><tr><th></th><th>Video Douyin</th><th>Trạng thái</th><th>Bản trên YouTube</th></tr></thead>{"".join(rows)}</table></div>"""
    ten = re.sub(r'[\\/:*?"<>|]', "_", author or "kenh")[:40]
    path = OUT / f"{datetime.now():%Y%m%d_%H%M}_{ten}.html"
    path.write_text(page, encoding="utf-8")
    return path


# ───────────────────────── các bước dùng chung (viral.py cũng gọi) ─────────────────────────

def cau_tim_video(v: dict) -> list[str]:
    out = []
    zh = v["caption"][:40].strip()
    if len(_han(zh)) >= 4 or len(zh) >= 8:
        out.append(zh)
    if v.get("vi"):
        out.append(v["vi"])
    return out


def tim_pool(queries: list[str]) -> dict:
    """Tìm YouTube cho mọi câu, gộp kết quả (mỗi video YouTube 1 lần)."""
    queries = list(dict.fromkeys(q for q in queries if q and q.strip()))
    pool: dict[str, dict] = {}
    for i, q in enumerate(queries, 1):
        log(f"• Tìm YouTube {i}/{len(queries)}: {q[:50]}")
        for c in tim_youtube(q):
            pool.setdefault(c["id"], c)
        if i < len(queries):
            time.sleep(random.uniform(*NGHI_GIUA_LAN_TIM))
    log(f"• {len(pool)} video YouTube để so tiêu đề...")
    return pool


def so_khop(videos: list[dict], pool: dict) -> None:
    """Gắn v['matches'] cho từng video Douyin, rồi lấy ngày đăng / view chính xác của bản trùng."""
    for v in videos:
        ms = []
        for c in pool.values():
            ch = cham_diem(v, c, v.get("vi", ""))
            if ch["trung"]:
                ms.append({**c, "cham": ch})
        ms.sort(key=lambda m: -m["cham"]["diem"])
        v["matches"] = ms
    ids = list({m["id"] for v in videos for m in v["matches"]})[:40]
    if ids:
        log(f"• Lấy ngày đăng / view của {len(ids)} video trùng...")
        with ThreadPoolExecutor(4) as ex:
            info = dict(zip(ids, ex.map(chi_tiet_youtube, ids)))
        for v in videos:
            for m in v["matches"]:
                m.update({k: val for k, val in (info.get(m["id"]) or {}).items() if val})


def tong_hop_doi_thu(videos: list[dict]) -> list[dict]:
    doi: dict[str, dict] = {}
    for v in videos:
        for m in v.get("matches") or []:
            k = m.get("channel") or "?"
            d = doi.setdefault(k, {"channel": k, "url": m.get("channel_url"), "so": set(), "views": 0, "subs": m.get("subs")})
            d["so"].add(v["id"])
            d["views"] += m.get("views") or 0
    return sorted(({**d, "so": len(d["so"])} for d in doi.values()), key=lambda d: (-d["so"], -d["views"]))


def luu_doi_thu(doi_thu: list[dict], nguon: str) -> None:
    """Kênh YouTube đang reup → lưu lại để viral.py tự thêm vào danh sách kênh mồi."""
    con = db()
    for d in doi_thu:
        if d.get("url"):
            con.execute("INSERT OR REPLACE INTO doi_thu(url, kenh, nguon, ngay) VALUES(?,?,?,?)",
                        (d["url"], d["channel"], nguon, datetime.now().isoformat(timespec="minutes")))
    con.commit()


# ───────────────────────── main ─────────────────────────

def check(link: str, so_video: int = 10, dich: bool = True, hien_chrome: bool = False, mo: bool = True) -> Path:
    CACHE.mkdir(exist_ok=True)
    kenh = lay_kenh_douyin(link, so_video, hien_chrome)
    author, videos = kenh["author"], kenh["videos"]
    log(f"• Kênh: {author} — {len(videos)} video")

    vi = dich_tieng_viet(author, [v["caption"] for v in videos]) if dich else {}
    vi_author = vi.get("ten_kenh", "")
    for v, c in zip(videos, vi.get("cau_tim") or [""] * len(videos)):
        v["vi"] = c

    # Câu tìm: theo kênh (dùng chung cho mọi video) + theo từng video
    queries = []
    if author:
        queries += [author, f"{author} 抖音"]
    if vi_author and vi_author.lower() != author.lower():
        queries.append(vi_author)
    for v in videos:
        queries += cau_tim_video(v)

    pool = tim_pool(queries)
    so_khop(videos, pool)
    doi_thu = tong_hop_doi_thu(videos)
    chinh_chu = []
    names = {c.get("channel") or "": c for c in pool.values()}
    for name, c in names.items():
        a, b = _han(author), _han(name)
        same = (len(a) >= 2 and len(a & b) / len(a) >= 0.8) or (author and _norm(author).strip() == _norm(name).strip())
        if same:
            chinh_chu.append({"channel": name, "url": c.get("channel_url")})

    con = db()
    for v in videos:
        v["truoc"] = lan_truoc(con, v["id"])
    luu(con, link, author, videos)
    luu_doi_thu(doi_thu, author)

    path = bao_cao(link, author, vi_author, videos, doi_thu, chinh_chu)
    so_reup = sum(1 for v in videos if v["matches"])
    log("")
    log(f"══ KẾT QUẢ: {author} — {so_reup}/{len(videos)} video đã có trên YouTube ══")
    for v in videos:
        log(f"  {trang_thai(len(v['matches']))[0]:10}  {v['caption'][:50] or v['id']}")
    for d in doi_thu[:5]:
        log(f"  đối thủ: {d['channel']} — {d['so']} video")
    log(f"\nBáo cáo: {path}")
    if mo and sys.platform == "darwin" and not os.environ.get("SHIBA_APP"):
        os.system(f'open "{path}"')
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description="Check video kênh Douyin đã bị reup lên YouTube chưa")
    ap.add_argument("link", help="link kênh Douyin (douyin.com/user/... hoặc link rút gọn v.douyin.com)")
    ap.add_argument("--so-video", type=int, default=10)
    ap.add_argument("--khong-dich", action="store_true", help="không dùng Gemini dịch sang tiếng Việt")
    ap.add_argument("--hien-chrome", action="store_true", help="hiện cửa sổ Chrome (khi Douyin đòi xác minh)")
    a = ap.parse_args()
    try:
        check(a.link, max(1, min(a.so_video, 30)), not a.khong_dich, a.hien_chrome)
    except Exception as e:
        log(f"\n✗ Lỗi: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
