# -*- coding: utf-8 -*-
"""优酷弹幕直连抓取器：search -> episodes -> 按分钟序号签名 POST"""
import urllib.request, http.cookiejar, json, time, hashlib, base64, random, urllib.parse, re

SALT = "MkmC9SoIw6xCkSKHhJ7b5D2r51kBiREr"
APPKEY = "24679788"
# 伪装成华为视频（优酷 openapi 的 client_id/package 就是华为视频那一套，头也跟着走）
UA = ("Mozilla/5.0 (Linux; Android 12; 23127PN0CC Build/SP1A.210812.016) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.6099.144 "
      "Mobile Safari/537.36 HWVPlayer/11.1.0.4")

_cj = http.cookiejar.CookieJar()
_op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_cj))
_op.addheaders = [("User-Agent", UA)]
_GUID = "".join(random.choice("0123456789abcdef") for _ in range(24))
_TOK_AT = 0.0

def _cookie(name):
    for c in _cj:
        if c.name == name:
            return c.value
    return ""

def _token():
    v = _cookie("_m_h5_tk")
    return v.split("_")[0] if v else ""

def _boot(force=False):
    global _TOK_AT
    if not force and _TOK_AT and time.time() - _TOK_AT < 600 and _token():
        return
    t = str(int(time.time() * 1000))
    data = "{}"
    q = urllib.parse.urlencode({
        "jsv": "2.5.1", "appKey": APPKEY, "t": t,
        "sign": hashlib.md5(("%s&%s&%s&%s" % (_token(), t, APPKEY, data)).encode()).hexdigest(),
        "api": "mtop.com.youku.aplatform.weakget", "v": "1.0",
        "type": "originaljson", "dataType": "json", "data": data})
    try:
        _op.open("https://acs.youku.com/h5/mtop.com.youku.aplatform.weakget/1.0/?" + q, timeout=20).read()
        _TOK_AT = time.time()
    except Exception:
        pass

def _get(url, referer="https://v.youku.com/", timeout=25, raw=False):
    req = urllib.request.Request(url, headers={"Referer": referer, "User-Agent": UA})
    b = _op.open(req, timeout=timeout).read()
    return b if raw else b.decode("utf-8", "ignore")

# ---------- 1 搜索 ----------
def search(kw):
    u = "https://search.youku.com/api/search?" + urllib.parse.urlencode(
        {"keyword": kw, "site": "1", "categories": "0", "ftype": "0", "ob": "0", "pg": "1"})
    d = json.loads(_get(u, referer="https://www.youku.com/"))
    out = []
    for it in d.get("pageComponentList") or []:
        cd = it.get("commonData") or {}
        if not (cd.get("isYouku") or cd.get("hasYouku")):
            continue
        feat = cd.get("feature") or ""
        title = re.sub(r"<[^>]+>", "", (cd.get("titleDTO") or {}).get("displayName") or "").strip()
        m = re.search(r"([12][890][0-9][0-9])", feat)
        parts = [p.strip() for p in feat.split("·")]
        out.append({"showId": cd.get("showId"), "title": title,
                    "year": int(m.group(1)) if m else None,
                    "type": parts[1] if len(parts) > 1 else "",
                    "eps": cd.get("episodeTotal")})
    return out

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

# ---------- 2 分集 ----------
def episodes(show_id, maxpage=6):
    vids = []
    for page in range(1, maxpage + 1):
        u = ("https://openapi.youku.com/v2/shows/videos.json?client_id=53e6cc67237fc59a"
             "&package=com.huawei.hwvplayer.youku&ext=show&show_id=%s&page=%d&count=100") % (show_id, page)
        try:
            d = json.loads(_get(u))
        except Exception:
            break
        vs = d.get("videos") or []
        for v in vs:
            try:
                st = int(v.get("stage") or 0)
            except Exception:
                st = len(vids) + 1
            vids.append((st, v.get("id")))
        if len(vs) < 100:
            break
        time.sleep(0.1)
    # stage 去重，保序
    seen, out = set(), []
    for st, vid in vids:
        if vid in seen: continue
        seen.add(vid); out.append((st, vid))
    return out

