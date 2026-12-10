"""Shiba Viral — tìm video viral trên Douyin + YouTube Việt Nam, và từ khoá đang lên.

Chạy:  python3 viral.py                 → chạy hết: Douyin + check trùng top viral + YouTube VN + từ khoá
       python3 viral.py douyin          → chỉ quét Douyin (+ check trùng top viral)
       python3 viral.py youtube         → chỉ quét YouTube VN + từ khoá
       python3 viral.py khampha         → chỉ tự tìm video lạ trên Douyin (từ khoá + hot search)
Tuỳ chọn: --so-video 30  --check-top 8  --ngay 30  --so-tu-khoa 10  --so-hot 5  --khong-check  --hien-chrome

Nguồn:
  Douyin  : các kênh đang theo dõi trong Shiba Downloader (~/DouyinDownloader/watchlist.json)
            + link thêm trong kenh_douyin.txt
  YouTube : kenh_moi.txt (mỗi dòng 1 kênh: link, @handle hoặc UC...)
            + kênh đối thủ mà Check trùng đã tìm ra (tự thêm)
            Có youtube_key.txt (YouTube Data API key) thì số liệu chính xác hơn; không có thì dùng yt-dlp.

Chấm điểm:
  Vượt trội (x) = lượt thích (Douyin) / view (YouTube) của video ÷ trung vị của chính kênh đó.
     x>=3 🔥 đáng chú ý · x>=10 🔥🔥 viral thật
  Tốc độ = tăng bao nhiêu mỗi giờ (tính từ lúc đăng, và từ lần quét trước nếu có).
  Douyin: share/like và lưu/like cao = nội dung lan truyền mạnh.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import sqlite3
import statistics
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import check_trung as ct

TOOL_DIR = ct.TOOL_DIR
VDB = TOOL_DIR / "viral.db"
KENH_MOI = TOOL_DIR / "kenh_moi.txt"
KENH_DOUYIN = TOOL_DIR / "kenh_douyin.txt"
YT_KEY = TOOL_DIR / "youtube_key.txt"
WATCHLIST = ct.DATA_DIR / "watchlist.json"
log = ct.log
NOW = time.time()


def vdb() -> sqlite3.Connection:
    con = sqlite3.connect(VDB)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS dy_video(id TEXT PRIMARY KEY, author TEXT, caption TEXT, time INT,
        duration REAL, url TEXT, cover TEXT);
    CREATE TABLE IF NOT EXISTS dy_snap(id TEXT, ts INT, likes INT, shares INT, saves INT, comments INT);
    CREATE TABLE IF NOT EXISTS dy_check(id TEXT PRIMARY KEY, ts INT, so_ban INT, data TEXT);
    CREATE TABLE IF NOT EXISTS yt_kenh(nguon TEXT PRIMARY KEY, channel_id TEXT, title TEXT);
    CREATE TABLE IF NOT EXISTS yt_video(id TEXT PRIMARY KEY, channel TEXT, channel_id TEXT, title TEXT,
        published INT, first_seen INT, duration REAL, is_short INT);
    CREATE TABLE IF NOT EXISTS yt_snap(id TEXT, ts INT, views INT);
    """)
    return con


def doc_dong(path: Path) -> list[str]:
    try:
        return [l.strip() for l in path.read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.strip().startswith("#")]
    except FileNotFoundError:
        return []


def snap_truoc(con, table: str, col: str, vid: str):
    """Lần quét gần nhất TRƯỚC lần này (cách ít nhất 30 phút) → (ts, giá trị)."""
    return con.execute(f"SELECT ts, {col} FROM {table} WHERE id=? AND ts < ? ORDER BY ts DESC LIMIT 1",
                       (vid, int(NOW) - 1800)).fetchone()


def _gio(ts) -> float:
    return max((NOW - ts) / 3600, 0.5) if ts else 0


# ═════════════════════════ DOUYIN ═════════════════════════

def kenh_douyin() -> list[dict]:
    out = []
    try:
        for k in json.loads(WATCHLIST.read_text(encoding="utf-8")):
            if k.get("link"):
                out.append({"link": k["link"], "name": k.get("alias") or k.get("name") or ""})
    except Exception as e:
        log(f"  (không đọc được watchlist Shiba Downloader: {e})")
    for l in doc_dong(KENH_DOUYIN):
        out.append({"link": l, "name": ""})
    seen, res = set(), []
    for k in out:
        m = re.search(r"/user/([\w-]+)", k["link"])
        key = m.group(1) if m else k["link"]
        if key not in seen:
            seen.add(key)
            res.append(k)
    return res


