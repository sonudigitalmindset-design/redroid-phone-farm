#!/usr/bin/env python3
"""Sonu Phone Farm - ReDroid multi-instance dashboard. Stdlib only."""
import base64, json, os, random, re, secrets, shlex, subprocess, threading, time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

TOKEN = os.environ.get("PHONES_TOKEN", "")
PORT = int(os.environ.get("PHONES_PORT", "3400"))
BIND = os.environ.get("PHONES_BIND", "127.0.0.1")
BASE = os.environ.get("PHONES_BASE", "/opt/redroid-dashboard")
STATE = os.path.join(BASE, "state.json")
IMAGE = os.environ.get("PHONES_IMAGE", "redroid/redroid:13.0.0_mindthegapps")
# Backend: auto (binder hai to ReDroid, nahi to /dev/kvm hai to emulator),
# ya force: PHONES_BACKEND=redroid|emulator. Codespaces me binder nahi hota
# lekin /dev/kvm milta hai — wahan Google emulator (budtmo/docker-android)
# KVM acceleration se boot hota hai, ADB port wahi rehta hai, isliye screen/
# control API bilkul same chalti hai.
BACKEND = os.environ.get("PHONES_BACKEND", "auto")
EMU_IMAGE = os.environ.get("PHONES_EMU_IMAGE", "budtmo/docker-android:emulator_13.0")
EMU_DEVICE = os.environ.get("PHONES_EMU_DEVICE", "Samsung Galaxy S10")
MAX_PHONES = int(os.environ.get("PHONES_MAX", "10"))
PHONE_CPUS = os.environ.get("PHONES_CPUS", "2")
PHONE_MEM = os.environ.get("PHONES_MEM", "5g")
DATA_BASE = os.environ.get("PHONES_DATA_BASE", "/opt/redroid/phones")
# Codespaces docker-in-docker: socket user-writable hai, sudo ki zaroorat nahi.
# Server par socket root-only hai, wahan sudo lagta hai.
DOCKER = ["docker"] if os.access("/var/run/docker.sock", os.W_OK) else ["sudo", "docker"]
LOCK = threading.RLock()
screen_cache = {}
DOCKER_ERROR = ""

def run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr.decode(errors="ignore")
    except Exception as e:
        return 1, b"", str(e)

def load_state():
    if os.path.exists(STATE):
        try: return json.load(open(STATE))
        except Exception: pass
    return {"instances": [{"id": 1, "name": "Phone 1", "container": "redroid", "adb_port": 5555,
                            "data": "/opt/redroid/data", "width": 720, "height": 1280, "dpi": 320,
                            "profile": {}, "proxy": {"type": "none"}}], "next_id": 2}

def save_state(s):
    os.makedirs(BASE, exist_ok=True)
    tmp = STATE + ".tmp"
    json.dump(s, open(tmp, "w"), indent=1)
    os.replace(tmp, STATE)

STATE_DATA = load_state(); save_state(STATE_DATA)

def adb(inst, *args, timeout=30):
    rc, out, err = run(["adb", "-s", f"127.0.0.1:{inst['adb_port']}", *args], timeout)
    if rc != 0 and ("not found" in err or "offline" in err or "no devices" in err):
        run(["adb", "connect", f"127.0.0.1:{inst['adb_port']}"], 10)
        rc, out, err = run(["adb", "-s", f"127.0.0.1:{inst['adb_port']}", *args], timeout)
    return rc, out, err

def adb_shell(inst, cmd, timeout=30):
    return adb(inst, "shell", cmd, timeout=timeout)

def docker_status():
    global DOCKER_ERROR
    rc, out, err = run([*DOCKER, "ps", "-a", "--format", "{{.Names}}|{{.State}}|{{.Status}}"])
    DOCKER_ERROR = "" if rc == 0 else (err.strip()[-300:] or "docker ps failed")
    d = {}
    for line in out.decode(errors="ignore").splitlines():
        p = line.split("|")
        if len(p) >= 3: d[p[0]] = {"state": p[1], "status": p[2]}
    return d

def binder_present():
    return os.path.exists("/dev/binder") or os.path.exists("/dev/binderfs/binder")

def kvm_present():
    return os.path.exists("/dev/kvm")

def backend_for(inst):
    """Is phone ka backend: state me saved, warna host dekh kar decide."""
    b = inst.get("backend") or BACKEND
    if b in ("redroid", "emulator"): return b
    if binder_present(): return "redroid"
    if kvm_present(): return "emulator"
    return "redroid"  # dono nahi: ensure_binder sach wala error dega

def host_status():
    """codespace-start.sh likhta hai; dashboard 'missing' ki wajah dikhata hai."""
    try: return json.load(open(os.path.join(BASE, "host-status.json")))
    except Exception: return {}

def ensure_binder():
    """Binder laane ki poori koshish: binderfs mount, kmod install, modprobe.
    Returns (ok, reason). Codespace me host kernel GitHub ka hai — module
    load nahi hoga, reason me wahi sach likha milega."""
    if binder_present(): return True, ""
    # binderfs built into host kernel?
    try: fs = open("/proc/filesystems").read()
    except Exception: fs = ""
    if re.search(r"\bbinder\b", fs):
        run(["sudo", "mkdir", "-p", "/dev/binderfs"])
        run(["sudo", "mount", "-t", "binder", "binder", "/dev/binderfs"])
        if binder_present(): return True, ""
    # modprobe missing? kmod install karo
    rc, _, _ = run(["sh", "-c", "command -v modprobe"])
    if rc != 0:
        run(["sudo", "apt-get", "update", "-qq"], timeout=180)
        run(["sudo", "env", "DEBIAN_FRONTEND=noninteractive",
             "apt-get", "install", "-y", "-qq", "kmod"], timeout=180)
    rc, out, err = run(["sudo", "modprobe", "binder_linux",
                        "devices=binder,hwbinder,vndbinder"], timeout=60)
    if binder_present(): return True, ""
    if re.search(r"\bbinder\b", fs):
        run(["sudo", "mkdir", "-p", "/dev/binderfs"])
        run(["sudo", "mount", "-t", "binder", "binder", "/dev/binderfs"])
        if binder_present(): return True, ""
    detail = (err or out.decode(errors="ignore")).strip()[-300:]
    return False, ("Binder kernel driver missing hai — Android boot nahi ho sakta. "
                   f"modprobe error: {detail or 'module not found'}. "
                   "Codespace GitHub ke shared host kernel par chalta hai, usme "
                   "binder nahi hai aur container se kernel module load nahi hota. "
                   "Phone chalane ke liye apne Ubuntu server par install.sh chalao.")

