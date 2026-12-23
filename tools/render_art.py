"""渲染界面上的 3D 装饰图：登录页主图、仪表盘台座、空白页的图、指标和各页标题的图标。图里没有数据和文字。

    blender -b -P tools/render_art.py -- frontend/src/assets/art [名字 ...]

用 Blender 5.3 做的。不带名字就全部重渲。
"""
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

ARGS = sys.argv[sys.argv.index("--") + 1:]
OUT = Path(ARGS[0]).resolve()
ONLY = ARGS[1:]


def rgb(code):
    """'#2f62f0' 转成线性颜色。"""
    c = [int(code[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return (*[x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c], 1.0)


def mat(name, color, rough=0.28, glass=0.0, glow=0.0, coat=0.6):
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = rgb(color)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Coat Weight"].default_value = coat
    b.inputs["Coat Roughness"].default_value = 0.08
    b.inputs["Transmission Weight"].default_value = glass
    b.inputs["IOR"].default_value = 1.25
    if glow:
        b.inputs["Emission Color"].default_value = rgb(color)
        b.inputs["Emission Strength"].default_value = glow
    return m


def finish(obj, material, bevel=0.0, smooth=True):
    obj.data.materials.append(material)
    if bevel:
        mod = obj.modifiers.new("bevel", "BEVEL")
        mod.width, mod.segments, mod.limit_method = bevel, 5, "ANGLE"
    if smooth:
        for p in obj.data.polygons:
            p.use_smooth = True
        obj.data.set_sharp_from_angle(angle=math.radians(40))
    return obj


def prism(points, depth, material, at=(0, 0, 0), bevel=0.06, rot=(0, 0, 0)):
    """把 XZ 平面上的轮廓挤出 depth 厚，正面朝 -Y（朝镜头）。"""
    n = len(points)
    verts = [(x, -depth / 2, z) for x, z in points] + [(x, depth / 2, z) for x, z in points]
    faces = [list(range(n)), list(range(2 * n - 1, n - 1, -1))]
    faces += [[i, i + n, (i + 1) % n + n, (i + 1) % n] for i in range(n)]
    mesh = bpy.data.meshes.new("prism")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("prism", mesh)
    bpy.context.collection.objects.link(obj)
    obj.location, obj.rotation_euler = at, rot
    return finish(obj, material, bevel)


def rounded(w, h, r, cx=0.0, cz=0.0, seg=10):
    """圆角矩形的轮廓，逆时针。"""
    pts = []
    for ox, oz, start in ((w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90),
                          (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)):
        for i in range(seg + 1):
            a = math.radians(start + 90 * i / seg)
            pts.append((cx + ox + r * math.cos(a), cz + oz + r * math.sin(a)))
    return pts


def stroke(path, width):
    """折线加宽成轮廓（打勾用）。"""
    def side(sign):
        out = []
        for i, p in enumerate(path):
            a = Vector(path[max(i - 1, 0)])
            b = Vector(path[min(i + 1, len(path) - 1)])
            d = (b - a).normalized()
            k = 1.0
            if 0 < i < len(path) - 1:
                d1 = (Vector(p) - a).normalized()
                k = 1 / max(d.dot(d1), 0.35)
            out.append((p[0] - d.y * width / 2 * k * sign, p[1] + d.x * width / 2 * k * sign))
        return out
    return side(1) + side(-1)[::-1]


def star(r, inner, n=4):
    return [((r if i % 2 == 0 else inner) * math.cos(math.pi / 2 + math.pi * i / n),
             (r if i % 2 == 0 else inner) * math.sin(math.pi / 2 + math.pi * i / n)) for i in range(n * 2)]


def cylinder(radius, depth, material, at, bevel=0.05, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=radius, depth=depth, location=at, rotation=rot)
    return finish(bpy.context.object, material, bevel)


def ball(radius, material, at):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=radius, location=at)
    return finish(bpy.context.object, material)


def ring(major, minor, material, at, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=major, minor_radius=minor, major_segments=128,
                                     minor_segments=24, location=at, rotation=rot)
    return finish(bpy.context.object, material)


def stage(size, samples=160):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            for d in prefs.devices:
                d.use = d.type == kind
            scene.cycles.device = "GPU"
            break
        except TypeError:
            continue
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.film_transparent_glass = True
    scene.render.film_transparent = True
    scene.render.resolution_x, scene.render.resolution_y = size
    scene.view_settings.view_transform = "Standard"  # 浅色要亮，AgX 会发灰
    s = scene.render.image_settings
    s.file_format, s.color_mode, s.quality = "WEBP", "RGBA", 88

    world = bpy.data.worlds.new("w")
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = rgb("#dfe9ff")
    bg.inputs["Strength"].default_value = 0.75
    scene.world = world
    for at, power, color, size_ in (((-5, -6, 7), 520, "#ffffff", 5), ((6, -3, 3), 220, "#cfe0ff", 4),
                                    ((1, 5, 5), 300, "#d8c8ff", 3)):
        light = bpy.data.lights.new("l", "AREA")
        light.energy, light.color, light.size = power, rgb(color)[:3], size_
        obj = bpy.data.objects.new("l", light)
        scene.collection.objects.link(obj)
        obj.location = at
        obj.rotation_euler = (-Vector(at)).to_track_quat("-Z", "Y").to_euler()
    return scene


def shoot(scene, name, target, distance, elevation, azimuth=0, lens=70, ortho=0.0):
    cam = bpy.data.cameras.new("c")
    cam.lens = lens
    if ortho:
        cam.type, cam.ortho_scale = "ORTHO", ortho
    obj = bpy.data.objects.new("c", cam)
    scene.collection.objects.link(obj)
    el, az = math.radians(elevation), math.radians(azimuth)
    offset = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el))) * distance
    obj.location = Vector(target) + offset
    obj.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
    scene.camera = obj
    scene.render.filepath = str(OUT / f"{name}.webp")
    bpy.ops.render.render(write_still=True)


