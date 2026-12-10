"""Shiba Tìm Douyin — tự tìm video đang nổ trên Douyin (không cần danh sách kênh), rồi check YouTube VN đã ai reup chưa.

Chạy:  python3 douyin.py [--max-phut 3] [--ngay 30] [--xep tocdo|tim] [--min-tim 1000]
                         [--so-tu-khoa 10] [--so-hot 10] [--so-moi-tu 60] [--check-top 8] [--khong-check] [--hien-chrome]

Nguồn video:
  1. Top thịnh hành Douyin: bảng hot search (抖音热榜), mở từng chủ đề hot để lấy video.
  2. Từ khoá của bạn: tu_khoa_douyin.txt (Trung hoặc Việt; tiếng Việt được Gemini dịch sang Trung).
  3. Từ khoá YouTube VN đang lên (lấy từ lần chạy TIM YOUTUBE gần nhất, nếu có).

Quy tắc lọc (mặc định):
  - Thời lượng <= 3 phút          (--max-phut)
  - Đăng trong 30 ngày gần nhất    (--ngay)
  - Ít nhất 1.000 tim              (--min-tim)
  - Xếp theo tốc độ tăng (tim/giờ) hoặc theo tổng tim (--xep tim)
Check trùng YouTube (chỉ bằng chữ) cho 8 video đứng đầu.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime

import check_trung as ct
import viral as vr

log = ct.log


def loc(vids: list[dict], max_phut: float, ngay: int, min_tim: int) -> list[dict]:
    out = []
    for v in vids:
        if not v["duration"] or v["duration"] > max_phut * 60:
            continue
        if not v["time"] or v["tuoi_gio"] > ngay * 24:
            continue
        if v["likes"] < min_tim:
            continue
        out.append(v)
    return out


def chips(max_phut: float):
    if max_phut <= 3:
        return [(0, 99999, "Tất cả"), (0, 30, "< 30 giây"), (30, 60, "30 giây–1 phút"),
                (60, 120, "1–2 phút"), (120, 99999, "2–3 phút")]
    return vr.CHIP_MAC_DINH


def bao_cao(ds: list[dict], tong: int, goi_y: list[dict], nguon: dict, a) -> "vr.Path":
    e = ct.html.escape
    sx = "like" if a.xep == "tim" else "vel"
    co_hoi = sorted([v for v in ds if "matches" in v and not v["matches"]],
                    key=lambda v: -(v["likes"] if a.xep == "tim" else v["toc_do"]))
    ch = "".join(
        f'<li><b>{e(v["kenh"])}</b> — <a href="{v["url"]}" target="_blank">{e(v["caption"][:80] or v["id"])}</a>'
        f'<br><small>{e(v.get("vi") or "")} · {vr._dur(v["duration"])} · ⚡ {ct._so(v["toc_do"])} tim/giờ · '
        f'❤ {ct._so(v["likes"])}</small></li>' for v in co_hoi) or "<li>Chưa có (cần video đã check và chưa ai reup)</li>"
    gy = "".join(
        f'<li><a href="{e(k["url"])}" target="_blank"><b>{e(k["ten"])}</b></a> <small>· {ct._so(k["fan"])} fan · '
        f'{k["so"]} video nóng · nhanh nhất {ct._so(k["toc_do"])} tim/giờ</small></li>' for k in goi_y) or "<li>Chưa có</li>"
    hot = "".join(f'<span class="tag">🔥 {e(w)}</span>' for w in nguon["hot"]) or "<small>không đọc được</small>"
    tu = "".join(f'<span class="tag">{e(w)}</span>' for w in nguon["tu"]) or "<small>không có</small>"
    loi_html = ('<div class="box" style="border:1px solid #f66"><b>⚠️ Lỗi trong lần chạy này:</b><ul>'
                + "".join(f"<li>{e(x)}</li>" for x in dict.fromkeys(ct.LOI)) + "</ul></div>") if ct.LOI else ""
    page = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Tìm Douyin {datetime.now():%d/%m}</title>{vr.CSS}
<h1>Tìm Douyin — {datetime.now():%H:%M %d/%m/%Y}</h1>
<div class="box"><b>Quy tắc:</b> ≤ {a.max_phut:g} phút · đăng trong {a.ngay} ngày · ≥ {ct._so(a.min_tim)} tim ·
xếp theo {"tổng tim" if a.xep == "tim" else "tốc độ (tim/giờ)"}<br>
<small>{len(ds)} video qua bộ lọc / {tong} video tìm được</small>
<p>Top thịnh hành: {hot}</p><p>Từ khoá: {tu}</p></div>
{loi_html}<div class="box"><h2>🎯 Cơ hội: video nóng + chưa ai reup lên YouTube VN</h2><ul>{ch}</ul></div>
<div class="box"><h2>Tất cả video</h2><small>Bấm tiêu đề cột để sắp xếp (bấm lại để đảo chiều). Like/fan cao = kênh nhỏ mà vẫn nổ.</small>
<div class="scroll">{vr._bang_dy("bang", ds, "x_fan", "Like/fan", sx, chips(a.max_phut))}</div></div>
<div class="box"><h2>Kênh lạ nên theo dõi thêm</h2><ul>{gy}</ul></div>{vr.JS}"""
    ct.OUT.mkdir(exist_ok=True)
    path = ct.OUT / f"douyin_{datetime.now():%Y%m%d_%H%M}.html"
    path.write_text(page, encoding="utf-8")
    return path


