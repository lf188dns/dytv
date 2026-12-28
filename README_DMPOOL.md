# dm — 静态弹幕池（CDN 直发，无服务器）

这个仓库就是弹幕池本体：**每集一个 XML 文件，播放器拿到的是静态直链**。没有接口、没有查询、没有回源抓取，所以不存在“池子慢”和“池子掉线”的问题。

```
xml/<slug>/<集号>.xml     每集一份 bilibili 格式弹幕 XML（未压缩，播放器直接解析）
index.json                剧名 → slug / 集数 / 每集条数，给别的 JSON 或程序对表
watch.txt                 要维护的剧清单，Actions 每次按它补齐
tools/fetch_series.py     抓取脚本（dandanplay 公共镜像，聚合 iqiyi/腾讯/优酷/B站）
.github/workflows/dm-prefetch.yml   每天定时补齐并提交
push.sh                   一条命令推仓库
```

## 现在能用的直链

《两京十五日》26 集，slug = `ljswr`：

```
https://cdn.jsdelivr.net/gh/lf188dns/dm@main/xml/ljswr/1.xml
https://cdn.jsdelivr.net/gh/lf188dns/dm@main/xml/ljswr/2.xml
...
https://cdn.jsdelivr.net/gh/lf188dns/dm@main/xml/ljswr/26.xml
```

备用通道（jsDelivr 刚推完还没缓存时用它，或者国内直连不稳时用它）：

```
https://gh-proxy.com/https://raw.githubusercontent.com/lf188dns/dm/main/xml/ljswr/1.xml
```

规则很简单：**第 N 集 = 目录 + N + `.xml`**。你自己写的别的 JSON、别的 spider、别的播放器，只要能拼出这个地址就能接。

## 加新剧

三种方式，随便一种：

1. 在 `watch.txt` 加一行 `剧名 --slug 短名`，然后等 Actions 跑（每天 03:17 北京时间），或者手动点一次 workflow。
2. 本地跑：`python3 tools/fetch_series.py 剧名 --slug 短名`
3. 本地跑全清单：`python3 tools/fetch_series.py --manifest watch.txt`

抓完 `index.json` 会自动更新，直接 commit 即可。已有集不会重抓。

关键字参数：`--eps 1-12,15` 只抓部分集；不写 `--slug` 会按剧名算一个稳定哈希做目录名。

## 体积账（决定能放多少）

- 每集 XML 未压缩约 **1.3MB**（16,000 条量级）
- 一部 26 集的剧 ≈ **33MB**
- 仓库建议总量压在 1GB 内 → 约 **30 部剧**；再往上就别用 GitHub 了

超了之后的去处（都还是静态直链，spider 不用改）：

| 方案 | 容量 | 说明 |
|---|---|---|
| Cloudflare R2 + 自定义域 | 免费 10GB，出网不收流量费 | 仓库只管抓，文件扔 R2，URL 换成自己的域 |
| 自己的托管机 / NAS + 反代 | 看盘 | 就是之前那套 `pool.py`，数据目录指过去 |
| Cloudflare Pages | 跟仓库同体量 | 从本仓库直接部署，等于自带 CDN |

## 注意

- 仓库必须 **public**，jsDelivr 和 raw 才能直读。
- jsDelivr 对 `@main` 上新推的文件可能延迟缓存几分钟到几小时，这段时间用 `gh-proxy + raw` 那条。
- 这些是**真静态文件**，不存在过期、签名、失效；仓库在、文件在、链接就在。
