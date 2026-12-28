# -*- coding: utf-8 -*-
"""腾讯云 SCF：抓弹幕 → 生成 XML → 提交进 GitHub 静态池仓库"""
import base64, difflib, json, os, re, time, hashlib, urllib.parse, urllib.request, urllib.error

DD = "https://dandan.wenjian.de/wenjian/api/v2"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"
SIZE = 32
WHITE = (220, 220, 220)      # #DCDCDC 近白（电影天堂的白不是纯白）
PALETTE = [
    (190, 100, 100),   # 砖红  #BE6464
    (160, 90, 90),     # 暗红  #A05A5A
    (160, 200, 140),   # 浅绿  #A0C88C
    (200, 170, 110),   # 米黄  #C8AA6E
    (200, 200, 200),   # 浅灰  #C8C8C8
    (200, 150, 140),   # 浅粉  #C8968C
    (150, 130, 190),   # 淡紫  #9682BE
    (150, 190, 200),   # 淡青  #96BEC8
    (120, 160, 170),   # 蓝灰  #78A0AA
]
# 按截图里各色出现比例排的权重（前面出现得多）
WEIGHTS = [30, 6, 18, 12, 4, 11, 9, 8, 2]


def _pack(c):
    r, g, b = c
    v = (r << 16) | (g << 8) | b
    return v - (1 << 32) if v >= (1 << 31) else v


WHITE_INT = _pack(WHITE)
PALETTE_INT = [_pack(c) for c in PALETTE]
_TABLE = []
for _c, _w in zip(PALETTE_INT, WEIGHTS):
    _TABLE += [_c] * _w


def _hash(s):
    h = 2166136261
    for ch in s.encode("utf-8"):
        h = ((h ^ ch) * 16777619) & 0xFFFFFFFF
    return h % 100


def pick(text, t):
    """一条弹幕用什么颜色：白底为主、其余按截图比例铺柔和色，同一条永远同色"""
    h = _hash(text + "%.2f" % t)
    if h < 34:
        return WHITE_INT
    return _TABLE[(h * 7 + len(text)) % len(_TABLE)]


def nearest(color_int):
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    best, bi = 1 << 30, 0
    for i, (pr, pg, pb) in enumerate(PALETTE):
        d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
        if d < best:
            best, bi = d, i
    return PALETTE_INT[bi]


REPO = os.environ.get("DM_REPO", "lf188dns/dytv")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
MAX_DRAMA_PER_RUN = int(os.environ.get("DM_MAX_DRAMA", "3"))
MAX_EP = int(os.environ.get("DM_MAX_EP", "40"))
MAX_CMT = int(os.environ.get("DM_MAX_CMT", "25000"))
NTFY = os.environ.get("DM_NTFY", "dytv-q-8f3a2c")


def norm(s):
    return re.sub(r"[\s:：·・\-—_()（）\[\]【】,.，。!！?？'\"“”‘’]", "", s or "").lower()


def slug(name):
    return hashlib.md5(norm(name).encode("utf-8")).hexdigest()[:10]


