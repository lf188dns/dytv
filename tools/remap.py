# -*- coding: utf-8 -*-
"""按电影天堂调色盘重刷全部弹幕：取该文件历史最大版本(防误覆盖成早期试跑文件)，字号固定32，颜色按 pick()"""
import base64, json, os, re, urllib.error, urllib.parse, urllib.request

exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "palette.py")).read())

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


def fetch(url, raw=False):
    req = urllib.request.Request(url, headers={"User-Agent": "dm", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return (r.read() if raw else r.read().decode("utf-8", "ignore"))


def size_of(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "dm"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return int(r.headers.get("Content-Length") or 0)
    except Exception:
        return 0


def style(m):
    p = m.group(1).split(",")
    body = m.group(2)
    if len(p) < 5:
        return m.group(0)
    try:
        t = float(p[0])
    except ValueError:
        t = 0.0
    p[2] = "32"
    p[3] = str(pick(body, t))
    return '<d p="%s">%s</d>' % (",".join(p), body)


CAP = int(os.environ.get("DM_MAX_CMT", "12000"))


def cap(xml):
    """单集超上限时按时间轴均匀抽样，避免每集都是开头的弹幕"""
    items = re.findall(r'<d p="[^"]*">[^<]*</d>', xml)
    if len(items) <= CAP:
        return xml
    step = len(items) / float(CAP)
    keep = [items[int(i * step)] for i in range(CAP)]
    head = xml.split("<d ", 1)[0]
    return head + "\n".join(keep) + "\n</i>\n"


def main():
    total = changed = skipped = 0
    _, dirs = api("contents/xml")
    for d in sorted(dirs, key=lambda x: x["name"]):
        _, files = api("contents/xml/" + urllib.parse.quote(d["name"]))
        for f in files:
            path = f["path"]
            q = urllib.parse.quote(path)
            total += 1
            code, commits = api("commits?path=%s&per_page=100" % q)
            if code != 200 or not commits:
                skipped += 1
                print("no history", path)
                continue
            # 历史里体积最大的那一版 = 真正的全量数据，避免把早期试跑的小文件写回去
            best, best_size = None, -1
            for c in commits:
                s = size_of(RAW + c["sha"] + "/" + q)
                if s > best_size:
                    best, best_size = c, s
            if not best:
                skipped += 1
                continue
            try:
                xml = fetch(RAW + best["sha"] + "/" + q)
            except Exception as e:
                skipped += 1
                print("fetch fail", path, e)
                continue
            new = cap(re.sub(r'<d p="([^"]*)">([^<]*)</d>', style, xml))
            got, want = new.count('<d p='), min(xml.count('<d p='), CAP)
            if got != want:                             # 防丢数据：条数必须等于 min(原条数, 上限)
                skipped += 1
                print("guard skip", path, got, want)
                continue
            if new == xml:
                continue
            code, _ = api("contents/" + q, "PUT", {
                "message": "style: 电影天堂调色盘 %s" % f["name"],
                "content": base64.b64encode(new.encode("utf-8")).decode(),
                "sha": f["sha"], "branch": "main"})
            if code in (200, 201):
                changed += 1
            else:
                skipped += 1
                print("put fail", path, code)
    print(json.dumps({"files": total, "changed": changed, "skipped": skipped}, ensure_ascii=False))


if __name__ == "__main__":
    main()
