# -*- coding: utf-8 -*-
"""把仓库里已生成的弹幕 XML 按「电影天堂式柔和调色盘」重刷颜色"""
import base64, json, os, re, urllib.parse, urllib.request, urllib.error

REPO = os.environ.get("DM_REPO", "lf188dns/dytv")
TOKEN = os.environ["GITHUB_TOKEN"]
RAW = "https://raw.githubusercontent.com/%s/main/" % REPO
PALETTE = [16777215, 16777215, 16777215, 16777164, 13434828, 13434879, 16767462, 13428735]


def pick_color(txt, t):
    h = 0
    for ch in txt:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    h = (h ^ int(t * 10)) & 0xFFFFFFFF
    return PALETTE[h % len(PALETTE)]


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


def one(m):
    p = m.group(1).split(",")
    body = m.group(2)
    if len(p) < 4:
        return m.group(0)
    try:
        tt = float(p[0])
    except ValueError:
        tt = 0.0
    p[2] = "32"                      # 第三位是字号（OK影视吃这个）
    p[3] = str(pick_color(body, tt))  # 第四位才是颜色
    return '<d p="%s">%s</d>' % (",".join(p), body)


def main():
    total = changed = 0
    _, dirs = api("contents/xml")
    for d in dirs:
        _, files = api("contents/xml/" + urllib.parse.quote(d["name"]))
        for f in files:
            path = f["path"]
            total += 1
            try:
                xml = get(RAW + urllib.parse.quote(path))
            except Exception as e:
                print("fetch fail", path, e)
                continue
            new = re.sub(r'<d p="([^"]*)">([^<]*)</d>', one, xml)
            if new == xml:
                continue
            code, _ = api("contents/" + urllib.parse.quote(path), "PUT", {
                "message": "style: 柔和调色盘 %s" % f["name"],
                "content": base64.b64encode(new.encode("utf-8")).decode(),
                "sha": f["sha"], "branch": "main"})
            if code in (200, 201):
                changed += 1
            else:
                print("put fail", path, code)
    print(json.dumps({"files": total, "changed": changed}, ensure_ascii=False))


if __name__ == "__main__":
    main()
