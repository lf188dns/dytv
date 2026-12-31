# -*- coding: utf-8 -*-
"""腾讯视频直连：MbSearch搜剧(只留playSites含qq的自有版权) -> GetPageData取分集 -> barrage base+segment拉弹幕"""
import urllib.request, json, re, time

# 伪装成腾讯视频安卓 App：接口本来就是这个客户端在调，用 App 头比浏览器头稳，也不容易被当爬虫拦
UA_APP = ("Mozilla/5.0 (Linux; Android 12; 23127PN0CC Build/SP1A.210812.016; wv) "
          "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.6099.144 "
          "Mobile Safari/537.36 TencentVideo/8.2.96")
UA_WEB = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
UA = UA_APP


def _open(u, data=None, timeout=30):
    """App 头优先，被拦了自动回落浏览器头，两套都不行才抛。"""
    last = None
    for ua in (UA_APP, UA_WEB):
        h = {"User-Agent": ua, "Content-Type": "application/json",
             "Origin": "https://v.qq.com", "Referer": "https://v.qq.com/",
             "Accept": "application/json, text/plain, */*"}
        try:
            return urllib.request.urlopen(urllib.request.Request(u, data=data, headers=h),
                                          timeout=timeout).read()
        except Exception as e:
            last = e
    raise last


def _post(u, p, timeout=30):
    return json.loads(_open(u, json.dumps(p).encode(), timeout).decode("utf-8", "ignore"))


def _get(u, timeout=30):
    return _open(u, None, timeout).decode("utf-8", "ignore")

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
            ms = off is not None          # time_offset 是毫秒，time 才是秒
            if off is None: off = b.get("time")
            try: off = float(off)
            except Exception: continue
            if ms: off = off / 1000.0
            rows.append((off, c, str(b.get("uid") or "")))
        time.sleep(0.05)
    rows.sort()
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
