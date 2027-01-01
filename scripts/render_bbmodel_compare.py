#!/usr/bin/env python3
"""
Standalone 4-row orthographic Z-buffered comparison renderer for Blockbench (.bbmodel) files.

Renders each model as a column with 4 rows:
  1. 3D Clay Geometry (Front 45 deg) - pure structure, symmetry & angled silhouette
  2. 3D Textured Skin (Front 45 deg) - per-pixel nearest-neighbor UV render
  3. 3D Textured Skin (Back 45 deg)  - back-side completeness
  4. 2D Skin Texture Atlas           - embedded PNG over checkerboard + stats

Usage:
  python scripts/render_bbmodel_compare.py --models-dir ./models --out ./images/astral_construct_4way_full_compare.png
  python scripts/render_bbmodel_compare.py model_a.bbmodel model_b.bbmodel --out compare.png
"""

import argparse
import base64
import io
import json
import math
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# Preferred display order for known Astral Construct benchmark suffixes
PREFERRED_ORDER = [
    "kimi3.1pro-db",
    "glm5.4-db",
    "dsv4.1-f-1214-db",
    "dsv4.1-f-1214-wb",
]

# Standard Blockbench cube face definitions:
# Vertex index mapping for cube [from, to]:
#   0:(fx,fy,fz) 1:(tx,fy,fz) 2:(tx,ty,fz) 3:(fx,ty,fz)
#   4:(fx,fy,tz) 5:(tx,fy,tz) 6:(tx,ty,tz) 7:(fx,ty,tz)
FACES_DEF = [
    ("south", (4, 5, 6, 7), ((0, 1), (1, 1), (1, 0), (0, 0))),  # +Z front
    ("north", (1, 0, 3, 2), ((0, 1), (1, 1), (1, 0), (0, 0))),  # -Z back
    ("east",  (5, 1, 2, 6), ((0, 1), (1, 1), (1, 0), (0, 0))),  # +X right
    ("west",  (0, 4, 7, 3), ((0, 1), (1, 1), (1, 0), (0, 0))),  # -X left
    ("up",    (3, 7, 6, 2), ((0, 0), (0, 1), (1, 1), (1, 0))),  # +Y top
    ("down",  (0, 1, 5, 4), ((0, 1), (1, 1), (1, 0), (0, 0))),  # -Y bottom
]


def load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        # Windows
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        # Linux
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for fp in candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except OSError:
                continue
    return ImageFont.load_default()


def rot_pt(p: Tuple[float, float, float], orig: List[float], rot_deg: List[float]) -> Tuple[float, float, float]:
    x, y, z = p[0] - orig[0], p[1] - orig[1], p[2] - orig[2]
    rx, ry, rz = (math.radians(a) for a in rot_deg)
    if abs(rx) > 1e-6:
        c, s = math.cos(rx), math.sin(rx)
        y, z = y * c - z * s, y * s + z * c
    if abs(ry) > 1e-6:
        c, s = math.cos(ry), math.sin(ry)
        x, z = x * c + z * s, -x * s + z * c
    if abs(rz) > 1e-6:
        c, s = math.cos(rz), math.sin(rz)
        x, y = x * c - y * s, x * s + y * c
    return (x + orig[0], y + orig[1], z + orig[2])


def collect_transforms(outliner: list, groups_by_uuid: dict, parent_chain: list) -> dict:
    res = {}
    for item in outliner:
        if isinstance(item, str):
            res[item] = list(parent_chain)
        elif isinstance(item, dict):
            gu = item.get("uuid")
            g = groups_by_uuid.get(gu, item)
            orig = g.get("origin", [0, 0, 0])
            rot = g.get("rotation", [0, 0, 0])
            chain = [(orig, rot)] + parent_chain
            res.update(collect_transforms(item.get("children", []), groups_by_uuid, chain))
    return res


