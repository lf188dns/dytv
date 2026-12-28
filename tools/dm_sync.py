# -*- coding: utf-8 -*-
"""腾讯云 SCF：抓弹幕 → 生成 XML → 提交进 GitHub 静态池仓库"""
import base64, difflib, gzip, json, os, re, time, hashlib, urllib.parse, urllib.request, urllib.error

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



# ---------------- 配置 ----------------
REPO = os.environ.get("DM_REPO", "lf188dns/dytv")      # 01 号仓（索引、日志、状态都放这）
OWNER = REPO.split("/")[0]
REPO_NAME = REPO.split("/")[1]
TOKEN = os.environ.get("GITHUB_TOKEN", "")             # Actions 自带，读写本仓够用
PAT = os.environ.get("DM_PAT", "")                     # 建新仓 / 自续跑 才需要
LIMIT_MB = int(os.environ.get("DM_LIMIT_MB", "700"))   # 单仓软上限，满了自动开下一个仓
MAX_CMT = int(os.environ.get("DM_MAX_CMT", "12000"))
MAX_EP = int(os.environ.get("DM_MAX_EP", "0"))         # 0 = 整部剧全部集
WATCH = os.environ.get("DM_WATCH", "0") == "1"          # 1 = 常驻守望（有上报立刻灌）
RUN_HOURS = float(os.environ.get("DM_RUN_HOURS", "5.4"))
POLL = int(os.environ.get("DM_POLL", "45"))            # 空闲时轮询频道的间隔（秒）
NTFY = os.environ.get("DM_NTFY", "dytv-q-8f3a2c")
EST_EP_BYTES = 260 * 1024                              # 压缩后每集约 0.2MB，留点余量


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


def gh(repo, path, method="GET", data=None):
    return api("https://api.github.com/repos/%s/%s" % (full(repo), path.lstrip("/")), method, data)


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


# ---------------- 分仓（序号 + 自动新建） ----------------
STATE_PATH = "repos.json"


def load_state():
    st, sha = read_json_file(STATE_PATH, None)
    if not st or "active" not in st:
        st = {"active": REPO_NAME, "seq": 1, "used": 0, "limit_mb": LIMIT_MB,
              "repos": [{"no": 1, "name": REPO_NAME, "used": 0, "note": "第 01 号仓（勿删）"}]}
    st["limit_mb"] = LIMIT_MB
    return st, sha


def save_state(st, sha, msg="chore: 更新分仓状态"):
    if not sha:
        st2, s2 = read_json_file(STATE_PATH, None)
        sha = s2
    code = write_json_file(STATE_PATH, st, msg, sha)
    return code


def rotate(st, log):
    """当前仓装不下了：新建下一个带序号分的仓 dytv-02、dytv-03…（名字带序号，防误删）"""
    n = int(st.get("seq", 1)) + 1
    name = "%s-%02d" % (REPO_NAME, n)
    code, _ = api("https://api.github.com/repos/%s/%s" % (OWNER, name))
    if code == 404:
        if not PAT:
            log.append("!! 需要建新仓 %s，但没有 DM_PAT，跳过建仓" % name)
            raise RuntimeError("缺 DM_PAT")
        c2, _ = api("https://api.github.com/user/repos", "POST", {
            "name": name, "private": False, "auto_init": True,
            "description": "第 %02d 号弹幕静态仓（自动创建，请勿删除）" % n,
            "has_issues": False, "has_wiki": False, "has_projects": False}, tok=PAT)
        if c2 != 201:
            log.append("!! 建仓失败 %s HTTP %s" % (name, c2))
            raise RuntimeError("建仓失败")
        log.append("++ 已新建第 %02d 号仓 %s（请勿删除）" % (n, name))
        time.sleep(8)
    st["seq"] = n
    st["active"] = name
    st["used"] = 0
    st.setdefault("repos", []).append({"no": n, "name": name, "used": 0,
                                      "note": "第 %02d 号仓（勿删）" % n})
    return st


