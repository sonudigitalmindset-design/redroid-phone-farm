import json, re
sp = "/opt/redroid-dashboard/server.py"
s = open(sp).read()

# 1) apply_runtime: extra smooth settings + bloat disable + default browser + wm size
old = '''        "settings put system screen_off_timeout 2147483647",
        "settings put global stay_on_while_plugged_in 3",
    ]'''
new = '''        "settings put system screen_off_timeout 2147483647",
        "settings put global stay_on_while_plugged_in 3",
        "settings put secure long_press_timeout 300",
        "settings put secure multi_press_timeout 300",
        "settings put system pointer_speed 2",
        "settings put global heads_up_notifications_enabled 0",
        "settings put global wifi_scan_always_enabled 0",
        "settings put global ble_scan_always_enabled 0",
        "settings put global mobile_data_always_on 0",
        f"wm size {inst['width']}x{inst['height']}",
        f"wm density {inst['dpi']}",
        "cmd role add-role-holder --user 0 android.app.role.BROWSER org.chromium.chrome",
    ]
    for pkg in ("com.google.android.marvin.talkback", "com.google.android.projection.gearhead",
                "com.google.android.feedback", "com.google.android.partnersetup",
                "com.android.music", "com.android.musicfx",
                "com.google.android.googlequicksearchbox"):
        cmds.append(f"pm disable-user --user 0 {pkg} >/dev/null 2>&1")'''
assert old in s; s = s.replace(old, new)

# 2) screen endpoint: raw screencap -> ffmpeg jpeg, jpeg cache
old_block = s[s.index('        m = re.match(r"/api/instances/(\\d+)/screen'):s.index('        return self.send_json({"error": "not found"}, 404)\n    def do_POST')]
new_block = '''        m = re.match(r"/api/instances/(\\d+)/screen\\.(png|jpg)$", u.path)
        if m:
            inst = find(int(m.group(1)))
            if not inst: return self.send_json({"error": "not found"}, 404)
            want_jpg = m.group(2) == "jpg"
            now = time.time(); cached = screen_cache.get(inst["id"])
            fresh = q.get('fresh', [''])[0] == '1'
            if cached and now - cached[0] < (0.25 if fresh else 0.6):
                data, ctype = cached[1], cached[2]
                if not want_jpg and ctype != "image/png":
                    data = None
            else:
                data = None
            if data is None:
                if want_jpg:
                    # raw screencap (no PNG encode on device) -> ffmpeg jpeg: much faster
                    rc, raw, err = adb(inst, "exec-out", "screencap", timeout=15)
                    data = None
                    if rc == 0 and len(raw) > 100000:
                        import struct
                        w, h = struct.unpack("<II", raw[:8])
                        if 0 < w <= 4096 and 0 < h <= 8192 and len(raw) >= 16 + w * h * 4:
                            try:
                                pr = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo",
                                    "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-i", "pipe:0",
                                    "-vf", "scale=540:-1", "-q:v", "5", "-f", "image2", "pipe:1"],
                                    input=raw[16:16 + w * h * 4], capture_output=True, timeout=10)
                                if pr.returncode == 0 and len(pr.stdout) > 1000:
                                    data = pr.stdout
                            except Exception: pass
                    if data is None:  # fallback PNG path
                        rc, png, err = adb(inst, "exec-out", "screencap", "-p", timeout=15)
                        if rc != 0 or len(png) < 1000: return self.send_json({"error": "screen unavailable"}, 503)
                        try:
                            pr = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0",
                                "-vf", "scale=540:-1", "-q:v", "5", "-f", "image2", "pipe:1"],
                                input=png, capture_output=True, timeout=10)
                            data = pr.stdout if pr.returncode == 0 and len(pr.stdout) > 1000 else png
                        except Exception: data = png
                    ctype = "image/jpeg" if data[:2] == b"\\xff\\xd8" else "image/png"
                else:
                    rc, png, err = adb(inst, "exec-out", "screencap", "-p", timeout=15)
                    if rc != 0 or len(png) < 1000: return self.send_json({"error": "screen unavailable"}, 503)
                    data, ctype = png, "image/png"
                screen_cache[inst["id"]] = (now, data, ctype)
            self.send_response(200); self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data); return
'''
s = s.replace(old_block, new_block)
open(sp, "w").write(s)

# 3) index.html faster refresh
ip = "/opt/redroid-dashboard/index.html"
h = open(ip).read()
h = h.replace("fullTimer=setInterval(refreshFull,800)", "fullTimer=setInterval(refreshFull,450)")
h = h.replace("setTimeout(refreshFull,350);setTimeout(refreshFull,900)", "setTimeout(refreshFull,200);setTimeout(refreshFull,600)")
h = h.replace("setTimeout(refreshFull,600)},{passive:false})", "setTimeout(refreshFull,300)},{passive:false})")
h = h.replace("function key(c){control({action:'key',code:c});setTimeout(refreshFull,600)}",
              "function key(c){control({action:'key',code:c});setTimeout(refreshFull,300)}")
h = h.replace("Live thumbnails refresh every 2s (JPEG, fast).", "Live screen refresh fast (raw capture, JPEG).")
open(ip, "w").write(h)

# 4) state: 540x1200 dpi 240 (smoother render + stream, same Pixel 7 ratio)
st = json.load(open("/opt/redroid-dashboard/state.json"))
for i in st["instances"]:
    i["width"], i["height"], i["dpi"] = 540, 1200, 240
json.dump(st, open("/opt/redroid-dashboard/state.json", "w"), indent=1)
print("patched ok")