def load_model(bb_path: Path, glb_path: Optional[Path]):
    with bb_path.open("r", encoding="utf-8") as f:
        d = json.load(f)

    tex_img: Optional[Image.Image] = None
    if d.get("textures"):
        src = d["textures"][0].get("source", "")
        if "," in src:
            tex_img = Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1]))).convert("RGBA")

    res_info = d.get("resolution", {})
    tw = int(res_info.get("width", tex_img.width if tex_img else 128))
    th = int(res_info.get("height", tex_img.height if tex_img else 128))

    groups_by_uuid = {g.get("uuid"): g for g in d.get("groups", []) if isinstance(g, dict)}
    chains = collect_transforms(d.get("outliner", []), groups_by_uuid, [])
    cubes = [e for e in d.get("elements", []) if e.get("type", "cube") == "cube"]
    anims = [a.get("name", "") for a in d.get("animations", [])]

    cube_data = []
    all_pts = []
    uv_tiles = set()
    max_u = max_v = 0.0

    for c in cubes:
        fx, fy, fz = c["from"]
        tx, ty, tz = c["to"]
        verts = [
            (fx, fy, fz), (tx, fy, fz), (tx, ty, fz), (fx, ty, fz),
            (fx, fy, tz), (tx, fy, tz), (tx, ty, tz), (fx, ty, tz),
        ]
        corig = c.get("origin", [0, 0, 0])
        crot = c.get("rotation", [0, 0, 0])
        chain = [(corig, crot)] + chains.get(c.get("uuid"), [])
        wverts = []
        for v in verts:
            p = v
            for o, r in chain:
                if any(abs(a) > 1e-5 for a in r):
                    p = rot_pt(p, o, r)
            wverts.append(p)
        all_pts.extend(wverts)
        faces = c.get("faces", {})
        for finfo in faces.values():
            uv = finfo.get("uv")
            if uv and len(uv) == 4:
                uv_tiles.add(tuple(round(x, 2) for x in uv))
                max_u = max(max_u, uv[0], uv[2])
                max_v = max(max_v, uv[1], uv[3])
        cube_data.append((wverts, faces))

    pts_arr = np.array(all_pts, dtype=np.float32) if all_pts else np.zeros((1, 3), dtype=np.float32)
    mn = pts_arr.min(axis=0)
    mx = pts_arr.max(axis=0)
    dims = mx - mn

    if tex_img is not None:
        ta = np.array(tex_img)
        mask = ta[:, :, 3] > 0
        cov_pct = float(mask.sum()) / float(ta.shape[0] * ta.shape[1]) * 100.0
        rgb_active = ta[:, :, :3][mask]
        uniq_cols = len(np.unique(rgb_active.reshape(-1, 3), axis=0)) if len(rgb_active) > 0 else 0
        tex_sz = (tex_img.width, tex_img.height)
    else:
        cov_pct, uniq_cols, tex_sz = 0.0, 0, (0, 0)

    angled = sum(1 for c in cubes if any(abs(a) > 0.01 for a in c.get("rotation", [0, 0, 0])))
    stats = {
        "cubes": len(cubes),
        "angled": angled,
        "groups": len(groups_by_uuid),
        "anims": anims,
        "uv_tiles": len(uv_tiles),
        "glb_kb": glb_path.stat().st_size / 1024.0 if (glb_path and glb_path.exists()) else 0.0,
        "bb_kb": bb_path.stat().st_size / 1024.0,
        "tex_sz": tex_sz,
        "cov_pct": cov_pct,
        "uniq_cols": uniq_cols,
        "dims": (float(dims[0]), float(dims[1]), float(dims[2])),
        "min_y": float(mn[1]),
        "max_y": float(mx[1]),
    }
    return cube_data, tex_img, tw, th, stats