def quet_douyin(kenhs: list[dict], so_video: int, hien_chrome: bool) -> list[dict]:
    """Mở lần lượt từng kênh trong CÙNG một Chrome, lấy ~so_video video mới nhất mỗi kênh."""
    bw = ct.nap_shiba()
    from playwright.sync_api import sync_playwright
    tat_ca = []
    lock = bw.acquire_lock()
    try:
        with sync_playwright() as p:
            ctx = bw.open_browser(p, visible=hien_chrome or None)
            try:
                for i, k in enumerate(kenhs, 1):
                    raw, st = {}, {"has_more": True}

                    def on_response(resp, raw=raw, st=st):
                        if bw.POST_API not in resp.url:
                            return
                        try:
                            data = resp.json()
                        except Exception:
                            return
                        st["has_more"] = bool(data.get("has_more"))
                        for a in data.get("aweme_list") or []:
                            if a.get("aweme_id") and not a.get("images"):
                                raw[str(a["aweme_id"])] = a

                    log(f"• Douyin {i}/{len(kenhs)}: {k['name'] or k['link'][:60]}")
                    page = bw.new_page(ctx)
                    try:
                        page.on("response", on_response)
                        bw.open_url(page, k["link"])
                        for j in range(80):
                            if len(raw) >= so_video or (raw and not st["has_more"]):
                                break
                            if j % 5 == 4:
                                try:
                                    page.evaluate(bw.SCROLL_JS)
                                except Exception:
                                    pass
                            page.wait_for_timeout(500)
                    finally:
                        try:
                            page.close()
                        except Exception:
                            pass
                    if not raw:
                        log("    ! không lấy được video (Douyin đòi xác minh? thử --hien-chrome)")
                        continue
                    vids = [ct.tach_video(ctx, bw, a, tai_bia=False) for a in raw.values()]
                    vids.sort(key=lambda v: v["time"], reverse=True)
                    vids = vids[:so_video]
                    cham_douyin(vids)
                    # chỉ tải ảnh bìa cho video nổi bật (dùng để so ảnh khi check trùng)
                    for v in vids:
                        if v["x"] >= 2:
                            v["cover"] = ct.tach_video(ctx, bw, raw[v["id"]], tai_bia=True)["cover"]
                    for v in vids:
                        v["kenh"] = k["name"] or v["author"]
                    log(f"    {len(vids)} video · trung vị {ct._so(vids[0]['median'])} like · "
                        f"{sum(v['x'] >= 3 for v in vids)} video vượt trội")
                    tat_ca += vids
                    if i < len(kenhs):
                        time.sleep(random.uniform(3, 6))
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    finally:
        lock.close()
    return tat_ca


def cham_douyin(vids: list[dict]) -> None:
    likes = [v["likes"] for v in vids if v["likes"] is not None]
    med = statistics.median(likes) if likes else 0
    for v in vids:
        v["median"] = med
        v["x"] = round(v["likes"] / max(med, 1), 1)
        v["share_rate"] = v["shares"] / max(v["likes"], 1)
        v["save_rate"] = v["saves"] / max(v["likes"], 1)
        v["tuoi_gio"] = _gio(v["time"])
        v["toc_do"] = v["likes"] / v["tuoi_gio"] if v["tuoi_gio"] else 0


def luu_douyin(con, vids: list[dict]) -> None:
    for v in vids:
        truoc = snap_truoc(con, "dy_snap", "likes", v["id"])
        v["toc_do_moi"] = (v["likes"] - truoc[1]) / max((NOW - truoc[0]) / 3600, 0.5) if truoc else None
        con.execute("INSERT OR REPLACE INTO dy_video VALUES(?,?,?,?,?,?,?)",
                    (v["id"], v["kenh"], v["caption"], v["time"], v["duration"], v["url"], v["cover"]))
        con.execute("INSERT INTO dy_snap VALUES(?,?,?,?,?,?)",
                    (v["id"], int(NOW), v["likes"], v["shares"], v["saves"], v["comments"]))
    con.commit()


def check_top(con, ung_vien: list[dict], top: int) -> None:
    """Check trùng YouTube cho `top` video đầu danh sách (đã xếp sẵn). Video check trong 3 ngày → dùng lại kết quả."""
    can_check = []
    for v in ung_vien:
        r = con.execute("SELECT ts, data FROM dy_check WHERE id=?", (v["id"],)).fetchone()
        if r and NOW - r[0] < 3 * 86400:
            v["matches"] = json.loads(r[1])
            v["check_luc"] = r[0]
        elif len(can_check) < top:
            can_check.append(v)
    if not can_check:
        return
    log(f"• Check trùng YouTube cho {len(can_check)} video viral nhất...")
    vi = ct.dich_tieng_viet("", [v["caption"] for v in can_check])
    for v, c in zip(can_check, vi.get("cau_tim") or [""] * len(can_check)):
        v["vi"] = c
    queries = [q for v in can_check for q in ct.cau_tim_video(v)]
    pool = ct.tim_pool(queries) if queries else {}
    ct.so_khop(can_check, pool)
    for v in can_check:
        v["check_luc"] = NOW
        con.execute("INSERT OR REPLACE INTO dy_check VALUES(?,?,?,?)",
                    (v["id"], int(NOW), len(v["matches"]), json.dumps(v["matches"], ensure_ascii=False, default=str)))
    con.commit()
    ct.luu_doi_thu(ct.tong_hop_doi_thu(can_check), "viral")


# ═════════════════════════ KHÁM PHÁ (không cần danh sách kênh) ═════════════════════════

TU_KHOA_DY = TOOL_DIR / "tu_khoa_douyin.txt"


def _co_han(s: str) -> bool:
    return any("一" <= c <= "鿿" for c in s)


def tu_khoa_kham_pha(kw_youtube: list[dict], so_tu: int) -> list[str]:
    """Từ khoá tìm Douyin = tu_khoa_douyin.txt (Trung hoặc Việt) + từ khoá YouTube VN đang lên.
    Từ khoá tiếng Việt được Gemini dịch sang cách người Trung hay tìm trên Douyin."""
    tu_file = doc_dong(TU_KHOA_DY)
    zh = [t for t in tu_file if _co_han(t)]
    vi = [t for t in tu_file if not _co_han(t)] + [k["tu"] for k in kw_youtube[:8]]
    vi = list(dict.fromkeys(vi))
    if vi:
        out = ct.goi_gemini_json(
            "Dịch các từ khoá tiếng Việt sau (chủ đề video ngắn) sang từ khoá tiếng Trung giản thể NGẮN (2-6 chữ) "
            "mà người dùng Douyin hay gõ để tìm đúng loại video đó. Trả JSON: {\"zh\": [...]} đúng thứ tự.\n"
            + "\n".join(f"{i+1}. {t}" for i, t in enumerate(vi)))
        if out and isinstance(out.get("zh"), list):
            zh += [z for z in out["zh"] if isinstance(z, str) and z.strip()]
        elif vi:
            log("  (không dịch được từ khoá tiếng Việt → chỉ dùng từ khoá tiếng Trung)")
    return list(dict.fromkeys(z.strip() for z in zh))[:so_tu]