def run_emulator(inst):
    """KVM emulator container banao (Codespaces fallback). ADB port wahi,
    isliye dashboard screen/control bina badle chalta hai. Pehli baar image
    pull bada hai (~2-3 GB, 5-10 min), boot 2-5 min KVM par."""
    if not kvm_present():
        return False, ("/dev/kvm nahi hai is host par — emulator fallback bhi "
                       "nahi chalega. Apne Ubuntu server par install.sh chalao.")
    rc, _, _ = run([*DOCKER, "image", "inspect", EMU_IMAGE])
    if rc != 0:
        rc, out, err = run([*DOCKER, "pull", EMU_IMAGE], timeout=1800)
        if rc != 0: return False, "Emulator image pull fail: " + err.strip()[-400:]
    vnc_port = 6080 + inst["id"] - 1
    # Codespaces docker-in-docker me docker-proxy binary missing ho sakta hai
    # ("failed to start userland proxy ... docker-proxy: no such file") — tab
    # -p port publish fail hota hai. Host network me ADB 5555 / noVNC 6080
    # seedha host par bind hote hain, proxy ki zaroorat hi nahi. Host network
    # sirf Phone 1 (adb 5555) ke liye hai; zyada phone par port takrayenge.
    proxy_missing = not any(os.path.exists(x) for x in
        ("/usr/libexec/docker/docker-proxy", "/usr/bin/docker-proxy",
         "/usr/local/bin/docker-proxy"))
    def emu_run(host_net):
        net = ["--network", "host"] if host_net else [
            "-p", f"127.0.0.1:{inst['adb_port']}:5555",
            "-p", f"127.0.0.1:{vnc_port}:6080"]
        return run([*DOCKER, "run", "-d", "--privileged",
            "--device", "/dev/kvm", "--restart", "unless-stopped",
            "--cpus", PHONE_CPUS, "--memory", PHONE_MEM,
            "--name", inst["container"],
            "-e", f"EMULATOR_DEVICE={EMU_DEVICE}", "-e", "WEB_VNC=true",
            *net, EMU_IMAGE], timeout=180)
    host_net = proxy_missing and inst["adb_port"] == 5555
    rc, out, err = emu_run(host_net)
    if rc != 0 and not host_net and inst["adb_port"] == 5555 and "docker-proxy" in err:
        # Port publish docker-proxy ki wajah se fail — aadha bana container
        # hata kar host network se dobara try karo.
        run([*DOCKER, "rm", "-f", inst["container"]], timeout=60)
        rc, out, err = emu_run(True)
    if rc != 0:
        return False, "Emulator container create fail: " + (err.strip()[-500:] or out.decode(errors="ignore")[-300:])
    inst["backend"] = "emulator"
    with LOCK: save_state(STATE_DATA)
    threading.Thread(target=lambda: wait_boot(inst, 420) and apply_runtime(inst), daemon=True).start()
    return True, ""

def ensure_phone(inst):
    """Container missing ho to create karo (binder + image + docker run),
    ho to start karo. Returns (ok, error_detail)."""
    ds = docker_status()
    if DOCKER_ERROR:
        return False, f"Docker nahi chal raha: {DOCKER_ERROR}"
    if inst["container"] in ds:
        if ds[inst["container"]]["state"] == "running": return True, ""
        rc, out, err = run([*DOCKER, "start", inst["container"]], timeout=60)
        return rc == 0, "" if rc == 0 else (err.strip()[-400:] or "docker start failed")
    if backend_for(inst) == "emulator":
        return run_emulator(inst)
    ok, reason = ensure_binder()
    if not ok: return False, reason
    rc, _, _ = run([*DOCKER, "image", "inspect", IMAGE])
    if rc != 0:
        rc, out, err = run([*DOCKER, "pull", IMAGE], timeout=900)
        if rc != 0: return False, "Image pull fail: " + err.strip()[-400:]
    try: os.makedirs(inst["data"], exist_ok=True)
    except Exception: run(["sudo", "mkdir", "-p", inst["data"]])
    ident = ensure_identity(inst)
    rc, out, err = run([*DOCKER, "run", "-d", "--privileged", "--restart", "unless-stopped",
        "--cpus", PHONE_CPUS, "--memory", PHONE_MEM, "--shm-size", "1g",
        "--name", inst["container"], "-v", f"{inst['data']}:/data",
        "-p", f"127.0.0.1:{inst['adb_port']}:5555", IMAGE,
        f"androidboot.redroid_width={inst['width']}", f"androidboot.redroid_height={inst['height']}",
        f"androidboot.redroid_dpi={inst['dpi']}", "androidboot.redroid_gpu_mode=guest",
        "androidboot.hardware=panther", "androidboot.bootloader=slider-1.2-9894658",
        f"androidboot.serialno={ident['serial']}"], timeout=180)
    if rc != 0:
        return False, "Container create fail: " + (err.strip()[-500:] or out.decode(errors="ignore")[-300:])
    threading.Thread(target=lambda: wait_boot(inst) and deep_apply(inst), daemon=True).start()
    return True, ""

def mem_available_mb():
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0