def draw_line_z(color_buf, z_buf, x0, y0, z0, x1, y1, z1, col, eps=0.12):
    dx, dy = x1 - x0, y1 - y0
    steps = int(max(abs(dx), abs(dy))) + 1
    if steps <= 0:
        return
    t = np.linspace(0.0, 1.0, steps, dtype=np.float32)
    xs = np.rint(x0 + dx * t).astype(np.int32)
    ys = np.rint(y0 + dy * t).astype(np.int32)
    zs = (z0 + (z1 - z0) * t) + eps
    h, w, _ = color_buf.shape
    ok = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    xs, ys, zs = xs[ok], ys[ok], zs[ok]
    hit = zs >= z_buf[ys, xs]
    if np.any(hit):
        color_buf[ys[hit], xs[hit]] = col


def render_zbuf(cube_data, tex_img, tw, th, yaw_deg, pitch_deg, w=340, h=340, clay=False, bg=(22, 26, 36)):
    cy, sy = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    cp, sp = math.cos(math.radians(pitch_deg)), math.sin(math.radians(pitch_deg))

    def cam_xform(pt):
        x, y, z = pt
        x1 = x * cy + z * sy
        z1 = -x * sy + z * cy
        y2 = y * cp - z1 * sp
        z2 = y * sp + z1 * cp
        return (x1, y2, z2)

    all_c = []
    xcubes = []
    for wverts, faces in cube_data:
        cv = [cam_xform(p) for p in wverts]
        all_c.extend(cv)
        xcubes.append((cv, faces))

    pts = np.array(all_c, dtype=np.float32)
    xmin, ymin = pts[:, 0].min(), pts[:, 1].min()
    xmax, ymax = pts[:, 0].max(), pts[:, 1].max()
    span = max(xmax - xmin, ymax - ymin, 10.0)
    sc = min(w * 0.78, h * 0.78) / span
    cx = (xmin + xmax) * 0.5
    cy_pt = (ymin + ymax) * 0.5

    def to_scr(p):
        return (w * 0.5 + (p[0] - cx) * sc, h * 0.52 - (p[1] - cy_pt) * sc, p[2])

    color_buf = np.zeros((h, w, 3), dtype=np.uint8)
    color_buf[:, :] = bg
    z_buf = np.full((h, w), -1e9, dtype=np.float32)

    tex_arr = np.array(tex_img) if (tex_img is not None and not clay) else None
    tex_w_px = tex_arr.shape[1] if tex_arr is not None else 1
    tex_h_px = tex_arr.shape[0] if tex_arr is not None else 1
    sx_uv = tex_w_px / float(tw or tex_w_px)
    sy_uv = tex_h_px / float(th or tex_h_px)

    lx, ly, lz = 0.35, 0.58, 0.73
    llen = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / llen, ly / llen, lz / llen

    edges_to_draw = []
    for cv, cfaces in xcubes:
        sv = [to_scr(p) for p in cv]
        for fname, idxs, uvc in FACES_DEF:
            p0, p1, p2, _ = [cv[i] for i in idxs]
            ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
            nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
            if nz < 0:
                nx, ny, nz = -nx, -ny, -nz

            ndotl = max(0.0, nx * lx + ny * ly + nz * lz)
            if clay:
                shade = 0.42 + 0.58 * ndotl
                base_col = np.array([205.0, 214.0, 226.0], dtype=np.float32) * shade
                uv = (0, 0, 1, 1)
            else:
                shade = 0.62 + 0.38 * ndotl
                uv = cfaces.get(fname, {}).get("uv", [0, 0, 1, 1])
                if not uv or len(uv) < 4:
                    uv = [0, 0, 1, 1]

            u0, v0, u1, v1 = uv[0], uv[1], uv[2], uv[3]
            q_uvs = [(u0 if c_x == 0 else u1, v0 if c_y == 0 else v1) for c_x, c_y in uvc]
            s_quad = [sv[i] for i in idxs]

            for tri_i in ((0, 1, 2), (0, 2, 3)):
                t0, t1, t2 = s_quad[tri_i[0]], s_quad[tri_i[1]], s_quad[tri_i[2]]
                uv0, uv1, uv2 = q_uvs[tri_i[0]], q_uvs[tri_i[1]], q_uvs[tri_i[2]]
                minx = max(0, int(math.floor(min(t0[0], t1[0], t2[0]))))
                maxx = min(w - 1, int(math.ceil(max(t0[0], t1[0], t2[0]))))
                miny = max(0, int(math.floor(min(t0[1], t1[1], t2[1]))))
                maxy = min(h - 1, int(math.ceil(max(t0[1], t1[1], t2[1]))))
                if minx > maxx or miny > maxy:
                    continue
                denom = (t1[1] - t2[1]) * (t0[0] - t2[0]) + (t2[0] - t1[0]) * (t0[1] - t2[1])
                if abs(denom) < 1e-6:
                    continue
                inv_d = 1.0 / denom
                gx, gy = np.meshgrid(
                    np.arange(minx, maxx + 1, dtype=np.float32) + 0.5,
                    np.arange(miny, maxy + 1, dtype=np.float32) + 0.5,
                )
                w0 = ((t1[1] - t2[1]) * (gx - t2[0]) + (t2[0] - t1[0]) * (gy - t2[1])) * inv_d
                w1 = ((t2[1] - t0[1]) * (gx - t2[0]) + (t0[0] - t2[0]) * (gy - t2[1])) * inv_d
                w2 = 1.0 - w0 - w1
                inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
                if not np.any(inside):
                    continue
                z_val = w0 * t0[2] + w1 * t1[2] + w2 * t2[2]
                sub_z = z_buf[miny:maxy + 1, minx:maxx + 1]
                upd = inside & (z_val > sub_z)
                if not np.any(upd):
                    continue

                if clay or tex_arr is None:
                    sub_z[upd] = z_val[upd]
                    color_buf[miny:maxy + 1, minx:maxx + 1][upd] = np.clip(base_col, 0, 255).astype(np.uint8)
                else:
                    uu = w0[upd] * uv0[0] + w1[upd] * uv1[0] + w2[upd] * uv2[0]
                    vv = w0[upd] * uv0[1] + w1[upd] * uv1[1] + w2[upd] * uv2[1]
                    pu = np.clip(np.floor(uu * sx_uv).astype(np.int32), 0, tex_w_px - 1)
                    pv = np.clip(np.floor(vv * sy_uv).astype(np.int32), 0, tex_h_px - 1)
                    sampled = tex_arr[pv, pu]
                    alpha_ok = sampled[:, 3] > 20
                    if not np.any(alpha_ok):
                        continue
                    ys_all, xs_all = np.where(upd)
                    ys_ok = ys_all[alpha_ok]
                    xs_ok = xs_all[alpha_ok]
                    sub_z[ys_ok, xs_ok] = z_val[upd][alpha_ok]
                    rgb = np.clip(sampled[alpha_ok, :3].astype(np.float32) * shade, 0, 255).astype(np.uint8)
                    color_buf[miny + ys_ok, minx + xs_ok] = rgb

            if clay:
                for ei in ((0, 1), (1, 2), (2, 3), (3, 0)):
                    edges_to_draw.append((s_quad[ei[0]], s_quad[ei[1]]))

    if clay:
        edge_col = np.array([34, 42, 58], dtype=np.uint8)
        for a, b in edges_to_draw:
            draw_line_z(color_buf, z_buf, a[0], a[1], a[2], b[0], b[1], b[2], edge_col, eps=0.12)

    return Image.fromarray(color_buf, mode="RGB")