def login():
    scene = stage((1200, 1100), samples=256)
    white = mat("white", "#f4f7ff", rough=0.22)
    pale = mat("pale", "#b9ccff", rough=0.16, glass=0.55)
    blue = mat("blue", "#3f6ff5", rough=0.14, glass=0.35)
    deep = mat("deep", "#2f56e0", rough=0.3)
    violet = mat("violet", "#8d6bf0", rough=0.2)
    teal = mat("teal", "#19c3ad", rough=0.2)
    orange = mat("orange", "#ff9d4d", rough=0.25)
    glow = mat("glow", "#7aa6ff", glow=2.2)
    ink = mat("ink", "#ffffff", rough=0.35, glow=0.35)

    # 台座
    cylinder(2.75, 0.34, pale, (0, 0, -1.93), bevel=0.14)
    cylinder(2.1, 0.3, white, (0, 0, -1.6), bevel=0.12)
    ring(1.86, 0.035, glow, (0, 0, -1.43))
    ring(3.25, 0.018, mat("orbit", "#8fb0ff", glow=0.8), (0, 0, -1.55), rot=(math.radians(3), math.radians(-5), 0))

    # AI 的回答气泡
    bubble = rounded(3.1, 2.3, 0.55, 0, 0.35)
    tail = [(-0.95, -0.8), (-1.02, -1.3), (-0.3, -0.8)]
    cut = next(i for i, (x, z) in enumerate(bubble) if z < -0.79 and x > -0.95)
    prism(bubble[:cut] + tail + bubble[cut:], 0.5, blue, at=(0, 0, 0.05), bevel=0.14, rot=(0, 0, math.radians(-7)))
    for z, w, x in ((0.85, 1.9, -0.18), (0.38, 2.15, -0.05), (-0.09, 1.35, -0.45)):
        prism(rounded(w, 0.22, 0.11, x, 0), 0.12, ink, at=(0, -0.34, z), bevel=0.05, rot=(0, 0, math.radians(-7)))
    prism(star(0.42, 0.13), 0.16, mat("spark", "#ffe08a", glow=0.9), at=(1.22, -0.62, 1.55), bevel=0.04)
    prism(star(0.2, 0.065), 0.1, ink, at=(0.82, -0.6, 1.95), bevel=0.02)

    # 右上：趋势卡片
    tilt = (0, 0, math.radians(-20))
    prism(rounded(1.55, 1.25, 0.24), 0.14, white, at=(2.3, 0.15, 0.95), bevel=0.05, rot=tilt)
    for i, (h, m) in enumerate(((0.36, pale), (0.56, blue), (0.82, violet))):
        x = -0.4 + i * 0.4
        c, s = math.cos(tilt[2]), math.sin(tilt[2])
        prism(rounded(0.24, h, 0.1), 0.12, m, at=(2.3 + x * c + 0.12 * s, 0.15 + x * s - 0.12 * c, 0.52 + h / 2),
              bevel=0.04, rot=tilt)

    # 左：打勾的圆章
    cylinder(0.66, 0.24, teal, (-2.25, -0.35, 0.55), bevel=0.09, rot=(math.radians(90), 0, math.radians(18)))
    prism(stroke([(-0.3, 0.0), (-0.08, -0.22), (0.32, 0.22)], 0.16), 0.1, ink,
          at=(-2.21, -0.52, 0.55), bevel=0.035, rot=(0, 0, math.radians(18)))

    # 右下：放大镜
    lens_at = Vector((1.75, -1.35, -0.45))
    ring(0.52, 0.11, violet, lens_at, rot=(math.radians(90), 0, 0))
    cylinder(0.5, 0.05, mat("lens", "#e6eeff", rough=0.05, glass=0.92), lens_at, rot=(math.radians(90), 0, 0))
    cylinder(0.12, 0.8, deep, lens_at + Vector((0.6, 0, -0.6)), bevel=0.06, rot=(0, math.radians(-45), 0))

    for r, m, at in ((0.24, violet, (-1.9, -0.9, 1.75)), (0.15, orange, (-2.75, -0.2, -0.55)),
                     (0.19, blue, (2.65, -0.6, -0.95)), (0.11, teal, (0.2, -1.2, 2.3)),
                     (0.3, pale, (-1.65, -1.55, -1.05))):
        ball(r, m, at)

    shoot(scene, "login", target=(0, 0, 0.02), distance=17, elevation=17, azimuth=-6, lens=85)