def _tim_aweme(obj, out: dict) -> None:
    """Đi khắp JSON tìm mọi video (dict có aweme_id + statistics) — chạy được với nhiều kiểu API search."""
    if isinstance(obj, dict):
        if obj.get("aweme_id") and isinstance(obj.get("statistics"), dict) and obj.get("author"):
            if not obj.get("images"):
                out[str(obj["aweme_id"])] = obj
            return
        for v in obj.values():
            _tim_aweme(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _tim_aweme(v, out)


def _tim_hot(obj, out: list) -> None:
    if isinstance(obj, dict):
        for w in obj.get("word_list") or []:
            if isinstance(w, dict) and w.get("word"):
                out.append({"word": w["word"], "hot": w.get("hot_value") or 0})
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _tim_hot(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _tim_hot(v, out)


def quet_kham_pha(tu_khoas: list[str], so_hot: int, so_moi_tu: int, hien_chrome: bool) -> list[dict]:
    """Tìm video trên Douyin theo từ khoá + chủ đề hot search. Trả về video của MỌI kênh (kể cả kênh lạ)."""
    bw = ct.nap_shiba()
    from playwright.sync_api import sync_playwright
    ket_qua: dict[str, dict] = {}
    lock = bw.acquire_lock()
    try:
        with sync_playwright() as p:
            ctx = bw.open_browser(p, visible=hien_chrome or None)
            try:
                def mo(url: str, can: int, bat_hot: list | None = None) -> dict:
                    raw = {}

                    def on_response(resp):
                        u = resp.url
                        if "douyin.com/aweme/" not in u:
                            return
                        if "search" not in u and "hot" not in u:
                            return
                        try:
                            data = resp.json()
                        except Exception:
                            return
                        _tim_aweme(data, raw)
                        if bat_hot is not None:
                            _tim_hot(data, bat_hot)
                    page = bw.new_page(ctx)
                    try:
                        page.on("response", on_response)
                        bw.open_url(page, url)
                        cuon = 0
                        for j in range(50):
                            if len(raw) >= can or (bat_hot is not None and bat_hot):
                                break
                            if j % 6 == 5 and cuon < 4:
                                cuon += 1
                                try:
                                    page.evaluate("window.scrollBy(0, 4000)")
                                    page.evaluate(bw.SCROLL_JS)
                                except Exception:
                                    pass
                            page.wait_for_timeout(500)
                    finally:
                        try:
                            page.close()
                        except Exception:
                            pass
                    return raw

                viec = [(t, "từ khoá") for t in tu_khoas]
                if so_hot:
                    log("• Đọc bảng hot search Douyin...")
                    hot: list = []
                    mo("https://www.douyin.com/hot", 0, hot)
                    hot = sorted({h["word"]: h for h in hot}.values(), key=lambda h: -h["hot"])[:so_hot]
                    if hot:
                        log("    " + " · ".join(h["word"] for h in hot))
                    else:
                        log("    ! không đọc được bảng hot (bỏ qua)")
                    viec += [(h["word"], "hot search") for h in hot]

                for i, (tu, loai) in enumerate(viec, 1):
                    log(f"• Khám phá {i}/{len(viec)} ({loai}): {tu}")
                    raw = mo(f"https://www.douyin.com/search/{urllib.parse.quote(tu)}?type=video", so_moi_tu)
                    if not raw:
                        log("    ! không có kết quả (Douyin đòi xác minh? thử --hien-chrome)")
                    for aid, a in raw.items():
                        if aid in ket_qua:
                            ket_qua[aid]["nguon"].append(tu)
                            continue
                        v = ct.tach_video(ctx, bw, a, tai_bia=False)
                        v["nguon"], v["_raw"] = [tu], a
                        ket_qua[aid] = v
                    log(f"    {len(raw)} video")
                    if i < len(viec):
                        time.sleep(random.uniform(3, 6))

                vids = list(ket_qua.values())
                cham_kham_pha(vids)
                # chỉ tải ảnh bìa cho video đủ "nóng" (để so ảnh khi check trùng)
                for v in sorted(vids, key=lambda v: -v["toc_do"])[:40]:
                    v["cover"] = ct.tach_video(ctx, bw, v["_raw"], tai_bia=True)["cover"]
                for v in vids:
                    v.pop("_raw", None)
                return vids
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    finally:
        lock.close()


def cham_kham_pha(vids: list[dict]) -> None:
    for v in vids:
        v["kenh"] = v["author"]
        v["tuoi_gio"] = _gio(v["time"])
        v["toc_do"] = v["likes"] / v["tuoi_gio"] if v["tuoi_gio"] else 0
        v["share_rate"] = v["shares"] / max(v["likes"], 1)
        v["save_rate"] = v["saves"] / max(v["likes"], 1)
        # like ÷ số fan: kênh nhỏ mà video nhiều like = nội dung tự viral, không nhờ fan
        v["x_fan"] = round(v["likes"] / v["followers"], 2) if v["followers"] else None
        v["x"] = v["x_fan"] or 0
        v["median"] = 0


def goi_y_kenh(vids: list[dict], da_theo_doi: list[dict]) -> list[dict]:
    """Kênh lạ có video nóng → gợi ý thêm vào Shiba Downloader."""
    biet = set()
    for k in da_theo_doi:
        m = re.search(r"/user/([\w-]+)", k["link"])
        if m:
            biet.add(m.group(1))
    kenh: dict[str, dict] = {}
    for v in vids:
        if not v.get("sec_uid") or v["sec_uid"] in biet:
            continue
        k = kenh.setdefault(v["sec_uid"], {"ten": v["author"], "fan": v["followers"], "so": 0, "like": 0,
                                            "toc_do": 0, "url": f"https://www.douyin.com/user/{v['sec_uid']}"})
        k["so"] += 1
        k["like"] += v["likes"]
        k["toc_do"] = max(k["toc_do"], v["toc_do"])
    out = [k for k in kenh.values() if k["so"] >= 2 or k["toc_do"] >= 2000]
    return sorted(out, key=lambda k: (-k["so"], -k["toc_do"]))[:20]


# ═════════════════════════ YOUTUBE VN ═════════════════════════

def _api(path: str, **params) -> dict:
    key = YT_KEY.read_text(encoding="utf-8").strip()
    url = f"https://www.googleapis.com/youtube/v3/{path}?" + urllib.parse.urlencode({**params, "key": key})
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.loads(r.read())


def _iso_giay(s: str) -> float:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def _ts(iso: str) -> int:
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except Exception:
        return 0


def kenh_youtube() -> list[str]:
    out = doc_dong(KENH_MOI)
    try:
        con = sqlite3.connect(ct.DB)
        out += [r[0] for r in con.execute("SELECT url FROM doi_thu WHERE url LIKE 'http%'")]
    except Exception:
        pass
    return list(dict.fromkeys(out))


def _channel_id(con, nguon: str) -> tuple[str, str] | None:
    r = con.execute("SELECT channel_id, title FROM yt_kenh WHERE nguon=?", (nguon,)).fetchone()
    if r:
        return r
    m = re.search(r"(UC[\w-]{22})", nguon)
    h = re.search(r"@([\w.\-%]+)", nguon)
    try:
        if m:
            d = _api("channels", part="snippet", id=m.group(1))
        elif h:
            d = _api("channels", part="snippet", forHandle="@" + urllib.parse.unquote(h.group(1)))
        else:
            u = re.search(r"/(?:c|user)/([^/?]+)", nguon)
            d = _api("channels", part="snippet", forUsername=u.group(1)) if u else {}
        it = (d.get("items") or [None])[0]
    except Exception as e:
        log(f"    ! lỗi API: {str(e)[:100]}")
        return None
    if not it:
        log(f"    ! không tìm thấy kênh: {nguon}")
        return None
    res = (it["id"], it["snippet"]["title"])
    con.execute("INSERT OR REPLACE INTO yt_kenh VALUES(?,?,?)", (nguon, *res))
    return res


def quet_kenh_api(con, nguon: str) -> list[dict]:
    r = _channel_id(con, nguon)
    if not r:
        return []
    cid, title = r
    pl = _api("playlistItems", part="contentDetails", playlistId="UU" + cid[2:], maxResults=50)
    ids = [i["contentDetails"]["videoId"] for i in pl.get("items") or []]
    if not ids:
        return []
    d = _api("videos", part="snippet,statistics,contentDetails", id=",".join(ids), maxResults=50)
    out = []
    for it in d.get("items") or []:
        dur = _iso_giay(it["contentDetails"].get("duration", ""))
        out.append({"id": it["id"], "title": it["snippet"]["title"], "channel": title, "channel_id": cid,
                    "published": _ts(it["snippet"]["publishedAt"]), "duration": dur,
                    "is_short": dur <= 180, "views": int(it["statistics"].get("viewCount", 0))})
    return out


def quet_kenh_ytdlp(nguon: str) -> list[dict]:
    """Không có API key: đọc tab Videos + Shorts bằng yt-dlp (không có ngày đăng → tốc độ tính theo lần quét)."""
    from yt_dlp import YoutubeDL
    base = nguon if nguon.startswith("http") else (
        f"https://www.youtube.com/{nguon}" if nguon.startswith("@") else f"https://www.youtube.com/channel/{nguon}")
    base = re.sub(r"/(videos|shorts|featured|streams)/?$", "", base.rstrip("/"))
    out = []
    for tab, short in (("videos", False), ("shorts", True)):
        try:
            with YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
                            "playlistend": 30, "skip_download": True}) as y:
                info = y.extract_info(f"{base}/{tab}", download=False)
        except Exception:
            continue
        ch = info.get("channel") or info.get("uploader") or info.get("title") or nguon
        for e in info.get("entries") or []:
            if e.get("id") and e.get("view_count") is not None:
                out.append({"id": e["id"], "title": e.get("title") or "", "channel": ch,
                            "channel_id": info.get("channel_id") or "", "published": 0,
                            "duration": e.get("duration") or 0, "is_short": short, "views": e["view_count"]})
        time.sleep(random.uniform(1, 3))
    return out