# ---------- 3 单分钟段 ----------
def seg(vid, mat, mcount=1, retry=2):
    for _ in range(retry + 1):
        try:
            _boot()
            msg = {"pid": 0, "ctype": 10004, "cver": "v1.0", "guid": _GUID,
                   "mat": mat, "mcount": mcount, "sver": "3.1.0", "type": 1, "vid": vid}
            mb = base64.b64encode(json.dumps(msg, separators=(',', ':')).encode()).decode()
            pl = dict(msg); pl["msg"] = mb
            pl["sign"] = hashlib.md5((mb + SALT).encode()).hexdigest()
            data = json.dumps(pl, separators=(',', ':'))
            t = str(int(time.time() * 1000))
            outer = hashlib.md5(("%s&%s&%s&%s" % (_token(), t, APPKEY, data)).encode()).hexdigest()
            q = urllib.parse.urlencode({"jsv": "2.5.6", "appKey": APPKEY, "t": t, "sign": outer,
                                        "api": "mopen.youku.danmu.list", "v": "1.0", "type": "originaljson",
                                        "dataType": "jsonp", "timeout": "20000", "jsonpIncPrefix": "utility"})
            req = urllib.request.Request(
                "https://acs.youku.com/h5/mopen.youku.danmu.list/1.0/?" + q,
                data=("data=" + urllib.parse.quote(data)).encode(),
                headers={"Content-Type": "application/x-www-form-urlencoded",
                         "Referer": "https://v.youku.com", "User-Agent": UA})
            b = _op.open(req, timeout=25).read().decode("utf-8", "ignore")
            j = json.loads(b)
            if not (j.get("ret") and "SUCCESS" in str(j["ret"])):
                _TOK_AT = 0.0
                time.sleep(0.6); continue
            inner = json.loads(j["data"]["result"])
            return inner.get("data", {}).get("result") or []
        except Exception:
            _TOK_AT = 0.0
            time.sleep(0.8)
    return None  # None=失败

# ---------- 4 单集整集 ----------
def danmu_one(vid, max_min=70, empty_stop=2):
    """按分钟段拉整集。mcount=2 一次吃两分钟，请求数减半。"""
    rows, empty, m = [], 0, 0
    while m < max_min:
        items = seg(vid, m, 2)
        if items is None:
            return None
        if items:
            empty = 0
            for it in items:
                try:
                    t = float(it.get("playat") or 0) / 1000.0
                except Exception:
                    continue
                c = (it.get("content") or "").strip()
                if c: rows.append((t, c, it.get("uid") or 0))
        else:
            empty += 1
            if empty >= empty_stop and m >= 2:
                break
        m += 2
        time.sleep(0.1)
    return rows

def to_xml(rows):
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    out = ['<?xml version="1.0" encoding="UTF-8"?><i><chatserver>chat.bilibili.com</chatserver>'
           '<chatid>1</chatid><mission>0</mission><maxlimit>100000</maxlimit><state>0</state>'
           '<real_name>0</real_name><source>k-v</source>']
    for t, c, u in sorted(rows, key=lambda x: x[0]):
        out.append('<d p="%.2f,1,32,%s,0,0,0,0">%s</d>' % (t, u, esc(c)))
    out.append("</i>")
    return "".join(out)

# ---------- 5 剧名 -> 全剧集 ----------
def fetch_youku(title, want=None, max_ep=60, log=print):
    cands = search(title)
    if not cands:
        log("优酷搜索无结果"); return {}
    best = pick(title, cands)
    log("优酷命中 %s(%s)%s eps=%s" % (best["title"], best.get("year"), best.get("type"), best.get("eps")))
    eps = episodes(best["showId"])
    if not eps:
        log("优酷分集为空"); return {}
    log("优酷分集 %d 集" % len(eps))
    res = {}
    for stage, vid in eps[:max_ep]:
        if want and stage not in want: continue
        rows = danmu_one(vid)
        if rows is None:
            log("  第%d集 接口失败" % stage); continue
        if not rows:
            log("  第%d集 0 条" % stage); continue
        res[stage] = to_xml(rows)
        log("  第%d集 %d 条" % (stage, len(rows)))
    return res