def tile(color):
    """图标底座：一块圆角厚方片。"""
    prism(rounded(2.3, 2.3, 0.62), 0.55, mat("tile", color, rough=0.18), bevel=0.2)


def icon(name, color, draw):
    scene = stage((192, 192), samples=128)
    tile(color)
    draw(mat("ink", "#ffffff", rough=0.3, glow=0.25), mat("shade", color, rough=0.2))
    shoot(scene, name, target=(0, 0, 0), distance=12, elevation=20, azimuth=-24, ortho=2.95)


def mention(ink, shade):
    pts = rounded(1.45, 1.05, 0.34, 0, 0.1)
    cut = next(i for i, (x, z) in enumerate(pts) if z < -0.42 and x > -0.45)
    prism(pts[:cut] + [(-0.46, -0.42), (-0.5, -0.72), (-0.08, -0.42)] + pts[cut:], 0.22, ink, at=(0, -0.36, 0))
    for x in (-0.34, 0.0, 0.34):
        ball(0.11, shade, (x, -0.47, 0.1))


def cite(ink, shade):
    # 两个引号
    for x in (-0.36, 0.36):
        cylinder(0.27, 0.22, ink, (x, -0.38, 0.14), bevel=0.06, rot=(math.radians(90), 0, 0))
        prism([(x - 0.01, 0.1), (x + 0.27, 0.1), (x + 0.2, -0.25), (x - 0.19, -0.5), (x - 0.02, -0.2)],
              0.22, ink, at=(0, -0.38, 0), bevel=0.04)


def article(ink, shade):
    prism([(-0.55, -0.72), (0.55, -0.72), (0.55, 0.38), (0.2, 0.73), (-0.55, 0.73)], 0.2, ink, at=(0, -0.36, 0))
    for z, w in ((0.3, 0.5), (0.02, 0.76), (-0.26, 0.76), (-0.52, 0.5)):
        prism(rounded(w, 0.11, 0.055, -0.38 + w / 2, z), 0.08, shade, at=(0, -0.47, 0), bevel=0.02)


