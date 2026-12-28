# -*- coding: utf-8 -*-
"""电影天堂式弹幕调色盘：取自真实截图取色，原色按最近色映射，字号固定 32"""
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