def chay(a) -> "vr.Path":
    ct.CACHE.mkdir(exist_ok=True)
    con = vr.vdb()
    kw_yt = vr.tu_khoa(con)             # từ khoá YouTube VN từ lần chạy TIM YOUTUBE trước (không quét lại)
    tus = vr.tu_khoa_kham_pha(kw_yt, a.so_tu_khoa)
    hot_words: list = []
    vids = vr.quet_kham_pha(tus, a.so_hot, a.so_moi_tu, a.hien_chrome, hot_words)
    vr.luu_douyin(con, vids)
    ds = loc(vids, a.max_phut, a.ngay, a.min_tim)
    key = (lambda v: -v["likes"]) if a.xep == "tim" else (lambda v: -v["toc_do"])
    ds.sort(key=key)
    if not tus and not hot_words:
        ct.LOI.append("Không có từ khoá và không đọc được bảng hot → không tìm được gì")
    log(f"• {len(ds)}/{len(vids)} video qua bộ lọc (≤{a.max_phut:g} phút, {a.ngay} ngày, ≥{a.min_tim} tim)")
    if a.check_top and ds:
        vr.check_top(con, ds, a.check_top)
    goi_y = vr.goi_y_kenh(ds, vr.kenh_douyin())
    path = bao_cao(ds, len(vids), goi_y, {"hot": hot_words, "tu": tus}, a)
    log("")
    for v in ds[:10]:
        st = ct.trang_thai(len(v["matches"]))[0] if "matches" in v else "chưa check"
        log(f"  ⚡{ct._so(v['toc_do']):>6}/giờ ❤{ct._so(v['likes']):>6} {vr._dur(v['duration']):>5} {st:10} {v['caption'][:34]}")
    log(f"\nBáo cáo: {path}")
    vr.mo_file(path)
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description="Tự tìm video đang nổ trên Douyin")
    ap.add_argument("--max-phut", type=float, default=3, help="chỉ lấy video ngắn hơn N phút (mặc định 3)")
    ap.add_argument("--ngay", type=int, default=30, help="chỉ lấy video đăng trong N ngày (mặc định 30)")
    ap.add_argument("--min-tim", type=int, default=1000, help="bỏ video ít hơn N tim")
    ap.add_argument("--xep", choices=["tocdo", "tim"], default="tocdo", help="xếp theo tốc độ (tim/giờ) hoặc tổng tim")
    ap.add_argument("--so-tu-khoa", type=int, default=10)
    ap.add_argument("--so-hot", type=int, default=10, help="số chủ đề top thịnh hành Douyin (0 = bỏ)")
    ap.add_argument("--so-moi-tu", type=int, default=60, help="số video lấy cho mỗi từ khoá / chủ đề")
    ap.add_argument("--check-top", type=int, default=8, help="check trùng YouTube cho N video đầu bảng")
    ap.add_argument("--khong-check", action="store_true")
    ap.add_argument("--hien-chrome", action="store_true")
    a = ap.parse_args()
    if a.khong_check:
        a.check_top = 0
    try:
        chay(a)
    except Exception as e:
        log(f"\n✗ Lỗi: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