def todo(ink, shade):
    # 铃铛
    half = [(0.0, 0.66), (0.2, 0.62), (0.34, 0.5), (0.44, 0.28), (0.46, -0.1), (0.54, -0.26), (0.66, -0.34)]
    prism(half + [(0.66, -0.42), (-0.66, -0.42)] + [(-x, z) for x, z in half[:0:-1]], 0.26, ink,
          at=(0, -0.38, 0.02), bevel=0.05)
    ball(0.14, ink, (0, -0.4, 0.74))
    ball(0.17, ink, (0, -0.4, -0.55))


UP = (math.radians(90), 0, 0)  # 圆柱、圆环的正面朝镜头


def bar(ink, a, b, width, y=-0.38, depth=0.2):
    """从 a 到 b 的圆头粗线。"""
    a, b = Vector(a), Vector(b)
    d = b - a
    mid, ang = (a + b) / 2, math.atan2(d.y, d.x)
    prism(rounded(d.length + width, width, width / 2 - 0.001), depth, ink, at=(mid.x, y, mid.y), bevel=0.04,
          rot=(0, -ang, 0))


def lens(ink, x, z, r):
    ring(r, 0.1, ink, (x, -0.38, z), rot=UP)
    k = r * 0.72
    bar(ink, (x + k + 0.08, z - k - 0.08), (x + k + 0.4, z - k - 0.4), 0.22)


def questions(ink, shade):
    pts = [(math.cos(math.radians(a)) * 0.36, 0.34 + math.sin(math.radians(a)) * 0.36) for a in range(170, -61, -10)]
    prism(stroke(pts + [(0.02, -0.08), (0.0, -0.28)], 0.22), 0.22, ink, at=(0, -0.38, 0), bevel=0.05)
    ball(0.15, ink, (0, -0.38, -0.6))


def facts(ink, shade):
    for s in (-1, 1):  # 摊开的书
        pts = [(0.03, -0.5), (0.72, -0.36), (0.72, 0.58), (0.03, 0.44)]
        prism([(s * x, z) for x, z in (pts if s > 0 else pts[::-1])], 0.2, ink, at=(0, -0.38, 0))
        for z in (0.22, -0.02, -0.26):
            bar(shade, (s * 0.22, z + 0.03), (s * 0.55, z + 0.1), 0.08, y=-0.49, depth=0.06)


def runs(ink, shade):
    prism([(-0.4, -0.62), (0.68, 0.0), (-0.4, 0.62)], 0.26, ink, at=(0, -0.38, 0), bevel=0.11)


def reports(ink, shade):
    for x, h in ((-0.46, 0.55), (0.0, 0.9), (0.46, 1.3)):
        prism(rounded(0.3, h, 0.1, x, -0.65 + h / 2), 0.24, ink, at=(0, -0.38, 0), bevel=0.05)


def verify(ink, shade):
    prism([(-0.78, -0.55), (0.78, -0.55), (0.0, 0.78)], 0.22, ink, at=(0, -0.38, -0.02), bevel=0.1)
    bar(shade, (0, 0.3), (0, -0.08), 0.15, y=-0.5, depth=0.08)
    ball(0.09, shade, (0, -0.51, -0.33))


def inspection(ink, shade):
    top = [(0.82 * math.cos(math.radians(a)), 0.5 * math.sin(math.radians(a)) * abs(math.sin(math.radians(a))) ** 0.3)
           for a in range(0, 360, 10)]
    prism(top, 0.2, ink, at=(0, -0.36, 0), bevel=0.05)
    cylinder(0.32, 0.12, shade, (0, -0.48, 0), rot=UP)
    ball(0.09, ink, (0.1, -0.55, 0.11))


