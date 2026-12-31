# -*- coding: utf-8 -*-
"""腾讯云 SCF：抓弹幕 → 生成 XML → 提交进 GitHub 静态池仓库"""
import base64, difflib, gzip, json, os, re, sys, time, importlib, hashlib, urllib.parse, urllib.request, urllib.error

DD = "https://dandan.wenjian.de/wenjian/api/v2"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"
SIZE = 26
# ---- 开场提示：参数全部来自同目录 hint.conf，改配置 + 跑 apply_hint.py 即全库生效 ----
HINT_DEFAULT = dict(ver="6", mode=1, count=5, groups=1, gap=1.20, step=0.20, size=36, start=0.60,
                    text="萌心预警：共 %d 条弹幕正在向你飞奔而来",
                    color="palette", silent=6.1)  # 定稿：单批5条并排滚动、滚一轮、留空档再上正文


def _load_hint():
    cfg = dict(HINT_DEFAULT)
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hint.conf")
    if os.path.exists(p):
        for ln in open(p, encoding="utf-8"):
            ln = ln.split("#", 1)[0].strip()
            if "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            k = k.strip()
            if k in cfg and v.strip():
                cfg[k] = v.strip()
    for k in ("mode", "count", "groups", "size"):
        cfg[k] = int(cfg[k])
    for k in ("gap", "step", "start", "silent"):
        cfg[k] = float(cfg[k])
    return cfg


HINT = _load_hint()
HINT_SIZE = HINT["size"]
HINT_END = HINT["silent"]


def hint_color_at(g, i):
    """第 g 组第 i 条的颜色"""
    if HINT["color"] == "white":
        return WHITE_INT
    if HINT["color"] == "pick":
        return pick(HINT["text"], HINT["start"] + g * HINT["gap"] + i * HINT["step"])
    return PALETTE_INT[((g * HINT["count"] + i) * 7) % len(PALETTE_INT)]


def hint_sig():
    """当前提示样式的特征：p 串 + 文案指纹，两者都命中才算已是新版（避免重复重写）
    文案里不再放版本号，指纹取文案里 %d 之前的那段固定文字（如“萌心预警：共”）"""
    p = ('"%.2f,%d,%d,%d,0,0,0,0"' % (HINT["start"], HINT["mode"], HINT["size"], hint_color_at(0, 0))).encode()
    txt = HINT["text"]
    v = (txt.split("%")[0].strip() or txt).encode()
    return p, v


def hint_total():
    return HINT["groups"] * HINT["count"]

WHITE = (255, 255, 255)      # #DCDCDC 近白（电影天堂的白不是纯白）
PALETTE = [
    (203, 131, 131),   # 砖红  #CB8383（原有提亮）
    (179, 123, 123),   # 暗红  #B37B7B（原有提亮）
    (179, 211, 163),   # 浅绿  #B3D3A3（原有提亮）
    (211, 187, 139),   # 米黄  #D3BB8B（原有提亮）
    (211, 211, 211),   # 浅灰  #D3D3D3（原有提亮）
    (211, 171, 163),   # 浅粉  #D3ABA3（原有提亮）
    (171, 155, 203),   # 淡紫  #AB9BCB（原有提亮）
    (171, 203, 211),   # 淡青  #ABCBD3（原有提亮）
    (147, 179, 187),   # 蓝灰  #93B3BB（原有提亮）
    (225, 186, 137),   # 浅橙  #E1BA89（新增）
    (175, 208, 232),   # 天蓝  #AFD0E8（新增）
    (185, 224, 211),   # 薄荷  #B9E0D3（新增）
    (224, 175, 192),   # 玫粉  #E0AFC0（新增）
    (165, 210, 205),   # 亮青  #A5D2CD（新增）
    (205, 186, 224),   # 藕荷  #CDBADE（新增）
]
WEIGHTS = [30, 6, 18, 12, 4, 11, 9, 8, 2, 14, 9, 7, 9, 6, 5]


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
    if h % 100 < 45:          # 45% 走白色：彩色每条都不一样，电视上边缘最闪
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


def norm(s):
    return re.sub(r"[\s:：·・\-—_()（）\[\]【】,.，。!！?？'\"“”‘’]", "", s or "").lower()


def slug(name):
    return hashlib.md5(norm(name).encode("utf-8")).hexdigest()[:10]


class RateLimited(Exception):
    pass


COOL_UNTIL = 0.0        # 源站 429 后全局冷却到这个时刻，期间不再发请求（越撞越狠）
HITS = 0                # 本轮连续 429 次数：冷却 60/90/120/150 秒，成功一次即归零（实测源 40 秒就恢复）


def get(url, timeout=25, tries=2):
    global COOL_UNTIL, HITS
    if time.time() < COOL_UNTIL:
        raise RateLimited("源冷却中")
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                HITS = 0
                return json.loads(r.read().decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429:
                HITS += 1
                wait = min(60 + 30 * min(HITS - 1, 3), 180)   # 实测恢复约 40 秒，60 秒起、最多 3 分钟
                COOL_UNTIL = max(COOL_UNTIL, time.time() + wait)
                raise RateLimited("429 限流，冷却 %d 秒" % wait)
            time.sleep(2)
        except Exception as e:
            last = e; time.sleep(1)
    raise last


_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u2B00-\u2BFF\u3030\u303D]")


