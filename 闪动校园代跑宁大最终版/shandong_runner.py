#!/usr/bin/env python3
"""闪动校园阳光跑 / 自由跑代跑工具（协议版）

用法：
  python shandong_runner.py info
  python shandong_runner.py sun  --distance 3200 --pace 400
  python shandong_runner.py free --distance 2000 --pace 360

配置：同目录 config.json（从 config.example.json 复制后填写）
"""

import argparse
import base64
import hashlib
import io
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request

# Windows 控制台默认 GBK，强制 UTF-8 输出避免中文乱码
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

BASE_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
API_BASE = "https://api.huachenjie.com"
IV = b"01234ABCDEF56789"


def load_config(account=None):
    if not os.path.exists(CONFIG_PATH):
        print(f"[!] 找不到配置文件：{CONFIG_PATH}")
        print("    请复制 config.example.json 为 config.json 并填写 jwt / satoken")
        sys.exit(1)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)

    # 多账号模式：{"accounts": {"名字": {"jwt","satoken",...}}, "active": "名字"}
    if "accounts" in cfg:
        active = account or cfg.get("active")
        if not active or active not in cfg["accounts"]:
            names = list(cfg["accounts"].keys())
            print(f"[!] 账号 {active!r} 不存在，可用账号：{names}")
            print("    先用 import --har 导入 HAR 包")
            sys.exit(1)
        merged = {k: v for k, v in cfg.items() if k not in ("accounts", "active")}
        merged.update(cfg["accounts"][active])
        cfg = merged
        print(f"[+] 使用账号：{active}")

    for k in ("jwt", "satoken", "device_id"):
        if not cfg.get(k):
            print(f"[!] 缺少 {k}（请先用 import --har 导入 HAR 包）")
            sys.exit(1)
    return cfg


class ShanDongClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.jwt = cfg["jwt"]
        self.satoken = cfg["satoken"]
        self.device_id = cfg["device_id"]
        self.app_version = cfg.get("app_version", "8.8.5")
        self.build_version = str(cfg.get("build_version", "1"))
        self.model_name = cfg.get("model_name", "iPhone 17 Pro")
        self.system_version = cfg.get("system_version", "27.3")
        self.sign_seed = cfg.get("sign_seed", "Z3MDTC9JATA1SSYB")
        self.run_img_secret = cfg.get("run_img_secret", "STnuKS6lwrCo4OSSJup7sEMZ5SZYMNcq")

    # ---------- 协议层 ----------
    def _sign(self, body_str):
        digest = hashlib.sha256(body_str.encode()).hexdigest()
        rotated = digest[-8:] + digest[8:-8] + digest[:8]
        key = self.sign_seed.encode()[:32].ljust(32, b"\x00")
        encrypted = AES.new(key, AES.MODE_CBC, IV).encrypt(pad(rotated.encode(), 16))
        return base64.b64encode(encrypted).decode()

    def _common(self):
        return {
            "deviceId": self.device_id,
            "buildVersion": self.build_version,
            "appVersion": self.app_version,
            "platform": 1,
            "appCode": "SD001",
            "systemVersion": self.system_version,
            "modelName": self.model_name,
            "timestamp": str(int(time.time() * 1000)),
        }

    def post(self, path, payload):
        body_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        req = urllib.request.Request(API_BASE + path, data=body_str.encode("utf-8"), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", self.jwt)
        req.add_header("satoken", self.satoken)
        req.add_header("e", "0")
        req.add_header("User-Agent", f"ShanDong/{self.app_version} (iPhone; iOS {self.system_version}; Scale/3.00)")
        req.add_header("sign", self._sign(body_str))
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8", "ignore"))
        except urllib.error.HTTPError as ex:
            try:
                return json.loads(ex.read().decode("utf-8", "ignore"))
            except Exception:
                return {"code": ex.code, "message": str(ex)}
        except Exception as ex:
            return {"code": -1, "message": f"{type(ex).__name__}: {ex}"}

    # ---------- 业务查询 ----------
    def plan_list(self):
        return self.post("/run-front/run/plan/selectList", {"semesterCode": "", **self._common()})

    def fences(self, school_code):
        p = self._common()
        p["schoolCode"] = school_code
        return self.post("/run-front/school/querySchoolFences", p)

    # ---------- 轨迹生成 ----------
    @staticmethod
    def nearest_time(pois, lat, lng, threshold_m=12.0):
        """按轨迹顺序找**第一次**进入打卡点阈值范围的时间（保证按 sort 递增）。"""
        if not pois:
            return int(time.time() * 1000)

        def dist_m(p):
            dlat = (float(p["lat"]) - float(lat)) * 111320.0
            dlng = (float(p["lng"]) - float(lng)) * 111320.0 * math.cos(math.radians(float(lat)))
            return math.hypot(dlat, dlng)

        for p in pois:
            if dist_m(p) <= threshold_m:
                return int(p["collectTime"])
        # 兜底：全局最近点
        best = min(pois, key=dist_m)
        return int(best["collectTime"])

    @staticmethod
    def _smooth_polygon(pts, iterations=2):
        """Chaikin 平滑：把多边形拐角磨圆，让轨迹更像跑道而不是直角矩形。"""
        for _ in range(iterations):
            new_pts = []
            for i in range(len(pts)):
                p0, p1 = pts[i], pts[(i + 1) % len(pts)]
                new_pts.append((0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]))
                new_pts.append((0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]))
            pts = new_pts
        return pts

    @staticmethod
    def _along_polygon(polygon, distance_m, step=5.0, scale=0.62):
        """沿多边形生成轨迹（内缩到 62%，贴近田径场跑道内圈）。"""
        pts = [(float(p["lat"]), float(p["lng"])) for p in polygon]
        if len(pts) < 3:
            return []
        # 以质心为中心向内缩放，避免跑在围栏外圈
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        pts = [(cx + (p[0] - cx) * scale, cy + (p[1] - cy) * scale) for p in pts]
        # 拐角圆滑（4 点矩形 → 圆角跑道）
        pts = ShanDongClient._smooth_polygon(pts, 2)
        segs = []
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            segs.append(math.hypot(
                (a[0] - b[0]) * 111320.0,
                (a[1] - b[1]) * 111320.0 * math.cos(math.radians((a[0] + b[0]) / 2)),
            ))
        coords = []
        walked = 0.0
        seg_idx = 0
        while walked < distance_m:
            a = pts[seg_idx]
            b = pts[(seg_idx + 1) % len(pts)]
            seg_len = segs[seg_idx]
            n_steps = max(1, int(seg_len / step))
            for k in range(n_steps):
                if walked >= distance_m:
                    break
                t = k / n_steps
                coords.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
                walked += step
            seg_idx = (seg_idx + 1) % len(pts)
        return coords

    @staticmethod
    def _interp(a, b, n):
        return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]

    def build_pois(self, center, distance_m, pace_sec_per_km, waypoints=None, polygon=None):
        """生成轨迹点。优先级：polygon(跑道围栏) > waypoints(打卡点) > 圆形(兜底)。"""
        step = 5.0  # 每点 5 米
        n = max(20, int(distance_m / step))
        speed = 1000.0 / max(60, pace_sec_per_km)  # m/s
        interval = step / speed  # 每点秒数
        start_ms = int(time.time() * 1000) - int(n * interval * 1000)
        coords = []
        if polygon:
            coords = self._along_polygon(polygon, distance_m, step)
        elif waypoints:
            pts = [(w["lat"], w["lng"]) for w in waypoints]
            per_seg = max(2, n // max(1, len(pts)))
            while len(coords) < n:
                for i in range(len(pts)):
                    if len(coords) >= n:
                        break
                    a, b = pts[i], pts[(i + 1) % len(pts)]
                    coords.extend(self._interp(a, b, per_seg))
        else:
            radius_m = max(40.0, distance_m / (2 * math.pi))
            lat_per_m = 1.0 / 111320.0
            lng_per_m = 1.0 / (111320.0 * math.cos(math.radians(center[0])))
            for i in range(n):
                ang = 2 * math.pi * i / n
                coords.append((center[0] + radius_m * lat_per_m * math.sin(ang),
                               center[1] + radius_m * lng_per_m * math.cos(ang)))
        coords = coords[:n]
        # 三段配速：前 20% 快 8%、中间 60% 稳、后 20% 慢 8%（平均仍等于目标配速）
        n_fast = max(1, int(n * 0.2))
        n_slow = max(1, int(n * 0.2))
        n_mid = max(1, n - n_fast - n_slow)
        fast_speed = speed * 1.08
        slow_speed = speed * 0.92
        total_secs = n_fast * step / fast_speed + n_mid * step / speed + n_slow * step / slow_speed
        start_ms = int(time.time() * 1000) - int(total_secs * 1000)
        pois = []
        t_sec = 0.0
        for i, (lat, lng) in enumerate(coords):
            if i < n_fast:
                seg_speed = fast_speed
            elif i >= n_fast + n_mid:
                seg_speed = slow_speed
            else:
                seg_speed = speed
            t_sec += step / seg_speed
            # 随机抖动：坐标 ±0.6m、速度 ±0.28m/s、时间 ±250ms、精度 2-4、过点距离 5-7m
            lat_j = random.uniform(-0.6, 0.6) / 111320.0
            lng_j = random.uniform(-0.6, 0.6) / (111320.0 * math.cos(math.radians(lat)))
            inst_speed = round(max(0.8, seg_speed + random.uniform(-0.28, 0.28)), 3)
            collect_t = start_ms + int(t_sec * 1000) + random.randint(-250, 250)
            pass_d = random.randint(5, 7)
            accuracy = round(random.uniform(2.0, 4.0), 2)
            pois.append({
                "status": 0,
                "instantSpeed": inst_speed,
                "collectTime": collect_t,
                "passDistance": pass_d,
                "lat": f"{lat + lat_j:.6f}",
                "lng": f"{lng + lng_j:.6f}",
                "accuracy": accuracy,
                "index": i,
            })
        return pois, int(len(pois) * step), int(total_secs)

    def build_stride(self, pois, cadence=180, speed_mps=None):
        """阳光跑 uploadStrideRecord：{"index","stride","stepCount","distance","time"}。

        真实抓包：每段 time=60 秒（与 finish 的 stepInterval=60 一致），
        且 stride × stepCount ≈ distance（米），三者自洽，否则服务端丢弃。
        """
        n = len(pois)
        total_secs = max(60, n * 2)          # 每点约 2 秒
        seg_secs = 60                         # 固定 60 秒一段（真实值）
        chunks = max(1, total_secs // seg_secs)
        per_points = max(1, n // chunks)
        seg_dist = per_points * 5             # 每段距离（米）
        steps_per_sec = max(0.5, cadence / 60.0)
        out = []
        for i in range(chunks):
            steps = max(1, int(seg_secs * steps_per_sec + random.uniform(-3, 3)))
            stride_cm = max(40, int(round(seg_dist / steps * 100)))
            out.append({
                "index": i,
                "time": seg_secs,
                "distance": seg_dist,
                "stride": stride_cm,
                "stepCount": steps,
            })
        return out

    def build_free_step(self, pois, cadence=180):
        """自由跑 finishFreeRun 的 stepList：[{"step": 每段步数, "time": 每段秒数}]。"""
        n = len(pois)
        total_secs = max(1, n * 2)
        chunks = max(1, total_secs // 20)
        per_secs = max(1, total_secs // chunks)
        sps = max(0.5, cadence / 60.0)
        out = []
        for i in range(chunks):
            out.append({"step": max(1, int(per_secs * sps + random.uniform(-3, 3))),
                        "time": per_secs})
        return out

    def build_step_freqs(self, pois, cadence=180):
        """自由跑 stepList：每段步频（数字数组），最后一段减速（第一版语义）。"""
        chunks = max(2, len(pois) // 50)
        vals = [int(max(40, cadence + random.uniform(-10, 10))) for _ in range(chunks - 1)]
        vals.append(int(max(30, cadence * random.uniform(0.3, 0.5))))
        return vals

    def build_pace_freqs(self, pois, pace=400, distance_m=1000):
        """自由跑 paceList：每公里一段的配速（秒/公里，数字数组）。"""
        km = max(1, int(distance_m / 1000))
        return [int(max(120, pace + random.uniform(-25, 25))) for _ in range(km)]

    def build_pace(self, pois, pace=400):
        """paceList: 每 50 米一段的 {"index","time","distance"}（真实抓包格式）。

        三段配速：前 20% 快 8%、中间 60% 稳、后 20% 慢 8%，平均仍等于目标配速。
        """
        n = len(pois)
        chunks = max(1, n // 10)  # 50 米 = 10 个点（每点 5 米）
        out = []
        for i in range(chunks):
            frac = i / max(1, chunks)
            if frac < 0.2:
                seg_pace = pace * 0.92      # 前段快
            elif frac > 0.8:
                seg_pace = pace * 1.08      # 后段慢
            else:
                seg_pace = pace             # 中间稳
            seg_time = max(1, int(50 * seg_pace / 1000.0 + random.uniform(-1, 1)))
            out.append({"index": i, "time": seg_time, "distance": "50"})
        return out

    # ---------- 阳光跑 ----------
    def sun_run(self, distance, pace, fence_index=0, cadence=180):
        plans = self.plan_list()
        if plans.get("code") != 0:
            print(f"[!] 查询方案失败：{plans}")
            return False
        data = plans["data"]
        school_code = data.get("schoolCode", "")
        plan_code = (data.get("list") or [{}])[0].get("runPlanCode", "")
        print(f"[+] 学校 {school_code}，方案 {plan_code}")

        fr = self.fences(school_code)
        fences = fr.get("data") or []
        if not fences:
            print(f"[!] 没有可用的电子围栏：{fr}")
            return False
        for i, f in enumerate(fences):
            print(f"    [{i}] {f.get('fenceName')} ({f.get('fenceCode')})")
        if fence_index >= len(fences):
            fence_index = 0
        fence = fences[fence_index]
        print(f"[+] 使用围栏：{fence.get('fenceName')}")

        # 1) 开始
        p = self._common()
        p.update({
            "runPlanCode": plan_code,
            "targetDistance": str(distance),
            "sportType": "1",
            "lng": str(fence.get("lng")),
            "lat": str(fence.get("lat")),
            "useCreditSword": "false",
            "fenceCode": fence.get("fenceCode"),
        })
        r = self.post("/run-front/run/startSunRun_v2", p)
        if r.get("code") != 0:
            print(f"[!] 开始阳光跑失败：{r.get('code')} {r.get('message')}")
            return False
        run_code = r["data"]["runRecordCode"]
        targets = r["data"].get("targetPoints") or []
        print(f"[+] runRecordCode={run_code}，打卡点 {len(targets)} 个")

        # 2) 轨迹（沿跑道围栏，经过打卡点只用于 clockTime）
        waypoints = sorted(targets, key=lambda x: x.get("sort", 0))
        center = (fence.get("lat"), fence.get("lng"))
        pois, real_dist, duration = self.build_pois(
            center, distance, pace, waypoints, polygon=fence.get("fenceList")
        )
        print(f"[+] 轨迹 {len(pois)} 点 / {real_dist}m / {duration}s")

        # 3) 上传轨迹（真实抓包是分批 ~7 条/次，一次性 640 条可能被拒）
        #    安全优先：批间加小延时，避免瞬间大量请求触发风控
        batch_size = 7
        uploaded = 0
        for start in range(0, len(pois), batch_size):
            batch = pois[start:start + batch_size]
            p2 = self._common()
            p2["runRecordCode"] = run_code
            p2["pois"] = batch
            r2 = self.post("/run-front/run/uploadRunRecord", p2)
            if r2.get("code") != 0:
                print(f"    uploadRunRecord[{start}]: {r2.get('code')} {r2.get('message')}")
                break
            uploaded += len(batch)
            time.sleep(random.uniform(0.3, 0.6))
        print(f"    uploadRunRecord: {uploaded}/{len(pois)} 点（分 {max(1, (len(pois)+batch_size-1)//batch_size)} 批）")

        # 4) 打卡（clockTime 必须取轨迹经过该点的真实时间）
        tp = []
        for t in targets:
            clock = self.nearest_time(pois, t["lat"], t["lng"])
            tp.append({
                "code": t["code"],
                "lng": f"{t['lng']:.6f}",
                "lat": f"{t['lat']:.6f}",
                "passStatus": True,
                "type": t.get("type", 2),
                "clockTime": str(clock),
            })
        p3 = self._common()
        p3["runRecordCode"] = run_code
        p3["targetPoints"] = tp
        r3 = self.post("/run-front/run/uploadPassPoint", p3)
        print(f"    uploadPassPoint: {r3.get('code')} {r3.get('message')}")

        # 5) 步频 + 配速（模拟实时上传：每次 1 段，服务端按时间轴记录 → 曲线才画得出来）
        #    安全优先：每段之间加小延时，避免"瞬间 90 个请求"被风控识别为机器人
        stride_list = self.build_stride(pois, cadence)
        for seg in stride_list:
            p4 = self._common()
            p4.update({"runRecordCode": run_code, "strideInterval": 200, "strideList": [seg]})
            r4 = self.post("/run-front/run/uploadStrideRecord", p4)
            if r4.get("code") != 0:
                print(f"    uploadStrideRecord[{seg['index']}]: {r4.get('code')} {r4.get('message')}")
                break
            time.sleep(random.uniform(0.4, 0.9))
        print(f"    uploadStrideRecord: {len(stride_list)} 段（实时逐段上传）")

        pace_list = self.build_pace(pois, pace)
        for idx, seg in enumerate(pace_list):
            p5 = self._common()
            p5.update({"runRecordCode": run_code, "paceInterval": 50, "paceList": [seg]})
            r5 = self.post("/run-front/run/uploadPaceRecord", p5)
            if r5.get("code") != 0:
                print(f"    uploadPaceRecord[{idx}]: {r5.get('code')} {r5.get('message')}")
                break
            time.sleep(random.uniform(0.3, 0.7))
        print(f"    uploadPaceRecord: {len(pace_list)} 段（实时逐段上传）")

        # 6) 结算
        now_ts = str(int(time.time() * 1000))
        img = hashlib.md5(
            (run_code + self.build_version + self.app_version + self.run_img_secret + now_ts).encode()
        ).hexdigest()
        p6 = self._common()
        start_ms = str(pois[0]["collectTime"])
        end_ms = str(pois[-1]["collectTime"])
        p6.update({
            "runRecordCode": run_code,
            "distance": str(real_dist),
            "duration": str(duration),
            "totalStep": str(int(duration * cadence / 60.0)),
            "stepInterval": 60,
            "targetPoints": tp,
            "runImgRecord": img,
            # 关键：服务端用 startTime/endTime 画轨迹，缺了会变成 33 秒的"瞬移"
            "startTime": start_ms,
            "endTime": end_ms,
            "pauseCount": 0,
            "pauseTimes": 0,
            "faceCheckRecordList": [],
        })
        r6 = self.post("/run-front/run/finishSunRun_v2", p6)
        d = r6.get("data") or {}
        print(f"\n[=] finishSunRun_v2: code={r6.get('code')} status={d.get('status')} "
              f"validDistance={d.get('validDistance')} pace={d.get('pace')}")
        if d.get("alertTip"):
            print(f"[!] 提示：{d['alertTip']}")
        return r6.get("code") == 0 and d.get("status") == 1

    # ---------- 自由跑 ----------
    def free_run(self, distance, pace, lat, lng, cadence=180, fence_index=0):
        # 用学校围栏的跑道形状生成轨迹（没有围栏时退回圆形）
        polygon = None
        plans = self.plan_list()
        if plans.get("code") == 0:
            school = plans["data"].get("schoolCode", "")
            fr = self.fences(school)
            fences = fr.get("data") or []
            if fences:
                if fence_index >= len(fences):
                    fence_index = 0
                polygon = fences[fence_index].get("fenceList")
                print(f"[+] 使用围栏跑道：{fences[fence_index].get('fenceName')}")
        p = self._common()
        p.update({"aimDistance": str(distance), "lng": str(lng), "lat": str(lat)})
        r = self.post("/run-front/run/startFreeRun", p)
        if r.get("code") != 0:
            print(f"[!] 开始自由跑失败：{r.get('code')} {r.get('message')}")
            return False
        run_code = r["data"]["runRecordCode"]
        print(f"[+] runRecordCode={run_code}")

        pois, real_dist, duration = self.build_pois((lat, lng), distance, pace, polygon=polygon)
        print(f"[+] 轨迹 {len(pois)} 点 / {real_dist}m / {duration}s")

        p2 = self._common()
        p2.update({
            "runRecordCode": run_code,
            "distance": str(real_dist),
            "duration": str(duration),
            "totalStep": str(int(duration * cadence / 60.0)),
            # 第一版格式：stepList 是「每段步频」数字数组（不是字典！）
            "stepInterval": 20,
            "paceInterval": 50,
            "status": 2,
            "stepList": self.build_free_step(pois, cadence),
            "paceList": self.build_pace(pois, pace),
            "pois": pois,
        })
        r2 = self.post("/run-front/run/finishFreeRun", p2)
        print(f"[=] finishFreeRun: {r2.get('code')} {r2.get('message')}")
        return r2.get("code") == 0


def _normalize_path(p):
    """把拖拽产生的 file:///C:/... 转成 Windows 路径。"""
    p = str(p or "").strip().strip('"').strip("'")
    low = p.lower()
    if low.startswith("file:///"):
        p = p[8:]
    elif low.startswith("file://"):
        p = p[7:]
    p = p.replace("/", "\\")
    return p


def extract_from_har(har_path):
    """从 HAR 文件自动提取账号凭证（Authorization / satoken / deviceId）。"""
    har_path = _normalize_path(har_path)
    if not os.path.exists(har_path):
        print(f"[!] HAR 文件不存在：{har_path}")
        return None
    try:
        with open(har_path, encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
    except Exception as ex:
        print(f"[!] 读取 HAR 失败：{ex}")
        return None
    entries = data.get("log", {}).get("entries", [])
    for e in entries:
        req = e.get("request", {})
        url = req.get("url", "")
        if "huachenjie" not in url:
            continue
        hdrs = {h.get("name", "").lower(): h.get("value", "") for h in req.get("headers", [])}
        auth = hdrs.get("authorization", "")
        satoken = hdrs.get("satoken", "")
        if not (auth and satoken):
            continue
        body = req.get("postData", {}).get("text", "")
        device_id = ""
        try:
            device_id = json.loads(body).get("deviceId", "")
        except Exception:
            pass
        print(f"[+] 从 HAR 提取到凭证（来源 {url.split('huachenjie.com')[-1]}）")
        return {"jwt": auth, "satoken": satoken, "device_id": device_id}
    print("[!] HAR 里没有找到闪动校园的请求（需要 api.huachenjie.com 的请求）")
    return None


def _read_cfg_file():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def cmd_accounts(_args):
    """列出 config.json 里所有已导入的账号（凭证脱敏显示）。"""
    cfg = _read_cfg_file()
    accounts = cfg.get("accounts", {})
    if not accounts:
        print("[!] 还没有导入任何账号")
        print("    用 auto / import --har 导入，或手动编辑 config.json")
        return True
    active = cfg.get("active", "")
    print(f"=== 账号列表（共 {len(accounts)} 个，默认：{active or '无'}）===")
    for name, acc in accounts.items():
        mark = "  ← 默认" if name == active else ""
        jwt = str(acc.get("jwt", ""))
        satoken = str(acc.get("satoken", ""))
        jwt_show = jwt[:28] + "..." if len(jwt) > 30 else (jwt or "(空)")
        sat_show = satoken[:18] + "..." if len(satoken) > 20 else (satoken or "(空)")
        print(f"\n  {name}{mark}")
        print(f"    jwt:     {jwt_show}")
        print(f"    satoken: {sat_show}")
    print()
    return True


def cmd_import(args):
    info = extract_from_har(args.har)
    if not info:
        return False
    cfg = _read_cfg_file()
    accounts = cfg.setdefault("accounts", {})
    name = args.name or f"导入{time.strftime('%m%d%H%M%S')}"
    # device_id 跟着账号走（每个账号独立的设备码，不能再写全局）
    accounts[name] = {k: v for k, v in info.items() if v}
    cfg["active"] = name
    defaults = {
        "app_version": "8.8.5", "build_version": "1",
        "model_name": "iPhone 17 Pro", "system_version": "27.3",
        "sign_seed": "Z3MDTC9JATA1SSYB",
        "run_img_secret": "STnuKS6lwrCo4OSSJup7sEMZ5SZYMNcq",
    }
    for k, v in defaults.items():
        cfg.setdefault(k, v)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print(f"[+] 已保存账号 {name}（device_id 已随 HAR 导入），可以直接跑了")
    return True


def cmd_auto(args):
    info = extract_from_har(args.har)
    if not info:
        return False
    cfg = _read_cfg_file()
    merged = {k: v for k, v in cfg.items() if k not in ("accounts", "active")}
    merged.update({k: v for k, v in info.items() if v})
    client = ShanDongClient(merged)
    print(f"[+] 自动使用 HAR 凭证直接跑")
    if args.type == "sun":
        ok = client.sun_run(args.distance, args.pace, 0, args.cadence)
    else:
        ok = client.free_run(args.distance, args.pace, args.lat, args.lng, args.cadence, 0)
    print("\n[结果]", "✅ 成功" if ok else "❌ 失败")
    return ok


def cmd_info(client):
    plans = client.plan_list()
    print("=== 跑步方案 ===")
    print(json.dumps(plans, ensure_ascii=False, indent=2)[:800])
    if plans.get("code") == 0:
        school = plans["data"].get("schoolCode", "")
        fr = client.fences(school)
        print("\n=== 电子围栏 ===")
        for f in fr.get("data") or []:
            print(f"  {f.get('fenceName')} ({f.get('fenceCode')}) 中心=({f.get('lat')},{f.get('lng')})")


def main():
    ap = argparse.ArgumentParser(description="闪动校园代跑工具")
    ap.add_argument("--account", default=None, help="账号名（config.json 里 accounts 的键）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("info", help="查询方案与围栏")
    sp = sub.add_parser("sun", help="阳光跑")
    sp.add_argument("--distance", type=int, default=3200, help="目标距离（米），学校最低 3000")
    sp.add_argument("--pace", type=int, default=400, help="配速（秒/公里）")
    sp.add_argument("--cadence", type=int, default=180, help="步频（步/分钟），常见 160-200")
    sp.add_argument("--fence", type=int, default=0, help="围栏序号（默认第一个）")

    fp = sub.add_parser("free", help="自由跑")
    fp.add_argument("--distance", type=int, default=2000)
    fp.add_argument("--pace", type=int, default=360)
    fp.add_argument("--cadence", type=int, default=180, help="步频（步/分钟）")
    fp.add_argument("--fence", type=int, default=0, help="围栏序号（用其跑道形状，默认第一个）")
    fp.add_argument("--lat", type=float, default=29.910570)
    fp.add_argument("--lng", type=float, default=121.627817)

    ip = sub.add_parser("import", help="从 HAR 文件导入账号（保存到 config.json）")
    ip.add_argument("--har", required=True, help="HAR 文件路径")
    ip.add_argument("--name", default=None, help="账号名（默认自动生成）")

    sub.add_parser("accounts", help="查看所有已导入的账号")

    au = sub.add_parser("auto", help="从 HAR 自动导入并直接跑（一步到位）")
    au.add_argument("--har", required=True, help="HAR 文件路径")
    au.add_argument("--type", default="sun", choices=["sun", "free"], help="跑步类型")
    au.add_argument("--distance", type=int, default=3200)
    au.add_argument("--pace", type=int, default=400)
    au.add_argument("--cadence", type=int, default=170)
    au.add_argument("--lat", type=float, default=29.910570)
    au.add_argument("--lng", type=float, default=121.627817)

    args = ap.parse_args()

    # import / auto / accounts 不需要预先配置（直接从 HAR 或 config 读取）
    if args.cmd == "import":
        sys.exit(0 if cmd_import(args) else 1)
    if args.cmd == "auto":
        sys.exit(0 if cmd_auto(args) else 1)
    if args.cmd == "accounts":
        sys.exit(0 if cmd_accounts(args) else 1)

    cfg = load_config(getattr(args, "account", None))
    client = ShanDongClient(cfg)

    if args.cmd == "info":
        cmd_info(client)
    elif args.cmd == "sun":
        ok = client.sun_run(args.distance, args.pace, args.fence, args.cadence)
        print("\n[结果]", "✅ 阳光跑成功" if ok else "❌ 失败")
        sys.exit(0 if ok else 1)
    elif args.cmd == "free":
        ok = client.free_run(args.distance, args.pace, args.lat, args.lng, args.cadence, args.fence)
        print("\n[结果]", "✅ 自由跑成功" if ok else "❌ 失败")
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
