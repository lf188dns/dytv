# -*- coding: utf-8 -*-
"""按电影天堂调色盘重刷历史弹幕：从该文件的初始提交取回原始颜色，映射到最近色"""
import base64, json, os, re, urllib.parse, urllib.request, urllib.error
exec(open(os.path.join(os.path.dirname(__file__), "palette.py")).read())

REPO = os.environ.get("DM_REPO", "lf188dns/dytv")
TOKEN = os.environ["GITHUB_TOKEN"]
RAW = "https://raw.githubusercontent.com/%s/" % REPO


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
        orig = int(p[3])
    except ValueError:
        orig = 16777215
    if orig < 0:                      # 已带 alpha 的按 RGB 取出
        orig &= 0xFFFFFF
    p[2] = "32"
    p[3] = str(nearest(orig))
    return '<d p="%s">%s</d>' % (",".join(p), body)


def main():
    total = changed = 0
    _, dirs = api("contents/xml")
    for d in dirs:
        _, files = api("contents/xml/" + urllib.parse.quote(d["name"]))
        for f in files:
            path = f["path"]
            total += 1
            q = urllib.parse.quote(path)
            code, commits = api("commits?path=%s&per_page=100" % q)
            if code != 200 or not commits:
                print("no history", path); continue
            base = commits[-1]["sha"]          # 最早一次提交 = 原始彩色版本
            try:
                xml = get(RAW + base + "/" + q)
            except Exception as e:
                print("fetch fail", path, e); continue
            new = re.sub(r'<d p="([^"]*)">([^<]*)</d>', one, xml)
            if new == xml:
                continue
            code, _ = api("contents/" + q, "PUT", {
                "message": "style: 按电影天堂调色盘重刷 %s" % f["name"],
                "content": base64.b64encode(new.encode("utf-8")).decode(),
                "sha": f["sha"], "branch": "main"})
            if code in (200, 201):
                changed += 1
            else:
                print("put fail", path, code)
    print(json.dumps({"files": total, "changed": changed}, ensure_ascii=False))


if __name__ == "__main__":
    main()