def quet_youtube(con, ngay: int) -> list[dict]:
    kenhs = kenh_youtube()
    if not kenhs:
        log("• Chưa có kênh YouTube nào: thêm link kênh vào kenh_moi.txt (hoặc chạy Check trùng để tự thêm đối thủ)")
        return []
    co_key = YT_KEY.exists() and YT_KEY.read_text(encoding="utf-8").strip()
    log(f"• Quét {len(kenhs)} kênh YouTube ({'API' if co_key else 'yt-dlp'})...")
    tat_ca = []
    for i, k in enumerate(kenhs, 1):
        try:
            vids = quet_kenh_api(con, k) if co_key else quet_kenh_ytdlp(k)
        except Exception as e:
            log(f"    ! {k[:50]}: {str(e)[:100]}")
            continue
        if not vids:
            continue
        # trung vị theo từng dạng (Shorts so với Shorts, video dài so với video dài)
        for short in (True, False):
            nhom = [v for v in vids if v["is_short"] == short]
            med = statistics.median([v["views"] for v in nhom]) if nhom else 0
            for v in nhom:
                v["median"], v["x"] = med, round(v["views"] / max(med, 1), 1)
        for v in vids:
            r = con.execute("SELECT first_seen, published FROM yt_video WHERE id=?", (v["id"],)).fetchone()
            first = r[0] if r else int(NOW)
            v["published"] = v["published"] or (r[1] if r else 0)
            v["tuoi_gio"] = _gio(v["published"] or first)
            v["co_ngay_dang"] = bool(v["published"])
            v["toc_do"] = v["views"] / v["tuoi_gio"] if v["tuoi_gio"] else 0
            truoc = snap_truoc(con, "yt_snap", "views", v["id"])
            v["toc_do_moi"] = (v["views"] - truoc[1]) / max((NOW - truoc[0]) / 3600, 0.5) if truoc else None
            con.execute("INSERT OR REPLACE INTO yt_video VALUES(?,?,?,?,?,?,?,?)",
                        (v["id"], v["channel"], v["channel_id"], v["title"], v["published"], first,
                         v["duration"], int(v["is_short"])))
            con.execute("INSERT INTO yt_snap VALUES(?,?,?)", (v["id"], int(NOW), v["views"]))
        con.commit()
        log(f"    {i}/{len(kenhs)} {vids[0]['channel'][:40]} — {sum(v['x'] >= 3 for v in vids)} video vượt trội")
        tat_ca += vids
    return tat_ca


