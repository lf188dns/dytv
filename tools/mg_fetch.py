# -*- coding: utf-8 -*-
"""芒果TV弹幕直连：aphone搜索 -> showlist分集 -> getctlbarrage拿CDN -> 按分钟片拉弹幕"""
import urllib.request, urllib.parse, hashlib, time, json, re

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
APP_UA = "Dalvik/2.1.0 (Linux; U; Android 16; 23127PN0CC Build/AP1A.240505.003)"

def _get(url, ua=None, referer="https://www.mgtv.com/", timeout=25):
    """默认整条链路都走芒果 App 伪装头，被拦才回落浏览器头。"""
    uas = (ua,) if ua else (APP_UA, UA)
    last = None
    for u in uas:
        h = {"User-Agent": u, "Referer": referer}
        try:
            r = urllib.request.Request(url, headers=h)
            return urllib.request.urlopen(r, timeout=timeout).read().decode("utf-8", "ignore")
        except Exception as e:
            last = e
    raise last

def search(kw):
    ms = str(int(time.time() * 1000))
    did = hashlib.md5(ms.encode()).hexdigest()
    seq = hashlib.md5((did + "." + ms).encode()).hexdigest()
    p = {"q": kw, "_support": "10100001", "device": "23127PN0CC", "osVersion": "16",
         "appVersion": "9.3.3", "did": did, "mac": did, "seqId": seq, "ticket": "",
         "userId": "0", "osType": "android", "type": "10", "abroad": "0"}
    d = json.loads(_get("https://mobileso.bz.mgtv.com/aphone/search/rebirth/v2?" + urllib.parse.urlencode(p), ua=APP_UA))
    out = []
    for c in (d.get("data") or {}).get("contents") or []:
        if c.get("type") not in ("mediaRebirthV2", "mediaRebirthV3"):
            continue
        for it in c.get("data") or []:
            cid = str(it.get("clipId") or "")
            if not cid:
                continue
            desc = it.get("desc")
            desc = desc[0] if isinstance(desc, list) and desc else (desc or "")
            m = re.search(r"([12][890][0-9][0-9])", str(desc))
            ty = re.search(r"类型:\s*([^/]+)", str(desc))
            out.append({"cid": cid, "title": re.sub(r"<[^>]+>", "", it.get("title") or "").strip(),
                        "year": int(m.group(1)) if m else None,
                        "type": ty.group(1).strip() if ty else "",
                        "eps": it.get("videoCount")})
    return out

def episodes(collectionId):
    base = "https://pcweb.api.mgtv.com/variety/showlist?" + urllib.parse.urlencode(
        {"allowedRC": "1", "collection_id": str(collectionId), "month": "", "page": "1", "_support": "10000000"})
    d = json.loads(_get(base))
    tm = (d.get("data") or {}).get("tab_m") or []
    months = []
    if isinstance(tm, list):
        for x in tm:
            months.append(x.get("m") if isinstance(x, dict) else str(x))
    elif isinstance(tm, dict):
        months = [tm.get("m")]
    if not months:
        months = [""]
    items = []
    for month in months:
        u = "https://pcweb.api.mgtv.com/variety/showlist?" + urllib.parse.urlencode(
            {"allowedRC": "1", "collection_id": str(collectionId), "month": month, "page": "1", "_support": "10000000"})
        try:
            dd = json.loads(_get(u))
        except Exception:
            continue
        items += (dd.get("data") or {}).get("list") or []
        time.sleep(0.1)
    out = []
    for it in items:
        if str(it.get("src_clip_id")) != str(collectionId):
            continue
        vid = str(it.get("video_id") or "")
        if not vid:
            continue
        t = (str(it.get("t1") or "") + str(it.get("t2") or "")).strip()
        m = re.search(r"第(\d+)集", t)
        no = int(m.group(1)) if m else len(out) + 1
        out.append((no, vid))
    seen, res = set(), []
    for no, vid in out:
        if vid in seen: continue
        seen.add(vid); res.append((no, vid))
    return res

def _duration(cid, vid):
    u = "https://pcweb.api.mgtv.com/video/info?" + urllib.parse.urlencode({"cid": cid, "vid": vid})
    try:
        d = json.loads(_get(u))
        t = str(((d.get("data") or {}).get("info") or {}).get("time") or "00:00")
        p = [int(x) for x in t.split(":") if x.strip().isdigit()]
        s = 0
        for v in p: s = s * 60 + v
        return s or 2700
    except Exception:
        return 2700

def danmu_one(cid, vid, max_seg=0):
    dur = _duration(cid, vid)
    q = {"version": "8.1.39", "abroad": "0", "uuid": "", "os": "10.15.7", "platform": "0",
         "mac": "", "vid": vid, "pid": "", "cid": cid, "ticket": ""}
    d = json.loads(_get("https://galaxy.bz.mgtv.com/getctlbarrage?" + urllib.parse.urlencode(q)))
    data = d.get("data") or {}
    cdn = str(data.get("cdn_list") or "").split(",")[0]
    ver = data.get("cdn_version") or ""
    if not cdn or not ver:
        return []
    n = int(dur / 60) + 1
    if max_seg: n = min(n, max_seg)
    rows = []
    for i in range(n):
        try:
            seg = json.loads(_get("https://%s/%s/%d.json" % (cdn, ver, i)))
        except Exception:
            continue
        for it in (seg.get("data") or {}).get("items") or []:
            c = (it.get("content") or "").strip()
            if not c: continue
            try:
                t = float(it.get("time") or 0) / 1000.0
            except Exception:
                continue
            rows.append((t, c, it.get("uid") or ""))
        time.sleep(0.03)
    return rows

_BADWORD = re.compile(r"原型|花絮|预告|片段|纯享|解说|盘点|合集|速看|混剪|幕后|特辑|彩蛋|名场面|影评|彩排|见面会|发布会|探班|高光|精彩|reaction|深度解读|剧情揭秘|揭秘|解读|解析|大结局|分集|速览|cut|混剪")


def _norm(x):
    return re.sub(r"[\s·:：\-—_第季集部()（）【】\[\]0-9]", "", x or "")


def rank(kw, cands, year=None):
    """按匹配度从高到低排，分数高的先试。评分看：全等 > 前后缀 > 包含，再扣长度差、年份、类型、花絮黑名单。
       低于 4 分直接丢掉——宁可不认，也不要拿「F1：狂飙飞车」去顶《狂飙》。"""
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