def ensure_room(st, log, need):
    if st.get("used", 0) + need <= LIMIT_MB * 1024 * 1024:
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
    if code == 422:   # 已存在但没带 sha：补一次
        c2, d2 = gh(full(repo), "contents/" + urllib.parse.quote(path))
        if c2 == 200 and d2.get("sha"):
            body["sha"] = d2["sha"]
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
def upd_index(title, real, sl, repo):
    idx, sha = read_json_file("index.json", {})
    if not isinstance(idx, dict):
        idx = {}
    val = sl if repo == REPO_NAME else "%s@%s" % (sl, repo)
    before = dict(idx)
    keys = [title, re.sub(r"[0-9０-９]+", "", re.split(r"[（(\[【]", real)[0]).strip()]
    for k in keys:
        if k and k not in idx:
            idx[k] = val
    if idx == before:
        return 200
    return write_json_file("index.json", idx, "index: " + title, sha)


# ---------------- 抓一部剧（整部，压缩存） ----------------
def drama_uses_gz(repo, sl):
    """这部剧已有裸 .xml 就继续写 .xml（客户端直取，v27 老路），否则才写 .gz"""
    code, _ = gh(full(repo), "contents/" + urllib.parse.quote("xml/%s/1.xml" % sl))
    return code != 200


def fetch_one(title, log, sl=None):
    sl = sl or slug(title)
    hit = resolve(title)
    if not hit:
        log.append("%s: 上游无此剧" % title)
        return 0, False
    real, eps = hit
    nos = sorted(eps)
    if MAX_EP > 0:
        nos = nos[:MAX_EP]
    st, sha = load_state()
    st = ensure_room(st, log, len(nos) * EST_EP_BYTES)
    repo = st["active"]
    log.append("%s -> 命中 %s（%d 集）｜写入 %s" % (title, real, len(nos), repo))
    upd_index(title, real, sl, repo)
    use_gz = drama_uses_gz(repo, sl)
    done = 0
    first = nos[0] if nos else 0
    for no in nos:
        if has_ep(repo, sl, no):
            continue
        try:
            d = get(DD + "/comment/%s?withRelated=true&chConvert=0" % eps[no])
        except Exception as e:
            log.append("%s 第%d集 抓取失败 %s" % (title, no, e))
            continue
        xml, n = to_xml(d.get("comments") or [])
        if n == 0:
            continue
        if no == first and n < 30:
            log.append("%s: 首集仅 %d 条，疑错配 %s，放弃本剧" % (title, n, real))
            return 0, False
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
    save_state(st, sha, "dm: 分仓用量 +%d" % done)
    return done, True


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
            out.append(nm)          # ntfy 本身按时间正序 → 先上报的排前面（FIFO 排队）
    if out:
        log.append("频道待处理 %d 部: %s" % (len(out), ", ".join(out[:6])))
    return out


def candidates(log):
    out = [(x, None) for x in ntfy_candidates(log)]
    code, data = gh(REPO, "contents/queue")
    if code == 200:
        for it in data:
            nm = urllib.parse.unquote(it["name"]).replace(".json", "")
            out.append((nm, None))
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
                out.append((parts[0], hint))
    seen, res = [], []
    for nm, hint in out:
        if nm not in seen:
            seen.append(nm)
            res.append((nm, hint))
    return res


def write_log(log):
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


def main(event, context):
    log = ["== %s 启动 WATCH=%s ==" % (time.strftime("%Y-%m-%d %H:%M:%S"), WATCH)]
    if not TOKEN:
        return {"ok": False, "msg": "缺 GITHUB_TOKEN"}
    end = time.time() + RUN_HOURS * 3600
    seen = set()
    total = 0
    processed = 0
    while True:
        todo = [c for c in candidates(log) if c[0] not in seen]
        if todo:
            t, hint = todo[0]
            seen.add(t)
            try:
                n, ok = fetch_one(t, log, hint)
            except Exception as e:
                log.append("%s 处理异常 %s" % (t, e))
                n, ok = 0, False
            total += n
            processed += 1
            if ok and n > 0:
                gh(REPO, "contents/" + urllib.parse.quote("queue/%s.json" % t), "DELETE",
                   {"message": "dm: 队列完成 " + t, "branch": "main"})
            write_log(log)
            continue
        if not WATCH or time.time() >= end - 90:
            redispatch(log) if WATCH else None
            break
        time.sleep(POLL)
    write_log(log)
    return {"ok": True, "committed": total, "dramas": processed, "log": log[-40:]}


if __name__ == "__main__":
    r = main({}, None)
    print(json.dumps(r, ensure_ascii=False, indent=1))