# ═════════════════════════ TỪ KHOÁ ═════════════════════════

STOP = set("""và của là có cho một những các này khi thì được với trong đã không người video tập phần shorts short
full the a to bị ra vào lại cũng rồi nào gì đi đến từ như mà nên sẽ đang hay rất quá vậy thế ai sao lúc
ở về làm ta tôi mình bạn anh em chị nó họ hết cái con cả vì để nhưng còn mới phải""".split())


def _ngram(title: str) -> set[str]:
    t = re.sub(r"https?://\S+", " ", title.lower())
    t = re.sub(r"[^\w\s]", " ", t)
    w = [x for x in t.split() if not x.isdigit()]
    out = set()
    for n in (2, 3):
        for i in range(len(w) - n + 1):
            g = w[i:i + n]
            if g[0] in STOP or g[-1] in STOP or all(x in STOP for x in g):
                continue
            out.add(" ".join(g))
    return out


def tu_khoa(con, ngay: int = 7, top: int = 30) -> list[dict]:
    """Cụm từ xuất hiện nhiều ở video vượt trội tuần này, so với mọi video đã quét."""
    rows = con.execute("""SELECT v.id, v.title, COALESCE(NULLIF(v.published,0), v.first_seen),
        (SELECT views FROM yt_snap s WHERE s.id=v.id ORDER BY ts DESC LIMIT 1), v.channel_id, v.is_short
        FROM yt_video v""").fetchall()
    if not rows:
        return []
    # trung vị view theo kênh + dạng
    by = {}
    for r in rows:
        by.setdefault((r[4], r[5]), []).append(r[3] or 0)
    med = {k: statistics.median(v) for k, v in by.items()}
    hot, base = {}, {}
    for vid, title, ts, views, cid, short in rows:
        grams = _ngram(title)
        for g in grams:
            base[g] = base.get(g, 0) + 1
        x = (views or 0) / max(med[(cid, short)], 1)
        if NOW - ts <= ngay * 86400 and x >= 2:
            w = math.log10((views or 0) + 10) * min(x, 20)
            for g in grams:
                h = hot.setdefault(g, {"tu": g, "diem": 0, "so_hot": 0, "vi_du": []})
                h["diem"] += w
                h["so_hot"] += 1
                if len(h["vi_du"]) < 3:
                    h["vi_du"].append({"id": vid, "title": title, "views": views})
    res = [h | {"so_tong": base[h["tu"]]} for h in hot.values() if h["so_hot"] >= 2]
    res.sort(key=lambda h: -h["diem"] * h["so_hot"] / h["so_tong"])
    # bỏ cụm 2 chữ đã nằm trong cụm 3 chữ cùng điểm
    out = []
    for h in res:
        if any(h["tu"] in o["tu"] and o["so_hot"] == h["so_hot"] for o in out):
            continue
        out.append(h)
        if len(out) >= top:
            break
    return out


# ═════════════════════════ BÁO CÁO ═════════════════════════

def _gio_txt(h: float) -> str:
    return f"{h:.0f} giờ" if h < 48 else f"{h / 24:.0f} ngày"


def _lua(x: float) -> str:
    return "🔥🔥" if x >= 10 else "🔥" if x >= 3 else ""


