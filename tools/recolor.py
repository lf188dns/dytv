# -*- coding: utf-8 -*-
"""一次性：把仓库里已生成的弹幕 XML 颜色统一（默认白色）"""
import base64, json, os, re, sys, urllib.parse, urllib.request, urllib.error

REPO = os.environ.get("DM_REPO", "lf188dns/dytv")
TOKEN = os.environ["GITHUB_TOKEN"]
COLOR = int(os.environ.get("DM_COLOR", "16777215"))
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
                    p[2] = str(COLOR)
                return '<d p="%s">' % ",".join(p)
            new = re.sub(r'<d p="([^"]*)">', fix, xml)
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
