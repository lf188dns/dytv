# -*- coding: utf-8 -*-
"""电影天堂式弹幕调色盘（取自真实截图取色），原色按最近色映射，字号固定 32"""
PALETTE = [
    (190, 100, 100),   # 砖红   #BE6464
    (160, 90, 90),     # 暗红   #A05A5A
    (160, 200, 140),   # 浅绿   #A0C88C
    (200, 170, 110),   # 米黄   #C8AA6E
    (200, 200, 200),   # 浅灰   #C8C8C8
    (220, 220, 220),   # 近白   #DCDCDC
    (200, 150, 140),   # 浅粉   #C8968C
    (150, 130, 190),   # 淡紫   #9682BE
    (150, 190, 200),   # 淡青   #96BEC8
    (120, 160, 170),   # 蓝灰   #78A0AA
]


def _pack(c):
    r, g, b = c
    v = (r << 16) | (g << 8) | b
    return v - (1 << 32) if v >= (1 << 31) else v


PALETTE_INT = [_pack(c) for c in PALETTE]


def nearest(color_int):
    """把任意 RGB 映射到调色盘里最接近的颜色"""
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    best, bi = 1 << 30, 0
    for i, (pr, pg, pb) in enumerate(PALETTE):
        d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
        if d < best:
            best, bi = d, i
    return PALETTE_INT[bi]