def _dy_rows(ds: list[dict], cot_x: str) -> str:
    """Hàng bảng Douyin, có data-* để JS sắp xếp / lọc."""
    e = ct.html.escape
    rows = []
    for v in ds:
        if "matches" in v:
            tt = ct.trang_thai(len(v["matches"]))[0]
            if v["matches"]:
                m = v["matches"][0]
                tt += (f'<br><small><a href="{e(m["url"])}" target="_blank">{e((m.get("channel") or "")[:30])}</a>'
                       f' · {ct._so(m.get("views"))} view</small>')
            yt_rank = len(v["matches"])
        else:
            tt, yt_rank = "<small>chưa check</small>", 99
        cover = f'<img src="file://{e(v["cover"])}">' if v.get("cover") else ""
        moi = f'<br><small>gần đây +{ct._so(v["toc_do_moi"])}/giờ</small>' if v.get("toc_do_moi") else ""
        nguon = f'<br><small>🔎 {e(", ".join(v["nguon"][:3]))}</small>' if v.get("nguon") else ""
        fan = f' <small>({ct._so(v["followers"])} fan)</small>' if v.get("followers") else ""
        if cot_x == "x":
            xv, xt = v["x"], f'{_lua(v["x"])} x{v["x"]}'
        else:
            xv = v.get("x_fan") or 0
            xt = f'{xv:g}' if v.get("x_fan") is not None else "?"
        ngay_dang = datetime.fromtimestamp(v["time"]).strftime("%d/%m") if v["time"] else "?"
        rows.append(
            f'<tr data-dur="{v["duration"]:.0f}" data-vel="{v["toc_do"]:.0f}" data-like="{v["likes"]}" '
            f'data-x="{xv}" data-share="{v["share_rate"]:.3f}" data-tuoi="{v["tuoi_gio"]:.0f}" data-yt="{yt_rank}">'
            f'<td>{cover}</td><td><b>{e(v["kenh"])}</b>{fan}<br><a href="{v["url"]}" target="_blank">'
            f'{e(v["caption"][:110] or "(không caption)")}</a><br><small>{e(v.get("vi") or "")}</small>{nguon}</td>'
            f'<td class="n">{_dur(v["duration"])}</td>'
            f'<td class="n vel">{ct._so(v["toc_do"])}{moi}</td><td class="n">{ct._so(v["likes"])}</td>'
            f'<td class="n x">{xt}</td><td class="n">{v["share_rate"]:.0%}<br><small>★ {v["save_rate"]:.0%}</small></td>'
            f'<td class="n">{ngay_dang}<br><small>{_gio_txt(v["tuoi_gio"])}</small></td><td>{tt}</td></tr>')
    return "".join(rows)


def _dur(s: float) -> str:
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"


def _bang_dy(id_: str, ds: list[dict], cot_x: str, ten_x: str) -> str:
    if not ds:
        return "<p>Chưa có dữ liệu.</p>"
    return (f'<div class="loc" data-bang="{id_}">Thời lượng: <button data-min="0" data-max="99999" class="on">Tất cả</button>'
            f'<button data-min="0" data-max="60">&lt; 1 phút</button><button data-min="60" data-max="180">1–3 phút</button>'
            f'<button data-min="180" data-max="600">3–10 phút</button><button data-min="600" data-max="99999">&gt; 10 phút</button>'
            f' <small class="dem"></small></div>'
            f'<table class="sx" id="{id_}"><thead><tr><th></th><th>Video</th>'
            f'<th data-k="dur">Thời lượng</th><th data-k="vel" class="dang">Like/giờ ▼</th><th data-k="like">Like</th>'
            f'<th data-k="x">{ten_x}</th><th data-k="share">Share</th><th data-k="tuoi" data-tang="1">Đăng</th>'
            f'<th data-k="yt" data-tang="1">YouTube VN</th></tr></thead><tbody>{_dy_rows(ds, cot_x)}</tbody></table>')


JS = """<script>
document.querySelectorAll('table.sx').forEach(t=>{
  const tb=t.tBodies[0];
  t.querySelectorAll('th[data-k]').forEach(th=>th.onclick=()=>{
    const k=th.dataset.k, tang=th.classList.contains('dang')? !th._tang : !!th.dataset.tang;
    t.querySelectorAll('th[data-k]').forEach(x=>{x.classList.remove('dang');x.textContent=x.textContent.replace(/ [▲▼]$/,'')});
    th.classList.add('dang'); th._tang=tang; th.textContent+=tang?' ▲':' ▼';
    [...tb.rows].sort((a,b)=>(parseFloat(a.dataset[k])-parseFloat(b.dataset[k]))*(tang?1:-1)).forEach(r=>tb.appendChild(r));
  });
  [...tb.rows].sort((a,b)=>b.dataset.vel-a.dataset.vel).forEach(r=>tb.appendChild(r));
});
document.querySelectorAll('.loc').forEach(box=>{
  const t=document.getElementById(box.dataset.bang), dem=box.querySelector('.dem');
  const ap=(b)=>{let n=0;[...t.tBodies[0].rows].forEach(r=>{const d=+r.dataset.dur,ok=d>=+b.dataset.min&&d<+b.dataset.max;r.style.display=ok?'':'none';n+=ok});dem.textContent=n+' video'};
  box.querySelectorAll('button').forEach(b=>b.onclick=()=>{box.querySelectorAll('button').forEach(x=>x.classList.remove('on'));b.classList.add('on');ap(b)});
  ap(box.querySelector('button.on'));
});
</script>"""