def goldset(ink, shade):
    prism(rounded(1.15, 1.45, 0.18), 0.2, ink, at=(0, -0.36, 0))
    prism(rounded(0.52, 0.24, 0.09, 0, 0.72), 0.3, ink, at=(0, -0.38, 0))
    prism(stroke([(-0.32, -0.02), (-0.08, -0.26), (0.34, 0.24)], 0.17), 0.1, shade, at=(0, -0.49, 0), bevel=0.03)


def goldruns(ink, shade):
    for s in (-1, 1):  # 奖牌
        bar(ink, (s * 0.12, 0.2), (s * 0.4, 0.75), 0.26, y=-0.32, depth=0.12)
    cylinder(0.52, 0.22, ink, (0, -0.4, -0.2), bevel=0.06, rot=UP)
    prism(star(0.33, 0.15, 5), 0.1, shade, at=(0, -0.54, -0.2), bevel=0.02)


def diagnose(ink, shade):
    lens(ink, -0.14, 0.14, 0.5)
    beat = [(-0.48, 0.12), (-0.3, 0.12), (-0.2, 0.34), (-0.06, -0.08), (0.02, 0.12), (0.2, 0.12)]
    for a, b in zip(beat, beat[1:]):
        bar(ink, a, b, 0.09, depth=0.09)


def where(ink, shade):
    pts = [(0.52 * math.cos(math.radians(a)), 0.2 + 0.52 * math.sin(math.radians(a))) for a in range(-28, 209, 8)]
    prism(pts + [(0.0, -0.78)], 0.24, ink, at=(0, -0.38, 0), bevel=0.06)
    cylinder(0.2, 0.1, shade, (0, -0.51, 0.2), bevel=0.03, rot=UP)


def content(ink, shade):
    c = math.sqrt(0.5)
    turn = lambda pts: [((x - z) * c, (x + z) * c) for x, z in pts]
    prism(turn(rounded(1.0, 0.34, 0.06, 0.16, 0)), 0.24, ink, at=(0, -0.38, 0), bevel=0.05)
    prism(turn([(-0.42, -0.17), (-0.42, 0.17), (-0.82, 0.0)][::-1]), 0.24, ink, at=(0, -0.38, 0), bevel=0.04)
    prism(turn(rounded(0.09, 0.36, 0.02, 0.4, 0)), 0.27, shade, at=(0, -0.38, 0), bevel=0.01)


def publish(ink, shade):
    prism([(-0.72, 0.02), (0.76, 0.7), (0.2, -0.74), (-0.02, -0.16)][::-1], 0.18, ink, at=(0, -0.38, 0), bevel=0.05)
    bar(shade, (0.02, -0.1), (0.5, 0.42), 0.07, y=-0.48, depth=0.05)


def replies(ink, shade):
    prism(rounded(1.0, 0.72, 0.26, -0.2, 0.3), 0.2, ink, at=(0, -0.33, 0))
    prism([(-0.5, 0.0), (-0.52, -0.28), (-0.12, 0.0)], 0.2, ink, at=(0, -0.33, 0), bevel=0.03)
    prism(rounded(0.92, 0.64, 0.24, 0.26, -0.3), 0.2, mat("pale2", "#dfe6ff", rough=0.3, glow=0.15), at=(0, -0.52, 0))
    for x in (0.0, 0.26, 0.52):
        ball(0.075, shade, (x, -0.63, -0.3))


def deploy(ink, shade):
    ring(0.68, 0.085, ink, (0, -0.4, 0), rot=UP)
    ring(0.68, 0.075, ink, (0, -0.4, 0), rot=UP).scale.x = 0.46
    for z, half in ((0.0, 0.66), (0.36, 0.56), (-0.36, 0.56)):
        bar(ink, (-half, z), (half, z), 0.11, depth=0.12, y=-0.4)


def retest(ink, shade):
    for s in (-1, 1):
        z = 0.28 * s
        bar(ink, (-0.55, z), (0.55, z), 0.17)
        bar(ink, (0.58 * s, z), (0.3 * s, z + 0.27), 0.17)
        bar(ink, (0.58 * s, z), (0.3 * s, z - 0.27), 0.17)


