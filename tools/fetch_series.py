#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把「剧名 → 每集 XML」抓到仓库里，供 CDN（jsDelivr / Cloudflare Pages）直接当静态文件下发。
请求路径上永远不跑这段逻辑：播放器拿到的就是一个静态 .xml 直链。

用法:
  python3 tools/fetch_series.py 两京十五日                    # 全剧
  python3 tools/fetch_series.py 两京十五日 --slug ljswr       # 指定目录名
  python3 tools/fetch_series.py 两京十五日 --eps 1-26         # 只抓部分集
  python3 tools/fetch_series.py --manifest watch.txt          # 每行: 剧名[ --slug xxx]
  python3 tools/fetch_series.py --list                        # 看仓库里已有啥

目录约定:
  xml/<slug>/<集号>.xml        每集一个 bilibili 格式 XML（未压缩，播放器直接解析）
  index.json                   剧名 → slug / 集数 / 文件大小，给别的 JSON 或程序对表用

上游: dandanplay 公共镜像（一个源聚合 爱奇艺/腾讯/优酷/B站 弹幕）
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://dandan.wenjian.de/wenjian/api/v2"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XMLDIR = os.path.join(ROOT, "xml")
INDEX = os.path.join(ROOT, "index.json")
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"
SIZE = 32  # 弹幕字号(px)；OK影视 会再乘客户端「弹幕大小」系数（2.0 → 64px）


def norm(s):
    return re.sub(r"[\s:：·・\-—_()（）\[\]【】,.，。!！?？'\"“”‘’]", "", s or "").lower()


def slug_of(title):
    return hashlib.md5(norm(title).encode("utf-8")).hexdigest()[:10]


def get(url, timeout=40, tries=6):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429:
                time.sleep(5 * (i + 1))
                continue
            time.sleep(1 + i)
        except Exception as e:  # noqa
            last = e
            time.sleep(1 + i)
    raise last


def to_xml(cmts):
    out = ['<?xml version="1.0" encoding="UTF-8"?><i><chatserver>chat.bilibili.com</chatserver>'
           '<chatid>1</chatid><mission>0</mission><maxlimit>100000</maxlimit><state>0</state>'
           '<real_name>0</real_name><source>k-v</source>']
    n = 0
    for c in cmts:
        p = (c.get("p") or "").split(",")
        if len(p) < 3:
            continue
        try:
            t = float(p[0])
            mode = int(p[1])
            color = int(p[2])
        except ValueError:
            continue
        txt = (c.get("m") or "").strip()
        if not txt:
            continue
        txt = txt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        if mode not in (1, 4, 5):
            mode = 1
        out.append('<d p="%.2f,%d,%d,%d,0,0,0,0">%s</d>' % (t, mode, SIZE, color, txt))
        n += 1
    out.append("</i>")
    return "".join(out), n


def save(slug, ep, xml):
    d = os.path.join(XMLDIR, slug)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, "%d.xml" % ep)
    tmp = dst + ".part"
    with open(tmp, "wb") as f:
        f.write(xml.encode("utf-8"))
    os.replace(tmp, dst)
    return os.path.getsize(dst)


def load_index():
    try:
        with open(INDEX, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"note": "剧名 → slug 对表。base 指向该剧第 N 集的目录，播放时 base+N+.xml 即可", "series": {}}


def save_index(idx):
    with open(INDEX, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=2, sort_keys=True)


def resolve(title):
    q = urllib.parse.quote(title)
    res = get(BASE + "/search/anime?keyword=" + q)
    animes = res.get("animes") or []
    if not animes:
        return None
    want = norm(title)
    best = None
    for a in animes:
        n = norm(a.get("animeTitle"))
        score = 0
        if n == want:
            score = 3
        elif want and want in n:
            score = 2
        elif n and n in want:
            score = 1
        if score and (best is None or score > best[0]):
            best = (score, a)
    if best is None:
        return None
    a = best[1]
    raw = get(BASE + "/bangumi/%s" % a["animeId"])
    bangumi = raw.get("bangumi") or raw
    eps = {}
    song = {}
    for e in (bangumi.get("episodes") or []):
        try:
            no = int(str(e.get("episodeNumber", "")).strip())
        except ValueError:
            continue
        if no <= 0:
            continue
        eps[str(no)] = e.get("episodeId")
        song[str(no)] = e.get("episodeTitle")
    if not eps:
        return None
    return {"dandanTitle": a.get("animeTitle"), "bangumiId": a["animeId"], "eps": eps, "epSong": song}


def prefetch(title, slug=None, eps=None):
    slug = slug or slug_of(title)
    rec = resolve(title)
    if rec is None:
        print(" [!] 上游搜不到: %s" % title)
        return 0
    idx = load_index()
    ent = idx["series"].get(title) or {"name": title, "slug": slug, "episodes": {}}
    ent["slug"] = slug
    ent["dandanTitle"] = rec.get("dandanTitle")
    ent["bangumiId"] = rec.get("bangumiId")
    done = 0
    for no_s, ep_id in sorted(rec["eps"].items(), key=lambda x: int(x[0])):
        no = int(no_s)
        if eps and no not in eps:
            continue
        dst = os.path.join(XMLDIR, slug, "%d.xml" % no)
        if os.path.exists(dst) and os.path.getsize(dst) > 500:
            done += 1
            continue
        try:
            d = get(BASE + "/comment/%s?withRelated=true&chConvert=0" % ep_id)
        except Exception as ex:  # noqa
            print("  [-] 第%d集 失败 %s" % (no, ex))
            continue
        time.sleep(0.8)
        xml, n = to_xml(d.get("comments") or [])
        if n == 0:
            print("  [ ] 第%d集 上游无弹幕" % no)
            continue
        sz = save(slug, no, xml)
        ent["episodes"][str(no)] = {"n": n, "bytes": sz}
        print("  [√] 第%-3d集 %6d 条 %6.0fKB" % (no, n, sz / 1024.0))
        done += 1
    ent["total"] = len(ent["episodes"])
    ent["base"] = "xml/%s/" % slug
    ent["updated"] = time.strftime("%Y-%m-%d")
    idx["series"][title] = ent
    save_index(idx)
    print(" [=] %s → xml/%s/ 共 %d 集" % (title, slug, done))
    return done


def parse_eps(s):
    out = set()
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out


def main():
    args = sys.argv[1:]
    if not args or args[0] == "--list":
        idx = load_index()
        for name, e in sorted(idx["series"].items()):
            print("%-20s xml/%s/  %d 集" % (name, e.get("slug"), e.get("total", 0)))
        return
    if args[0] == "--manifest":
        lines = [l.strip() for l in open(args[1], encoding="utf-8") if l.strip() and not l.startswith("#")]
        for l in lines:
            parts = l.split()
            title = parts[0]
            slug = None
            if "--slug" in parts:
                slug = parts[parts.index("--slug") + 1]
            prefetch(title, slug)
        return
    title = args[0]
    slug = None
    eps = None
    if "--slug" in args:
        slug = args[args.index("--slug") + 1]
    if "--eps" in args:
        eps = parse_eps(args[args.index("--eps") + 1])
    prefetch(title, slug, eps)


if __name__ == "__main__":
    main()