def bao_cao(dy: list[dict], yt: list[dict], kw: list[dict], ngay: int,
            kp: list[dict] | None = None, goi_y: list[dict] | None = None) -> Path:
    e = ct.html.escape
    kp = kp or []
    dy = sorted([v for v in dy if v["tuoi_gio"] <= ngay * 24 and v["x"] >= 2], key=lambda v: -v["toc_do"])[:80]
    kp = sorted([v for v in kp if v["tuoi_gio"] <= ngay * 24], key=lambda v: -v["toc_do"])[:150]

    co_hoi = [v for v in dy if v["x"] >= 3 and "matches" in v and not v["matches"]] + \
             [v for v in kp if "matches" in v and not v["matches"]]
    co_hoi.sort(key=lambda v: -v["toc_do"])
    ch_html = "".join(
        f'<li><b>{e(v["kenh"])}</b> — <a href="{v["url"]}" target="_blank">{e(v["caption"][:80] or v["id"])}</a>'
        f' <small>· {_dur(v["duration"])} · {ct._so(v["toc_do"])} like/giờ · {ct._so(v["likes"])} like</small></li>'
        for v in co_hoi) or "<li>Chưa có (cần video nóng đã check và chưa ai reup)</li>"

    gy_html = "".join(
        f'<li><a href="{e(k["url"])}" target="_blank"><b>{e(k["ten"])}</b></a> <small>· {ct._so(k["fan"])} fan · '
        f'{k["so"]} video nóng · nhanh nhất {ct._so(k["toc_do"])} like/giờ</small></li>' for k in (goi_y or [])
    ) or "<li>Chưa có</li>"

    # ── YouTube
    def yt_rows(ds):
        out = []
        for v in ds:
            url = f"https://www.youtube.com/{'shorts/' if v['is_short'] else 'watch?v='}{v['id']}"
            moi = f' · gần đây +{ct._so(v["toc_do_moi"])}/giờ' if v.get("toc_do_moi") else ""
            tuoi = _gio_txt(v["tuoi_gio"]) + (" trước" if v["co_ngay_dang"] else " (từ lần quét đầu)")
            out.append(
                f'<tr><td><a href="{url}" target="_blank"><img src="https://i.ytimg.com/vi/{v["id"]}/mqdefault.jpg"></a></td>'
                f'<td><b>{e(v["channel"])}</b><br><a href="{url}" target="_blank">{e(v["title"][:110])}</a></td>'
                f'<td class="x">{_lua(v["x"])} x{v["x"]}</td><td><small>{ct._so(v["views"])} view · trung vị kênh {ct._so(v["median"])}<br>'
                f'{tuoi} · {ct._so(v["toc_do"])} view/giờ{moi} · {_dur(v["duration"])}</small></td></tr>')
        return "".join(out)
    yt_moi = [v for v in yt if v["tuoi_gio"] <= ngay * 24]
    yt_top = sorted([v for v in yt_moi if v["x"] >= 2], key=lambda v: -v["x"])[:40]
    yt_nhanh = sorted(yt_moi, key=lambda v: -(v.get("toc_do_moi") or v["toc_do"]))[:20]
    yt_html = (f'<h3>Vượt trội nhất ({ngay} ngày)</h3><table>{yt_rows(yt_top)}</table>'
               f'<h3>Tăng nhanh nhất</h3><table>{yt_rows(yt_nhanh)}</table>') if yt else \
        "<p>Chưa có dữ liệu YouTube (thêm kênh vào kenh_moi.txt).</p>"

    kw_html = "".join(
        f'<tr><td><b>{e(k["tu"])}</b></td><td>{k["so_hot"]} video hot / {k["so_tong"]} video</td><td><small>'
        + "<br>".join(f'<a href="https://www.youtube.com/watch?v={x["id"]}" target="_blank">{e(x["title"][:80])}</a> ({ct._so(x["views"])})'
                      for x in k["vi_du"]) + "</small></td></tr>" for k in kw) or "<tr><td>Chưa đủ dữ liệu (cần quét YouTube vài lần)</td></tr>"

    page = f"""<!doctype html><meta charset="utf-8"><title>Shiba Viral {datetime.now():%d/%m}</title>
<style>body{{font-family:-apple-system,sans-serif;margin:24px;background:#111;color:#eee}}a{{color:#8cf}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #333;padding:7px;vertical-align:top;text-align:left}}
td img{{width:110px;border-radius:6px}}.x{{font-weight:bold;white-space:nowrap;color:#fc3}}small{{color:#aaa}}
.n{{white-space:nowrap}}.vel{{color:#7e7;font-weight:bold}}th[data-k]{{cursor:pointer;user-select:none;color:#8cf}}
th.dang{{color:#fc3}}.loc{{margin:8px 0 10px}}.loc button{{background:#2a2a2a;color:#ddd;border:1px solid #444;
border-radius:14px;padding:4px 12px;margin-right:6px;cursor:pointer}}.loc button.on{{background:#fc3;color:#111;border-color:#fc3}}
.box{{background:#1d1d1d;padding:14px 18px;border-radius:10px;margin-bottom:22px}}nav a{{margin-right:16px}}</style>
<h1>Shiba Viral — {datetime.now():%H:%M %d/%m/%Y}</h1>
<nav><a href="#cohoi">🎯 Cơ hội</a><a href="#khampha">🔎 Khám phá</a><a href="#douyin">Kênh theo dõi</a>
<a href="#youtube">YouTube VN</a><a href="#tukhoa">Từ khoá</a></nav>
<p><small>Bấm tiêu đề cột để sắp xếp (bấm lại để đảo chiều). Nút thời lượng để lọc.</small></p>
<div class="box" id="cohoi"><h2>🎯 Cơ hội: video nóng trên Douyin + chưa ai reup lên YouTube VN</h2><ul>{ch_html}</ul></div>
<div class="box" id="khampha"><h2>🔎 Khám phá — video lạ tự tìm trên Douyin ({ngay} ngày)</h2>
<p><small>Like/fan cao = kênh nhỏ mà video vẫn nổ → nội dung tự viral.</small></p>
{_bang_dy("bang_kp", kp, "x_fan", "Like/fan")}
<h3>Kênh lạ nên theo dõi thêm trong Shiba Downloader</h3><ul>{gy_html}</ul></div>
<div class="box" id="douyin"><h2>Kênh đang theo dõi — video vượt trội ({ngay} ngày)</h2>
{_bang_dy("bang_dy", dy, "x", "Vượt trội")}</div>
<div class="box" id="youtube"><h2>YouTube VN đang lên</h2>{yt_html}</div>
<div class="box" id="tukhoa"><h2>Từ khoá đang lên (7 ngày)</h2><table>{kw_html}</table></div>{JS}"""
    ct.OUT.mkdir(exist_ok=True)
    path = ct.OUT / f"viral_{datetime.now():%Y%m%d_%H%M}.html"
    path.write_text(page, encoding="utf-8")
    return path