def render_atlas(tex_img: Optional[Image.Image], stats: dict, font_sub, w=340, h=240) -> Image.Image:
    bg = Image.new("RGB", (w, h), (22, 26, 36))
    draw = ImageDraw.Draw(bg)
    if tex_img is None:
        draw.text((w // 2 - 40, h // 2), "NO TEXTURE", fill=(255, 100, 100), font=font_sub)
        return bg
    pad_top, pad_bot = 12, 38
    box_w, box_h = w - 28, h - pad_top - pad_bot
    tw, th = tex_img.size
    sc = min(box_w / float(tw), box_h / float(th))
    nw, nh = max(1, int(round(tw * sc))), max(1, int(round(th * sc)))
    ox, oy = (w - nw) // 2, pad_top + (box_h - nh) // 2
    chk = 10
    for yy in range(oy, oy + nh, chk):
        for xx in range(ox, ox + nw, chk):
            c = (44, 50, 64) if (((xx - ox) // chk + (yy - oy) // chk) % 2 == 0) else (30, 35, 46)
            draw.rectangle([xx, yy, min(ox + nw - 1, xx + chk - 1), min(oy + nh - 1, yy + chk - 1)], fill=c)
    scaled = tex_img.resize((nw, nh), resample=Image.NEAREST)
    bg.paste(scaled, (ox, oy), mask=scaled.split()[3])
    draw.rectangle([ox - 1, oy - 1, ox + nw, oy + nh], outline=(90, 110, 145), width=1)
    txt = f"{tw}x{th} | 覆盖率 {stats['cov_pct']:.1f}% | 色数 {stats['uniq_cols']}"
    draw.text((14, h - 28), txt, fill=(185, 220, 255), font=font_sub)
    return bg


def short_label(stem: str) -> str:
    for suf in PREFERRED_ORDER:
        if stem.endswith(suf):
            return suf
    parts = stem.split("_")
    return parts[-1] if parts else stem


def discover_models(models_dir: Optional[Path], explicit: List[str]) -> List[Tuple[str, Path, Optional[Path]]]:
    pairs: List[Tuple[str, Path, Optional[Path]]] = []
    if explicit:
        for raw in explicit:
            p = Path(raw).resolve()
            glb = p.with_suffix(".glb")
            if not glb.exists():
                alt = p.parent.parent / "glb" / (p.stem + ".glb")
                glb = alt if alt.exists() else None
            pairs.append((short_label(p.stem), p, glb))
        return pairs

    if models_dir is None:
        return []
    bb_dir = models_dir / "bbmodel" if (models_dir / "bbmodel").is_dir() else models_dir
    glb_dir = models_dir / "glb" if (models_dir / "glb").is_dir() else models_dir
    for p in sorted(bb_dir.glob("*.bbmodel")):
        glb = glb_dir / (p.stem + ".glb")
        pairs.append((short_label(p.stem), p, glb if glb.exists() else None))

    def order_key(item):
        lbl = item[0]
        return (PREFERRED_ORDER.index(lbl) if lbl in PREFERRED_ORDER else 999, lbl)

    pairs.sort(key=order_key)
    return pairs


def main():
    parser = argparse.ArgumentParser(description="Render 4-row comparison sheet for Blockbench .bbmodel files.")
    parser.add_argument("models", nargs="*", help="Explicit .bbmodel file paths.")
    parser.add_argument("--models-dir", type=Path, default=None, help="Directory containing bbmodel/ and glb/ folders.")
    parser.add_argument("--out", type=Path, default=Path("compare.png"), help="Output PNG path.")
    parser.add_argument("--title", default="星灵构造体", help="Header title.")
    parser.add_argument("--subtitle", default="四模型全维度对比", help="Header subtitle.")
    args = parser.parse_args()

    pairs = discover_models(args.models_dir, args.models)
    if not pairs:
        print("ERROR: No .bbmodel files found.", file=sys.stderr)
        sys.exit(2)

    font_title = load_font(17)
    font_sub = load_font(12)
    font_row = load_font(14)

    left_w, col_w = 148, 340
    header_h, row_h_3d, row_h_atlas = 74, 340, 240
    total_w = left_w + col_w * len(pairs)
    total_h = header_h + row_h_3d * 3 + row_h_atlas

    sheet = Image.new("RGB", (total_w, total_h), (14, 17, 24))
    draw = ImageDraw.Draw(sheet)

    draw.rectangle([0, 0, left_w - 1, header_h - 1], fill=(22, 27, 38), outline=(55, 68, 92))
    draw.text((14, 16), args.title, fill=(240, 246, 255), font=font_title)
    draw.text((14, 42), args.subtitle, fill=(148, 197, 255), font=font_sub)

    row_specs = [
        (header_h, row_h_3d, "纯几何白模", "45° 正前\n看结构/对称/斜角"),
        (header_h + row_h_3d, row_h_3d, "贴皮成品图", "45° 正前\n像素UV实渲染"),
        (header_h + row_h_3d * 2, row_h_3d, "贴皮背面图", "45° 正后\n看背面完整度"),
        (header_h + row_h_3d * 3, row_h_atlas, "2D 皮肤贴图", "内嵌PNG原图\n利用率与色阶"),
    ]
    for y0, rh, title, desc in row_specs:
        draw.rectangle([0, y0, left_w - 1, y0 + rh - 1], fill=(20, 24, 34), outline=(50, 62, 84))
        draw.text((14, y0 + rh // 2 - 28), title, fill=(235, 242, 255), font=font_row)
        draw.text((14, y0 + rh // 2 - 2), desc, fill=(145, 165, 195), font=font_sub)

    for i, (label, bb_p, glb_p) in enumerate(pairs):
        cube_data, tex_img, tw, th, st = load_model(bb_p, glb_p)
        print(
            f"[{label}] cubes={st['cubes']} angled={st['angled']} groups={st['groups']} "
            f"uv_tiles={st['uv_tiles']} glb={st['glb_kb']:.1f}KB bb={st['bb_kb']:.1f}KB "
            f"tex={st['tex_sz'][0]}x{st['tex_sz'][1]} cov={st['cov_pct']:.1f}% colors={st['uniq_cols']} "
            f"bbox=({st['dims'][0]:.1f}x{st['dims'][1]:.1f}x{st['dims'][2]:.1f}) minY={st['min_y']:.1f}"
        )

        x0 = left_w + i * col_w
        is_top = "1214" in label
        hdr_bg = (30, 44, 62) if is_top else (28, 32, 44)
        accent = (110, 231, 183) if is_top else (251, 191, 36)
        draw.rectangle([x0, 0, x0 + col_w - 1, header_h - 1], fill=hdr_bg, outline=(62, 76, 102))
        draw.text((x0 + 12, 10), label, fill=accent, font=font_title)
        draw.text(
            (x0 + 12, 34),
            f"方块 {st['cubes']} | 斜角 {st['angled']} | 组 {st['groups']} | 动画 {len(st['anims'])}",
            fill=(220, 232, 248),
            font=font_sub,
        )
        draw.text(
            (x0 + 12, 52),
            f"GLB {st['glb_kb']:.1f}KB | 尺寸 {st['dims'][0]:.1f}×{st['dims'][1]:.1f}×{st['dims'][2]:.1f} | minY {st['min_y']:.1f}",
            fill=(165, 190, 220),
            font=font_sub,
        )

        im_clay = render_zbuf(cube_data, tex_img, tw, th, 35, 18, col_w, row_h_3d, clay=True)
        im_front = render_zbuf(cube_data, tex_img, tw, th, 35, 18, col_w, row_h_3d, clay=False)
        im_back = render_zbuf(cube_data, tex_img, tw, th, 215, 18, col_w, row_h_3d, clay=False)
        im_atlas = render_atlas(tex_img, st, font_sub, col_w, row_h_atlas)

        sheet.paste(im_clay, (x0, header_h))
        sheet.paste(im_front, (x0, header_h + row_h_3d))
        sheet.paste(im_back, (x0, header_h + row_h_3d * 2))
        sheet.paste(im_atlas, (x0, header_h + row_h_3d * 3))

        for ry, rh in (
            (header_h, row_h_3d),
            (header_h + row_h_3d, row_h_3d),
            (header_h + row_h_3d * 2, row_h_3d),
            (header_h + row_h_3d * 3, row_h_atlas),
        ):
            draw.rectangle([x0, ry, x0 + col_w - 1, ry + rh - 1], outline=(50, 62, 84), width=1)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out)
    print(f"SAVED: {args.out} ({args.out.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