def get(url, timeout=25, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            last = e
            time.sleep(20 * (i + 1) if e.code == 429 else 2)
        except Exception as e:
            last = e; time.sleep(1)
    raise last


def gh(path, method="GET", data=None):
    url = "https://api.github.com/repos/%s/%s" % (REPO, path.lstrip("/"))
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": "Bearer " + TOKEN, "Accept": "application/vnd.github+json",
        "User-Agent": "dm-cron", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def exists(path):
    code, _ = gh("contents/" + urllib.parse.quote(path))
    return code == 200


def put_file(path, content, msg):
    code, _ = gh("contents/" + urllib.parse.quote(path), "PUT", {
        "message": msg, "content": base64.b64encode(content.encode("utf-8")).decode(), "branch": "main"})
    return code


def to_xml(cmts):
    cmts = cmts[:MAX_CMT]
    out = ['<?xml version="1.0" encoding="UTF-8"?><i><chatserver>chat.bilibili.com</chatserver>'
           '<chatid>1</chatid><mission>0</mission><maxlimit>100000</maxlimit><state>0</state>'
           '<real_name>0</real_name><source>k-v</source>']
    n = 0
    for c in cmts:
        p = (c.get("p") or "").split(",")
        if len(p) < 3:
            continue
        try:
            t = float(p[0]); mode = int(p[1]); color = int(p[2])
        except ValueError:
            continue
        txt = (c.get("m") or "").strip()
        if not txt:
            continue
        txt = txt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        if mode not in (1, 4, 5):
            mode = 1
        out.append('<d p="%.2f,%d,%d,%d,0,0,0,0">%s</d>' % (t, mode, SIZE, pick(txt, t), txt))
        n += 1
    out.append("</i>")
    return "".join(out), n


def clean(t):
    t = re.split(r"[（(\[【]", t or "")[0]
    t = re.sub(r"from.*$", "", t)
    return norm(t)


def resolve(title):
    res = get(DD + "/search/anime?keyword=" + urllib.parse.quote(title))
    animes = res.get("animes") or []
    if not animes:
        return None
    want = norm(title)
    best = None
    for a in animes:
        n = clean(a.get("animeTitle"))
        if not n:
            continue
        # 相似度 + 前缀加成，明确排斥“特别版/剧场版”这类衍生（除非剧名自带）
        score = difflib.SequenceMatcher(None, want, n).ratio()
        if n.startswith(want) or want.startswith(n):
            score += 0.15
        for bad in ("特别版", "剧场版", "花絮", "预告"):
            if bad in n and bad not in want:
                score -= 0.4
        # 季数要一致：剧名没写“第X季”就不要选带“第X季”的
        if ("季" in n) and ("季" not in want):
            score -= 0.25
        if best is None or score > best[0]:
            best = (score, a)
    if best is None or best[0] < 0.45:
        return None
    a = best[1]
    raw = get(DD + "/bangumi/%s" % a["animeId"])
    b = raw.get("bangumi") or raw
    eps = {}
    for e in (b.get("episodes") or []):
        try:
            no = int(str(e.get("episodeNumber", "")).strip())
        except ValueError:
            continue
        if no > 0:
            eps[no] = e.get("episodeId")
    if not eps:
        return None
    return a["animeTitle"], eps


def fetch_one(title, log):
    return _fetch_one(title, log, None)


def _fetch_one(title, log, sl=None):
    sl = sl or slug(title)
    hit = resolve(title)
    if not hit:
        log.append("%s: 上游无此剧" % title); return 0
    real, eps = hit
    log.append("%s -> 命中 %s (%d 集)" % (title, real, len(eps)))
    upd_index(title, real, sl)
    done = 0
    for no in sorted(eps)[:MAX_EP]:
        path = "xml/%s/%d.xml" % (sl, no)
        if exists(path):
            continue
        try:
            d = get(DD + "/comment/%s?withRelated=true&chConvert=0" % eps[no])
        except Exception as e:
            log.append("%s 第%d集 抓取失败 %s" % (title, no, e)); continue
        xml, n = to_xml(d.get("comments") or [])
        if n == 0:
            continue
        if done == 0 and no == sorted(eps)[0] and n < 30:
            log.append("%s: 首集仅 %d 条，疑错配 %s，放弃本剧" % (title, n, real))
            return 0
        code = put_file(path, xml, "dm: %s 第%d集 %d条" % (title, no, n))
        if code in (200, 201):
            done += 1
            log.append("%s 第%d集 %d条 已提交" % (title, no, n))
        else:
            log.append("%s 第%d集 提交失败 HTTP %s" % (title, no, code))
        time.sleep(3.0)
    return done


def upd_index(title, real, sl):
    """把「抓取用名」+「上游规范名」写进 index.json，供 spider 端匹配"""
    code, data = gh("contents/index.json")
    idx, sha = {}, None
    if code == 200 and data.get("content"):
        sha = data.get("sha")
        try:
            idx = json.loads(base64.b64decode(data["content"]).decode("utf-8", "ignore"))
        except Exception:
            idx = {}
    keys = [title, re.sub(r"[0-9０-９]+", "", re.split(r"[（(\[【]", real)[0]).strip()]
    before = dict(idx)
    for k in keys:
        if k and k not in idx:
            idx[k] = sl
    if idx == before:            # 内容没变就别再提交一次，免得刷 commit
        return 200
    body = {"message": "index: " + title, "content": base64.b64encode(
        json.dumps(idx, ensure_ascii=False, indent=1).encode()).decode(), "branch": "main"}
    if sha:
        body["sha"] = sha
    return gh("contents/index.json", "PUT", body)[0]


def ntfy_candidates(log):
    """TV 端点开详情页时把剧名发到这个频道（无需令牌），这里读最近 30 小时的"""
    out = []
    try:
        req = urllib.request.Request("https://ntfy.sh/%s/json?poll=1&since=30h" % NTFY,
                                     headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read().decode("utf-8", "ignore")
    except Exception as e:
        log.append("ntfy 读取失败 %s" % e)
        return out
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if m.get("event") != "message":
            continue
        nm = (m.get("message") or "").strip()
        if 1 < len(nm) <= 40 and nm not in out:
            out.insert(0, nm)          # ntfy 按时间正序返回，插到最前面 = 最近播的优先灌库
    if out:
        log.append("ntfy 收到 %d 部: %s" % (len(out), ", ".join(out[:6])))
    return out


def candidates(log):
    """候选剧：仓库 queue/ 目录下的文件名（有人搜就写一个） + watch.txt 里的清单"""
    out = ntfy_candidates(log)
    code, data = gh("contents/queue")
    if code == 200:
        for it in data:
            nm = urllib.parse.unquote(it["name"]).replace(".json", "")
            out.append(nm)
    code, data = gh("contents/watch.txt")
    if code == 200 and data.get("content"):
        for line in base64.b64decode(data["content"]).decode("utf-8", "ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                parts = line.split()
                hint = None
                for i, w in enumerate(parts):
                    if w == "--slug" and i + 1 < len(parts):
                        hint = parts[i + 1]
                out.append((parts[0], hint) if hint else parts[0])
    seen, res = [], []
    for x in out:
        nm = x[0] if isinstance(x, tuple) else x
        if nm not in seen:
            seen.append(nm)
            res.append(x if isinstance(x, tuple) else (x, None))
    return res


def main(event, context):
    log = []
    if not TOKEN:
        return {"ok": False, "msg": "缺 GITHUB_TOKEN"}
    cands = candidates(log)
    log.append("候选: %s" % ", ".join(c[0] for c in cands[:10]))
    total = 0
    for t, hint in cands[:MAX_DRAMA_PER_RUN]:
        n = fetch_one(t, log) if hint is None else _fetch_one(t, log, hint)
        total += n
        if n > 0:      # 只有真抓到了才清队列，失败的留着下轮重试
            gh("contents/" + urllib.parse.quote("queue/%s.json" % t), "DELETE",
               {"message": "dm: 队列完成 " + t, "branch": "main"})
    try:
        put_file("last_run.log", "\n".join(log[-400:]), "dm: 运行日志")
    except Exception:
        pass
    return {"ok": True, "committed": total, "log": log}


if __name__ == "__main__":
    import sys
    r = main({}, None)
    print(json.dumps(r, ensure_ascii=False, indent=1))