def plinth():
    """仪表盘柱子下面的玻璃台座。尺寸对着 dashboardCharts.tsx 里的画布：1 = 100 个单位，盘面半径 272。"""
    scene = stage((1280, 360), samples=224)
    cylinder(2.95, 0.16, mat("pale", "#b9ccff", rough=0.16, glass=0.55), (0, 0, -0.3), bevel=0.07)
    cylinder(2.72, 0.22, mat("white", "#f4f7ff", rough=0.2), (0, 0, -0.11), bevel=0.07)
    ring(2.56, 0.016, mat("glow", "#7aa6ff", glow=2.2), (0, 0, 0.0))
    shoot(scene, "plinth", target=(0, 0, -0.2), distance=20, elevation=math.degrees(math.asin(50 / 272)), ortho=6.4)


def empty():
    """还没有内容时的图：空文件盒上飘着一张纸。"""
    scene = stage((420, 340), samples=160)
    pale = mat("pale", "#b9ccff", rough=0.16, glass=0.4)
    white = mat("white", "#f4f7ff", rough=0.22)
    blue = mat("blue", "#3f6ff5", rough=0.16)
    prism(rounded(2.6, 1.3, 0.2, 0, -0.75), 0.1, pale, at=(0, 0.55, 0.12), bevel=0.04)
    prism(rounded(1.35, 1.7, 0.16), 0.08, white, at=(-0.1, 0.1, 0.55), bevel=0.03, rot=(0, math.radians(-8), 0))
    for z, w in ((0.95, 0.8), (0.65, 0.95), (0.35, 0.6)):
        prism(rounded(w, 0.11, 0.055, w / 2 - 0.5, 0), 0.05, pale, at=(-0.1 + (z - 0.55) * -0.14, 0.03, z), bevel=0.02,
              rot=(0, math.radians(-8), 0))
    prism(rounded(2.8, 1.2, 0.24, 0, -0.85), 0.14, blue, at=(0, -0.55, 0), bevel=0.06)
    prism(rounded(0.8, 0.16, 0.079, 0, -0.85), 0.08, white, at=(0, -0.66, 0), bevel=0.03)
    ball(0.15, mat("violet", "#8d6bf0", rough=0.2), (1.45, -0.2, 0.75))
    ball(0.1, mat("teal", "#19c3ad", rough=0.2), (-1.4, -0.3, 0.55))
    prism(star(0.24, 0.075), 0.1, mat("spark", "#ffe08a", glow=0.9), at=(1.0, -0.3, 1.25), bevel=0.02)
    shoot(scene, "empty", target=(0, 0, 0.02), distance=14, elevation=16, azimuth=-14, ortho=4.2)


BLUE, VIOLET, TEAL, ORANGE = "#3f6ff5", "#8a5fe8", "#14b3a0", "#f9832f"
PAGES = {  # 菜单里每页一个，颜色跟着分组走
    "questions": (BLUE, questions), "facts": (BLUE, facts),
    "runs": (VIOLET, runs), "reports": (VIOLET, reports), "verify": (VIOLET, verify), "inspection": (VIOLET, inspection),
    "goldset": (VIOLET, goldset), "goldruns": (VIOLET, goldruns),
    "diagnose": (TEAL, diagnose), "where": (TEAL, where), "content": (TEAL, content), "publish": (TEAL, publish),
    "replies": (TEAL, replies), "deploy": (TEAL, deploy), "retest": (TEAL, retest),
}

JOBS = {
    "login": login,
    "mention": lambda: icon("mention", "#3f6ff5", mention),
    "cite": lambda: icon("cite", "#14b3a0", cite),
    "article": lambda: icon("article", "#8a5fe8", article),
    "todo": lambda: icon("todo", ORANGE, todo),
    "plinth": plinth,
    "empty": empty,
    **{f"page-{key}": (lambda key=key, c=c, draw=draw: icon(f"page-{key}", c, draw)) for key, (c, draw) in PAGES.items()},
}

OUT.mkdir(parents=True, exist_ok=True)
for key, job in JOBS.items():
    if not ONLY or key in ONLY:
        job()
        print("done", key)