# ═════════════════════════ main ═════════════════════════

def chay(viec: str = "tat_ca", so_video: int = 30, check: int = 8, ngay: int = 30,
         hien_chrome: bool = False, mo: bool = True, so_tu: int = 10, so_hot: int = 5,
         so_moi_tu: int = 40) -> Path:
    ct.CACHE.mkdir(exist_ok=True)
    con = vdb()
    dy, yt, kw, kp, goi_y = [], [], [], [], []
    if viec in ("tat_ca", "youtube"):
        yt = quet_youtube(con, ngay)
        kw = tu_khoa(con)
    if viec in ("tat_ca", "douyin"):
        kenhs = kenh_douyin()
        if kenhs:
            dy = quet_douyin(kenhs, so_video, hien_chrome)
            luu_douyin(con, dy)
            if check:
                uv = sorted([v for v in dy if v["x"] >= 2 and v["tuoi_gio"] <= ngay * 24], key=lambda v: -v["x"])
                check_top(con, uv, check)
        else:
            log("• Chưa có kênh Douyin theo dõi (bỏ qua phần này)")
    if viec in ("tat_ca", "khampha"):
        tus = tu_khoa_kham_pha(kw, so_tu)
        if not tus and not so_hot:
            log("• Chưa có từ khoá khám phá: thêm vào tu_khoa_douyin.txt")
        else:
            kp = quet_kham_pha(tus, so_hot, so_moi_tu, hien_chrome)
            luu_douyin(con, kp)
            goi_y = goi_y_kenh(kp, kenh_douyin())
            if check:
                uv = sorted([v for v in kp if v["tuoi_gio"] <= ngay * 24 and v["likes"] >= 1000],
                            key=lambda v: -v["toc_do"])
                check_top(con, uv, check)
    path = bao_cao(dy, yt, kw, ngay, kp, goi_y)
    log("")
    hot = sorted([v for v in dy if v["x"] >= 3 and v["tuoi_gio"] <= ngay * 24], key=lambda v: -v["x"])
    log(f"══ Khám phá: {len(kp)} video · kênh theo dõi: {len(hot)} vượt trội · "
        f"YouTube: {sum(v['x'] >= 3 for v in yt)} · từ khoá: {len(kw)} ══")
    for v in sorted([v for v in kp if v["tuoi_gio"] <= ngay * 24], key=lambda v: -v["toc_do"])[:10]:
        st = ct.trang_thai(len(v["matches"]))[0] if "matches" in v else "chưa check"
        log(f"  {ct._so(v['toc_do']):>6}/giờ {_dur(v['duration']):>6} {st:10} {v['kenh'][:12]:12} {v['caption'][:36]}")
    for v in hot[:10]:
        st = ct.trang_thai(len(v["matches"]))[0] if "matches" in v else "chưa check"
        log(f"  x{v['x']:<6} {st:10} {v['kenh'][:14]:14} {v['caption'][:40]}")
    log(f"\nBáo cáo: {path}")
    if mo and sys.platform == "darwin":
        import os
        os.system(f'open "{path}"')
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description="Tìm video viral Douyin + YouTube VN")
    ap.add_argument("viec", nargs="?", default="tat_ca", choices=["tat_ca", "douyin", "khampha", "youtube"])
    ap.add_argument("--so-video", type=int, default=30, help="số video mới nhất mỗi kênh Douyin theo dõi")
    ap.add_argument("--check-top", type=int, default=8, help="check trùng YouTube cho N video nóng nhất (mỗi phần)")
    ap.add_argument("--khong-check", action="store_true")
    ap.add_argument("--ngay", type=int, default=30, help="chỉ xét video đăng trong N ngày")
    ap.add_argument("--so-tu-khoa", type=int, default=10, help="số từ khoá tìm trên Douyin (khám phá)")
    ap.add_argument("--so-hot", type=int, default=5, help="số chủ đề hot search Douyin để xem (0 = bỏ)")
    ap.add_argument("--so-moi-tu", type=int, default=40, help="số video lấy cho mỗi từ khoá")
    ap.add_argument("--hien-chrome", action="store_true")
    a = ap.parse_args()
    try:
        chay(a.viec, a.so_video, 0 if a.khong_check else a.check_top, a.ngay, a.hien_chrome,
             so_tu=a.so_tu_khoa, so_hot=a.so_hot, so_moi_tu=a.so_moi_tu)
    except Exception as e:
        log(f"\n✗ Lỗi: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
