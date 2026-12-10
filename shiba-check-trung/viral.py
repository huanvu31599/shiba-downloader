"""Phần dùng chung cho douyin.py (tìm video Douyin) và youtube.py (YouTube VN + từ khoá).
Không chạy trực tiếp file này: bấm TIM DOUYIN.command hoặc TIM YOUTUBE.command.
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
    CREATE TABLE IF NOT EXISTS kenh_the_loai(sec_uid TEXT PRIMARY KEY, ten TEXT, the_loai TEXT, ts INT);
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


NGACH = TOOL_DIR / "ngach.txt"
NGACH_MAC_DINH = "đời thường, mẹ và bé, hài hước, lớp học / trường học, động vật"
# Dùng khi Gemini lỗi: từ khoá Douyin phổ biến cho các ngách trên
TU_DU_PHONG = ["萌娃日常", "搞笑日常", "课堂趣事", "萌宠", "宝妈日常", "温馨家庭", "小学生搞笑", "猫咪", "狗狗", "反转剧情"]


def doc_ngach() -> str:
    """Ngách nội dung của kênh (ngach.txt, mỗi dòng 1 ngách) — dùng để lọc bảng hot và tạo từ khoá."""
    d = doc_dong(NGACH)
    return ", ".join(d) if d else NGACH_MAC_DINH


def tu_khoa_kham_pha(kw_youtube: list[dict], so_tu: int) -> list[str]:
    """Từ khoá tìm Douyin, theo thứ tự ưu tiên:
    1. tu_khoa_douyin.txt (tiếng Trung giữ nguyên, tiếng Việt được dịch)
    2. từ khoá YouTube VN đang lên (dịch sang Trung)
    3. từ khoá Gemini tự tạo theo ngách trong ngach.txt
    Một lần gọi Gemini cho cả dịch lẫn tạo từ khoá."""
    tu_file = doc_dong(TU_KHOA_DY)
    zh = [t for t in tu_file if _co_han(t)]
    vi = list(dict.fromkeys([t for t in tu_file if not _co_han(t)] + [k["tu"] for k in kw_youtube[:8]]))
    ngach = doc_ngach()
    out = ct.goi_gemini_json(
        "Bạn giúp tìm video ngắn trên Douyin để reup cho kênh YouTube Việt Nam.\n"
        f"Ngách của kênh: {ngach}.\n"
        "1) Dịch các từ khoá tiếng Việt dưới đây sang từ khoá tiếng Trung giản thể NGẮN (2-6 chữ) mà người dùng "
        "Douyin hay gõ để tìm đúng loại video đó (đúng thứ tự, trả vào \"zh\").\n"
        "2) Tạo thêm 12 từ khoá tiếng Trung giản thể NGẮN, đa dạng, phủ đều các ngách trên, kiểu nội dung đang hay "
        "viral trên Douyin (tình huống, cảm xúc, bất ngờ), trả vào \"ngach\".\n"
        'Trả JSON: {"zh": [...], "ngach": [...]}\n\nTừ khoá tiếng Việt:\n'
        + ("\n".join(f"{i+1}. {t}" for i, t in enumerate(vi)) or "(không có)"))
    if out:
        zh += [z for z in out.get("zh") or [] if isinstance(z, str) and z.strip()]
        zh += [z for z in out.get("ngach") or [] if isinstance(z, str) and z.strip()]
    else:
        log("  (không gọi được Gemini → dùng từ khoá ngách có sẵn)")
        zh += TU_DU_PHONG
    return list(dict.fromkeys(z.strip() for z in zh))[:so_tu]


def loc_hot_theo_ngach(hot: list[dict], so: int) -> list[dict]:
    """Bảng hot Douyin toàn tin tức / người nổi tiếng → Gemini chỉ giữ chủ đề hợp ngách và reup được."""
    if not hot:
        return []
    ngach = doc_ngach()
    out = ct.goi_gemini_json(
        f"Kênh YouTube Việt Nam reup video ngắn Douyin, ngách: {ngach}.\n"
        "Dưới đây là các chủ đề trên bảng hot search Douyin. Chỉ GIỮ chủ đề mà khi tìm sẽ ra video hợp ngách trên "
        "và reup được: chuyện đời thường, gia đình, em bé, học sinh, động vật, tình huống hài/cảm động của người thường. "
        "BỎ: tin thời sự, chính trị, thiên tai, tai nạn, kinh tế, thể thao chuyên nghiệp, phim/show, ca sĩ, diễn viên, "
        "người nổi tiếng, game, quảng cáo nhãn hàng, sự kiện chỉ người Trung Quốc mới hiểu.\n"
        'Trả JSON: {"giu": [số thứ tự các chủ đề giữ lại, xếp từ hợp nhất]}\n\n'
        + "\n".join(f"{i+1}. {h['word']}" for i, h in enumerate(hot)))
    if not out or not isinstance(out.get("giu"), list):
        log("    (không lọc được bằng Gemini → bỏ qua bảng hot để tránh lẫn tin tức)")
        ct.LOI.append("Đọc được bảng hot nhưng Gemini lọc theo ngách bị lỗi → bỏ qua bảng hot")
        return []
    giu = []
    for i in out["giu"]:
        try:
            h = hot[int(i) - 1]
        except (ValueError, TypeError, IndexError):
            continue
        if h not in giu:
            giu.append(h)
    return giu[:so]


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


def quet_kham_pha(tu_khoas: list[str], so_hot: int, so_moi_tu: int, hien_chrome: bool,
                  hot_ra: list | None = None) -> list[dict]:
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
                        for j in range(70):
                            if len(raw) >= can or (bat_hot is not None and bat_hot):
                                break
                            if j % 6 == 5 and cuon < 8:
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
                    hot = sorted({h["word"]: h for h in hot}.values(), key=lambda h: -h["hot"])[:50]
                    if hot:
                        log(f"    {len(hot)} chủ đề hot → lọc theo ngách ({doc_ngach()})...")
                        hot = loc_hot_theo_ngach(hot, so_hot)
                        log("    giữ: " + (" · ".join(h["word"] for h in hot) or "(không chủ đề nào hợp ngách)"))
                        if hot_ra is not None:
                            hot_ra += [h["word"] for h in hot]
                    else:
                        log("    ! không đọc được bảng hot (bỏ qua)")
                        ct.LOI.append("Không đọc được bảng hot search Douyin")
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
                                            "toc_do": 0, "url": f"https://www.douyin.com/user/{v['sec_uid']}",
                                            "sec_uid": v["sec_uid"], "the_loai": v.get("the_loai") or ""})
        k["so"] += 1
        k["like"] += v["likes"]
        k["toc_do"] = max(k["toc_do"], v["toc_do"])
    out = [k for k in kenh.values() if k["so"] >= 2 or k["toc_do"] >= 2000]
    return sorted(out, key=lambda k: (-k["so"], -k["toc_do"]))[:20]


def the_loai_ds() -> list[str]:
    """Các thể loại để gắn cho kênh = ngách trong ngach.txt + "Khác"."""
    ds = doc_dong(NGACH) or [x.strip() for x in NGACH_MAC_DINH.split(",")]
    return [x[:1].upper() + x[1:] for x in ds] + ["Khác"]


def phan_loai_kenh(con, vids: list[dict]) -> None:
    """Gắn v["the_loai"] cho từng video theo KÊNH của nó.
    Kênh đã phân loại trong 30 ngày → dùng lại (viral.db); kênh mới → 1 lần gọi Gemini cho cả lô,
    dựa trên tên kênh + vài caption của kênh đó."""
    loai = the_loai_ds()
    kenh: dict[str, dict] = {}
    for v in vids:
        if v.get("sec_uid"):
            k = kenh.setdefault(v["sec_uid"], {"ten": v["author"], "cap": []})
            if v["caption"] and len(k["cap"]) < 3:
                k["cap"].append(v["caption"][:60])
    da = {}
    for uid in kenh:
        r = con.execute("SELECT the_loai, ts FROM kenh_the_loai WHERE sec_uid=?", (uid,)).fetchone()
        if r and NOW - r[1] < 30 * 86400 and r[0] in loai:
            da[uid] = r[0]
    moi = [u for u in kenh if u not in da]
    for i in range(0, len(moi), 80):                      # mỗi lần gọi tối đa 80 kênh
        lo = moi[i:i + 80]
        out = ct.goi_gemini_json(
            "Phân loại kênh Douyin theo thể loại nội dung, dựa trên tên kênh và vài caption video.\n"
            f"Chỉ được chọn 1 trong các thể loại: {', '.join(loai)}. Không hợp cái nào thì chọn \"Khác\".\n"
            'Trả JSON: {"the_loai": ["...", ...]} đúng thứ tự, đủ số lượng.\n\n'
            + "\n".join(f"{j+1}. {kenh[u]['ten']} — " + " | ".join(kenh[u]["cap"]) for j, u in enumerate(lo)))
        kq = (out or {}).get("the_loai") or []
        for u, t in zip(lo, kq):
            t = next((x for x in loai if isinstance(t, str) and x.lower() == t.strip().lower()), "Khác")
            da[u] = t
            con.execute("INSERT OR REPLACE INTO kenh_the_loai VALUES(?,?,?,?)", (u, kenh[u]["ten"], t, int(NOW)))
    con.commit()
    for v in vids:
        v["the_loai"] = da.get(v.get("sec_uid"), "")


# ═════════════════════════ YOUTUBE VN ═════════════════════════

def _api(path: str, **params) -> dict:
    key = YT_KEY.read_text(encoding="utf-8").strip()
    url = f"https://www.googleapis.com/youtube/v3/{path}?" + urllib.parse.urlencode({**params, "key": key})
    with ct.mo_url(url, timeout=30) as r:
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
    """Thẻ video Douyin, có data-* để JS sắp xếp / lọc."""
    e = ct.html.escape
    rows = []
    for v in ds:
        if "matches" in v:
            n = len(v["matches"])
            cls = "ok" if n == 0 else "warn" if n <= 2 else "bad"
            tt = ct.trang_thai(n)[0]
            if v["matches"]:
                m = v["matches"][0]
                tt += (f' · <a href="{e(m["url"])}" target="_blank">{e((m.get("channel") or "")[:24])}</a>'
                       f' {ct._so(m.get("views"))} view')
            yt_rank = n
        else:
            cls, tt, yt_rank = "chua", "Chưa check YouTube", 99
        moi = f'<span class="pill">📈 +{ct._so(v["toc_do_moi"])}/giờ gần đây</span>' if v.get("toc_do_moi") else ""
        nguon = f'<div class="nguon">🔎 {e(" · ".join(v["nguon"][:3]))}</div>' if v.get("nguon") else ""
        fan = f' · {ct._so(v["followers"])} fan' if v.get("followers") else ""
        loai = f' <span class="loai">{e(v["the_loai"])}</span>' if v.get("the_loai") else ""
        if cot_x == "x":
            xv, xt = v["x"], f'{_lua(v["x"])} x{v["x"]}'
        else:
            xv = v.get("x_fan") or 0
            xt = f'like/fan {xv:g}' if v.get("x_fan") is not None else ""
        ngay_dang = datetime.fromtimestamp(v["time"]).strftime("%d/%m") if v["time"] else "?"
        bia = (f'<img src="{e(v["cover_url"])}" referrerpolicy="no-referrer" loading="lazy" alt="" '
               f'onerror="this.remove()">' if v.get("cover_url") else "")
        yt1 = "https://www.youtube.com/results?search_query=" + ct.urllib.parse.quote(v.get("kenh") or "")
        yt2 = "https://www.youtube.com/results?search_query=" + ct.urllib.parse.quote(v["caption"] or "")
        rows.append(
            f'<article class="card" data-dur="{v["duration"]:.0f}" data-vel="{v["toc_do"]:.0f}" data-like="{v["likes"]}" '
            f'data-x="{xv}" data-share="{v["share_rate"]:.3f}" data-tuoi="{v["tuoi_gio"]:.0f}" data-yt="{yt_rank}">'
            f'<div class="bia">{bia}<span class="dur">{_dur(v["duration"])}</span></div>'
            f'<div class="nd"><div class="kenh">{e(v["kenh"])}{fan}'
            f'{loai}</div>'
            f'<a class="cap" href="{v["url"]}" target="_blank">{e(v["caption"][:110] or "(không caption)")}</a>'
            f'<div class="vi">{e(v.get("vi") or "")}</div>'
            f'<div class="so"><span class="vel">⚡ {ct._so(v["toc_do"])} tim/giờ</span><span class="pill">❤ {ct._so(v["likes"])}</span>'
            f'{f"<span class=pill>{xt}</span>" if xt else ""}<span class="pill">↗ {v["share_rate"]:.0%}</span>'
            f'<span class="pill">{ngay_dang} · {_gio_txt(v["tuoi_gio"])}</span>{moi}</div>{nguon}'
            f'<div class="yt {cls}">{tt}</div>'
            f'<div class="nut"><a class="btn" href="{v["url"]}" target="_blank">▶ Mở Douyin</a>'
            f'<a class="btn phu" href="{e(yt1)}" target="_blank" '
            f'onclick="window.open(\'{e(yt2)}\',\'_blank\')">🔍 Tìm trên YouTube</a></div>'
            f'</div></article>')
    return "".join(rows)


def _dur(s: float) -> str:
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"


CHIP_MAC_DINH = [(0, 99999, "Tất cả"), (0, 60, "< 1 phút"), (60, 180, "1–3 phút"), (180, 600, "3–10 phút"), (600, 99999, "> 10 phút")]
COT_SX = [("vel", "⚡ Tim/giờ"), ("like", "❤ Tim"), ("dur", "⏱ Thời lượng"), ("x", "Like/fan"), ("share", "↗ Share"),
          ("tuoi", "🆕 Mới nhất"), ("yt", "🟢 Chưa reup")]


def _bang_dy(id_: str, ds: list[dict], cot_x: str, ten_x: str, sx: str = "vel", chips=None) -> str:
    """Danh sách thẻ video Douyin + thanh nút sắp xếp / lọc thời lượng. sx = kiểu xếp mặc định."""
    if not ds:
        return '<p class="trong">Chưa có video nào qua bộ lọc.</p>'
    e = ct.html.escape
    chips = chips or CHIP_MAC_DINH
    tang = {"tuoi", "yt"}                     # các cột xếp tăng dần mặc định (mới nhất, ít bản reup nhất)
    nut_sx = "".join(f'<button class="chip{" on" if k == sx else ""}" data-k="{k}"{" data-tang=1" if k in tang else ""}>'
                     f'{e(ten_x if k == "x" else n)}</button>' for k, n in COT_SX)
    nut_loc = "".join(f'<button class="chip{" on" if i == 0 else ""}" data-min="{a}" data-max="{b}">{e(t)}</button>'
                      for i, (a, b, t) in enumerate(chips))
    return (f'<div class="dk" data-list="{id_}"><div class="hang"><span class="nhan">Sắp xếp</span>{nut_sx}</div>'
            f'<div class="hang loc"><span class="nhan">Thời lượng</span>{nut_loc}</div>'
            f'<div class="dem"></div></div><div class="list" id="{id_}" data-sx="{sx}">{_dy_rows(ds, cot_x)}</div>')


JS = """<script>
{
document.querySelectorAll('.dk').forEach(dk=>{
  const list=document.getElementById(dk.dataset.list), dem=dk.querySelector('.dem');
  const sxs=[...dk.querySelectorAll('.hang:not(.loc) .chip')], locs=[...dk.querySelectorAll('.loc .chip')];
  let cur=list.dataset.sx||'vel', tang=false;
  const sort=()=>{[...list.children].sort((a,b)=>(parseFloat(a.dataset[cur])-parseFloat(b.dataset[cur]))*(tang?1:-1)).forEach(c=>list.appendChild(c));
    sxs.forEach(b=>{b.classList.toggle('on',b.dataset.k===cur);b.textContent=b.textContent.replace(/ [▲▼]$/,'')+(b.dataset.k===cur?(tang?' ▲':' ▼'):'')})};
  sxs.forEach(b=>b.onclick=()=>{if(b.dataset.k===cur)tang=!tang;else{cur=b.dataset.k;tang=!!b.dataset.tang}sort()});
  const loc=b=>{let n=0;[...list.children].forEach(c=>{const d=+c.dataset.dur,ok=d>=+b.dataset.min&&d<+b.dataset.max;c.hidden=!ok;n+=ok});
    locs.forEach(x=>x.classList.toggle('on',x===b));dem.textContent=n+' video'};
  locs.forEach(b=>b.onclick=()=>loc(b));
  tang=!!(sxs.find(b=>b.dataset.k===cur)||{dataset:{}}).dataset.tang; sort(); loc(locs[0]);
});
}
</script>"""

CSS = ct.CSS


def mo_file(path: Path) -> None:
    import os
    if os.environ.get("SHIBA_APP"):          # chạy từ trang localhost → không mở tab mới
        return
    if sys.platform == "darwin":
        import os
        os.system(f'open "{path}"')


def luu_json(ten: str, data: dict) -> Path:
    """Kết quả mới nhất cho trang localhost (app.py) đọc."""
    ct.OUT.mkdir(exist_ok=True)
    p = ct.OUT / ten
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(p)
    return p


def video_json(v: dict) -> dict:
    m = (v.get("matches") or [None])[0] if "matches" in v else None
    return {k: v.get(k) for k in ("id", "kenh", "the_loai", "sec_uid", "ai", "followers", "caption", "vi", "url", "cover_url", "duration", "toc_do",
                                   "toc_do_moi", "likes", "x_fan", "share_rate", "save_rate", "tuoi_gio", "time", "nguon")} | {
        "yt": len(v["matches"]) if "matches" in v else None,
        "yt_top": {"url": m.get("url"), "channel": m.get("channel"), "views": m.get("views")} if m else None}
