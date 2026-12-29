# -*- coding: utf-8 -*-
"""腾讯视频直连：MbSearch搜剧(只留playSites含qq的自有版权) -> GetPageData取分集 -> barrage base+segment拉弹幕"""
import urllib.request, json, re, time

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
H = {"User-Agent": UA, "Content-Type": "application/json",
     "Origin": "https://v.qq.com", "Referer": "https://v.qq.com/"}

def _post(u, p, timeout=30):
    req = urllib.request.Request(u, data=json.dumps(p).encode(), headers=H)
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore"))

def _get(u, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=timeout).read().decode("utf-8", "ignore")

def search(kw):
    p = {"query": kw, "version": "25071701", "clientType": 1, "filterValue": "", "uuid": "",
         "retry": 0, "pagenum": 0, "isPrefetch": True, "pagesize": 20,
         "extraInfo": {"isNewMarkSection": True}}
    d = _post("https://pbaccess.video.qq.com/trpc.videosearch.mobile_search.MultiTerminalSearch/MbSearch?vplatform=2", p)
    items = (d.get("data") or {}).get("normalList", {}).get("itemList") or []
    out = []
    for it in items:
        vi = it.get("videoInfo") or {}
        cid = (it.get("doc") or {}).get("id") or ""
        if not cid: continue
        sites = [s.get("enName") for s in (vi.get("playSites") or [])]
        if "qq" not in sites:  # sdp 开头是聚合跳转页，没分集；只认腾讯自有
            continue
        title = re.sub(r"<[^>]+>", "", vi.get("title") or "").strip()
        try: year = int(vi.get("year") or 0)
        except Exception: year = 0
        out.append({"cid": cid, "title": title, "year": year,
                    "type": vi.get("typeName") or "", "areas": vi.get("area") or []})
    return out

def episodes(cid):
    """分集用 float_vinfo2（GetPageData 的 pageParams 已改版，恒 ret 10401）。"""
    d = json.loads(_get("https://node.video.qq.com/x/api/float_vinfo2?cid=" + cid))
    ids = ((d.get("c") or {}).get("video_ids")) or []
    out, seen = [], set()
    for vid in ids:
        vid = str(vid)
        if not vid or vid in seen:
            continue
        seen.add(vid)
        out.append((len(out) + 1, vid))
    return out


def danmu_one(vid):
    base = json.loads(_get("https://dm.video.qq.com/barrage/base/" + vid))
    idx = base.get("segment_index") or {}
    rows = []
    for k, v in idx.items():
        name = (v or {}).get("segment_name") or str(k)
        try:
            seg = json.loads(_get("https://dm.video.qq.com/barrage/segment/%s/%s" % (vid, name)))
        except Exception:
            continue
        for b in (seg.get("barrage_list") or []):
            c = (b.get("content") or "").strip()
            if not c: continue
            off = b.get("time_offset")
            if off is None: off = b.get("time")
            try: off = float(off)
            except Exception: continue
            rows.append((off, c, str(b.get("uid") or "")))
        time.sleep(0.05)
    rows.sort()
    return rows

def pick(kw, cands, year=None):
    if not cands: return None
    k = re.sub(r"[\s·:：\-—_第季集部()（）0-9]", "", kw)
    best, sc = None, -1
    for c in cands:
        t = re.sub(r"[\s·:：\-—_第季集部()（）0-9]", "", c.get("title") or "")
        s = 0
        if t == k: s += 10
        elif k and (k in t or t in k): s += 5
        if year and c.get("year") == year: s += 4
        if "电视剧" in (c.get("type") or "") or "动漫" in (c.get("type") or ""): s += 2
        if s > sc: best, sc = c, s
    return best if sc > 0 else cands[0]
