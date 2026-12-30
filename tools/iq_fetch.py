# -*- coding: utf-8 -*-
"""爱奇艺弹幕直连：搜索拿linkId -> decode拿tvid/albumId -> avlistinfo拿分集 -> cmts分片(zlib)"""
import urllib.request, json, re, zlib, time

# 伪装成爱奇艺安卓 App（pcv 13.074 那一套），比浏览器头稳
UA_APP = ("Mozilla/5.0 (Linux; Android 12; 23127PN0CC Build/SP1A.210812.016; wv) "
          "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.6099.144 "
          "Mobile Safari/537.36 iQIYI/13.074.22699")
UA_WEB = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
UA = UA_APP


def _get(u, timeout=25):
    last = None
    for ua in (UA_APP, UA_WEB):
        h = {"User-Agent": ua, "Referer": "https://www.iqiyi.com/",
             "Origin": "https://www.iqiyi.com", "Accept": "*/*"}
        try:
            return urllib.request.urlopen(urllib.request.Request(u, headers=h), timeout=timeout).read()
        except Exception as e:
            last = e
    raise last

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

_BADWORD = re.compile(r"原型|花絮|预告|片段|纯享|解说|盘点|合集|速看|混剪|幕后|特辑|彩蛋|名场面|影评|彩排|见面会|发布会|探班|高光|精彩|reaction|深度解读|剧情揭秘|揭秘|解读|解析|大结局|分集|速览|cut|混剪")


def _norm(x):
    return re.sub(r"[\s·:：\-—_第季集部()（）【】\[\]0-9]", "", x or "")


def rank(kw, cands, year=None):
    """按匹配度从高到低排，分数高的先试。评分看：全等 > 前后缀 > 包含，再扣长度差、年份、类型、花絮黑名单。
       低于 4 分的直接丢掉——宁可不认，也不要拿「F1：狂飙飞车」去顶《狂飙》。"""
    if not cands:
        return []
    k = _norm(kw)
    out = []
    for c in cands:
        title = c.get("title") or ""
        t = _norm(title)
        s = 0.0
        if t == k:
            s += 20
        elif k and (t.startswith(k) or t.endswith(k)):
            s += 10
        elif k and k in t:
            s += 7
        elif k and t in k:
            s += 3
        else:
            s -= 10
        s -= min(abs(len(t) - len(k)) * 1.2, 6)
        if year:
            cy = c.get("year")
            if cy == year:
                s += 4
            elif cy:
                # 同名不同版最常见：年份差 2 年以上直接判死，避免拿 2014 版顶 2025 版
                try:
                    _d = abs(int(cy) - int(year))
                except Exception:
                    _d = 1
                s -= 20 if _d >= 2 else 6
        ty = c.get("type") or ""
        if "电视剧" in ty or "动漫" in ty or "网剧" in ty or "短剧" in ty:
            s += 2
        elif "综艺" in ty or "纪录片" in ty:
            s -= 5
        elif "电影" in ty:
            s -= 3
        if _BADWORD.search(title):
            s -= 12
        out.append((s, c))
    out.sort(key=lambda x: -x[0])
    return [c for s, c in out if s >= 4]


def pick(kw, cands, year=None):
    r = rank(kw, cands, year)
    return r[0] if r else None
