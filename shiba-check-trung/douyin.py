"""Shiba Tìm Douyin — tự tìm video đang nổ trên Douyin theo chủ đề.

Chạy:  python3 douyin.py [--tu-khoa "mèo con, em bé nấu ăn, 萌娃"] [--max-phut 3] [--ngay 30] [--min-tim 1000]
                         [--xep tocdo|tim] [--giu-ai] [--hien-chrome]

  --tu-khoa có chữ  → chỉ tìm đúng các chủ đề đó (tiếng Việt tự dịch sang tiếng Trung, cách nhau bằng dấu phẩy
                      hoặc xuống dòng).
  --tu-khoa bỏ trống → tự tìm mọi chủ đề hợp ngách: từ khoá Gemini tạo theo ngach.txt + tu_khoa_douyin.txt
                      + bảng hot search Douyin (đã lọc theo ngách).
Lọc mặc định: ≤ 3 phút · đăng trong 30 ngày · ≥ 1.000 tim · bỏ video AI · bỏ kênh bạn ĐÃ CHECK
(kenh_da_check.json — ghi lại mỗi lần bấm nút "Kênh trên YouTube" trong báo cáo).
Xong → báo cáo HTML: ket_qua/douyin_bao_cao.html (+ bản lưu theo giờ).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import check_trung as ct
import viral as vr

log = ct.log
DA_CHECK = ct.TOOL_DIR / "kenh_da_check.json"
BAO_CAO = "douyin_bao_cao.html"


# ── kênh đã check ───────────────────────────────────────────────────────────

def doc_da_check() -> dict:
    try:
        d = json.loads(DA_CHECK.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def danh_dau(sec_uid: str, ten: str, bo: bool = False) -> None:
    """Ghi / bỏ một kênh khỏi danh sách đã check (Shiba Downloader gọi khi bấm nút trong báo cáo)."""
    d = doc_da_check()
    if bo:
        d.pop(sec_uid, None)
    else:
        d[sec_uid] = {"ten": ten, "luc": datetime.now().isoformat(timespec="minutes")}
    tmp = DA_CHECK.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(DA_CHECK)


# ── từ khoá ─────────────────────────────────────────────────────────────────

def tach_tu_khoa(s: str) -> list[str]:
    return list(dict.fromkeys(t.strip() for t in re.split(r"[,\n;，、]+", s or "") if t.strip()))[:30]


def dich_sang_trung(tus: list[str]) -> list[str]:
    zh = [t for t in tus if vr._co_han(t)]
    vi = [t for t in tus if not vr._co_han(t)]
    if vi:
        out = ct.goi_gemini_json(
            "Dịch các chủ đề tiếng Việt sau sang từ khoá tiếng Trung giản thể NGẮN (2-6 chữ) mà người dùng Douyin "
            "hay gõ để tìm đúng loại video đó. Mỗi chủ đề có thể cho 1-2 từ khoá. "
            'Trả JSON: {"zh": [...]}\n' + "\n".join(f"- {t}" for t in vi))
        if out and isinstance(out.get("zh"), list):
            zh += [z for z in out["zh"] if isinstance(z, str) and z.strip()]
        else:
            log("  (không dịch được từ khoá tiếng Việt → chỉ dùng từ khoá tiếng Trung bạn nhập)")
    return list(dict.fromkeys(z.strip() for z in zh))


# ── lọc ─────────────────────────────────────────────────────────────────────

def loc(vids: list[dict], a, da_check: dict) -> tuple[list[dict], dict]:
    out, bo = [], {"ai": 0, "da_check": 0}
    for v in vids:
        if v.get("sec_uid") in da_check:
            bo["da_check"] += 1
            continue
        if v.get("ai") and not a.giu_ai:
            bo["ai"] += 1
            continue
        if not v["duration"] or v["duration"] > a.max_phut * 60:
            continue
        if not v["time"] or v["tuoi_gio"] > a.ngay * 24:
            continue
        if v["likes"] < a.min_tim:
            continue
        out.append(v)
    return out, bo


# ── báo cáo ─────────────────────────────────────────────────────────────────

TRANG = (ct.TOOL_DIR / "bao_cao_mau.html")


def bao_cao(ds: list[dict], tong: int, bo: dict, goi_y: list[dict], nguon: dict, a) -> Path:
    data = {
        "luc": datetime.now().strftime("%H:%M %d/%m/%Y"),
        "quy_tac": {"max_phut": a.max_phut, "ngay": a.ngay, "min_tim": a.min_tim, "xep": a.xep, "giu_ai": a.giu_ai},
        "tong": tong, "bo": bo, "hot": nguon["hot"], "tu": nguon["tu"], "nhap": nguon["nhap"],
        "loi": list(dict.fromkeys(ct.LOI)),
        "videos": [{k: v.get(k) for k in ("id", "kenh", "the_loai", "sec_uid", "ai", "followers", "caption", "url",
                                          "cover_url", "duration", "toc_do", "toc_do_moi", "likes", "x_fan",
                                          "share_rate", "tuoi_gio", "nguon")} for v in ds],
        "goi_y": goi_y,
    }
    js = json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")
    page = TRANG.read_text(encoding="utf-8").replace("/*__DATA__*/null", js)
    ct.OUT.mkdir(exist_ok=True)
    (ct.OUT / BAO_CAO).write_text(page, encoding="utf-8")
    luu = ct.OUT / f"douyin_{datetime.now():%Y%m%d_%H%M}.html"
    luu.write_text(page, encoding="utf-8")
    return ct.OUT / BAO_CAO


def chay(a) -> Path:
    ct.CACHE.mkdir(exist_ok=True)
    con = vr.vdb()
    nhap = tach_tu_khoa(a.tu_khoa)
    if nhap:
        tus = dich_sang_trung(nhap)
        so_hot = 0
        log(f"• Chủ đề bạn nhập: {', '.join(nhap)} → {', '.join(tus) or '(không có)'}")
    else:
        tus = vr.tu_khoa_kham_pha([], a.so_tu_khoa)
        so_hot = a.so_hot
        log(f"• Không nhập chủ đề → tự tìm theo ngách: {', '.join(tus)}")
    if not tus and not so_hot:
        ct.LOI.append("Không có từ khoá nào để tìm")
    hot_words: list = []
    vids = vr.quet_kham_pha(tus, so_hot, a.so_moi_tu, a.hien_chrome, hot_words) if (tus or so_hot) else []
    vr.luu_douyin(con, vids)
    da_check = doc_da_check()
    ds, bo = loc(vids, a, da_check)
    ds.sort(key=(lambda v: -v["likes"]) if a.xep == "tim" else (lambda v: -v["toc_do"]))
    log(f"• {len(ds)}/{len(vids)} video qua bộ lọc · bỏ {bo['ai']} video AI · bỏ {bo['da_check']} video của kênh đã check")
    if ds:
        vr.phan_loai_kenh(con, ds)
    goi_y = vr.goi_y_kenh(ds, vr.kenh_douyin())
    path = bao_cao(ds, len(vids), bo, goi_y, {"hot": hot_words, "tu": tus, "nhap": nhap}, a)
    log(f"\nBáo cáo: {path}")
    vr.mo_file(path)
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description="Tự tìm video đang nổ trên Douyin")
    ap.add_argument("--tu-khoa", default="", help="chủ đề cần tìm, cách nhau bằng dấu phẩy (trống = tự tìm theo ngách)")
    ap.add_argument("--max-phut", type=float, default=3)
    ap.add_argument("--ngay", type=int, default=30)
    ap.add_argument("--min-tim", type=int, default=1000)
    ap.add_argument("--xep", choices=["tocdo", "tim"], default="tocdo")
    ap.add_argument("--so-tu-khoa", type=int, default=10, help="(khi không nhập chủ đề) số từ khoá tự tạo")
    ap.add_argument("--so-hot", type=int, default=10, help="(khi không nhập chủ đề) số chủ đề hot")
    ap.add_argument("--so-moi-tu", type=int, default=60)
    ap.add_argument("--giu-ai", action="store_true")
    ap.add_argument("--hien-chrome", action="store_true")
    ap.add_argument("--danh-dau", nargs=2, metavar=("SEC_UID", "TEN"), help="(nội bộ) ghi kênh đã check")
    ap.add_argument("--kenh", help="(nội bộ) liệt kê video mới nhất của 1 kênh để chọn tải")
    ap.add_argument("--so", type=int, default=30, help="(với --kenh) số video lấy")
    a = ap.parse_args()
    if a.danh_dau:
        danh_dau(*a.danh_dau)
        return
    if a.kenh:
        try:
            k = ct.lay_kenh_douyin(a.kenh, max(1, min(a.so, 200)), a.hien_chrome)
            out = {"ok": True, "author": k["author"], "videos": [
                {x: v.get(x) for x in ("id", "caption", "url", "cover_url", "duration", "likes", "shares", "time", "ai")}
                for v in k["videos"]]}
        except Exception as e:
            out = {"ok": False, "message": str(e)}
        print("JSON:" + json.dumps(out, ensure_ascii=False), flush=True)
        return
    try:
        chay(a)
    except Exception as e:
        log(f"\n✗ Lỗi: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
