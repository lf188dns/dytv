# -*- coding: utf-8 -*-
"""爱奇艺弹幕直连：搜索拿linkId -> decode拿tvid/albumId -> avlistinfo拿分集 -> cmts分片(zlib)"""
import urllib.request, json, re, zlib, time

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
H = {"User-Agent": UA, "Referer": "https://www.iqiyi.com/", "Origin": "https://www.iqiyi.com"}

def _get(u, timeout=25):
    return urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=timeout).read()

def _json(u):
    return json.loads(_get(u).decode("utf-8", "ignore"))

def search(kw):
    p = {"key": kw, "current_page": "1", "mode": "1", "source": "input", "pcv": "13.074.22699",
         "version": "13.074.22699", "pageNum": "1", "pageSize": "25",
         "u": "f6440fc5d919dca1aea12b6aff56e1c7", "scale": "200", "userVip": "0",
         "vipType": "-1", "osShortName": "win10"}
    q = "&".join("%s=%s" % (k, urllib.request.quote(str(v))) for k, v in p.items())
    d = _json("https://mesh.if.iqiyi.com/portal/lw/search/homePageV3?" + q)
    out = []
    for t in (d.get("data") or {}).get("templates") or []:
        if t.get("template") not in (101, 102, 103):
            continue
        ai = t.get("albumInfo") or {}
        url = ai.get("pageUrl") or ""
        m = re.search(r"/v_(\w+?)\.html", url)
        if not m:
            continue
        y = ai.get("year")
        y = (y or {}).get("value") if isinstance(y, dict) else y
        try:
            y = int(y)
        except Exception:
            y = None
        ch = ai.get("channel") or ""
        ty = "电影" if "电影" in ch else ("动漫" if "动漫" in ch else ("综艺" if "综艺" in ch else "电视剧"))
        out.append({"linkId": m.group(1), "title": re.sub(r"<[^>]+>", "", ai.get("title") or "").strip(),
                    "year": y, "type": ty})
    return out

def decode(linkId):
    d = _json("https://pcw-api.iq.com/api/decode/%s?platformId=3&modeCode=intl&langCode=sg" % linkId)
    return str(d.get("data") or "")

def album_of(tvid):
    d = _json("https://pcw-api.iqiyi.com/video/video/baseinfo/%s" % tvid)
    info = d.get("data") or {}
    return str(info.get("albumId") or ""), int(info.get("durationSec") or 0), str(info.get("channelId") or info.get("categoryId") or "")

def episodes(aid, size=100):
    out = []
    for page in range(1, 4):
        try:
            d = _json("https://pcw-api.iqiyi.com/albums/album/avlistinfo?aid=%s&page=%d&size=%d" % (aid, page, size))
        except Exception:
            break
        eps = (d.get("data") or {}).get("epsodelist") or []
        if not eps:
            break
        for e in eps:
            tv = str(e.get("tvId") or "")
            if not tv:
                continue
            t = str(e.get("shortTitle") or e.get("name") or "")
            m = re.search(r"第(\d+)集", t)
            no = int(m.group(1)) if m else len(out) + 1
            out.append((no, tv))
        if len(eps) < size:
            break
        time.sleep(0.1)
    seen, res = set(), []
    for no, tv in out:
        if tv in seen: continue
        seen.add(tv); res.append((no, tv))
    return res

def danmu_one(tvid, album="", cat="", max_seg=0):
    if not album:
        album, _dur, cat = album_of(tvid)
    else:
        _d = _json("https://pcw-api.iqiyi.com/video/video/baseinfo/%s" % tvid)
        _i = _d.get("data") or {}
        _dur = int(_i.get("durationSec") or 0)
    n = int(_dur / 300) + 1
    if max_seg: n = min(n, max_seg)
    rows = []
    for i in range(1, n + 1):
        u = ("https://cmts.iqiyi.com/bullet/%s/%s/%s_300_%d.z?rn=0.123456789&business=danmu"
             "&is_iqiyi=true&is_video_page=true&tvid=%s&albumid=%s&categoryid=%s&qypid=010102101000000000"
             % (tvid[-4:-2], tvid[-2:], tvid, i, tvid, album, cat))
        try:
            raw = _get(u)
            xml = zlib.decompress(raw, 15).decode("utf-8", "ignore")
        except Exception:
            continue
        for m in re.finditer(r"<bulletInfo>.*?</bulletInfo>", xml, re.S):
            blk = m.group(0)
            c = re.search(r"<content>(.*?)</content>", blk, re.S)
            t = re.search(r"<showTime>(\d+)</showTime>", blk)
            if not c or not t:
                continue
            txt = c.group(1)
            txt = txt.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").strip()
            if not txt: continue
            rows.append((float(t.group(1)), txt, ""))
        time.sleep(0.03)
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
        if "电视剧" in (c.get("type") or ""): s += 2
        if "预告" in (c.get("title") or "") or "片段" in (c.get("title") or ""): s -= 6
        if s > sc: best, sc = c, s
    return best if sc > 0 else cands[0]