def enrich(inst, ds):
    i = dict(inst)
    st = ds.get(inst["container"], {"state": "missing", "status": "not created"})
    i["state"] = st["state"]; i["status"] = st["status"]; i["booted"] = False; i["model"] = ""
    i["backend"] = backend_for(inst)
    i["reason"] = ""
    if st["state"] == "missing":
        if DOCKER_ERROR:
            i["reason"] = f"Docker nahi chal raha: {DOCKER_ERROR}"
        elif inst.get("last_error"):
            i["reason"] = inst["last_error"]
        elif i["backend"] == "emulator":
            i["reason"] = ("Emulator phone abhi bana nahi hai — Create + Start dabao. "
                           "Pehli baar image download 5-10 min, boot 2-5 min lagega.")
        elif not binder_present():
            hs = host_status()
            i["reason"] = hs.get("reason") or (
                "Binder kernel driver missing hai — is host par Android boot nahi "
                "ho sakta (Codespace me ye GitHub ki limit hai). Start dabane par "
                "dobara try hoga aur pura error dikhega.")
        else:
            i["reason"] = "Container abhi bana nahi hai — Start dabao, ban jayega."
    if st["state"] == "running":
        rc, out, _ = adb_shell(inst, "getprop sys.boot_completed; getprop ro.product.model", timeout=6)
        lines = out.decode(errors="ignore").strip().splitlines()
        i["booted"] = bool(lines and lines[0].strip() == "1")
        i["model"] = lines[1].strip() if len(lines) > 1 else ""
    return i

def create_instance(name, width, height, dpi):
    with LOCK:
        s = STATE_DATA
        # resource guard: keep 2GB free, each phone ~900MB
        if mem_available_mb() < 2900:
            return None, f"RAM guard: only {mem_available_mb()} MB free. Stop a phone first."
        nid = s["next_id"]; s["next_id"] += 1
        port = 5555 + nid - 1
        while any(x["adb_port"] == port for x in s["instances"]): port += 1
        inst = {"id": nid, "name": name or f"Phone {nid}", "container": f"redroid-phone-{nid}",
                "adb_port": port, "data": os.path.join(DATA_BASE, str(nid), "data"),
                "width": width, "height": height, "dpi": dpi, "profile": {}, "proxy": {"type": "none"}}
        if backend_for(inst) == "emulator":
            # Emulator screen device profile se aati hai (Galaxy S10 1440x3040);
            # tap mapping ke liye asal size boot ke baad wm size se lena hoga,
            # abhi ke liye S10 size rakho taaki tap sahi jagah lage.
            inst["width"], inst["height"] = 1440, 3040
            s["instances"].append(inst); save_state(s)
            ok, reason = run_emulator(inst)
            if not ok:
                s["instances"] = [x for x in s["instances"] if x["id"] != nid]
                s["next_id"] -= 1; save_state(s)
                return None, reason
            return inst, None
        ok, reason = ensure_binder()
        if not ok:
            s["next_id"] -= 1
            return None, reason
        try: os.makedirs(inst["data"], exist_ok=True)
        except Exception: run(["sudo", "mkdir", "-p", inst["data"]])
        ident = ensure_identity(inst)
        rc, out, err = run([*DOCKER, "run", "-d", "--privileged", "--restart", "unless-stopped",
            "--cpus", PHONE_CPUS, "--memory", PHONE_MEM, "--shm-size", "1g",
            "--name", inst["container"], "-v", f"{inst['data']}:/data",
            "-p", f"127.0.0.1:{port}:5555", IMAGE,
            f"androidboot.redroid_width={width}", f"androidboot.redroid_height={height}",
            f"androidboot.redroid_dpi={dpi}", "androidboot.redroid_gpu_mode=guest",
            "androidboot.hardware=panther", "androidboot.bootloader=slider-1.2-9894658",
            f"androidboot.serialno={ident['serial']}"], timeout=120)
        if rc != 0: return None, err[-500:]
        s["instances"].append(inst); save_state(s)
        threading.Thread(target=lambda: wait_boot(inst) and deep_apply(inst), daemon=True).start()
        return inst, None

def find(iid):
    for x in STATE_DATA["instances"]:
        if x["id"] == iid: return x
    return None