def to_xml(cmts):
    """生成弹幕 XML。电视端抗抖动四件事：
    1) 字号 26（32 太大，滚动每帧只走 1~2 像素，整像素对齐会让字边缘来回跳）；
    2) 时间轴按 1/8 秒切槽、一槽一条 → 每秒最多 8 条，超出的顺延但最多顺延 1.5 秒，再超丢弃；
    3) 同秒重复文本合并、超 60 字长弹幕剔除（长条滚动行程最长，最占渲染）；
    4) 时间戳为 0 的一批只保留前 120 条、按 0.15 秒摊开，避免一开场炸屏。
    """
    rows = []
    for c in cmts:
        p = (c.get("p") or "").split(",")
        if len(p) < 3:
            continue
        try:
            t = float(p[0]); mode = int(p[1]); color = int(p[2])
        except ValueError:
            continue
        txt = (c.get("m") or "").strip()
        txt = _EMOJI.sub("", txt).strip()
        if not txt or len(txt) > 60:
            continue
        # 顶部/底部固定弹幕在电视上停 4 秒不动、叠成一坨还挡字幕，统一转滚动
        mode = 1
        rows.append((t, mode, color, txt))
    # 防呆：源平台若把弹幕时间写成毫秒（×1000，如腾讯 time_offset），时间轴会整体被拉到几万秒后，
    # 客户端表现就是「只有开场提示、后面一片空白」。这里按中位时间判定，整体还原成秒再排。
    if len(rows) > 20:
        _ts = sorted(r[0] for r in rows)
        _med = _ts[len(_ts) // 2]
        if _med > 10800:
            rows = [(r[0] / 1000.0, r[1], r[2], r[3]) for r in rows]
            print('!! 弹幕时间戳疑似毫秒（中位 %.0f 秒），已整体 /1000 还原' % _med, flush=True)
    rows.sort(key=lambda r: r[0])
    # 同秒同文本只留一条：源站刷屏重复很多，重叠在一起看着就是“字在抖”
    _seen, uniq = set(), []
    for r in rows:
        k = (int(r[0]), r[3])
        if k in _seen:
            continue
        _seen.add(k); uniq.append(r)
    rows = uniq
    if MAX_CMT > 0 and len(rows) > MAX_CMT:
        step = len(rows) / float(MAX_CMT)
        rows = [rows[int(i * step)] for i in range(MAX_CMT)]
    out = ['<?xml version="1.0" encoding="UTF-8"?><i><chatserver>chat.bilibili.com</chatserver>'
           '<chatid>1</chatid><mission>0</mission><maxlimit>%d</maxlimit><state>0</state>'
           '<real_name>0</real_name><source>k-v</source>' % MAX_CMT]
    slot = (1.0 / DENS) if DENS > 0 else 0.0
    max_push = int(1.5 / slot) if slot else 0
    used = {}
    uh = {}                  # 片头独立槽位表
    zero_i = 0
    n = 0
    body = []                # (t2, 行)：0 秒那批会被摊到 2~20 秒，必须最后统一按时间排，避免时间轴倒挂
    for t, mode, color, txt in rows:
        t2 = t
        if t2 < 0.3:
            if zero_i >= 120:
                continue
            t2 = HINT_END + zero_i * 0.15   # 开头只留提示，正文从 HINT_END 之后开始
            zero_i += 1
        elif t2 < HINT_END:
            continue
        if slot:
            if t2 < 30:                 # 片头打卡段最密，单独压到每秒 3 条
                s2 = 1.0 / 3
                i = int(t2 / s2)
                stop = i + int(1.5 / s2)
                while uh.get(i) and i < stop:
                    i += 1
                if uh.get(i):
                    continue
                uh[i] = 1
                t2 = i * s2 + s2 * 0.5
            else:
                i = int(t2 / slot)
                stop = i + max_push
                while used.get(i) and i < stop:
                    i += 1
                if used.get(i):
                    continue
                used[i] = 1
                t2 = i * slot + slot * 0.5
        txt2 = txt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        body.append((t2, '<d p="%.2f,%d,%d,%d,0,0,0,0">%s</d>' % (t2, mode, SIZE, pick(txt2, t2), txt2)))
        n += 1
    # 开场萌提示：同一句话连发 5 条 × 4 组（每半秒补一组）。
    # 固定弹幕每批只挂三四秒，靠连续刷新让这句话整段挂到六秒左右，看得清。
    # mode=5 顶部固定（水平天然居中）+ 常规位置，颜色复用 pick() 与正文同一套调色板。
    if n > 0:
        hx = HINT["text"].replace("{ver}", str(HINT["ver"])).replace("%d", str(n))
        for g in range(HINT["groups"]):
            for i in range(HINT["count"]):
                ht = HINT["start"] + g * HINT["gap"] + i * HINT["step"]
                col = hint_color_at(g, i)
                body.append((ht, '<d p="%.2f,%d,%d,%d,0,0,0,0">%s</d>' % (ht, HINT["mode"], HINT_SIZE, col, hx)))
    body.sort(key=lambda z: z[0])
    out.extend([b for _, b in body])
    out.append("</i>")
    return "".join(out), n


def clean(t):
    t = re.split(r"[（(\[【]", t or "")[0]
    t = re.sub(r"from.*$", "", t)
    return norm(t)


def _year_of(a):
    sd = str(a.get("startDate") or "")
    m = re.match(r"(\d{4})", sd)
    return int(m.group(1)) if m else 0


def _eps_of(a):
    """取某条源候选的集号->episodeId 映射（先导/预告/花絮不进正片编号）"""
    raw = get(DD + "/bangumi/%s" % a["animeId"])
    b = raw.get("bangumi") or raw
    eps = {}
    for e in (b.get("episodes") or []):
        ttl = str(e.get("episodeTitle") or "")
        if any(bad in ttl for bad in ("先导", "预告", "花絮", "片花", "彩蛋")):
            continue
        no = 0
        mm = re.search(r"第\s*(\d+)\s*集", ttl)
        if mm:
            no = int(mm.group(1))
        if no <= 0:
            try:
                no = int(str(e.get("episodeNumber", "")).strip())
            except ValueError:
                continue
        if no > 0:
            eps[no] = e.get("episodeId")
    return eps


def resolve(title, year="", eps=0, probe=0, log=None):
    """按名字模糊匹配源条目。同名多候选时**不硬过滤**：默认取评分第一，
       若给了 probe（用户正在看的集号）且第一候选抓不到真弹幕，就按分数顺序试下一个候选，
       用“真的能抓到数据”来选。全部抓不到时仍退回第一名，不因为严格而丢剧。"""
    res = get(DD + "/search/anime?keyword=" + urllib.parse.quote(title))
    animes = res.get("animes") or []
    if not animes:
        return None
    want = norm(title)
    scored = []
    for a in animes:
        n = clean(a.get("animeTitle"))
        if not n:
            continue
        score = difflib.SequenceMatcher(None, want, n).ratio()
        if n.startswith(want) or want.startswith(n):
            score += 0.15
        for bad in ("特别版", "剧场版", "花絮", "预告"):
            if bad in n and bad not in want:
                score -= 0.4
        if ("季" in n) and ("季" not in want):
            score -= 0.25
        try:
            wy = int(str(year).strip()[:4]) if str(year).strip() else 0
        except ValueError:
            wy = 0
        if wy:
            cy = _year_of(a)
            if cy:
                d = abs(cy - wy)
                score += {0: 0.30, 1: 0.12, 2: 0.0}.get(d, -0.18)
        try:
            want_eps = int(eps)
        except (TypeError, ValueError):
            want_eps = 0
        ec = a.get("episodeCount")
        if want_eps and isinstance(ec, (int, float)) and ec > 0:
            dd = abs(int(ec) - want_eps)
            if dd <= 2:
                score += 0.25
            elif dd <= 8:
                score += 0.10
            elif dd > max(10, int(want_eps * 0.25)):
                score -= 0.20
        scored.append((score, a))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if scored[0][0] < 0.45:
        return None
    cands = [a for sc, a in scored[:3] if sc >= 0.45]
    pick = cands[0]
    try:
        pno = int(str(probe).strip())
    except (TypeError, ValueError):
        pno = 0
    if pno > 0 and len(cands) > 1:
        for a in cands:
            try:
                ep = _eps_of(a)
            except Exception:
                continue
            eid = ep.get(pno) if pno in ep else (ep.get(min(ep)) if ep else None)
            if not eid:
                continue
            try:
                cdd = get(DD + "/comment/%s?withRelated=true&chConvert=0" % eid)
                _cx, cn = to_xml(cdd.get("comments") or [])
            except Exception:
                continue
            if cn >= 30:
                if a is not pick and log is not None:
                    log.append("选源：%s 按名字第一候选无弹幕，改用“%s”（第%d集 %d 条）"
                               % (title, clean(a.get("animeTitle")), pno, cn))
                pick = a
                break
    eps_map = _eps_of(pick)
    if not eps_map:
        return None
    return pick["animeTitle"], eps_map



# ---------------- 配置 ----------------
REPO = os.environ.get("DM_REPO", "lf188dns/dytv")      # 01 号仓（索引、日志、状态都放这）
OWNER = REPO.split("/")[0]
REPO_NAME = REPO.split("/")[1]
TOKEN = os.environ.get("GITHUB_TOKEN", "") or os.environ.get("DM_PAT", "").strip()  # Actions 自带；本机跑用 DM_PAT 兜底
PAT_ENV = os.environ.get("DM_PAT", "").strip()        # 读写分仓 / 建新仓 / 自续跑 必须
LIMIT_MB = int(os.environ.get("DM_LIMIT_MB", "700"))   # 单仓软上限，满了自动开下一个仓
MAX_CMT = int(os.environ.get("DM_MAX_CMT", "6000"))
MAX_EP = int(os.environ.get("DM_MAX_EP", "0"))         # 0 = 整部剧全部集
SKIP_ANIME = os.environ.get("DM_SKIP_ANIME", "1") == "1"  # 1 = 动漫不主动批量跑，只等人上报
DENS = int(os.environ.get("DM_DENS", "8"))              # 每秒最多上屏几条；0=不限（全保留，只摊开0秒）
WATCH = os.environ.get("DM_WATCH", "0") == "1"          # 1 = 常驻守望（有上报立刻灌）
RUN_HOURS = float(os.environ.get("DM_RUN_HOURS", "5.8"))
REFRESH_MIN_H = float(os.environ.get("DM_REFRESH_MIN", "48"))   # 收录满 48 小时才做增量刷新
REFRESH_MAX = int(os.environ.get("DM_REFRESH_MAX", "6"))        # 每轮最多刷新几部
REFRESHED = []                                                  # 本轮已刷过的剧
MIN_WRITE = int(os.environ.get("DM_MIN_KB", "50")) * 1024        # 生成内容小于这个就不写仓库（防空壳）
AUDIT_BAD = 2048                                                 # 巡检：文件小于 2KB 视为空壳要修
AUDIT_MAX = int(os.environ.get("DM_AUDIT_MAX", "200"))            # 每轮巡检最多修几集
POLL = int(os.environ.get("DM_POLL", "45"))            # 空闲时轮询频道的间隔（秒）
NTFY = os.environ.get("DM_NTFY", "dytv-q-8f3a2c")
EST_EP_BYTES = 780 * 1024                              # 裸 xml 每集约 0.76MB，留点余量


def api(url, method="GET", data=None, tok=None):
    t = tok or TOKEN
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": "Bearer " + t, "Accept": "application/vnd.github+json",
        "User-Agent": "dm-cron", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            b = r.read()
            return r.status, (json.loads(b) if b else {})
    except urllib.error.HTTPError as e:
        return e.code, {}
    except Exception:
        return 0, {}


def full(repo):
    """仓库名补全成 owner/repo（state 里存的是 dytv / dytv-02 这种短名）"""
    return repo if "/" in (repo or "") else "%s/%s" % (OWNER, repo)


_PAT = {"v": PAT_ENV, "t": 0.0}


def pat():
    """跨仓读写用的 token。来源优先级：
       ① DM_PAT 环境变量（Actions Secret，推荐）
       ② 私有仓 tools/pat.txt（没有 Secrets 权限时的兜底，明文仅本仓可读）
       空字符串 = 没有可用 PAT，此时写分仓必然 403（会被上游拦截，不会产生“假索引”）"""
    if _PAT["v"]:
        return _PAT["v"]
    if _PAT["t"] and time.time() - _PAT["t"] < 600:
        return ""
    _PAT["t"] = time.time()
    for f in ("tools/pat.b64", "tools/pat.txt"):
        c, d = api("https://api.github.com/repos/%s/contents/%s" % (REPO, f))
        if c != 200 or not d.get("content"):
            continue
        txt = base64.b64decode(d["content"]).decode("utf-8", "ignore").strip()
        if f.endswith(".b64"):
            try:
                txt = base64.b64decode(txt + "=" * (-len(txt) % 4)).decode("utf-8", "ignore").strip()
            except Exception:
                continue
        if txt:
            _PAT["v"] = txt
            return txt
    return ""


def gh(repo, path, method="GET", data=None):
    r = full(repo)
    tok = None
    # Actions 内置 GITHUB_TOKEN 只对本仓有写权限；读写分仓（dytv-02…）必须走 pat()
    if r != REPO and pat():
        tok = pat()
    return api("https://api.github.com/repos/%s/%s" % (r, path.lstrip("/")), method, data, tok)


def read_json_file(path, default=None):
    code, d = gh(REPO, "contents/" + urllib.parse.quote(path))
    if code != 200 or not d.get("content"):
        return default, None
    try:
        return json.loads(base64.b64decode(d["content"]).decode("utf-8", "ignore")), d.get("sha")
    except Exception:
        return default, d.get("sha")


def write_json_file(path, obj, msg, sha=None):
    body = {"message": msg, "branch": "main",
            "content": base64.b64encode(json.dumps(obj, ensure_ascii=False, indent=1).encode()).decode()}
    if sha:
        body["sha"] = sha
    return gh(REPO, "contents/" + urllib.parse.quote(path), "PUT", body)[0]




COLD = set()            # 冷门名单：欧美剧 / 日韩剧（电影与华语剧不算）
_COLD_AT = 0.0
COLD_MAX = int(os.environ.get("DM_COLD_MAX", "3"))   # 每轮最多跑几部冷门剧
REPORTED = set()        # 本轮已识别为“有人上报”的剧名，避免重复打 API


def load_coldlist():
    """拉 coldlist.txt（欧美剧/日韩剧）。冷门剧直连无源就不再进聚合，把配额让给国产热门剧。"""
    global COLD, _COLD_AT
    if COLD and time.time() - _COLD_AT < 3600:
        return COLD
    try:
        code, data = gh(REPO, "contents/coldlist.txt")
        if code == 200 and data.get("content"):
            txt = base64.b64decode(data["content"]).decode("utf-8", "ignore")
            COLD = set(x.strip() for x in txt.splitlines()
                       if x.strip() and not x.strip().startswith("#"))
            _COLD_AT = time.time()
    except Exception:
        pass
    return COLD


def is_cold(title):
    return title in load_coldlist()


def is_reported(title):
    """这部是不是有人上报过（queue/ 里有同名工单）。上报的动漫照抓，没上报的动漫跳过。"""
    if title in REPORTED:
        return True
    try:
        code, _ = gh(REPO, "contents/" + urllib.parse.quote("queue/%s.json" % title))
        return code == 200
    except Exception:
        return False


def _anime_skip(title, best, log):
    """动漫类（动漫/动画）默认不主动跑，避免把池子容量耗在没人看的番上。"""
    if not SKIP_ANIME:
        return False
    ty = (best.get("type") or "") + " " + (best.get("title") or "")
    if ("动漫" in ty) or ("动画" in ty) or ("番剧" in ty):
        if is_reported(title):
            log.append("%s: 动漫但有人上报，照抓" % title)
            return False
        log.append("%s: 是动漫（%s），按设置不主动跑，等上报" % (title, best.get("title")))
        return True
    return False


# ---------------- 抓取器自愈加载 ----------------
# 起班时四个抓取器是一起 curl 下来的，任何一个没落盘，那个平台就会整班缺席，
# 而日志里只有一句“模块不可用”，很难发现。这里改成：用到时才取，本地没有就当场下载
# （raw 主链路 → jsDelivr 备用），下完直接 import。一个平台取不到只影响它自己，其余照常轮询。
_MOD_CACHE = {}
_MOD_URLS = ("https://raw.githubusercontent.com/lf188dns/dytv/main/tools/%s.py",
             "https://cdn.jsdelivr.net/gh/lf188dns/dytv@main/tools/%s.py")


def load_mod(name):
    """取一个抓取器模块：先 import 本地 → 失败就地下载并 import → 都不行返回 None。"""
    if name in _MOD_CACHE:
        return _MOD_CACHE[name]
    d = os.path.dirname(os.path.abspath(__file__))
    if d not in sys.path:
        sys.path.insert(0, d)
    try:
        m = importlib.import_module(name)
        _MOD_CACHE[name] = m
        return m
    except Exception:
        pass
    for tpl in _MOD_URLS:
        try:
            src = urllib.request.urlopen(tpl % name, timeout=40).read()
            if len(src) < 500:          # 空壳/错误页，不落盘
                continue
            with open(os.path.join(d, name + ".py"), "wb") as f:
                f.write(src)
            importlib.invalidate_caches()
            m = importlib.import_module(name)
            _MOD_CACHE[name] = m
            return m
        except Exception:
            continue
    return None


# ---------------- 分仓（序号 + 自动新建） ----------------
STATE_PATH = "repos.json"


def load_state():
    st, sha = read_json_file(STATE_PATH, None)
    if not st or "active" not in st:
        st = {"active": REPO_NAME, "seq": 1, "used": 0, "limit_mb": LIMIT_MB,
              "repos": [{"no": 1, "name": REPO_NAME, "used": 0, "note": "第 01 号仓（勿删）"}]}
    st["limit_mb"] = LIMIT_MB
    # 顶层 used 必须以 active 仓的记录为准：两边一旦脱节（例如被并发写覆盖），
    # 会永远判“还有空间”而永不切仓，最后撞仓库上限才炸。每次加载都强制对齐。
    _n = st.get("active", REPO_NAME)
    for _it in st.get("repos", []):
        if _it.get("name") == _n:
            st["used"] = int(_it.get("used", 0))
            break
    return st, sha


def save_state(st, sha, msg="chore: 更新分仓状态"):
    if not sha:
        st2, s2 = read_json_file(STATE_PATH, None)
        sha = s2
    code = write_json_file(STATE_PATH, st, msg, sha)
    return code


def rotate(st, log):
    """当前仓装不下了：切到下一个带序号仓 dytv-02、dytv-03…
    预建的先用；探测到 404 就【自动建仓】（POST /user/repos），仓号可以一直往后长。
    跨仓写必须靠 DM_PAT（Actions 内置 token 只限本仓），否则写别仓一律 403。
    全部失败时只在日志里告警，绝不中断整轮任务。"""
    cur = int(st.get("seq", 1))
    if not pat():
        log.append("!! 没有跨仓写权限（DM_PAT 未配），先不切仓，继续写 %s；配好权限后自动恢复"
                   % st.get("active"))
        return st
    base = REPO_NAME if "-" not in REPO_NAME else REPO_NAME.split("-")[0]
    _ok = False
    for n in range(cur + 1, cur + 101):
        name = "%s-%02d" % (base, n)
        code, _ = api("https://api.github.com/repos/%s/%s" % (OWNER, name), tok=(pat() or TOKEN))
        if code == 200:
            st["seq"] = n
            st["active"] = name
            st["used"] = 0
            st.setdefault("repos", []).append({"no": n, "name": name, "used": 0,
                                              "note": "第 %02d 号仓（勿删）" % n})
            log.append("++ 已切到第 %02d 号仓 %s（请勿删除）" % (n, name))
            return st
        if code == 404:
            c2, d2 = api("https://api.github.com/user/repos", "POST",
                         {"name": name, "private": False, "auto_init": False,
                          "description": "弹幕静态池 第 %02d 号仓（勿删）" % n},
                         tok=(pat() or TOKEN))
            if c2 in (200, 201):
                time.sleep(2)
                st["seq"] = n
                st["active"] = name
                st["used"] = 0
                st.setdefault("repos", []).append({"no": n, "name": name, "used": 0,
                                                  "note": "第 %02d 号仓（自动建，勿删）" % n})
                log.append("++ 自动建仓并切入第 %02d 号仓 %s（勿删）" % (n, name))
                return st
            log.append("!! 建仓 %s 失败 HTTP %s %s，试下一个" % (name, c2, (d2.get("message") or "")[:40]))
            continue
        log.append("!! 探测 %s 失败 HTTP %s，找下一个" % (name, code))
    log.append("!! 第 %02d 号起 100 个仓位都试过了，继续写入 %s（容量告急需查建仓权限）"
               % (cur + 1, st.get("active")))
    st["exhausted"] = True
    return st


def cur_used(st):
    """当前 active 仓的已用量（以 repos[] 里的记录为准，顶层 used 只作兜底）"""
    _n = st.get("active", REPO_NAME)
    for _it in st.get("repos", []):
        if _it.get("name") == _n:
            return int(_it.get("used", 0))
    return int(st.get("used", 0))


def ensure_room(st, log, need, sl=None):
    if st.get("exhausted"):
        return st
    # 已经在某个仓里的剧，必须继续写那个仓：索引只记一个 repo，
    # 一旦后半部落到新仓，客户端就只看到前半部（宝珠就被这样拆成过两仓）。
    if sl:
        try:
            idx, _ = read_json_file("index.json", {})
            for k, v in (idx or {}).items():
                raw = str(v)
                if raw.split("@")[0] == sl:
                    # 老索引条目不带 @repo，默认就是 01 号仓
                    r = raw.split("@")[1] if "@" in raw else REPO_NAME
                    if r and r != st.get("active"):
                        st = dict(st)
                        log.append("%s: 沿用原仓 %s（原 active=%s，不拆剧）"
                                   % (sl, r, st.get("active")))
                        st["active"] = r
                        st["used"] = next((int(it.get("used") or 0)
                                           for it in (st.get("repos") or [])
                                           if it.get("name") == r), 0)
                    return st
        except Exception:
            pass
    if cur_used(st) + need <= LIMIT_MB * 1024 * 1024:
        return st
    st = rotate(st, log)
    return st


# ---------------- 仓库读写 ----------------
def has_ep(repo, sl, no):
    for ext in (".xml.gz", ".xml"):
        code, _ = gh(full(repo), "contents/" + urllib.parse.quote("xml/%s/%d%s" % (sl, no, ext)))
        if code == 200:
            return True
    return False


def put_gz(repo, path, raw, msg):
    body = {"message": msg, "branch": "main", "content": base64.b64encode(raw).decode()}
    code = gh(full(repo), "contents/" + urllib.parse.quote(path), "PUT", body)[0]
    # 422=已存在缺 sha；409=并发/冲突（宝珠第2集就是 409 一直没补上）→ 都带 sha 再试一次
    if code in (409, 422, 500, 502, 503):
        c2, d2 = gh(full(repo), "contents/" + urllib.parse.quote(path))
        if c2 == 200 and isinstance(d2, dict) and d2.get("sha"):
            body["sha"] = d2["sha"]
            time.sleep(1.0)
            code = gh(full(repo), "contents/" + urllib.parse.quote(path), "PUT", body)[0]
    return code


def put_file(path, content, msg):
    body = {"message": msg, "branch": "main",
            "content": base64.b64encode(content.encode("utf-8")).decode()}
    code, d = gh(REPO, "contents/" + urllib.parse.quote(path))
    if code == 200 and d.get("sha"):
        body["sha"] = d["sha"]
    return gh(REPO, "contents/" + urllib.parse.quote(path), "PUT", body)[0]


# ---------------- 索引 ----------------
def upd_index(title, real, sl, repo, year=""):
    idx, sha = read_json_file("index.json", {})
    if not isinstance(idx, dict):
        idx = {}
    val = sl if repo == REPO_NAME else "%s@%s" % (sl, repo)
    before = dict(idx)
    keys = [re.sub(r"[0-9０-９]+", "", re.split(r"[（(\[【]", real)[0]).strip()]
    y = str(year or "").strip()
    if y and re.match(r"^\d{4}", y):
        keys.insert(0, "%s#%s" % (title.strip(), y[:4]))   # 同名不同版：按 剧名#年份 分开记
    for k in keys:
        if not k:
            continue
        if k in idx:
            # 旧条目指向分仓（xxx@dytv-0N）但那个仓其实没数据：本次数据已真实落地，就地纠正指向
            if "@" in str(idx[k]) and idx[k] != val:
                idx[k] = val
        else:
            idx[k] = val
    t2 = title.strip()
    if t2 and not y:
        if t2 not in idx:
            idx[t2] = val
        elif "@" in str(idx[t2]) and idx[t2] != val:
            idx[t2] = val
    if idx == before:
        return 200
    return write_json_file("index.json", idx, "index: " + title, sha)


# ---------------- 抓一部剧（整部，压缩存） ----------------
def drama_uses_gz(repo, sl):
    """实测结论：.gz 在 OK影视 端读不出来（2026-12-28 手机端空枪实测无弹幕）。
    因此一律存裸 .xml，播放器直连读取；压缩版只作历史遗留，不再新写。"""
    return False



# ---------------- 优酷直连兜底（弹弹play 无数据时） ----------------
def fetch_one_youku(title, log, sl=None, year=""):
    """优酷弹幕直连：匿名 token + 按分钟签名 POST，不需要登录 cookie。
    实测 2026-12-30：一集 1.6~1.8 万条，约 20 秒/集；写裸 .xml（客户端不认 .gz）。"""
    YK = load_mod("yk_fetch")
    if not YK:
        log.append("%s: 优酷抓取器取不到（本地无、下载失败），跳过该源" % title)
        return 0, False
    try:
        cands = YK.search(title)
    except Exception as e:
        log.append("%s: 优酷搜索失败 %s" % (title, e))
        return 0, False
    y4 = str(year or "")[:4]
    best = YK.pick(title, cands, int(y4) if y4.isdigit() else None)
    if best and _anime_skip(title, best, log):
        return 0, False
    if not best:
        log.append("%s: 优酷也无此剧" % title)
        return 0, False
    eps = YK.episodes(best["showId"])
    if not eps:
        log.append("%s: 优酷分集为空" % title)
        return 0, False
    if MAX_EP > 0:
        eps = eps[:MAX_EP]
    log.append("%s: 优酷命中 %s（%d 集）" % (title, best["title"], len(eps)))
    st, sha = load_state()
    st = ensure_room(st, log, len(eps) * EST_EP_BYTES, sl=sl)
    repo = st["active"]
    if not sl:
        sl = slug(title)
    have = list_dir(repo, sl)
    done = 0
    zero_run = 0
    for stage, vid in eps:
        if have.get(stage):
            continue
        try:
            rows = YK.danmu_one(vid)
        except Exception as e:
            log.append("%s 优酷第%d集失败 %s" % (title, stage, e))
            continue
        if not rows:
            zero_run += 1
            if done == 0 and zero_run >= 3:
                log.append("%s: 优酷连续 %d 集无弹幕，放弃本剧" % (title, zero_run))
                break
            continue
        if done == 0 and len(rows) < 30:
            # 首集只有零星几条 = 这源是挂名条目（优酷的宝珠就是全剧 1 条），别当有数据写进仓
            log.append("%s: 首集仅 %d 条，判该源无内容，换下一个源" % (title, len(rows)))
            break
        zero_run = 0
        cmts = [{"p": "%.2f,1,16777215" % t, "m": c} for t, c, u in rows]
        xml, n = to_xml(cmts)
        if n == 0:
            continue
        raw = xml.encode("utf-8")
        code = put_gz(repo, "xml/%s/%d.xml" % (sl, stage), raw, "dm(yk): %s 第%d集 %d条" % (title, stage, n))
        if code in (200, 201):
            done += 1
            st["used"] = int(st.get("used", 0)) + len(raw)
            for it in st.get("repos", []):
                if it.get("name") == repo:
                    it["used"] = int(it.get("used", 0)) + len(raw)
            log.append("%s 优酷第%d集 %d条 %.0fKB 已存 %s" % (title, stage, n, len(raw) / 1024.0, repo))
        else:
            log.append("%s 优酷第%d集 提交失败 HTTP %s" % (title, stage, code))
        time.sleep(0.4)
    if done > 0 and has_ep(repo, sl, eps[0][0]):
        upd_index(title, best["title"], sl, repo, year)
    save_state(st, sha, "dm: 优酷补 %d 集" % done)
    if done > 0:
        try:
            meta, msha = load_meta()
            meta[(title + "#" + y4) if y4 else title] = {"slug": sl, "repo": repo, "ts": time.time(), "year": y4}
            save_meta(meta, msha, "meta: 已收录(优酷) " + title)
        except Exception:
            pass
    return done, (done > 0)



# ---------------- 芒果TV直连兜底 ----------------
def fetch_one_mango(title, log, sl=None, year=""):
    """芒果TV直连：aphone搜索 -> showlist分集 -> getctlbarrage取CDN -> 按分钟片拉。
    实测 2026-12-30：宝珠第1集 5346 条，约 17 秒/集。"""
    MG = load_mod("mg_fetch")
    if not MG:
        log.append("%s: 芒果抓取器取不到（本地无、下载失败），跳过该源" % title)
        return 0, False
    try:
        cands = MG.search(title)
    except Exception as e:
        log.append("%s: 芒果搜索失败 %s" % (title, e))
        return 0, False
    y4 = str(year or "")[:4]
    best = MG.pick(title, cands, int(y4) if y4.isdigit() else None)
    if best and _anime_skip(title, best, log):
        return 0, False
    if not best:
        log.append("%s: 芒果也无此剧" % title)
        return 0, False
    eps = MG.episodes(best["cid"])
    if not eps:
        log.append("%s: 芒果分集为空" % title)
        return 0, False
    if MAX_EP > 0:
        eps = eps[:MAX_EP]
    log.append("%s: 芒果命中 %s（%d 集）" % (title, best["title"], len(eps)))
    st, sha = load_state()
    st = ensure_room(st, log, len(eps) * EST_EP_BYTES, sl=sl)
    repo = st["active"]
    if not sl:
        sl = slug(title)
    have = list_dir(repo, sl)
    done = 0
    zero_run = 0
    for stage, vid in eps:
        if have.get(stage):
            continue
        try:
            rows = MG.danmu_one(best["cid"], vid)
        except Exception as e:
            log.append("%s 芒果第%d集失败 %s" % (title, stage, e))
            continue
        if not rows:
            zero_run += 1
            if done == 0 and zero_run >= 3:
                log.append("%s: 芒果连续 %d 集无弹幕，放弃" % (title, zero_run))
                break
            continue
        if done == 0 and len(rows) < 30:
            # 首集只有零星几条 = 这源是挂名条目（优酷的宝珠就是全剧 1 条），别当有数据写进仓
            log.append("%s: 首集仅 %d 条，判该源无内容，换下一个源" % (title, len(rows)))
            break
        zero_run = 0
        cmts = [{"p": "%.2f,1,16777215" % t, "m": c} for t, c, u in rows]
        xml, n = to_xml(cmts)
        if n == 0:
            continue
        raw = xml.encode("utf-8")
        code = put_gz(repo, "xml/%s/%d.xml" % (sl, stage), raw, "dm(iq): %s 第%d集 %d条" % (title, stage, n))
        if code in (200, 201):
            done += 1
            st["used"] = int(st.get("used", 0)) + len(raw)
            for it in st.get("repos", []):
                if it.get("name") == repo:
                    it["used"] = int(it.get("used", 0)) + len(raw)
            log.append("%s 芒果第%d集 %d条 %.0fKB 已存 %s" % (title, stage, n, len(raw) / 1024.0, repo))
        else:
            log.append("%s 芒果第%d集 提交失败 HTTP %s" % (title, stage, code))
        time.sleep(0.3)
    if done > 0 and has_ep(repo, sl, eps[0][0]):
        upd_index(title, best["title"], sl, repo, year)
    save_state(st, sha, "dm: 芒果补 %d 集" % done)
    if done > 0:
        try:
            meta, msha = load_meta()
            meta[(title + "#" + y4) if y4 else title] = {"slug": sl, "repo": repo, "ts": time.time(), "year": y4}
            save_meta(meta, msha, "meta: 已收录(芒果) " + title)
        except Exception:
            pass
    return done, (done > 0)


def fetch_one_tencent(title, log, sl=None, year=""):
    """腾讯视频直连：搜索只留 playSites 含 qq 的自有版权（sdp 开头是聚合跳转页，没分集）。
    barrage/base 给分片索引，逐片 GET；实测 2026-12-30 繁花第1集 52063 条，约 58 秒/集。"""
    TX = load_mod("tx_fetch")
    if not TX:
        log.append("%s: 腾讯抓取器取不到（本地无、下载失败），跳过该源" % title)
        return 0, False
    try:
        cands = TX.search(title)
    except Exception as e:
        log.append("%s: 腾讯搜索失败 %s" % (title, e))
        return 0, False
    y4 = str(year or "")[:4]
    best = TX.pick(title, cands, int(y4) if y4.isdigit() else None)
    if best and _anime_skip(title, best, log):
        return 0, False
    if not best:
        log.append("%s: 腾讯也无此剧" % title)
        return 0, False
    eps = TX.episodes(best["cid"])
    if not eps:
        log.append("%s: 腾讯分集为空" % title)
        return 0, False
    if MAX_EP > 0:
        eps = eps[:MAX_EP]
    log.append("%s: 腾讯命中 %s（%d 集）" % (title, best["title"], len(eps)))
    st, sha = load_state()
    st = ensure_room(st, log, len(eps) * EST_EP_BYTES, sl=sl)
    repo = st["active"]
    if not sl:
        sl = slug(title)
    have = list_dir(repo, sl)
    done = 0
    zero_run = 0
    for stage, vid in eps:
        if have.get(stage):
            continue
        try:
            rows = TX.danmu_one(vid)
        except Exception as e:
            log.append("%s 腾讯第%d集失败 %s" % (title, stage, e))
            continue
        if not rows:
            zero_run += 1
            if done == 0 and zero_run >= 3:
                log.append("%s: 腾讯连续 %d 集无弹幕，放弃本剧" % (title, zero_run))
                break
            continue
        if done == 0 and len(rows) < 30:
            # 首集只有零星几条 = 这源是挂名条目（优酷的宝珠就是全剧 1 条），别当有数据写进仓
            log.append("%s: 首集仅 %d 条，判该源无内容，换下一个源" % (title, len(rows)))
            break
        zero_run = 0
        cmts = [{"p": "%.2f,1,16777215" % t, "m": c} for t, c, u in rows]
        xml, n = to_xml(cmts)
        if n == 0:
            continue
        raw = xml.encode("utf-8")
        code = put_gz(repo, "xml/%s/%d.xml" % (sl, stage), raw, "dm(tx): %s 第%d集 %d条" % (title, stage, n))
        if code in (200, 201):
            done += 1
            st["used"] = int(st.get("used", 0)) + len(raw)
            for it in st.get("repos", []):
                if it.get("name") == repo:
                    it["used"] = int(it.get("used", 0)) + len(raw)
            log.append("%s 腾讯第%d集 %d条 %.0fKB 已存 %s" % (title, stage, n, len(raw) / 1024.0, repo))
        else:
            log.append("%s 腾讯第%d集 提交失败 HTTP %s" % (title, stage, code))
        time.sleep(0.4)
    if done > 0 and has_ep(repo, sl, eps[0][0]):
        upd_index(title, best["title"], sl, repo, year)
    save_state(st, sha, "dm: 腾讯补 %d 集" % done)
    if done > 0:
        try:
            meta, msha = load_meta()
            meta[(title + "#" + y4) if y4 else title] = {"slug": sl, "repo": repo, "ts": time.time(), "year": y4}
            save_meta(meta, msha, "meta: 已收录(腾讯) " + title)
        except Exception:
            pass
    return done, (done > 0)


def fetch_one_iqiyi(title, log, sl=None, year=""):
    """爱奇艺直连：mesh搜linkId -> decode拿tvid -> baseinfo拿albumId -> avlistinfo分集 -> cmts分片(zlib)。
    实测 2026-12-30：莲花楼第1集 14007 条 8.8s、狂飙第1集 6410 条 5.1s。"""
    IQ = load_mod("iq_fetch")
    if not IQ:
        log.append("%s: 爱奇艺抓取器取不到（本地无、下载失败），跳过该源" % title)
        return 0, False
    try:
        cands = IQ.search(title)
    except Exception as e:
        log.append("%s: 爱奇艺搜索失败 %s" % (title, e))
        return 0, False
    y4 = str(year or "")[:4]
    best = IQ.pick(title, cands, int(y4) if y4.isdigit() else None)
    if best and _anime_skip(title, best, log):
        return 0, False
    if not best:
        log.append("%s: 爱奇艺也无此剧" % title)
        return 0, False
    try:
        _tvid = IQ.decode(best["linkId"])
        _aid, _dur, _cat = IQ.album_of(_tvid)
    except Exception as e:
        log.append("%s: 爱奇艺取专辑失败 %s" % (title, e))
        return 0, False
    eps = IQ.episodes(_aid)
    if not eps:
        log.append("%s: 爱奇艺分集为空" % title)
        return 0, False
    if MAX_EP > 0:
        eps = eps[:MAX_EP]
    log.append("%s: 爱奇艺命中 %s（%d 集）" % (title, best["title"], len(eps)))
    st, sha = load_state()
    st = ensure_room(st, log, len(eps) * EST_EP_BYTES, sl=sl)
    repo = st["active"]
    if not sl:
        sl = slug(title)
    have = list_dir(repo, sl)
    done = 0
    zero_run = 0
    for stage, vid in eps:
        if have.get(stage):
            continue
        try:
            rows = IQ.danmu_one(vid, _aid, _cat)
        except Exception as e:
            log.append("%s 爱奇艺第%d集失败 %s" % (title, stage, e))
            continue
        if not rows:
            zero_run += 1
            if done == 0 and zero_run >= 3:
                log.append("%s: 爱奇艺连续 %d 集无弹幕，放弃" % (title, zero_run))
                break
            continue
        if done == 0 and len(rows) < 30:
            # 首集只有零星几条 = 这源是挂名条目（优酷的宝珠就是全剧 1 条），别当有数据写进仓
            log.append("%s: 首集仅 %d 条，判该源无内容，换下一个源" % (title, len(rows)))
            break
        zero_run = 0
        cmts = [{"p": "%.2f,1,16777215" % t, "m": c} for t, c, u in rows]
        xml, n = to_xml(cmts)
        if n == 0:
            continue
        raw = xml.encode("utf-8")
        code = put_gz(repo, "xml/%s/%d.xml" % (sl, stage), raw, "dm(iq): %s 第%d集 %d条" % (title, stage, n))
        if code in (200, 201):
            done += 1
            st["used"] = int(st.get("used", 0)) + len(raw)
            for it in st.get("repos", []):
                if it.get("name") == repo:
                    it["used"] = int(it.get("used", 0)) + len(raw)
            log.append("%s 爱奇艺第%d集 %d条 %.0fKB 已存 %s" % (title, stage, n, len(raw) / 1024.0, repo))
        else:
            log.append("%s 爱奇艺第%d集 提交失败 HTTP %s" % (title, stage, code))
        time.sleep(0.3)
    if done > 0 and has_ep(repo, sl, eps[0][0]):
        upd_index(title, best["title"], sl, repo, year)
    save_state(st, sha, "dm: 爱奇艺补 %d 集" % done)
    if done > 0:
        try:
            meta, msha = load_meta()
            meta[(title + "#" + y4) if y4 else title] = {"slug": sl, "repo": repo, "ts": time.time(), "year": y4}
            save_meta(meta, msha, "meta: 已收录(爱奇艺) " + title)
        except Exception:
            pass
    return done, (done > 0)


def fetch_one_direct(title, log, sl=None, year=""):
    """四平台直连，按优先级逐个试：优酷 -> 腾讯 -> 芒果 -> 爱奇艺。"""
    for fn in (fetch_one_youku, fetch_one_tencent, fetch_one_mango, fetch_one_iqiyi):
        n, ok = fn(title, log, sl=sl, year=year)
        if n:
            return n, True
    return 0, False


def fetch_one(title, log, sl=None, year="", eps=0):
    # 直连优先：聚合（弹弹play）按 IP 限流，队列几百部挨个先问它必然被限——
    # 之前整批“源冷却中”就是这么来的。四平台先试，都不行才回退聚合。
    try:
        _dn, _dok = fetch_one_direct(title, log, sl=sl, year=year)
    except Exception as e:
        log.append("%s: 直连异常 %s，改走聚合" % (title, e))
        _dn, _dok = 0, False
    if _dok and _dn > 0:
        return _dn, True
    if is_cold(title) and title not in REPORTED:
        log.append("%s 冷门剧（欧美/日韩）直连无源，跳过聚合，配额留给国产热门剧" % title)
        return 0, False
    hit = resolve(title, year, eps, probe=eps, log=log)
    if not hit:
        log.append("%s: 四平台直连与聚合都没有此剧" % title)
        return 0, False
    real, eps = hit
    nos = sorted(eps)
    if MAX_EP > 0:
        nos = nos[:MAX_EP]
    st, sha = load_state()
    st = ensure_room(st, log, len(nos) * EST_EP_BYTES, sl=sl)
    repo = st["active"]
    y = str(year or "").strip()
    y4 = y[:4] if re.match(r"^\d{4}", y) else ""
    if not sl:
        if list_dir(repo, slug(title)):
            sl = slug(title)                      # 池里已有同名同版：复用老目录
        elif y4:
            sl = slug(title + "#" + y4)            # 同名不同版：目录里带年份，互不干扰
        else:
            sl = slug(title)
    log.append("%s -> 命中 %s（%d 集，源%s）｜写入 %s/%s" % (title, real, len(nos), y4 or "-", repo, sl))
    use_gz = drama_uses_gz(repo, sl)
    done = 0
    first = nos[0] if nos else 0
    _have = list_dir(repo, sl)
    _miss = [n for n in nos if not _have.get(n)]
    if nos and not _miss:
        CLEAN_DONE.append(title)          # 源上所有集仓里都有：算完成，回收 watch.txt 那一行
        return 0, True
    for no in nos:
        if has_ep(repo, sl, no):
            continue
        try:
            d = get(DD + "/comment/%s?withRelated=true&chConvert=0" % eps[no])
        except RateLimited as e:
            log.append("%s 第%d集 %s，转直连源" % (title, no, e))
            _dv, _ = fetch_one_direct(title, log, sl=sl, year=year)
            if _dv:
                return _dv, True
            raise
        except Exception as e:
            log.append("%s 第%d集 抓取失败 %s" % (title, no, e))
            continue
        xml, n = to_xml(d.get("comments") or [])
        if n == 0:
            continue
        if no == first and n < 30:
            log.append("%s: 首集仅 %d 条，疑错配 %s，放弃本剧" % (title, n, real))
            return 0, False
        _raw_len = len(xml.encode("utf-8"))
        if _raw_len < MIN_WRITE:
            log.append("%s 第%d集 内容仅 %d条/%.0fKB（疑空壳），跳过不写" % (title, no, n, _raw_len / 1024.0))
            continue
        if use_gz:
            raw = gzip.compress(xml.encode("utf-8"), 9)
            path = "xml/%s/%d.xml.gz" % (sl, no)
        else:
            raw = xml.encode("utf-8")
            path = "xml/%s/%d.xml" % (sl, no)
        code = put_gz(repo, path, raw, "dm: %s 第%d集 %d条" % (title, no, n))
        if code in (200, 201):
            done += 1
            st["used"] = int(st.get("used", 0)) + len(raw)
            for it in st.get("repos", []):
                if it.get("name") == repo:
                    it["used"] = int(it.get("used", 0)) + len(raw)
            log.append("%s 第%d集 %d条 %.0fKB 已存 %s（%s）" % (title, no, n, len(raw) / 1024.0, repo, "gz" if use_gz else "xml"))
        else:
            log.append("%s 第%d集 提交失败 HTTP %s" % (title, no, code))
        time.sleep(2.2)
    # 索引必须等数据真的落地：首集确实在仓里才登记，杜绝“有索引无数据”
    if done > 0:
        _chk = nos[0] if nos else 0
        if _chk and has_ep(repo, sl, _chk):
            upd_index(title, real, sl, repo, year)
    save_state(st, sha, "dm: 分仓用量 +%d" % done)
    if done > 0:
        try:
            meta, msha = load_meta()
            mkey = (title + "#" + y4) if y4 else title
            meta[mkey] = {"slug": sl, "repo": repo, "ts": time.time(), "year": y4}
            save_meta(meta, msha, "meta: 已收录 " + title)
        except Exception:
            pass
    if done == 0:
        _dv, _ = fetch_one_direct(title, log, sl=sl, year=year)
        if _dv:
            return _dv, True
    return done, True


# ---------------- 增量刷新（源里弹幕变多了就更新） ----------------
META_PATH = "meta.json"


def load_meta():
    m, sha = read_json_file(META_PATH, {})
    return (m if isinstance(m, dict) else {}), sha


def save_meta(m, sha, msg):
    return write_json_file(META_PATH, m, msg, sha)


def list_dir(repo, sl):
    """返回 {集号: 已存字节数}（只算裸 .xml）"""
    code, d = gh(full(repo), "contents/" + urllib.parse.quote("xml/%s" % sl))
    out = {}
    if code != 200 or not isinstance(d, list):
        return out
    for it in d:
        n = it.get("name") or ""
        if not n.endswith(".xml"):
            continue
        try:
            out[int(n[:-4])] = int(it.get("size") or 0)
        except ValueError:
            pass
    return out


def pick_refresh(log):
    """挑一部最久没刷新的剧（按 meta 里的时间戳，没有时间戳的优先）"""
    idx, _ = read_json_file("index.json", {})
    if not isinstance(idx, dict):
        return None
    meta, _ = load_meta()
    now = time.time()
    cands = []
    for t in idx:
        if not t or t.startswith("_"):
            continue
        ts = float((meta.get(t) or {}).get("ts") or 0)
        if now - ts >= REFRESH_MIN_H * 3600:
            cands.append((ts, t))
    cands.sort()
    for ts, t in cands[:30]:
        if t not in REFRESHED:
            return t
    return None


def refresh_one(title, log):
    """增量刷新：逐集重抓，只有字节数明显变多才覆盖，条数没涨就不动"""
    idx, _ = read_json_file("index.json", {})
    val = idx.get(title) or ""
    sl = ""
    repo = REPO_NAME
    if isinstance(val, str) and val:
        parts = val.split("@")
        sl = parts[0]
        if len(parts) > 1 and parts[1]:
            repo = parts[1]
    meta, msha = load_meta()
    ent = dict(meta.get(title) or {})
    sl = sl or ent.get("slug") or slug(title)
    repo = ent.get("repo") or repo
    hit = resolve(title)
    if not hit:
        log.append("[刷新] %s 上游已查不到，稍后再试" % title)
        return 0
    real, eps = hit
    cur = list_dir(repo, sl)
    if not cur:
        log.append("[刷新] %s 本地无文件，跳过" % title)
        return 0
    grown = 0
    for no in sorted(eps):
        if no not in cur:
            continue
        try:
            d = get(DD + "/comment/%s?withRelated=true&chConvert=0" % eps[no])
        except Exception:
            continue
        xml, n = to_xml(d.get("comments") or [])
        if n == 0:
            continue
        raw = xml.encode("utf-8")
        if len(raw) < cur[no] * 1.03 + 2048:
            continue
        code = put_gz(repo, "xml/%s/%d.xml" % (sl, no), raw,
                      "dm: %s 第%d集 增量更新 %d条" % (title, no, n))
        log.append("[刷新] %s 第%d集 %d条 %dKB→%dKB HTTP %s"
                   % (title, no, n, cur[no] // 1024, len(raw) // 1024, code))
        if code in (200, 201):
            grown += 1
        time.sleep(1.5)
    ent.update({"slug": sl, "repo": repo, "ts": time.time()})
    meta[title] = ent
    save_meta(meta, msha, "meta: 已刷新 %s" % title)
    log.append("[刷新] %s 结束，更新 %d 集" % (title, grown))
    return grown


# ---------------- 候选（排队，先上报先灌） ----------------
def ntfy_candidates(log):
    out = []
    try:
        req = urllib.request.Request("https://ntfy.sh/%s/json?poll=1&since=30h" % NTFY,
                                     headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read().decode("utf-8", "ignore")
    except Exception as e:
        log.append("ntfy 读取失败 %s" % e)
        return out
    dead_seen, _dsha = read_json_file("dead_seen.json", {})
    dead_seen = dead_seen if isinstance(dead_seen, dict) else {}
    dead_changed = False
    tnow = time.time()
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
        parts = nm.split("\t")
        tag = (parts[0].strip().upper() if parts else "")
        if tag in ("POOL", "IDX", "DEAD"):
            name = parts[1].strip() if len(parts) > 1 else ""
            yr = parts[2].strip() if len(parts) > 2 else ""
            ep = parts[3].strip() if len(parts) > 3 else ""
        else:
            tag = "POOL"
            name = parts[0].strip()
            yr = parts[1].strip() if len(parts) > 1 else ""
            ep = parts[2].strip() if len(parts) > 2 else ""
        if tag == "DEAD":
            # DEAD 的载荷是“首集URL”，不是剧名；不去当剧名重试，记 7 天已读避免每轮空转
            h = hashlib.md5(nm.encode()).hexdigest()[:16]
            if tnow - float(dead_seen.get(h, 0) or 0) > 7 * 86400:
                dead_seen[h] = tnow
                dead_changed = True
            continue
        if 1 < len(name) <= 40:
            item = (name, yr, ep)
            if item not in out:
                out.append(item)     # ntfy 按时间正序 → 先上报先处理（FIFO 排队）
    if dead_changed:
        try:
            write_json_file("dead_seen.json", dead_seen, "dm: DEAD 已读标记")
        except Exception:
            pass
    if out:
        log.append("频道待处理 %d 部: %s" % (len(out), ", ".join(x[0] for x in out[:6])))
    return out


CAND_CACHE, CAND_AT = [], 0.0


def candidates(log):
    global CAND_CACHE, CAND_AT
    if CAND_CACHE and time.time() - CAND_AT < 60:
        return CAND_CACHE          # 60 秒内复用，别每轮都去打频道和仓库
    head = []
    # 上报插最前（每轮最多 3 条）：批量名单动辄上千行，排在后头上报的剧要等好几天才轮到
    try:
        _up = [(x[0], None, x[1], x[2]) for x in ntfy_candidates(log)][:3]
        head += _up
        for x in _up:
            REPORTED.add(x[0])
    except Exception:
        pass
    # 客户端上报工单（queue/）也排最前：原来它在 watch.txt 后面，队列上千行时根本轮不到
    code, data = gh(REPO, "contents/queue")
    if code == 200:
        for it in data:
            nm = urllib.parse.unquote(it["name"]).replace(".json", "")
            head.append((nm, None, "", ""))
            REPORTED.add(nm)
    # 批量名单：华语剧/电影在前，欧美剧/日韩剧这类冷门排到最后
    tail = []
    code, data = gh(REPO, "contents/watch.txt")
    if code == 200 and data.get("content"):
        for line in base64.b64decode(data["content"]).decode("utf-8", "ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                parts = line.split()
                hint = None
                for i, w in enumerate(parts):
                    if w == "--slug" and i + 1 < len(parts):
                        hint = parts[i + 1]
                tail.append((parts[0], hint, "", ""))
    _cold = load_coldlist()
    # priority.txt 点名的剧排到批量名单最前（即使它被划冷门也提前）
    _pr = []
    pc, pd = gh(REPO, "contents/priority.txt")
    if pc == 200 and pd.get("content"):
        _pr = [l.strip() for l in base64.b64decode(pd["content"]).decode("utf-8", "ignore").splitlines()
               if l.strip() and not l.strip().startswith("#")]
    _hot = [x for x in tail if x[0] not in _cold or x[0] in _pr]
    _low = [x for x in tail if x[0] in _cold and x[0] not in _pr]
    _hot.sort(key=lambda x: 0 if x[0] in _pr else 1)
    out = head + _hot + _low
    # （上报与工单已在最前面处理，这里不再重复）
    seen, res = [], []
    for nm, hint, yr, ep in out:
        if nm not in seen:
            seen.append(nm)
            res.append((nm, hint, yr, ep))
    CAND_CACHE, CAND_AT = res, time.time()
    return res


def write_log(log):
    try:
        if log:
            print("[log] " + log[-1], flush=True)
    except Exception:
        pass
    try:
        put_file("last_run.log", "\n".join(log[-400:]), "dm: 运行日志")
    except Exception:
        pass


def redispatch(log):
    """长跑快到期：自己拉下一个 6 小时的跑，接上不中断（GITHUB_TOKEN 不能自触发，必须 PAT）"""
    if not PAT:
        log.append("!! 缺 DM_PAT，无法自续跑（靠 cron 兜底）")
        return
    code, _ = api("https://api.github.com/repos/%s/actions/workflows/dm-sync.yml/dispatches" % REPO,
                  "POST", {"ref": "main"}, tok=PAT)
    log.append("续跑 dispatch HTTP %s" % code)


# ---------------- 巡检自愈：把空壳/过小文件自动补回来 ----------------

def audit(log, cap=None):
    """扫全库（含分仓），把 <2KB 的空壳集、以及“源上有仓里没有”的缺集补上。
       cap 控制本轮最多补几集：主巡检用 AUDIT_MAX，滚动巡检用较小配额。"""
    cap = int(cap or AUDIT_MAX)
    idx, _isha = read_json_file("index.json", {})
    idx = idx or {}
    groups = {}
    for k, v in idx.items():
        raw = str(v)
        sl = raw.split("@")[0]
        repo = raw.split("@")[1] if "@" in raw else REPO_NAME
        g = (sl, repo)
        groups.setdefault(g, [])
        if k not in groups[g]:
            groups[g].append(k)
    seen, _asha = read_json_file("audit.json", {})
    seen = seen or {}
    now = time.time()
    fixed = 0
    # 优先名单：priority.txt 里点名的剧排到最前，且不受“每剧最多补 8 集”限制
    pr = []
    pc, pd = gh(REPO, "contents/priority.txt")
    if pc == 200 and pd.get("content"):
        for line in base64.b64decode(pd["content"]).decode("utf-8", "ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                pr.append(line)
    items = []
    for (sl, repo), keys in groups.items():
        key = sorted(keys)[0]
        items.append((key.split("#")[0], sl, repo, key))
    items.sort(key=lambda it: 0 if it[0] in pr else 1)
    if pr:
        log.append("巡检优先名单: %s" % ", ".join(pr))
    for title, sl, repo, key in items:
        if fixed >= cap:
            break
        year = key.split("#")[1] if "#" in key else ""
        try:
            d = list_dir(repo, sl)
        except Exception:
            continue
        bad = set(no for no, b in d.items() if b < AUDIT_BAD)
        # 顺序按用户定的：先四平台直连，聚合只兜底。
        # 聚合（弹弹play）按访问 IP 限流，全库几百部都先问它既会被限流也拖慢；而且它能解析不代表有弹幕（宝珠就是 0 条）。
        if not d or bad:
            _dn, _ = fetch_one_direct(title, log, sl=sl, year=year)
            if _dn:
                fixed += _dn
                continue
        try:
            hit = resolve(title, year, 0)
        except RateLimited:
            log.append("巡检：%s 源限流，本轮跳过，下轮再补" % title)
            continue
        except Exception as e:
            log.append("巡检：%s 定位异常 %s，跳过" % (title, e))
            continue
        if not hit:
            log.append("巡检：%s(%s@%s) 直连与聚合都没有此剧，跳过" % (title, sl, repo))
            continue
        real, eps = hit
        miss = set(no for no in eps if no not in d)          # 源上有、仓里根本没有的集
        todo = sorted(bad | miss)
        todo = [no for no in todo
                if now - float(seen.get("%s#%d" % (sl, no), 0) or 0) > 7 * 86400]
        if title not in pr:
            todo = todo[:24]
        if not todo:
            continue
        log.append("巡检：%s(%s@%s) 空壳 %d 集 / 缺失 %d 集 → 待补 %s"
                   % (title, sl, repo, len(bad), len(miss), todo[:10]))
        # 聚合能解析不等于聚合有弹幕：先用首集探一下，0 条就整部交给四平台直连
        if todo[0] in eps:
            try:
                _d0 = get(DD + "/comment/%s?withRelated=true&chConvert=0" % eps[todo[0]])
                _n0 = len(_d0.get("comments") or [])
            except Exception:
                _n0 = -1
            if _n0 <= 0:
                log.append("巡检：%s 聚合首集 %d 条，转四平台直连补" % (title, _n0))
                _dn, _ = fetch_one_direct(title, log, sl=sl, year=year)
                if _dn:
                    fixed += _dn
                    continue
        for no in todo:
            if fixed >= cap:
                break
            if no not in eps:
                seen["%s#%d" % (sl, no)] = now
                continue
            try:
                dd = get(DD + "/comment/%s?withRelated=true&chConvert=0" % eps[no])
            except Exception as e:
                log.append("巡检 %s 第%d集 抓取失败 %s" % (title, no, e))
                continue
            xml, n = to_xml(dd.get("comments") or [])
            raw = xml.encode("utf-8")
            if len(raw) < MIN_WRITE:
                log.append("巡检 %s 第%d集 源仅 %d 条，留待下次" % (title, no, n))
                seen["%s#%d" % (sl, no)] = now
                continue
            p = urllib.parse.quote("xml/%s/%d.xml" % (sl, no))
            code, cur = gh(full(repo), "contents/" + p)
            body = {"message": "dm: 巡检修复 %s 第%d集 %d条" % (title, no, n),
                    "branch": "main", "content": base64.b64encode(raw).decode()}
            if code == 200 and isinstance(cur, dict) and cur.get("sha"):
                body["sha"] = cur["sha"]
            c2 = gh(full(repo), "contents/" + p, "PUT", body)[0]
            log.append("巡检 %s 第%d集 已修复 %d条 %.0fKB -> %s@%s"
                       % (title, no, n, len(raw) / 1024.0, c2, repo))
            if c2 in (200, 201):
                fixed += 1
                seen.pop("%s#%d" % (sl, no), None)
            time.sleep(2.2)
    try:
        write_json_file("audit.json", seen, "dm: 巡检记录")
    except Exception:
        pass
    if fixed:
        log.append("巡检完成：修复 %d 集" % fixed)
    return fixed


DIRS_PATH = "dirs.json"
DIRS_AT = [0.0]
DIRS_EVERY = 1800          # 半小时刷一次；只有内容变化才提交，避免无谓提交


def dump_dirs(log, force=False):
    """把每个仓 xml/ 下真实存在的剧目录写成 dirs.json。
       客户端用它判断“索引指向的那个仓里到底有没有这部剧”，防止索引登记了空仓导致没弹幕。
       这一步只读目录、不碰弹幕数据，成本 20 次 API/半小时。"""
    now = time.time()
    if not force and now - DIRS_AT[0] < DIRS_EVERY:
        return
    st, _ = load_state()
    names = [REPO_NAME]
    for it in st.get("repos", []):
        n = it.get("name")
        if n and n not in names:
            names.append(n)
    dirs = []
    for r in names:
        code, d = gh(full(r), "contents/xml")
        if code != 200 or not isinstance(d, list):
            continue
        for it in d:
            if it.get("type") == "dir" and it.get("name"):
                dirs.append("%s/%s" % (r, it["name"]))
    DIRS_AT[0] = now
    if not dirs:
        return
    old, sha = read_json_file(DIRS_PATH, [])
    if isinstance(old, list) and sorted(old) == sorted(dirs):
        return
    write_json_file(DIRS_PATH, dirs, "dm: 更新仓内目录清单 %d 条" % len(dirs), sha)
    log.append("目录清单已更新 %d 条" % len(dirs))


CLEAN_DONE = []


def flush_watch(log):
    """watch.txt 里已经补齐的剧自动删掉，避免每轮重复搜索、白占源站配额"""
    if not CLEAN_DONE:
        return
    code, d = gh(REPO, "contents/watch.txt")
    if code != 200 or not d.get("content"):
        return
    raw = base64.b64decode(d["content"]).decode("utf-8", "ignore").splitlines()
    keep, drop = [], 0
    for l in raw:
        s = l.strip()
        if not s or s.startswith("#"):
            keep.append(l)
            continue
        if s.split()[0] in CLEAN_DONE:
            drop += 1
            continue
        keep.append(l)
    if drop:
        gh(REPO, "contents/watch.txt", "PUT", {"message": "dm: 回收已完成 %d 部" % drop,
            "branch": "main", "sha": d.get("sha"),
            "content": base64.b64encode(("\n".join(keep) + "\n").encode()).decode()})
        log.append("watch.txt 回收已完成 %d 部（剩 %d 行）" % (drop, len(keep)))
    CLEAN_DONE[:] = []


def main(event, context):
    log = ["== %s 启动 WATCH=%s ==" % (time.strftime("%Y-%m-%d %H:%M:%S"), WATCH)]
    if not TOKEN:
        return {"ok": False, "msg": "缺 GITHUB_TOKEN"}
    end = time.time() + RUN_HOURS * 3600
    try:
        audit(log)
    except Exception as e:
        log.append("巡检异常 %s" % e)
    try:
        dump_dirs(log, force=True)
    except Exception as e:
        log.append("目录清单刷新异常 %s" % e)
    write_log(log)
    seen = set()
    refreshed = 0
    last_audit = time.time()      # 开头刚巡检过，滚动巡检 30 分钟后再来
    defer = {}          # 剧名 -> 解禁时间（源限流时先挂起，去干别的）
    total = 0
    processed = 0
    cold_hit = 0        # 本轮已跑冷门剧数量，超配额就不再跑冷门
    while True:
        now = time.time()
        todo = [c for c in candidates(log)
                if c[0] not in seen and defer.get(c[0], 0) <= now
                and not (c[0] in COLD and c[0] not in REPORTED and cold_hit >= COLD_MAX)]
        if todo:
            t, hint, tyear, tep = todo[0]
            try:
                n, ok = fetch_one(t, log, hint, tyear, tep)
            except RateLimited as e:
                defer[t] = max(time.time() + 150, COOL_UNTIL + 15)
                log.append("%s 源限流（%s）：已存部分保留，挂起等冷却" % (t, e))
                write_log(log)
                continue
            except Exception as e:
                log.append("%s 处理异常 %s" % (t, e))
                n, ok = 0, False
            seen.add(t)
            total += n
            processed += 1
            if t in COLD and t not in REPORTED:
                cold_hit += 1
            _qp = "queue/%s.json" % t
            _qc, _qd = gh(REPO, "contents/" + urllib.parse.quote(_qp))
            if ok and n > 0:
                if _qc == 200 and _qd.get("sha"):
                    gh(REPO, "contents/" + urllib.parse.quote(_qp), "DELETE",
                       {"message": "dm: 队列完成 " + t, "branch": "main", "sha": _qd["sha"]})
            elif _qc == 200 and _qd.get("sha"):
                # 抓不到也得收尾：记次数，连续 3 次撤单，否则这个工单会永远占着队首
                _tries = 1
                try:
                    _tries = int(json.loads(base64.b64decode(_qd.get("content") or "")).get("tries", 0)) + 1
                except Exception:
                    _tries = 1
                if _tries >= 3:
                    gh(REPO, "contents/" + urllib.parse.quote(_qp), "DELETE",
                       {"message": "dm: 连续 %d 次未抓到，撤单 %s" % (_tries, t), "branch": "main",
                        "sha": _qd["sha"]})
                    log.append("%s: 连续 %d 次抓不到，工单已撤" % (t, _tries))
                else:
                    gh(REPO, "contents/" + urllib.parse.quote(_qp), "PUT",
                       {"message": "dm: 第 %d 次未抓到 %s" % (_tries, t), "branch": "main",
                        "content": base64.b64encode(json.dumps(
                            {"title": t, "tries": _tries, "want": hint or "", "ts": time.time()},
                            ensure_ascii=False).encode()).decode(), "sha": _qd["sha"]})
            try:
                flush_watch(log)
            except Exception as e:
                log.append("回收名单异常 %s" % e)
            write_log(log)
            continue
        if WATCH and defer and all(defer.get(c[0], 0) > time.time()
                                   for c in candidates(log) if c[0] not in seen):
            nap = max(60, min(int(COOL_UNTIL - time.time()) + 5, 600))
            log.append("暂时没有可做的剧（源限流挂起中），歇 %d 秒" % nap)
            write_log(log)
            time.sleep(nap)
            continue
        # 空闲滚动巡检：没有新剧可抓时，每 30 分钟补一次缺口（不用干等下一轮）
        if WATCH and time.time() < end - 300 and time.time() - last_audit >= 1800:
            last_audit = time.time()
            try:
                if audit(log, 60):
                    write_log(log)
            except Exception as e:
                log.append("滚动巡检异常 %s" % e)
            try:
                dump_dirs(log)
            except Exception as e:
                log.append("目录清单刷新异常 %s" % e)
        if WATCH and refreshed < REFRESH_MAX and time.time() < end - 300:
            t = pick_refresh(log)
            if t:
                REFRESHED.append(t)
                refreshed += 1
                log.append("== 增量刷新 %d/%d: %s ==" % (refreshed, REFRESH_MAX, t))
                try:
                    refresh_one(t, log)
                except Exception as e:
                    log.append("刷新异常 %s" % e)
                write_log(log)
                continue
        if not WATCH or time.time() >= end - 90:
            redispatch(log) if WATCH else None
            break
        time.sleep(POLL)
    # 整班 0 产出要留个醒目的印记：不然上一班跑完了你还以为在正常干活
    if processed == 0:
        log.append("!! 本班 0 部剧处理、0 条写入：不是没剧，是抓取链路可能全挂了，查上面的源日志")
    elif total == 0:
        log.append("!! 本班处理了 %d 部但 0 条写入：四个直连源和聚合都没拿到数据，看是不是全平台限流" % processed)
    write_log(log)
    return {"ok": True, "committed": total, "dramas": processed, "log": log[-40:]}


if __name__ == "__main__":
    r = main({}, None)
    print(json.dumps(r, ensure_ascii=False, indent=1))
