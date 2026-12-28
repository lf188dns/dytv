# ⚠️ 弹幕仓库 —— 别删

这是**弹幕池**仓库，只放每集的静态弹幕 XML，给「电影天堂」spider 用。
不是垃圾文件，不是临时缓存，删了 TV 上弹幕就全没了。

配置源（json + jar）在另一个仓库：`lf188dns/dytt`

## 目录

```
xml/ljswr/1.xml … 26.xml   《两京十五日》26 集全量弹幕（每集 16,000+ 条）
index.json                 剧名 → 目录 对表（别的 JSON 引弹幕时查这个）
watch.txt                  要维护的剧清单
tools/fetch_series.py      抓取脚本
```

## 弹幕直链（第 N 集）

```
https://cdn.jsdelivr.net/gh/lf188dns/dytv@main/xml/ljswr/N.xml
```

国内直连不稳时用这条：

```
https://gh-proxy.com/https://raw.githubusercontent.com/lf188dns/dytv/main/xml/ljswr/N.xml
```

## 加新剧

```bash
python3 tools/fetch_series.py 剧名 --slug 短名
git add -A && git commit -m "dm: 加剧" && git push
```

或把剧名写进 `watch.txt` 后跑同一脚本。