def control_one(inst, a):
    t = a.get("action")
    if t == "tap":
        x, y = int(a["x"] * inst["width"]), int(a["y"] * inst["height"])
        adb_shell(inst, f"input tap {x} {y}")
    elif t == "swipe":
        adb_shell(inst, "input swipe %d %d %d %d %d" % (a["x1"]*inst["width"], a["y1"]*inst["height"],
                  a["x2"]*inst["width"], a["y2"]*inst["height"], int(a.get("ms", 300))))
    elif t == "key":
        adb_shell(inst, f"input keyevent {int(a['code'])}")
    elif t == "text":
        txt = str(a.get("text", "")).replace(" ", "%s")
        adb_shell(inst, "input text " + shlex.quote(txt))
    elif t == "launch":
        pkg = re.sub(r"[^A-Za-z0-9._]", "", str(a.get("package", "")))
        adb_shell(inst, f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1")
    elif t == "shell":
        rc, out, err = adb_shell(inst, str(a.get("cmd", ""))[:500])
        return out.decode(errors="ignore")[-2000:] + err[-500:]
    return "ok"


# ---------- deep device identity ----------
# Consistent real-device profile. Pixel 7 (panther) shipped with Android 13,
# so model/fingerprint/build/security-patch all agree with the Android 13
# ReDroid image. Every partition variant is written, plus serial, MAC,
# Android ID, timezone/locale, device name and animation-off speed settings.
# Honest limits: no modem (IMEI empty), no sensors, Play Integrity fails,
# ro.boot.* props come from the kernel cmdline and some cannot be overridden
# from build.prop (write-once ro.*), GPU renderer string stays ANGLE/SwiftShader.
BUILD_PROP_FILES = ["/system/build.prop", "/vendor/build.prop",
    "/system/product/etc/build.prop", "/system/system_ext/etc/build.prop",
    "/system/system_dlkm/etc/build.prop", "/vendor/odm/etc/build.prop",
    "/vendor/vendor_dlkm/etc/build.prop", "/vendor/odm_dlkm/etc/build.prop"]

def deep_props(inst, p):
    fp = "google/panther/panther:13/TQ3A.230805.001/10316531:user/release-keys"
    props = {
        "ro.product.model": "Pixel 7", "ro.product.brand": "google",
        "ro.product.manufacturer": "Google", "ro.product.device": "panther",
        "ro.product.name": "panther", "ro.product.board": "panther",
        "ro.build.fingerprint": fp, "ro.build.id": "TQ3A.230805.001",
        "ro.build.display.id": "TQ3A.230805.001",
        "ro.build.description": "panther-user 13 TQ3A.230805.001 10316531 release-keys",
        "ro.build.flavor": "panther-user", "ro.build.type": "user",
        "ro.build.tags": "release-keys", "ro.build.user": "android-build",
        "ro.build.host": "android-build", "ro.build.product": "panther",
        "ro.build.version.incremental": "10316531",
        "ro.build.version.security_patch": "2023-08-05",
        "ro.build.date": "Tue Aug 1 00:00:00 UTC 2023",
        "ro.build.date.utc": "1690848000",
        "ro.build.characteristics": "nosdcard",
        "ro.hardware": "panther", "ro.boot.hardware": "panther",
        "ro.board.platform": "gs201", "ro.soc.manufacturer": "Google",
        "ro.soc.model": "Tensor G2", "ro.chipname": "gs201",
        "ro.bootloader": "slider-1.2-9894658",
        "ro.product.first_api_level": "33",
        "ro.product.locale": "en-IN",
        "ro.serialno": p["serial"], "ro.boot.serialno": p["serial"],
        "dalvik.vm.heapsize": "768m", "dalvik.vm.heapgrowthlimit": "384m",
        "ro.kernel.qemu": "0",
        # --- Real mode: har point consistent (carrier/network/security/cpu) ---
        "ro.secure": "1", "ro.debuggable": "1", "ro.adb.secure": "0",  # adb control ke liye zaroori
        "ro.allow.mock.location": "0", "ro.config.low_ram": "false",
        "ro.boot.verifiedbootstate": "green", "ro.boot.flash.locked": "1",
        "ro.boot.vbmeta.device_state": "locked", "ro.boot.veritymode": "enforcing",
        "ro.warranty_bit": "0", "ro.boot.warranty_bit": "0",
        "sys.oem_unlock_allowed": "0", "ro.oem_unlock_supported": "0",
        "ro.opengles.version": "196610",
        # asal GPU driver yahi hai (angle/pastel) — mali likhne se SF crash/bootloop
        "ro.hardware.egl": "angle", "ro.hardware.vulkan": "pastel",
        "ro.telephony.default_network": "33",
        "persist.radio.multisim.config": "dsds",
        "ro.carrier": "unknown",
        "gsm.operator.alpha": p.get("carrier", "Jio"),
        "gsm.sim.operator.alpha": p.get("carrier", "Jio"),
        "gsm.operator.numeric": p.get("carrier_code", "405863"),
        "gsm.sim.operator.numeric": p.get("carrier_code", "405863"),
        "gsm.operator.iso-country": "in", "gsm.sim.operator.iso-country": "in",
        "gsm.network.type": "LTE", "gsm.data.network.type": "LTE",
        "wifi.interface": "wlan0", "ro.wifi.channels": "",
        "ro.config.ringtone": "Your_new_adventure.ogg",
        "ro.config.notification_sound": "Eureka.ogg",
        "ro.config.alarm_alert": "Bright_morning.ogg",
        "persist.sys.usb.config": "adb",  # mtp,adb par ReDroid adbd auto-start nahi hota
        "persist.service.adb.enable": "1",
        "service.adb.tcp.port": "5555",
        "ro.build.version.release_or_codename": "13",
        "ro.build.version.preview_sdk": "0",
        "ro.build.version.codename": "REL",
        "ro.product.first_api_level": "33",
        "ro.vendor.build.security_patch": "2023-08-05",
        "ro.com.google.gmsversion": "13_202308",
        "ro.setupwizard.mode": "OPTIONAL",
        "ro.opa.eligible_device": "true",
        "ro.com.google.ime.theme_id": "5",
        "persist.vendor.sensors.enable": "true",
        "ro.sensor.accelerometer": "true", "ro.sensor.gyroscope": "true",
        "ro.sensor.compass": "true", "ro.sensor.proximity": "true",
        "ro.sensor.light": "true", "ro.sensor.barometer": "true",
        "ro.camera.aux.packagelist": "com.google.android.GoogleCamera",
        "persist.vendor.camera.auxapp.list": "com.google.android.GoogleCamera",
        "ro.vendor.camera.aux.packagelist": "com.google.android.GoogleCamera",
        "ro.sf.lcd_density": str(inst.get("dpi") or 240),
        "qemu.hw.mainkeys": "0",
    }
    # partition variants so no partition still says "redroid"
    for part in ("system", "vendor", "product", "odm", "system_ext", "vendor_dlkm"):
        for k in ("model", "brand", "manufacturer", "device", "name"):
            props[f"ro.product.{part}.{k}"] = props[f"ro.product.{k}"]
        props[f"ro.{part}.build.fingerprint"] = fp
        props[f"ro.product.{part}.build.fingerprint"] = fp
    for part in ("system", "vendor", "product", "odm", "system_ext", "vendor_dlkm", "odm_dlkm", "system_dlkm"):
        props[f"ro.{part}.build.id"] = "TQ3A.230805.001"
        props[f"ro.{part}.build.type"] = "user"
        props[f"ro.{part}.build.tags"] = "release-keys"
        props[f"ro.{part}.build.version.incremental"] = "10316531"
        props[f"ro.{part}.build.version.release"] = "13"
        props[f"ro.{part}.build.version.sdk"] = "33"
    return props

def ensure_identity(inst):
    """Generate serial/Android ID/MAC once, persist in state.json profile."""
    p = inst.setdefault("profile", {})
    if not p.get("serial"):
        p["serial"] = "2A261FDH" + "".join(secrets.choice("0123456789") for _ in range(6))
    if not p.get("android_id"):
        p["android_id"] = secrets.token_hex(8)
    if not p.get("mac"):
        p["mac"] = "00:1a:11:" + ":".join(f"{secrets.randbelow(256):02x}" for _ in range(3))
    if not p.get("bt_mac"):
        p["bt_mac"] = "00:1a:11:" + ":".join(f"{secrets.randbelow(256):02x}" for _ in range(3))
    if not p.get("wifi_mac"):
        p["wifi_mac"] = p["mac"]
    p.setdefault("preset", "pixel7")
    p.setdefault("timezone", "Asia/Kolkata")
    p.setdefault("locale", "en-IN")
    # Real mode defaults (persisted; battery level drift thread se badalta hai)
    p.setdefault("carrier", "Jio"); p.setdefault("carrier_code", "405863")
    p.setdefault("battery_level", 73); p.setdefault("charging", True)
    p.setdefault("lat", 28.6139); p.setdefault("lon", 77.2090)  # New Delhi
    p.setdefault("brightness", 160); p.setdefault("volume", 10)
    with LOCK: save_state(STATE_DATA)
    return p

def write_build_props(inst, props):
    lines = "".join(f"{k}={v}\n" for k, v in props.items())
    tmp = f"/tmp/phones-props-{inst['id']}.txt"
    open(tmp, "w").write(lines)
    rc, out, err = run([*DOCKER, "cp", tmp, f"{inst['container']}:/data/local/tmp/props.txt"])
    if rc != 0: return "docker cp failed: " + err[-300:]
    files = " ".join(BUILD_PROP_FILES)
    script = (
        "while IFS= read -r line; do k=${line%%=*}; "
        f"for f in {files}; do [ -f $f ] && sed -i \"/^$k=/d\" $f; done; done < /data/local/tmp/props.txt; "
        f"for f in {files}; do [ -f $f ] && cat /data/local/tmp/props.txt >> $f; done; echo done")
    rc, out, err = run([*DOCKER, "exec", inst["container"], "sh", "-c", script], timeout=60)
    return None if rc == 0 else "build.prop edit failed: " + err[-300:]

def apply_runtime(inst):
    """Settings that live in /data or netns: re-apply after every boot."""
    p = ensure_identity(inst)
    cmds = [
        f"settings put secure android_id {p['android_id']}",
        "settings put global device_name 'Pixel 7'",
        "settings put global bluetooth_name 'Pixel 7'",
        f"setprop persist.sys.timezone {p['timezone']}",
        f"setprop persist.sys.locale {p['locale']}",
        "settings put global window_animation_scale 0",
        "settings put global transition_animation_scale 0",
        "settings put global animator_duration_scale 0",
        "settings put system screen_off_timeout 2147483647",
        "settings put global stay_on_while_plugged_in 3",
        "settings put secure long_press_timeout 300",
        "settings put secure multi_press_timeout 300",
        "settings put system pointer_speed 2",
        "settings put global wifi_scan_always_enabled 0",
        "settings put global ble_scan_always_enabled 0",
        f"wm size {inst['width']}x{inst['height']}",
        f"wm density {inst['dpi']}",
        "cmd role add-role-holder --user 0 android.app.role.BROWSER org.mozilla.fennec_fdroid",
    ]
    for pkg in ("com.google.android.marvin.talkback", "com.google.android.projection.gearhead",
                "com.google.android.feedback", "com.google.android.partnersetup",
                "com.android.music", "com.android.musicfx",
                "com.google.android.googlequicksearchbox"):
        cmds.append(f"pm disable-user --user 0 {pkg} >/dev/null 2>&1")
    adb_shell(inst, "; ".join(cmds), timeout=20)
    if p.get("real"):
        apply_real(inst)
    # MAC on eth0 via container netns (host side, persists only until restart)
    rc, out, _ = run([*DOCKER, "inspect", "-f", "{{.State.Pid}}", inst["container"]])
    pid = out.decode().strip()
    if pid and pid != "0":
        run(["sudo", "nsenter", "-t", pid, "-n", "ip", "link", "set", "dev", "eth0", "down"])
        run(["sudo", "nsenter", "-t", pid, "-n", "ip", "link", "set", "dev", "eth0", "address", p["mac"]])
        run(["sudo", "nsenter", "-t", pid, "-n", "ip", "link", "set", "dev", "eth0", "up"])

# ---------- Real mode: battery/GPS/network/settings, live drift ----------
# Battery: dumpsys battery set (present/level/ac/status/temp/counter) — health/
# voltage is build me set nahi hote (unknown option), wo 1/0 rehte hain.
# GPS: test provider (mock) — apps ko location milta hai, isMock flag rehta hai.
# Sensors/camera/modem HAL hi nahi hai ReDroid me — props/settings se aage nahi.
REAL_DRIFT_STARTED = set()

def battery_cmds(p):
    lvl = max(1, min(100, int(p.get("battery_level", 73))))
    chg = bool(p.get("charging", True))
    status = 5 if lvl >= 100 else (2 if chg else 3)  # full/charging/discharging
    temp = random.randint(288, 318)  # 28.8-31.8 C
    counter = int(lvl * 43500)  # ~4350mAh Pixel 7, uAh approx
    return (f"dumpsys battery set present 1; dumpsys battery set level {lvl}; "
            f"dumpsys battery set ac {1 if chg else 0}; dumpsys battery set usb 0; "
            f"dumpsys battery set wireless 0; dumpsys battery set status {status}; "
            f"dumpsys battery set temp {temp}; dumpsys battery set counter {counter}")

def apply_real(inst):
    p = ensure_identity(inst)
    lat, lon = p.get("lat", 28.6139), p.get("lon", 77.2090)
    cmds = [
        battery_cmds(p),
        # display / sound / input — real phone jaisi values
        f"settings put system screen_brightness {int(p.get('brightness',160))}",
        "settings put system screen_brightness_mode 0",
        "settings put system font_scale 1.0",
        "settings put system time_12_24 12",
        "settings put system date_format dd/MM/yyyy",
        "settings put system accelerometer_rotation 1",
        "settings put system volume_ring_speaker 5",
        "settings put system volume_notification_speaker 5",
        "settings put system volume_alarm_speaker 6",
        f"cmd media_session volume --stream 3 --set {int(p.get('volume',10))}",
        "cmd media_session volume --stream 2 --set 5",
        "cmd media_session volume --stream 5 --set 5",
        "cmd media_session volume --stream 4 --set 6",
        # radios / network / carrier
        "settings put global airplane_mode_on 0",
        "settings put global mobile_data 1",
        "settings put global data_roaming 0",
        "settings put global wifi_on 1",
        "settings put global bluetooth_on 0",  # BT HAL sim hai, on karne se crash loop
        "settings put global nfc_on 1",
        "settings put global preferred_network_mode 33",
        f"settings put secure bluetooth_address {p['bt_mac']}",
        "settings put global bluetooth_name 'Pixel 7'",
        "settings put global device_name 'Pixel 7'",
        f"setprop gsm.operator.alpha {p.get('carrier','Jio')}",
        f"setprop gsm.sim.operator.alpha {p.get('carrier','Jio')}",
        f"setprop gsm.operator.numeric {p.get('carrier_code','405863')}",
        f"setprop gsm.sim.operator.numeric {p.get('carrier_code','405863')}",
        "setprop gsm.network.type LTE",
        "setprop gsm.data.network.type LTE",
        "setprop gsm.sim.state READY",
        "setprop gsm.current.phone-type 1",
        # location on + GPS test provider (Delhi default, profile me badal sakte ho)
        "settings put secure location_mode 3",
        "cmd location set-location-enabled true",
        "appops set --uid 2000 android:mock_location allow",
        "settings put secure mock_location 1",
        "cmd location providers add-test-provider gps --requiresSatellite --supportsAltitude --supportsSpeed --supportsBearing --powerRequirement 3",
        "cmd location providers add-test-provider network --requiresNetwork --supportsAltitude --powerRequirement 2",
        "cmd location providers set-test-provider-enabled gps true",
        "cmd location providers set-test-provider-enabled network true",
        f"cmd location providers set-test-provider-location gps --location {lat},{lon} --accuracy 8",
        f"cmd location providers set-test-provider-location network --location {lat},{lon} --accuracy 25",
        # misc real settings
        "settings put global development_settings_enabled 1",  # 0 karne se adbd band ho jata hai
        "settings put global adb_enabled 1",
        "settings put secure install_non_market_apps 0",
        "settings put global auto_time 1",
        "settings put global auto_time_zone 0",
        "settings put system screen_off_timeout 2147483647",
        "settings put global stay_on_while_plugged_in 3",
        "settings put secure screensaver_enabled 0",
        "settings put global heads_up_notifications_enabled 1",
    ]
    adb_shell(inst, "; ".join(cmds), timeout=30)
    start_battery_drift(inst)
    return ("Real mode ON: battery present/charging level live drift, GPS location, "
            "Jio LTE carrier props, WiFi/BT on + BT MAC, brightness/volume, "
            "timezone/locale/device name — restart par bhi apply hoga")

def start_battery_drift(inst):
    if inst["id"] in REAL_DRIFT_STARTED: return
    REAL_DRIFT_STARTED.add(inst["id"])
    def loop():
        while True:
            time.sleep(90)
            try:
                p = inst.get("profile", {})
                if not p.get("real"): continue
                lvl = int(p.get("battery_level", 73)); chg = bool(p.get("charging", True))
                # charging: +1 har ~90s; full par discharge shuru; low par charge
                if chg:
                    lvl += 1
                    if lvl >= 100: lvl = 100; chg = False
                else:
                    lvl -= 1
                    if lvl <= 18: chg = True
                p["battery_level"] = lvl; p["charging"] = chg
                with LOCK: save_state(STATE_DATA)
                rc, out, _ = adb_shell(inst, "getprop sys.boot_completed", timeout=6)
                if out.decode(errors="ignore").strip() == "1":
                    # GPS ko halka sa hilao taaki location zinda lage (~10m)
                    lat = p.get("lat", 28.6139) + random.uniform(-0.00008, 0.00008)
                    lon = p.get("lon", 77.2090) + random.uniform(-0.00008, 0.00008)
                    adb_shell(inst, battery_cmds(p) +
                        f"; cmd location providers set-test-provider-location gps --location {lat:.6f},{lon:.6f} --accuracy {random.randint(5,14)}",
                        timeout=15)
            except Exception:
                pass
    threading.Thread(target=loop, daemon=True).start()

def real_apply(inst):
    """Real mode full: props (deep) + restart + runtime real settings."""
    p = ensure_identity(inst)
    p["real"] = True
    with LOCK: save_state(STATE_DATA)
    if backend_for(inst) == "emulator":
        apply_runtime(inst)
        return apply_real(inst)
    msg = deep_apply(inst)  # props + restart + apply_runtime (real included)
    return msg + " | " + apply_real(inst)

def wait_boot(inst, timeout_s=300):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        rc, out, _ = adb_shell(inst, "getprop sys.boot_completed", timeout=6)
        if out.decode(errors="ignore").strip() == "1": return True
        # adbd kabhi auto-start nahi hota (usb config badalne par) — docker se jagao.
        # Sirf docker-boot dekh kar return mat karo: runtime settings ADB se
        # lagti hain, isliye ADB par boot=1 milna hi asal ready hai.
        run([*DOCKER, "exec", inst["container"], "sh", "-c",
            "setprop service.adb.tcp.port 5555; start adbd"], timeout=10)
        time.sleep(3)
    return False

def deep_apply(inst, restart=True):
    """Full deep identity: build.prop files + runtime settings + restart.
    Emulator par build.prop edit nahi hota (system image read-only, docker cp
    wala rasta ReDroid ke liye hai) — wahan sirf runtime settings lagti hain."""
    if backend_for(inst) == "emulator":
        apply_runtime(inst)
        return "emulator phone: runtime settings applied (deep identity sirf ReDroid par)"
    p = ensure_identity(inst)
    err = write_build_props(inst, deep_props(inst, p))
    if err: return err
    if restart:
        run([*DOCKER, "restart", inst["container"]], timeout=90)
        if not wait_boot(inst): return "profile written but phone did not boot in time"
    apply_runtime(inst)
    return "deep Pixel 7 identity applied (model/brand/fingerprint/serial/MAC/Android ID/timezone), animations off"

def apply_profile(inst, p):
    if p.get("preset") == "pixel7" or p.get("deep"):
        inst["profile"] = {**inst.get("profile", {}), **{k: v for k, v in p.items() if v}}
        return deep_apply(inst)
    """Edit build.prop in container overlay (root) + android_id. Needs restart for ro.* props."""
    props = {}
    for k, prop in [("model","ro.product.model"),("brand","ro.product.brand"),
                    ("manufacturer","ro.product.manufacturer"),("device","ro.product.device"),
                    ("name","ro.product.name"),("fingerprint","ro.build.fingerprint")]:
        if p.get(k): props[prop] = re.sub(r"[^A-Za-z0-9 ._:/-]", "", str(p[k]))[:120]
    if props:
        lines = "".join(f"{k}={v}\n" for k, v in props.items())
        script = ("for f in /system/build.prop /vendor/build.prop; do "
                  "grep -v -E '^(" + "|".join(re.escape(k) for k in props) + ")=' $f > /tmp/bp && cat /tmp/bp > $f; "
                  f"printf %s {shlex.quote(lines)} >> $f; done; echo done")
        rc, out, err = run([*DOCKER, "exec", inst["container"], "sh", "-c", script])
        if rc != 0: return "build.prop edit failed: " + err[-300:]
    inst["profile"] = p
    with LOCK: save_state(STATE_DATA)
    if p.get("android_id"):
        aid = re.sub(r"[^a-fA-F0-9]", "", str(p["android_id"]))[:16] or secrets.token_hex(8)
        adb_shell(inst, f"settings put secure android_id {aid}")
    return "profile saved; restart phone to apply model/brand/fingerprint"

def apply_proxy(inst, p):
    typ = p.get("type", "none"); host = str(p.get("host", "")); port = int(p.get("port") or 0)
    # clear old
    adb_shell(inst, "settings put global http_proxy :0")
    stop_redsocks(inst)
    if typ == "http" and host and port:
        adb_shell(inst, f"settings put global http_proxy {host}:{port}")
        msg = "HTTP proxy set (apps that honour system proxy; some ignore it)"
    elif typ == "socks5" and host and port:
        msg = start_redsocks(inst, host, port, p.get("user",""), p.get("pass",""))
    else:
        msg = "proxy cleared"
    inst["proxy"] = {"type": typ, "host": host, "port": port}
    with LOCK: save_state(STATE_DATA)
    return msg

def redsocks_port(inst): return 18000 + inst["id"]

def stop_redsocks(inst):
    run(["sudo", "pkill", "-f", f"redsocks-{inst['id']}.conf"])
    rc, out, _ = run([*DOCKER, "inspect", "-f", "{{.State.Pid}}", inst["container"]])
    pid = out.decode().strip()
    if pid and pid != "0":
        run(["sudo", "nsenter", "-t", pid, "-n", "iptables", "-t", "nat", "-F", "OUTPUT"])

def start_redsocks(inst, host, port, user, pw):
    rp = redsocks_port(inst)
    conf = f"""base {{ log_debug = off; log_info = on; daemon = on; redirector = iptables; }}
redsocks {{ local_ip = 172.17.0.1; local_port = {rp}; ip = {host}; port = {port}; type = socks5;
"""
    if user: conf += f' login = "{user}"; password = "{pw}";\n'
    conf += "}\n"
    path = f"{BASE}/redsocks-{inst['id']}.conf"
    run(["sudo", "mkdir", "-p", BASE])
    p = subprocess.run(["sudo", "tee", path], input=conf.encode(), capture_output=True)
    rc, out, err = run(["sudo", "redsocks", "-c", path])
    if rc != 0: return "redsocks start failed: " + err[-300:]
    rc, out, _ = run([*DOCKER, "inspect", "-f", "{{.State.Pid}}", inst["container"]])
    pid = out.decode().strip()
    if not pid or pid == "0": return "phone not running"
    # DNAT container TCP (80/443/all) to redsocks on docker gateway; skip proxy host itself
    cmds = [["sudo","nsenter","-t",pid,"-n","iptables","-t","nat","-F","OUTPUT"],
            ["sudo","nsenter","-t",pid,"-n","iptables","-t","nat","-A","OUTPUT","-d",host,"-j","RETURN"],
            ["sudo","nsenter","-t",pid,"-n","iptables","-t","nat","-A","OUTPUT","-p","tcp","-j","DNAT","--to-destination",f"172.17.0.1:{rp}"]]
    for c in cmds:
        rc, out, err = run(c)
        if rc != 0: return "iptables failed: " + err[-300:]
    return "SOCKS5 proxy active for TCP (DNS/UDP not proxied)"

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def authed(self, q):
        tok = self.headers.get("X-Phones-Token") or q.get("token", [""])[0]
        cookie = self.headers.get("Cookie", "")
        m = re.search(r"phones_token=([^;]+)", cookie)
        if m: tok = m.group(1)
        if not TOKEN: return True  # no token configured = open (user choice)
        return secrets.compare_digest(tok or "", TOKEN)
    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 260_000_000: return {}
        try: return json.loads(self.rfile.read(n) or b"{}")
        except Exception: return {}
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), "rb").read()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html))); self.end_headers(); self.wfile.write(html); return
        if not self.authed(q): return self.send_json({"error": "unauthorized"}, 401)
        if u.path == "/api/instances":
            ds = docker_status()
            with ThreadPoolExecutor(10) as ex:
                items = list(ex.map(lambda i: enrich(i, ds), STATE_DATA["instances"]))
            return self.send_json({"instances": items, "mem_available_mb": mem_available_mb()})
        m = re.match(r"/api/instances/(\d+)/screen\.(png|jpg)$", u.path)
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
                    ctype = "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"
                else:
                    rc, png, err = adb(inst, "exec-out", "screencap", "-p", timeout=15)
                    if rc != 0 or len(png) < 1000: return self.send_json({"error": "screen unavailable"}, 503)
                    data, ctype = png, "image/png"
                screen_cache[inst["id"]] = (now, data, ctype)
            self.send_response(200); self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data); return
        return self.send_json({"error": "not found"}, 404)
    def do_POST(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/api/login":
            b = self.body_json()
            if not TOKEN or secrets.compare_digest(str(b.get("token", "")), TOKEN):
                body = b'{"ok":true}'
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Set-Cookie", f"phones_token={TOKEN}; Path=/phones/; Max-Age=2592000; SameSite=Lax")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
            return self.send_json({"error": "wrong token"}, 401)
        if not self.authed(q): return self.send_json({"error": "unauthorized"}, 401)
        b = self.body_json()
        if u.path == "/api/instances":
            if len(STATE_DATA["instances"]) >= MAX_PHONES:
                return self.send_json({"created": [], "error": f"Max {MAX_PHONES} phone(s) allowed (PHONES_MAX)."}, 400)
            count = min(int(b.get("count") or 1), MAX_PHONES - len(STATE_DATA["instances"])); created = []; err = None
            for k in range(count):
                inst, err = create_instance(b.get("name"), int(b.get("width") or 720),
                                            int(b.get("height") or 1280), int(b.get("dpi") or 320))
                if err: break
                created.append(inst["id"])
            return self.send_json({"created": created, "error": err}, 200 if created else 400)
        if u.path == "/api/control":
            ids = b.get("ids") or []
            targets = [find(i) for i in ids if find(i)]
            with ThreadPoolExecutor(10) as ex:
                results = list(ex.map(lambda i: control_one(i, b), targets))
            return self.send_json({"ok": True, "targets": len(targets), "results": results})
        if u.path == "/api/install":
            ids = b.get("ids") or []; targets = [find(i) for i in ids if find(i)]
            data = base64.b64decode(b.get("apk_base64", ""))
            if len(data) < 1000: return self.send_json({"error": "bad apk"}, 400)
            path = f"/tmp/phones-{int(time.time())}.apk"; open(path, "wb").write(data)
            def inst_one(i):
                rc, out, err = adb(i, "install", "-r", path, timeout=300)
                return out.decode(errors="ignore")[-300:] + err[-300:]
            with ThreadPoolExecutor(5) as ex: results = list(ex.map(inst_one, targets))
            os.unlink(path)
            return self.send_json({"ok": True, "results": results})
        m = re.match(r"/api/instances/(\d+)/(start|stop|restart|delete|profile|proxy|root|real)$", u.path)
        if m:
            inst = find(int(m.group(1))); act = m.group(2)
            if not inst: return self.send_json({"error": "not found"}, 404)
            if act == "start":
                if mem_available_mb() < 2000: return self.send_json({"error": "RAM guard: not enough free RAM"}, 400)
                # Missing container = yahin create karo (binder/image/docker run),
                # fail ho to pura error detail UI ko do, silent 'missing' nahi.
                ok, detail = ensure_phone(inst)
                inst["last_error"] = "" if ok else detail
                with LOCK: save_state(STATE_DATA)
                if not ok: return self.send_json({"ok": False, "error": detail}, 400)
                threading.Thread(target=lambda: wait_boot(inst, 420) and apply_runtime(inst), daemon=True).start()
                mins = "2-5 minute (emulator, pehli baar image download alag)" if backend_for(inst) == "emulator" else "1-2 minute"
                return self.send_json({"ok": True, "message": f"Phone start ho raha hai, boot me {mins} lagenge"})
            elif act == "stop":
                stop_redsocks(inst)
                rc, out, err = run([*DOCKER, "stop", inst["container"]], timeout=60)
            elif act == "restart":
                if inst["container"] not in docker_status():
                    ok, detail = ensure_phone(inst)
                    inst["last_error"] = "" if ok else detail
                    with LOCK: save_state(STATE_DATA)
                    if not ok: return self.send_json({"ok": False, "error": detail}, 400)
                    return self.send_json({"ok": True, "message": "Phone create karke start kar diya, boot me 1-2 minute"})
                rc, out, err = run([*DOCKER, "restart", inst["container"]], timeout=90)
                threading.Thread(target=lambda: wait_boot(inst) and apply_runtime(inst), daemon=True).start()
                if inst.get("proxy", {}).get("type") == "socks5":
                    threading.Timer(25, lambda: apply_proxy(inst, inst["proxy"])).start()
            elif act == "delete":
                if inst["id"] == 1: return self.send_json({"error": "Phone 1 is the original, delete blocked"}, 400)
                stop_redsocks(inst)
                rc, out, err = run([*DOCKER, "rm", "-f", inst["container"]], timeout=60)
                if b.get("wipe"): run(["sudo", "rm", "-rf", os.path.dirname(inst["data"])])
                with LOCK:
                    STATE_DATA["instances"] = [x for x in STATE_DATA["instances"] if x["id"] != inst["id"]]
                    save_state(STATE_DATA)
            elif act == "profile":
                return self.send_json({"ok": True, "message": apply_profile(inst, b)})
            elif act == "real":
                return self.send_json({"ok": True, "message": real_apply(inst)})
            elif act == "proxy":
                return self.send_json({"ok": True, "message": apply_proxy(inst, b)})
            elif act == "root":
                rc, out, err = adb(inst, "root", timeout=20)
                time.sleep(2)
                rc2, out2, _ = adb_shell(inst, "id")
                return self.send_json({"ok": b"uid=0" in out2, "message": out2.decode(errors="ignore").strip()})
            return self.send_json({"ok": rc == 0, "error": err[-400:] if rc else None})
        return self.send_json({"error": "not found"}, 404)

if __name__ == "__main__":
    os.makedirs(BASE, exist_ok=True)
    for _inst in STATE_DATA.get("instances", []):
        if _inst.get("profile", {}).get("real"):
            start_battery_drift(_inst)
            threading.Thread(target=lambda i=_inst: wait_boot(i) and apply_runtime(i), daemon=True).start()
    print(f"phones dashboard on {BIND}:{PORT}", flush=True)
    ThreadingHTTPServer((BIND, PORT), H).serve_forever()
