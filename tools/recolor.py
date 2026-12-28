# -*- coding: utf-8 -*-
"""一次性：把仓库里已生成的弹幕 XML 颜色统一（默认白色）"""
import base64, json, os, re, sys, urllib.parse, urllib.request, urllib.error

REPO = os.environ.get("DM_REPO", "lf188dns/dytv")
TOKEN = os.environ["GITHUB_TOKEN"]
PALETTE = [16777215, 16777215, 16777215, 16777164, 13434828, 13434879, 16767462, 13428735]


def pick_color(txt, t):
    """按内容+时间做稳定散列，在白/淡黄/淡绿/淡青/淡粉/淡蓝之间分配，模拟电影天堂的柔和弹幕色"""
    h = 0
    for ch in txt:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    h = (h ^ int(t * 10)) & 0xFFFFFFFF
    return PALETTE[h % len(PALETTE)]

RAW = "https://raw.githubusercontent.com/%s/main/" % REPO


def api(path, method="GET", data=None):
    req = urllib.request.Request("https://api.github.com/repos/%s/%s" % (REPO, path),
                                 data=json.dumps(data).encode() if data else None, method=method,
                                 headers={"Authorization": "Bearer " + TOKEN,
                                          "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json", "User-Agent": "dm"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            b = r.read()
            return r.status, (json.loads(b) if b else {})
    except urllib.error.HTTPError as e:
        return e.code, {"_body": e.read().decode()[:150]}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "dm", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read().decode("utf-8", "ignore")


def main():
    total = changed = 0
    _, dirs = api("contents/xml")
    for d in dirs:
        slug = d["name"]
        _, files = api("contents/xml/" + urllib.parse.quote(slug))
        for f in files:
            path = f["path"]
            total += 1
            try:
                xml = get(RAW + urllib.parse.quote(path))
            except Exception as e:
                print("fetch fail", path, e); continue
            # p 的第 3 段是颜色；统一替换
            def fix(m):
                p = m.group(1).split(",")
                if len(p) >= 3:
                    body = m.group(2)
                    try:
                        tt = float(p[0])
                    except ValueError:
                        tt = 0.0
                    p[2] = str(pick_color(body, tt))
                return '<d p="%s">%s</d>' % (",".join(p), m.group(2))
            new = re.sub(r'<d p="([^"]*)">([^<]*)</d>', lambda m: fix(m) + "</d>", xml)
            if new == xml:
                continue
            code, _ = api("contents/" + urllib.parse.quote(path), "PUT", {
                "message": "style: 统一弹幕颜色 %d (%s)" % (COLOR, f["name"]),
                "content": base64.b64encode(new.encode("utf-8")).decode(),
                "sha": f["sha"], "branch": "main"})
            if code in (200, 201):
                changed += 1
                print("ok", path)
            else:
                print("put fail", path, code)
    print(json.dumps({"files": total, "changed": changed, "color": COLOR}, ensure_ascii=False))


if __name__ == "__main__":
    main()
