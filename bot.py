"""بوت تليجرام لتحميل الفيديوهات (يوتيوب / تيك توك / فيسبوك / انستجرام / تويتر) من الرابط.
التوكن بيتقرا من متغير بيئة TELEGRAM_BOT_TOKEN أو من ملف .env (مش مكتوب في الكود)."""
import os
import subprocess, re, sys, time, json, uuid, shutil, tempfile, logging, threading
import requests
import urllib.parse
import yt_dlp

LIMIT = 49 * 1024 * 1024  # حد تليجرام للبوتات 50MB، سيبنا هامش
URL_RE = re.compile(r"https?://[^\s]+")
ALLOWED = ("youtube.com", "youtu.be", "tiktok.com", "facebook.com", "fb.watch",
           "fb.com", "instagram.com", "twitter.com", "x.com", "snapchat.com",
           "pinterest.com", "pin.it", "soundcloud.com")
log = logging.getLogger("bot")
DESC = ("🎵 نزّل أي حاجة في ثواني!\n"
        "ابعت لينك من يوتيوب أو تيك توك أو إنستجرام، أو اكتب اسم المهرجان أو الأغنية، واختار فيديو أو صوت.\n"
        "سريع، ببلاش، وسهل 🔥")
SHORT_DESC = "نزّل فيديو أو صوت من يوتيوب وتيك توك وإنستجرام ببلاش 🔥"


def load_token():
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not tok and os.path.exists(".env"):
        for line in open(".env", encoding="utf-8"):
            if line.startswith("TELEGRAM_BOT_TOKEN="):
                tok = line.split("=", 1)[1].strip().strip('"\'')
    return tok


def load_channels():
    """القنوات الإجبارية: من ملف channels.txt (سطر لكل قناة، مثال @mychannel) أو متغير REQUIRED_CHANNELS."""
    raw = []
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "channels.txt")
    if os.path.exists(p):
        raw += open(p, encoding="utf-8").read().splitlines()
    raw += (os.environ.get("REQUIRED_CHANNELS") or "").replace(",", "\n").splitlines()
    out = []
    for c in raw:
        c = c.strip()
        if not c or c.startswith("#"):
            continue
        c = c.replace("https://t.me/", "").replace("http://t.me/", "").lstrip("@").strip("/")
        out.append("@" + c)
    return out


def allowed(url):
    host = re.sub(r"^https?://([^/]+).*", r"\1", url).lower()
    return any(host == d or host.endswith("." + d) for d in ALLOWED)


HEIGHTS = [144, 240, 360, 480, 720, 1080]
PENDING_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pending.json")
try:
    with open(PENDING_FILE) as _f:
        PENDING = json.load(_f)
except Exception:
    PENDING = {}  # key -> (url, options) (callback_data محدود بـ 64 حرف)
TITLES = {}
PROBE_DUR = {}
UPL = {}
THUMBS = {}
META = {}
BOTUN = {"v": "bofdkdgfysbot"}
MUSIC_PENDING = {}  # key -> short YouTube result list


SEEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen.json")
try:
    with open(SEEN_FILE) as _f:
        SEEN = set(json.load(_f))
except Exception:
    SEEN = set()


WELCOMED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "welcomed.json")
try:
    with open(WELCOMED_FILE) as _f:
        WELCOMED = set(json.load(_f))
except Exception:
    WELCOMED = set()


def save_welcomed():
    try:
        with open(WELCOMED_FILE, "w") as f:
            json.dump(sorted(WELCOMED), f)
    except Exception:
        pass


NOTI_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "noti.json")
try:
    with open(NOTI_FILE) as _f:
        NOTI = set(json.load(_f))
except Exception:
    NOTI = set(SEEN) - {7931299387}


def save_noti():
    try:
        with open(NOTI_FILE, "w") as f:
            json.dump(sorted(NOTI), f)
    except Exception:
        pass


def save_seen():
    try:
        with open(SEEN_FILE, "w") as f:
            json.dump(sorted(SEEN), f)
    except Exception:
        pass


BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "state.json")
try:
    with open(STATE_FILE) as _f:
        STATE = json.load(_f)
except Exception:
    STATE = {}
STATE.setdefault("on", True)
STATE.setdefault("banned", [])
STATE.setdefault("notify", True)
ADMIN_WAIT = {}
BC_DRAFT = {}
DL_SEM = threading.Semaphore(2)


def save_state():
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(STATE, f)
    except Exception:
        pass


def load_admins():
    ids = set()
    raw = os.environ.get("ADMIN_IDS") or ""
    try:
        with open(os.path.join(BASE, "admin.txt")) as f:
            raw += "\n" + f.read()
    except Exception:
        pass
    for p in re.split(r"[\s,]+", raw):
        if p.strip().isdigit():
            ids.add(int(p))
    return ids


def is_admin(uid):
    return bool(uid) and uid in load_admins()


def save_pending():
    try:
        with open(PENDING_FILE, "w") as f:
            json.dump(PENDING, f)
    except Exception:
        pass


def clean_query(q):
    """بينضّف الاستعلام من الإيموجي والعلامات اللي بتلخبط البحث."""
    q = re.sub(r"[^\w\s\u0600-\u06FF]", " ", q or "")
    return re.sub(r"\s+", " ", q).strip()


def search_entries(query, needed):
    """بيدوّر على يوتيوب وبعدين ساوند كلاود، وبيعيد المحاولة باستعلام أنضف لو مفيش نتايج."""
    variants = []
    for q in (query, clean_query(query)):
        if q and q not in variants:
            variants.append(q)
    words = (clean_query(query) or "").split()
    if len(words) > 4:
        variants.append(" ".join(words[:3]))
    for q in variants:
        for prefix in ("ytsearch", "scsearch"):
            for attempt in (0, 1):
                try:
                    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True,
                                           "extract_flat": True, "socket_timeout": 30,
                                           "impersonate": IMP}) as ydl:
                        info = ydl.extract_info(f"{prefix}{needed + 1}:" + q, download=False)
                    entries = [e for e in (info.get("entries") or []) if e]
                except Exception as ex:
                    log.info("search %s %r failed: %s: %s", prefix, q, type(ex).__name__, str(ex)[:160])
                    break  # لو الاستعلام نفسه فشل، مش هنعيده
                if entries:
                    log.info("search ok: %s %r -> %d", prefix, q, len(entries))
                    return entries
                log.info("search %s %r: no entries (try %d)", prefix, q, attempt)
                time.sleep(1.5)
    return []


def short_num(n):
    if not isinstance(n, int) or n < 0:
        return "-"
    if n >= 1000000:
        return ("%.1fM" % (n / 1000000.0)).replace(".0M", "M")
    if n >= 1000:
        return ("%.1fK" % (n / 1000.0)).replace(".0K", "K")
    return str(n)


def fmt_for(h):
    return f"bv*[height<={h}]+ba/b[height<={h}]/b" if h else "b"


def mb(n):
    return f"{n / 1048576:.0f}MB"


try:
    import curl_cffi  # noqa: F401
    from yt_dlp.networking.impersonate import ImpersonateTarget
    IMP = ImpersonateTarget("chrome")
except Exception:
    IMP = None


RATE = {144: "90k", 240: "180k", 360: "300k", 480: "450k", 720: "800k"}


HTTP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

TIKTOK_DIRECT = {}  # url -> {"play":..., "title":..., "duration":..., "size":..., "cover":...}

SITE_NAMES = (("tiktok.com", "تيك توك"), ("facebook.com", "فيسبوك"), ("fb.watch", "فيسبوك"),
              ("fb.com", "فيسبوك"), ("instagram.com", "إنستجرام"), ("twitter.com", "إكس"),
              ("x.com", "إكس"), ("snapchat.com", "سناب شات"), ("pinterest.com", "بينترست"),
              ("pin.it", "بينترست"), ("soundcloud.com", "ساوند كلاود"), ("youtube.com", "يوتيوب"),
              ("youtu.be", "يوتيوب"))


def site_of(url):
    """اسم الموقع بالعربي من اللينك، عشان رسالة الخطأ تبقى صريحة."""
    host = re.sub(r"^https?://([^/]+).*", r"\1", url).lower()
    for d, name in SITE_NAMES:
        if host == d or host.endswith("." + d):
            return name
    return ""


def tiktok_id(url):
    m = re.search(r"/video/(\d{15,25})", url) or re.search(r"(?<!\d)(\d{19})(?!\d)", url)
    return m.group(1) if m else None


def tikwm_info(url, hint=""):
    """لما تيك توك يرفض yt-dlp (status 10231): بنجيب لينك مباشر من tikwm، مجاني ومن غير كوكيز."""
    canon = url
    vid = tiktok_id(url) or tiktok_id(hint or "")
    if vid:
        canon = "https://www.tiktok.com/@_/video/" + vid
    for base in ("https://www.tikwm.com/api/?url=", "https://tikwm.com/api/?url="):
        try:
            r = requests.get(base + urllib.parse.quote(canon, safe=""), timeout=25,
                             headers={"User-Agent": HTTP_UA, "Accept": "application/json"})
            j = r.json() or {}
            d = j.get("data") or {}
            play = d.get("hdplay") or d.get("play") or d.get("wmplay")
            if play:
                log.info("tikwm ok for %s (id %s)", canon[:70], d.get("id"))
                return {"play": play, "title": (d.get("title") or "")[:200],
                        "duration": d.get("duration") or 0,
                        "size": d.get("hd_size") or d.get("size") or 0,
                        "cover": d.get("origin_cover") or d.get("cover")}
            log.info("tikwm no play for %s: %s", canon[:70], str(j.get("msg"))[:120])
        except Exception as ex:
            log.info("tikwm failed %s: %s", base, str(ex)[:120])
    return None


def err_text(url, ex=None):
    """رسالة خطأ صريحة حسب الموقع بدل الرسالة العامة."""
    name = site_of(url)
    detail = str(ex or "").lower()
    if "no video" in detail:
        return "البوست ده مفيهوش فيديو 🙏 ابعت لينك فيديو أو ريل."
    if "tiktok.com" in url.lower():
        return "تيك توك رافض التحميل من السيرفر دلوقتي 🙏 جرب لينك تاني أو منصة تانية."
    if re.search(r"(facebook\.com|fb\.watch|fb\.com)", url, re.I):
        return "فيسبوك مش بيسلّم المحتوى من غير تسجيل دخول، فمش هينفع نحمل منه 🙏"
    if "instagram.com" in url.lower():
        return "إنستجرام محتاج تسجيل دخول، فمش هينفع نحمل منه 🙏"
    if "soundcloud.com" in url.lower():
        return "ساوند كلاود مش راضي يديني الملف ده 🙏 جرب لينك تاني."
    if any(w in detail for w in ("private", "login", "sign in", "log in", "cookies")):
        return (f"الرابط على {name} خاص أو محتاج تسجيل دخول 🙏" if name else "الرابط خاص أو محتاج تسجيل دخول 🙏")
    if any(w in detail for w in ("404", "not found", "unavailable", "not available", "removed")):
        return (f"مقدرتش ألاقي المحتوى على {name} (ممكن يكون محذوف أو اللينك بايظ) 🙏"
                if name else "مقدرتش ألاقي المحتوى (ممكن يكون محذوف أو اللينك بايظ) 🙏")
    return (f"{name} مش راضي يديني المحتوى ده دلوقتي 🙏 جرب لينك تاني."
            if name else "مقدرتش أقرا الرابط 🙏 جرب لينك تاني.")


def fetch_direct(direct, outdir, kind):
    """بينزّل اللينك المباشر اللي رجع من tikwm (mp4 من غير علامة مائية)."""
    src = os.path.join(outdir, "tt.mp4")
    limit = LIMIT * (12 if kind in ("a", "o") else 4)
    got = 0
    with requests.get(direct["play"], stream=True, timeout=90,
                      headers={"User-Agent": HTTP_UA, "Referer": "https://www.tiktok.com/"}) as r:
        r.raise_for_status()
        with open(src, "wb") as f:
            for chunk in r.iter_content(262144):
                if not chunk:
                    continue
                got += len(chunk)
                if got > limit:
                    raise TooBig("too big")
                f.write(chunk)
    if not got or not os.path.exists(src):
        raise RuntimeError("الملف فاضي.")
    META[outdir] = {"title": direct.get("title"), "uploader": "", "duration": direct.get("duration"),
                    "thumbnail": direct.get("cover")}
    if kind == "a":
        if not shutil.which("ffmpeg"):
            raise RuntimeError("تحويل الصوت مش متاح دلوقتي.")
        out = os.path.join(outdir, "tt.mp3")
        r = subprocess.run(["ffmpeg", "-y", "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", out],
                           capture_output=True, timeout=900)
        if r.returncode != 0 or not os.path.exists(out):
            raise RuntimeError("مقدرتش أطلع الصوت من الفيديو.")
        os.remove(src)
        return out
    return src


def probe(url):
    """بيرجّع (العنوان, [خيارات الفيديو], حجم الصوت). كل خيار: dict(q,label,fid,size)."""
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True,
                               "socket_timeout": 30, "impersonate": IMP}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as ex:
        log.info("probe failed: %s: %s", type(ex).__name__, str(ex)[:200])
        if re.search(r"tiktok\.com", url, re.I):
            tw = tikwm_info(url, str(ex))
            if tw:
                TIKTOK_DIRECT[url] = tw
                PROBE_DUR[url] = tw.get("duration") or 0
                title = (tw.get("title") or TITLES.get(url) or "").strip()
                if title:
                    TITLES[url] = title
                return title[:200], [{"q": 1080, "label": "فيديو (من غير علامة مائية)", "fid": "direct",
                                      "audio": True, "size": tw.get("size") or None, "scale": None,
                                      "play": tw["play"]}], None
        raise
    dur = info.get("duration") or 0
    PROBE_DUR[url] = dur
    fmts = info.get("formats") or []

    def size(f):
        sz = f.get("filesize") or f.get("filesize_approx")
        if not sz and f.get("tbr") and dur:
            sz = f["tbr"] * 125 * dur
        return sz

    audio = [size(f) for f in fmts if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")]
    asz = max([a for a in audio if a] or [0]) or None
    best = {}  # الجودة -> أحسن فورمات
    for f in fmts:
        if f.get("vcodec") == "none" or not f.get("format_id"):
            continue
        w, hh = f.get("width"), f.get("height")
        if w and hh:
            q = min(w, hh)  # الفيديو الطولي (تيك توك) ارتفاعه أكبر من جودته
            label = f"{q}p"
        elif hh:
            q = hh
            label = f"{q}p"
        else:
            fid = str(f["format_id"]).lower()
            if "hd" in fid:
                q, label = 100000, "جودة عالية HD"
            elif "sd" in fid:
                q, label = 50000, "جودة عادية SD"
            else:
                q, label = 75000, "فيديو"
        key = (q, label)
        cur = best.get(key)
        # Prefer Telegram-friendly AVC and an already muxed MP4 when possible.
        score = (f.get("vcodec", "").startswith("avc"),
                 f.get("acodec") not in (None, "none") and f.get("ext") == "mp4",
                 f.get("tbr") or 0)
        if cur is None or score > cur[0]:
            best[key] = (score, f)
    if any(k[0] < 50000 for k in best):
        best = {k: v for k, v in best.items() if k[0] != 75000}  # فورمات من غير أبعاد مكرر
    opts = []
    for (q, label), (_, f) in sorted(best.items()):
        v = size(f)
        has_audio = f.get("acodec") not in (None, "none")
        total = (v + (0 if has_audio else (asz or 0))) if v else None
        opts.append({"q": q, "label": label, "fid": f["format_id"], "audio": has_audio, "size": total, "scale": None})
    real = [o for o in opts if o["q"] < 50000]
    if real:  # جودات أقل بتتعمل بالتحويل من أقرب جودة أصلية أعلى منها
        top = max(o["q"] for o in real)
        have = {o["q"] for o in real}
        for t in (144, 240, 360, 480, 720):
            if t < top and t not in have:
                base = min((o for o in real if o["q"] > t), key=lambda o: o["q"])
                est = None  # حجم المحوَّل مش معروف قبل التحويل
                opts.append({"q": t, "label": f"{t}p", "fid": base["fid"], "audio": base["audio"],
                             "size": est, "scale": t})
    opts.sort(key=lambda o: o["q"])
    fit = [o for o in opts if not (o["size"] and o["size"] > LIMIT)]
    opts = fit or opts[:1]
    return (info.get("title") or "")[:200], opts, asz


def sc_fallback(url, outdir, opts, hint=None):
    """لو يوتيوب رفض: بنجيب العنوان من oembed وندوّر عليه في ساوند كلاود وننزّل الصوت."""
    title = (hint or TITLES.get(url) or "").strip()
    if not title:
        for u in ("https://www.youtube.com/oembed", "https://noembed.com/embed"):
            try:
                r = requests.get(u, params={"url": url, "format": "json"}, timeout=15)
                title = (r.json().get("title") or "").strip()
                log.info("oembed %s -> %r (http %s)", u, title[:50], r.status_code)
            except Exception as ex:
                log.info("oembed failed %s: %s", u, type(ex).__name__)
            if title:
                break
    if not title:
        log.info("sc fallback: no title for %s", url)
        return False
    full = clean_query(title) or title
    words = full.split()
    latin = " ".join(w for w in words if re.fullmatch(r"[A-Za-z0-9]+", w))
    variants = []
    for v in (full[:100], " ".join(words[:5]), latin, " ".join(words[:3])):
        if v and v not in variants:
            variants.append(v)
    cands = []
    for v in variants:
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "socket_timeout": 30}) as ydl:
                info = ydl.extract_info("scsearch3:" + v, download=False)
            cands = [e.get("url") or e.get("webpage_url") for e in (info.get("entries") or []) if e]
            log.info("sc search %r -> %s", v[:50], cands)
        except Exception as ex:
            log.info("sc search %r failed: %s: %s", v[:50], type(ex).__name__, str(ex)[:150])
        if cands:
            break
    for c in cands:
        if not c:
            continue
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.extract_info(c, download=True)
            log.info("sc fallback ok for %r", title[:50])
            return True
        except Exception as ex:
            log.info("sc fallback item failed: %s", str(ex)[:150])
    return False


class TooBig(RuntimeError):
    pass


def media_dur(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=60)
        return float(r.stdout.strip())
    except Exception:
        return None


def shrink_audio(path, outdir):
    """ملف صوتي أكبر من حد تليجرام: نقلل البيتريت، ولو لسه كبير نقسّمه أجزاء."""
    dur = media_dur(path)
    if not dur or not shutil.which("ffmpeg"):
        raise RuntimeError("الملف الصوتي كبير على تليجرام.")
    kbps = int(LIMIT * 8 / dur / 1000 * 0.92)
    if kbps >= 64:
        kbps = min(kbps, 128)
        out = os.path.join(outdir, "small.mp3")
        r = subprocess.run(["ffmpeg", "-y", "-i", path, "-vn", "-c:a", "libmp3lame", "-b:a", f"{kbps}k", out],
                           capture_output=True, timeout=1800)
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) <= LIMIT:
            log.info("audio shrunk to %sk (%.1fMB)", kbps, os.path.getsize(out) / 1048576)
            os.remove(path)
            return out
    mono = os.path.join(outdir, "mono.mp3")
    r = subprocess.run(["ffmpeg", "-y", "-i", path, "-vn", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k", mono],
                       capture_output=True, timeout=1800)
    if r.returncode != 0 or not os.path.exists(mono):
        raise RuntimeError("مقدرتش أصغّر الملف الصوتي.")
    os.remove(path)
    if os.path.getsize(mono) <= LIMIT:
        return mono
    pat = os.path.join(outdir, "part_%02d.mp3")
    r = subprocess.run(["ffmpeg", "-y", "-i", mono, "-f", "segment", "-segment_time", "7200", "-c", "copy", pat],
                       capture_output=True, timeout=1800)
    parts = sorted(os.path.join(outdir, f) for f in os.listdir(outdir) if f.startswith("part_"))
    if r.returncode != 0 or not parts:
        raise RuntimeError("مقدرتش أقسّم الملف الصوتي.")
    os.remove(mono)
    log.info("audio split into %s parts", len(parts))
    return parts


def download(url, outdir, kind, opt=None, hint=None):
    with DL_SEM:
        return _download(url, outdir, kind, opt, hint)


def _download(url, outdir, kind, opt=None, hint=None):
    """kind = 'v' فيديو بارتفاع h، أو 'a' صوت. بيرجّع مسار الملف."""
    opts = {"outtmpl": os.path.join(outdir, "%(id)s.%(ext)s"), "noplaylist": True, "quiet": True,
            "no_warnings": True, "max_filesize": LIMIT * (12 if kind in ("a", "o") else 4), "socket_timeout": 30, "retries": 3, "impersonate": IMP, "concurrent_fragment_downloads": 4}
    if kind in ("a", "o"):
        if kind == "a" and shutil.which("ffmpeg"):
            opts["format"] = "bestaudio/best"
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}]
        else:
            opts["format"] = "bestaudio[ext=m4a]/bestaudio"
    else:
        opts["format"] = (opt["fid"] if opt["audio"] else f'{opt["fid"]}+bestaudio/{opt["fid"]}') if opt else "b"
        opts["merge_output_format"] = "mp4"
    is_yt = bool(re.search(r"(youtube\.com|youtu\.be)", url, re.I))
    direct = TIKTOK_DIRECT.get(url)
    if not direct and opt and opt.get("play"):
        direct = {"play": opt["play"], "title": TITLES.get(url), "duration": PROBE_DUR.get(url), "cover": None}
    path = None
    if direct:
        try:
            path = fetch_direct(direct, outdir, kind)
            log.info("tikwm download ok %.1fMB", os.path.getsize(path) / 1048576)
        except TooBig:
            raise
        except Exception as ex:
            log.warning("tikwm download failed %s: %s", url, str(ex)[:200])
            path = None
    if path is None:
        attempts = [None] + (["tv", "mweb", "android_vr", "web_safari"] if is_yt else [])
        done = False
        last = None
        for client in attempts:
            o = dict(opts)
            if client:
                o["extractor_args"] = {"youtube": {"player_client": [client]}}
                if kind not in ("a", "o"):
                    o["format"] = "b[height<=720]/b"
            try:
                with yt_dlp.YoutubeDL(o) as ydl:
                    _info = ydl.extract_info(url, download=True)
                try:
                    META[outdir] = {"title": _info.get("title"), "uploader": _info.get("uploader") or _info.get("channel"), "duration": _info.get("duration"), "thumbnail": _info.get("thumbnail")}
                except Exception:
                    pass
                if client:
                    log.info("download ok with client %s", client)
                done = True
                break
            except Exception as e:
                last = e
                log.warning("download failed %s (client=%s): %s", url, client, str(e)[:300])
                for f in os.listdir(outdir):
                    try:
                        os.remove(os.path.join(outdir, f))
                    except Exception:
                        pass
        if not done and is_yt and kind in ("a", "o"):
            done = sc_fallback(url, outdir, opts, hint)
        if not done:
            if is_yt:
                raise RuntimeError("يوتيوب رافض التحميل من السيرفر دلوقتي. جرب مقطع تاني أو منصة تانية 🙏")
            raise RuntimeError(err_text(url, last))
        files = [os.path.join(outdir, f) for f in os.listdir(outdir)]
        if not files:
            raise RuntimeError("مقدرتش أحمّل الملف.")
        path = max(files, key=os.path.getsize)
    if kind == "a" and os.path.getsize(path) > LIMIT:
        return shrink_audio(path, outdir)
    if kind == "o":
        if not shutil.which("ffmpeg"):
            raise RuntimeError("تحويل البصمة الصوتية مش متاح دلوقتي.")
        out = os.path.join(outdir, "voice.ogg")
        r = subprocess.run(["ffmpeg", "-y", "-i", path, "-vn", "-c:a", "libopus", "-b:a", "48k", "-vbr", "on", out],
                           capture_output=True, timeout=300)
        if r.returncode != 0 or not os.path.exists(out):
            raise RuntimeError("مقدرتش أجهز البصمة الصوتية.")
        os.remove(path)
        path = out
    if kind == "v" and opt and opt.get("scale"):
        t = opt["scale"]
        out = os.path.join(outdir, f"out_{t}.mp4")
        vf = f"scale='if(gt(iw,ih),-2,{t})':'if(gt(iw,ih),{t},-2)'"
        r = subprocess.run(["ffmpeg", "-y", "-i", path, "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast",
                            "-crf", "30", "-maxrate", RATE.get(t, "800k"), "-bufsize", "1600k", "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", out],
                           capture_output=True, timeout=600)
        if r.returncode != 0 or not os.path.exists(out):
            raise RuntimeError("مقدرتش أحول الفيديو للجودة دي، جرب جودة تانية.")
        os.remove(path)
        path = out
    if os.path.getsize(path) > LIMIT and kind == "v":
        dur = media_dur(path)
        if dur and dur <= 2400 and shutil.which("ffmpeg"):
            vb = int(LIMIT * 8 / dur * 0.88) - 64000
            if vb >= 150000:
                out = os.path.join(outdir, "auto_small.mp4")
                vf = "scale='if(gt(iw,ih),-2,360)':'if(gt(iw,ih),360,-2)'"
                r = subprocess.run(["ffmpeg", "-y", "-i", path, "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast",
                                    "-b:v", str(min(vb, 1200000)), "-maxrate", str(min(vb, 1200000)), "-bufsize", str(min(vb, 1200000) * 2),
                                    "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", out],
                                   capture_output=True, timeout=1800)
                if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) <= LIMIT:
                    log.info("video auto-shrunk to %.1fMB", os.path.getsize(out) / 1048576)
                    os.remove(path)
                    return out
        raise TooBig("video too big")
    if os.path.getsize(path) > LIMIT:
        raise RuntimeError("الملف كبير على تليجرام.")
    return path


class Bot:
    def __init__(self, token):
        self.api = f"https://api.telegram.org/bot{token}/"
        self.s = requests.Session()

    def call(self, method, **kw):
        r = self.s.post(self.api + method, timeout=kw.pop("_t", 60), **kw)
        return r.json()

    def say(self, chat, text, markup=None):
        d = {"chat_id": chat, "text": text}
        if markup:
            d["reply_markup"] = json.dumps(markup)
        return self.call("sendMessage", data=d)

    def kill_msg(self, chat, mid):
        """بيمسح رسالة؛ لو فشل بيشيل الأزرار منها. وبيسجل رد تليجرام."""
        r = self.call("deleteMessage", data={"chat_id": chat, "message_id": mid})
        log.info("deleteMessage %s -> %s", mid, r)
        if not r.get("ok"):
            r2 = self.call("editMessageReplyMarkup", data={"chat_id": chat, "message_id": mid,
                                                            "reply_markup": json.dumps({"inline_keyboard": []})})
            log.info("editMessageReplyMarkup %s -> %s", mid, r2)

    def missing_channels(self, user_id):
        """بيرجّع القنوات اللي المستخدم مش مشترك فيها. لو مقدرناش نتحقق من قناة (البوت مش أدمن) بنعدّيها ونسجل."""
        miss = []
        for ch in load_channels():
            try:
                r = self.call("getChatMember", data={"chat_id": ch, "user_id": user_id})
            except Exception as e:
                log.warning("getChatMember %s failed: %s", ch, e)
                continue
            if not r.get("ok"):
                log.warning("getChatMember %s -> %s", ch, r)
                continue
            m = r["result"]
            if m.get("status") in ("creator", "administrator", "member") or (m.get("status") == "restricted" and m.get("is_member")):
                continue
            miss.append(ch)
        return miss

    def gate(self, chat, user_id):
        """True لو المستخدم لازم يشترك الأول (وبيبعتله رسالة الاشتراك)."""
        miss = self.missing_channels(user_id)
        if not miss:
            return False
        rows = [[{"text": ("📢 اشترك في القناة" if len(miss) == 1 else f"📢 اشترك في القناة {i}"), "url": f"https://t.me/{c[1:]}"}] for i, c in enumerate(miss, 1)]
        rows.append([{"text": "✅ تحققت", "callback_data": "chk|0|x"}])
        word = "القناة" if len(miss) == 1 else "القنوات"
        self.say(chat, f"تعذر الاستخدام، يرجى الاشتراك في {word} أولاً",
                 {"inline_keyboard": rows})
        return True

    def notify_admins(self, user):
        if not STATE.get("notify", True) or not user:
            return
        name = " ".join(x for x in [user.get("first_name"), user.get("last_name")] if x) or "-"
        un = ("@" + user["username"]) if user.get("username") else "مفيش"
        text = f"👤 مستخدم جديد دخل البوت\nالاسم: {name}\nاليوزر: {un}\nالرقم: {user.get('id')}\nإجمالي المستخدمين: {len(NOTI)}"
        for a in load_admins():
            try:
                r = self.say(a, text)
                log.info("notify admin -> ok=%s %s", r.get("ok"), r.get("description", ""))
            except Exception as e:
                log.warning("notify admin failed: %s", type(e).__name__)

    def welcome(self, chat, uid, user=None):
        """ترحيب مختصر وقائمة المنصات المدعومة."""
        name = ((user or {}).get("first_name") or "صاحبي").strip()[:40]
        text = (f"أهلاً {name} 👋\n\nيمكنك التحميل من المنصات التالية:\n"
                "▶️ يوتيوب\n📸 انستغرام\n🎵 تيك توك\n📌 بنترست\n🎧 ساوندكلاود\n"
                "📘 فيسبوك\n🐦 تويتر/X\n👻 سناب شات\n\nارسل رابط أو اسم للبحث والتنزيل.")
        if uid and uid not in SEEN:
            SEEN.add(uid)
            save_seen()
        if uid and uid in WELCOMED:
            return self.say(chat, "ارسل رابط أو اسم للبحث والتنزيل.")
        if uid:
            WELCOMED.add(uid)
            save_welcomed()
        return self.say(chat, text)

    def panel(self, chat):
        on = STATE["on"]
        rows = [
            [{"text": ("🟢 البوت شغال - اضغط للإيقاف" if on else "🔴 البوت واقف - اضغط للتشغيل"), "callback_data": "adm|toggle|x"}],
            [{"text": "🚫 حظر مستخدم", "callback_data": "adm|ban|x"}, {"text": "✅ فك حظر", "callback_data": "adm|unban|x"}],
            [{"text": "📋 المحظورين", "callback_data": "adm|list|x"}, {"text": "📊 الإحصائيات", "callback_data": "adm|stats|x"}],
            [{"text": "📢 إرسال إعلان", "callback_data": "adm|bc|x"}],
            [{"text": ("🔔 إشعار المستخدمين الجدد: شغال" if STATE.get("notify", True) else "🔕 إشعار المستخدمين الجدد: مقفول"), "callback_data": "adm|notify|x"}],
        ]
        self.say(chat, "لوحة التحكم ⚙️\nالبوت دلوقتي: " + ("شغال 🟢" if on else "واقف للصيانة 🔴"), {"inline_keyboard": rows})

    def set_ban(self, chat, target, ban):
        if ban and target not in STATE["banned"]:
            STATE["banned"].append(target)
        if not ban and target in STATE["banned"]:
            STATE["banned"].remove(target)
        save_state()
        self.say(chat, (f"اتحظر المستخدم {target} 🚫" if ban else f"اتفك الحظر عن {target} ✅"))

    def admin_text(self, chat, uid, text):
        """بيرجع True لو الرسالة كانت أمر أدمن واتعاملت."""
        t = text.strip()
        if t.startswith("/admin"):
            ADMIN_WAIT.pop(uid, None)
            self.panel(chat)
            return True
        if t.startswith("/cancel") and (uid in ADMIN_WAIT or uid in BC_DRAFT):
            ADMIN_WAIT.pop(uid, None)
            BC_DRAFT.pop(uid, None)
            self.say(chat, "اتلغى ✅")
            return True
        if ADMIN_WAIT.get(uid) == "bc" and t and not t.startswith("/"):
            ADMIN_WAIT.pop(uid, None)
            BC_DRAFT[uid] = text
            n = len(self.recipients())
            self.say(chat, "📢 معاينة الإعلان:\n\n" + text + f"\n\n— هيتبعت لـ {n} مستخدم.",
                     {"inline_keyboard": [[{"text": "✅ إرسال للجميع", "callback_data": "adm|bcgo|x"}, {"text": "❌ إلغاء", "callback_data": "adm|bcno|x"}]]})
            return True
        m = re.match(r"/(ban|unban)\s+(\d+)", t)
        if m:
            self.set_ban(chat, int(m.group(2)), m.group(1) == "ban")
            return True
        if uid in ADMIN_WAIT and t.isdigit():
            self.set_ban(chat, int(t), ADMIN_WAIT.pop(uid) == "ban")
            return True
        return False

    def admin_cb(self, cb):
        chat = cb["message"]["chat"]["id"]
        uid = (cb.get("from") or {}).get("id")
        op = cb["data"].split("|")[1]
        self.call("answerCallbackQuery", data={"callback_query_id": cb["id"]})
        if not is_admin(uid):
            return
        if op == "toggle":
            STATE["on"] = not STATE["on"]
            save_state()
            self.call("editMessageReplyMarkup", data={"chat_id": chat, "message_id": cb["message"]["message_id"], "reply_markup": json.dumps({"inline_keyboard": []})})
            self.panel(chat)
        elif op == "notify":
            STATE["notify"] = not STATE.get("notify", True)
            save_state()
            self.call("editMessageReplyMarkup", data={"chat_id": chat, "message_id": cb["message"]["message_id"], "reply_markup": json.dumps({"inline_keyboard": []})})
            self.panel(chat)
        elif op == "bc":
            ADMIN_WAIT[uid] = "bc"
            self.say(chat, "اكتب نص الإعلان (أو /cancel للإلغاء)")
        elif op == "bcno":
            BC_DRAFT.pop(uid, None)
            self.call("editMessageReplyMarkup", data={"chat_id": chat, "message_id": cb["message"]["message_id"], "reply_markup": json.dumps({"inline_keyboard": []})})
            self.say(chat, "اتلغى ✅")
        elif op == "bcgo":
            txt = BC_DRAFT.pop(uid, None)
            self.call("editMessageReplyMarkup", data={"chat_id": chat, "message_id": cb["message"]["message_id"], "reply_markup": json.dumps({"inline_keyboard": []})})
            if not txt:
                return self.say(chat, "مفيش إعلان جاهز، ابدأ من جديد.")
            threading.Thread(target=self.broadcast, args=(chat, txt), daemon=True).start()
        elif op in ("ban", "unban"):
            ADMIN_WAIT[uid] = op
            self.say(chat, "ارسل رقم المستخدم (الآيدي) " + ("اللي عايز تحظره" if op == "ban" else "اللي عايز تفك حظره"))
        elif op == "list":
            b = STATE["banned"]
            self.say(chat, "المحظورين:\n" + "\n".join(str(x) for x in b) if b else "مفيش حد محظور 👌")
        elif op == "stats":
            self.say(chat, f"📊 عدد المستخدمين: {len(SEEN)}\nالمحظورين: {len(STATE['banned'])}\nالبوت: " + ("شغال 🟢" if STATE["on"] else "واقف 🔴"))

    def handle_inline(self, iq):
        link = f"https://t.me/{BOTUN['v']}"
        q = (iq.get("query") or "").strip()
        res = []
        if q:
            res.append({"type": "article", "id": "q1", "title": f"📤 {q[:60]}",
                        "description": "شارك مع رابط البوت",
                        "input_message_content": {"message_text": f"🎬 {q}\n\n⬇️ حمّله من البوت:\n{link}"}})
        res.append({"type": "article", "id": "b1", "title": "📤 شارك البوت",
                    "description": "تحميل فيديوهات وأغاني من يوتيوب وتيك توك وإنستجرام وغيرهم",
                    "input_message_content": {"message_text": f"⬇️ بوت تحميل فيديوهات وأغاني من كل المواقع:\n{link}"}})
        r = self.call("answerInlineQuery", data={"inline_query_id": iq["id"], "results": json.dumps(res), "cache_time": "60", "is_personal": "false"})
        if not r.get("ok"):
            log.info("answerInlineQuery failed: %s", str(r.get("description"))[:150])

    def recipients(self):
        return sorted((set(SEEN) | set(WELCOMED)) - set(STATE.get("banned", [])))

    def broadcast(self, admin_chat, text):
        ids = self.recipients()
        self.say(admin_chat, f"جاري إرسال الإعلان لـ {len(ids)} مستخدم... ⏳")
        ok = blocked_n = failed = 0
        for uid in ids:
            for attempt in range(4):
                try:
                    r = self.call("sendMessage", data={"chat_id": uid, "text": text})
                except Exception as ex:
                    log.info("broadcast error %s: %s", uid, type(ex).__name__)
                    failed += 1
                    break
                if r.get("ok"):
                    ok += 1
                    break
                code = r.get("error_code")
                if code == 429:
                    time.sleep(int((r.get("parameters") or {}).get("retry_after", 5)) + 1)
                    continue
                if code in (403, 400):
                    blocked_n += 1
                else:
                    failed += 1
                    log.info("broadcast fail %s: %s", uid, str(r.get("description"))[:100])
                break
            time.sleep(0.05)
        log.info("broadcast done ok=%s blocked=%s failed=%s", ok, blocked_n, failed)
        self.say(admin_chat, f"✅ خلص الإعلان\nوصل: {ok}\nحاظرين البوت/محذوفين: {blocked_n}\nفشل: {failed}")

    def blocked(self, chat, uid):
        """True لو المستخدم محظور أو البوت واقف (الأدمن مستثنى)."""
        if is_admin(uid):
            return False
        if uid in STATE["banned"]:
            self.say(chat, "تم حظرك من استخدام البوت 🚫")
            return True
        if not STATE["on"]:
            self.say(chat, "البوت واقف دلوقتي للصيانة 🛠️\nهنرجعلك قريب.")
            return True
        return False

    def search_music(self, chat, query, page=0, key=None):
        query = query.strip()[:180]
        searching = self.say(chat, "جاري البحث... ⏳")
        searching_id = ((searching or {}).get("result") or {}).get("message_id")
        try:
            singer_query = len(query.split()) <= 3 and not re.search(r"\b(official|lyrics|كلمات|مهرجان|اغنية|أغنية|song)\b", query, re.I)
            count = 5
            needed = (page + 1) * count
            entries = search_entries(query, needed)
            if not entries:
                raise RuntimeError("no results")
            selected = entries[page * count:needed]
            if not selected:
                if searching_id:
                    self.call("deleteMessage", data={"chat_id": chat, "message_id": searching_id})
                return self.say(chat, "ملقتش نتيجة تانية.")
            if len(MUSIC_PENDING) > 500:
                MUSIC_PENDING.clear()
            key = key or uuid.uuid4().hex[:10]
            MUSIC_PENDING[key] = {"query": query, "count": count, "page": page}
            lines, rows = [f'🔍 نتائج البحث عن "{query}"'], []
            for entry in selected:
                vid = entry.get("id")
                if not vid:
                    continue
                title = re.sub(r"\s+", " ", entry.get("title") or "مقطع صوتي").strip()[:90]
                uploader = re.sub(r"\s+", " ", entry.get("uploader") or entry.get("channel") or "-").strip()[:48]
                dur = int(entry.get("duration") or 0)
                duration = f"{dur // 60}:{dur % 60:02d}" if dur else "-"
                views = entry.get("view_count")
                views_text = short_num(views)
                if len(PENDING) > 1500:
                    PENDING.clear()
                sid = uuid.uuid4().hex[:8]
                lines.append(f"🎵 {title}\n👤 {uploader}\n⏱ {duration} - 👁 {views_text}\n🔗 /dl_{sid}")
                thumb = entry.get("thumbnail")
                if not thumb and entry.get("thumbnails"):
                    thumb = (entry["thumbnails"][-1] or {}).get("url")
                if not thumb and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                    thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                PENDING[sid] = (entry.get("webpage_url") or entry.get("url") or f"https://www.youtube.com/watch?v={vid}", [{"title": title, "uploader": uploader, "duration": duration, "views": views_text, "thumbnail": thumb}])
            if page > 0:
                rows.append([{"text": "« السابق", "callback_data": f"n|{page-1}|{key}"}])
            if len(entries) > needed:
                rows.append([{"text": "التالي »", "callback_data": f"n|{page+1}|{key}"}])
            save_pending()
            if searching_id:
                self.call("deleteMessage", data={"chat_id": chat, "message_id": searching_id})
            return self.say(chat, "\n\n".join(lines), {"inline_keyboard": rows} if rows else None)
        except Exception as e:
            log.info("music search failed: %s", type(e).__name__)
            if searching_id:
                try:
                    self.call("deleteMessage", data={"chat_id": chat, "message_id": searching_id})
                except Exception:
                    pass
            return self.say(chat, "ملقتش نتيجة. جرّب اسم تاني.")

    def thumb_bytes(self, url, meta, tmp):
        """غلاف صغير (JPEG ~320px) للملف الصوتي."""
        cands = []
        m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url or "")
        if m:
            cands.append(f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg")
        for t in (THUMBS.get(url), meta.get("thumbnail")):
            if t:
                cands.append(t)
        for th in cands:
            try:
                img = self.s.get(th, timeout=20)
                if img.status_code != 200 or len(img.content) < 1000:
                    continue
                src = os.path.join(tmp, "_cover_src")
                out = os.path.join(tmp, "_cover.jpg")
                with open(src, "wb") as f:
                    f.write(img.content)
                if shutil.which("ffmpeg"):
                    r = subprocess.run(["ffmpeg", "-y", "-i", src, "-vf", "scale=320:-2", "-q:v", "5", out],
                                       capture_output=True, timeout=30)
                    if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) < 200000:
                        data = open(out, "rb").read()
                        os.remove(src)
                        os.remove(out)
                        return data
                os.remove(src)
                if len(img.content) < 200000:
                    return img.content
            except Exception as ex:
                log.info("cover error %s", type(ex).__name__)
        return None

    def music_card(self, chat, vid):
        ent = PENDING.get(vid)
        if not ent:
            return self.say(chat, "النتيجة انتهت، ابحث عنها تاني.")
        url, items = ent
        item = items[0] if items else {}
        key = uuid.uuid4().hex[:10]
        PENDING[key] = (url, [])
        save_pending()
        title = item.get("title") or "مقطع"
        TITLES[url] = title
        UPL[url] = item.get("uploader") or ""
        THUMBS[url] = item.get("thumbnail") or ""
        text = f"🎬 {title}"
        if item.get("uploader"):
            text += f"\n👤 {item['uploader']}"
        if item.get("duration") or item.get("views"):
            text += f"\n🕒 {item.get('duration') or '-'} - 👁 {item.get('views') or '-'}"
        markup = {"inline_keyboard": [
            [{"text": "🎬 فيديو", "callback_data": f"v|0|{key}"}],
            [{"text": "🎧 ملف صوتي", "callback_data": f"a|0|{key}"}, {"text": "🎙 بصمة صوتية", "callback_data": f"o|0|{key}"}],
        ]}
        srch = self.say(chat, "🔍 جارٍ البحث...")
        srch_id = ((srch or {}).get("result") or {}).get("message_id")
        try:
            return self._card_send(chat, url, text, markup, cands_for=item)
        finally:
            if srch_id:
                try:
                    self.call("deleteMessage", data={"chat_id": chat, "message_id": srch_id})
                except Exception:
                    pass

    def _card_send(self, chat, url, text, markup, cands_for):
        item = cands_for
        cands = []
        m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url or "")
        if m:
            cands.append(f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg")
        if item.get("thumbnail"):
            cands.append(item["thumbnail"])
        for th in cands:
            try:
                img = self.s.get(th, timeout=20)
                if img.status_code != 200 or len(img.content) < 1000:
                    log.info("thumb %s -> http %s", th[:80], img.status_code)
                    continue
                res = self.call("sendPhoto", data={"chat_id": chat, "caption": text[:1000], "reply_markup": json.dumps(markup)},
                                files={"photo": ("thumb.jpg", img.content)})
                if res.get("ok"):
                    return res
                log.info("sendPhoto failed: %s", str(res.get("description"))[:150])
            except Exception as ex:
                log.info("thumb error %s: %s", type(ex).__name__, str(ex)[:150])
        return self.say(chat, text, markup)

    def handle(self, msg):
        chat = msg["chat"]["id"]
        text = msg.get("text") or ""
        uid = (msg.get("from") or {}).get("id")
        if text.strip().split("@")[0] == "/myid":
            return self.say(chat, f"رقمك: {uid}")
        if text.startswith("/id") and is_admin(uid):
            return self.say(chat, f"رقمك: {uid}")
        if is_admin(uid) and self.admin_text(chat, uid, text):
            return
        if uid and uid not in NOTI and not is_admin(uid):
            NOTI.add(uid)
            save_noti()
            self.notify_admins(msg.get("from"))
        if self.blocked(chat, uid):
            return
        if uid and self.gate(chat, uid):
            return
        if text.startswith("/start") or text.startswith("/help"):
            return self.welcome(chat, uid, msg.get("from"))
        if uid and uid not in SEEN and not is_admin(uid):
            SEEN.add(uid)
            save_seen()
        m = URL_RE.search(text)
        if not m:
            dl_command = re.fullmatch(r"/dl_([A-Za-z0-9_-]+)", text.strip())
            if dl_command:
                return self.music_card(chat, dl_command.group(1))
            if text.strip().startswith("/"):
                return self.welcome(chat, uid, msg.get("from"))
            if not text.strip():
                return self.say(chat, "ارسل اسم أغنية أو رابط.")
            return self.search_music(chat, text)
        url = m.group(0)
        if not allowed(url):
            return self.say(chat, "للأسف الرابط ده مش مدعوم. ارسل رابط تاني 🙏")
        if re.search(r"(youtube\.com|youtu\.be)", url, re.I):
            return self.say(chat, "يوتيوب مش شغال دلوقتي 🙏\nجرب رابط من منصة تانية.")
        w = self.say(chat, "جاري التنزيل... ⏳")
        wid = ((w or {}).get("result") or {}).get("message_id")

        def drop():
            if wid:
                try:
                    self.call("deleteMessage", data={"chat_id": chat, "message_id": wid})
                except Exception:
                    pass
        try:
            title, vopts, asz = probe(url)
        except Exception as ex:
            log.info("probe failed: %s: %s", type(ex).__name__, str(ex)[:200])
            self.say(chat, err_text(url, ex))
            return drop()
        if len(PENDING) > 500:
            PENDING.clear()
        key = uuid.uuid4().hex[:10]
        PENDING[key] = (url, vopts)
        save_pending()
        rows = []
        for i, o in enumerate(vopts):
            sz = o["size"]
            label = o["label"] + (f" - ~{mb(sz)}" if sz else "")
            rows.append([{"text": label, "callback_data": f"v|{i}|{key}"}])
        if not vopts:
            rows.append([{"text": "🎬 فيديو (أفضل جودة تدخل)", "callback_data": f"v|-1|{key}"}])
        arow = [{"text": "🎧 صوت MP3 فقط" + (f" - ~{mb(asz)}" if asz else ""), "callback_data": f"a|0|{key}"}]
        big = (PROBE_DUR.get(url) or 0) > 1500 or any((o.get("size") or 0) > LIMIT for o in vopts)
        if big:
            arow = [{"text": "🎧 صوت MP3 (الأنسب للملفات الطويلة) 👈", "callback_data": f"a|0|{key}"}]
            rows.insert(0, arow)
        else:
            rows.append(arow)
        self.say(chat, "اختار الجودة 👇", {"inline_keyboard": rows})
        drop()

    def handle_cb(self, cb):
        chat = cb["message"]["chat"]["id"]
        if (cb.get("data") or "").startswith("adm|"):
            return self.admin_cb(cb)
        if self.blocked(chat, (cb.get("from") or {}).get("id")):
            self.call("answerCallbackQuery", data={"callback_query_id": cb["id"]})
            return
        if not (cb.get("data") or "").startswith(("chk|", "start|")):
            self.call("answerCallbackQuery", data={"callback_query_id": cb["id"]})
        data = cb.get("data") or ""
        if data.startswith("/dl_"):
            vid = data[4:]
            try:
                self.kill_msg(chat, cb["message"]["message_id"])
            except Exception:
                pass
            return self.music_card(chat, vid)
        try:
            kind, h, key = data.split("|")
        except ValueError:
            return
        uid = (cb.get("from") or {}).get("id")
        if kind == "start":
            self.call("answerCallbackQuery", data={"callback_query_id": cb["id"]})
            if uid and self.gate(chat, uid):
                return
            try:
                self.kill_msg(chat, cb["message"]["message_id"])
            except Exception:
                pass
            return self.welcome(chat, uid, cb.get("from"))
        if kind == "chk":
            miss = self.missing_channels(uid) if uid else []
            if miss:
                return self.call("answerCallbackQuery", data={"callback_query_id": cb["id"], "show_alert": "true",
                                                              "text": "يرجى الاشتراك في " + ("القناة" if len(miss) == 1 else "القنوات") + " لبدء الاستخدام"})
            self.call("answerCallbackQuery", data={"callback_query_id": cb["id"]})
            try:
                self.kill_msg(chat, cb["message"]["message_id"])
            except Exception:
                pass
            return self.say(chat, "تقدر تستخدم البوت، اضغط Start",
                            {"inline_keyboard": [[{"text": "Start", "callback_data": "start|0|x"}]]})
        if uid and self.gate(chat, uid):
            return
        if kind == "n":
            state = MUSIC_PENDING.get(key)
            if not state:
                return self.say(chat, "نتايج البحث انتهت، اكتب الاسم تاني.")
            try:
                self.kill_msg(chat, cb["message"]["message_id"])
            except Exception:
                pass
            return self.search_music(chat, state["query"], int(h), key)
        if kind != "c":
            try:
                self.kill_msg(chat, cb["message"]["message_id"])
            except Exception as e:
                log.warning("kill_msg failed: %s", e)
        if kind == "c":
            kind = "a"
        if kind == "m":
            results = MUSIC_PENDING.get(key) or []
            idx = int(h)
            if idx < 0 or idx >= len(results):
                return self.say(chat, "النتيجة انتهت، ابحث عنها تاني.")
            url, _title = results[idx]
            kind, vopts = "a", []
            hint = _title
        else:
            ent = PENDING.get(key)
            if not ent:
                return self.say(chat, "الرابط انتهى، أرسله تاني.")
            url, vopts = ent
        opt = vopts[int(h)] if kind == "v" and int(h) >= 0 and int(h) < len(vopts) else None
        wait = self.say(chat, "جاري التنزيل... ⏳")
        wait_id = ((wait or {}).get("result") or {}).get("message_id")
        tmp = tempfile.mkdtemp()
        try:
            try:
                path = download(url, tmp, kind, opt, locals().get("hint"))
            except TooBig:
                self.say(chat, "الفيديو طويل ومش هيدخل تليجرام، هبعتهولك صوت MP3 بدله 🎧")
                shutil.rmtree(tmp, ignore_errors=True)
                tmp = tempfile.mkdtemp()
                kind = "a"
                path = download(url, tmp, "a", None, locals().get("hint"))
            meta = META.pop(tmp, {})
            paths = path if isinstance(path, list) else [path]
            for part_i, path in enumerate(paths, 1):
                title = TITLES.get(url) or meta.get("title") or ""
                performer = UPL.get(url) or meta.get("uploader") or ""
                dur = meta.get("duration")
                try:
                    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                       capture_output=True, text=True, timeout=30)
                    dur = float(r.stdout.strip())
                except Exception:
                    pass
                dur_txt = f"{int(dur) // 60:02d}:{int(dur) % 60:02d}" if dur else "-"
                size_mb = os.path.getsize(path) / 1048576
                cap = f"@{BOTUN['v']} - {dur_txt}, {size_mb:.1f}MB" + (f" (جزء {part_i}/{len(paths)})" if len(paths) > 1 else "")
                share = {"text": "🔀 شارك", "switch_inline_query": (title or "")[:60]}
                rows = [[share]]
                if kind not in ("a", "o"):
                    ck = uuid.uuid4().hex[:10]
                    PENDING[ck] = (url, [])
                    save_pending()
                    rows.insert(0, [{"text": "🎧 تحويل لصوت", "callback_data": f"c|0|{ck}"}])
                data = {"chat_id": chat, "caption": cap, "reply_markup": json.dumps({"inline_keyboard": rows})}
                with open(path, "rb") as fh:
                    if kind == "a":
                        files = {"audio": fh}
                        data["title"] = title[:100]
                        data["performer"] = performer[:100]
                        if dur:
                            data["duration"] = str(int(dur))
                        tb = self.thumb_bytes(url, meta, tmp)
                        if tb:
                            files["thumbnail"] = ("cover.jpg", tb)
                        res = self.call("sendAudio", data=data, files=files, _t=300)
                        if not res.get("ok") and tb:
                            log.info("sendAudio with cover failed: %s", str(res.get("description"))[:150])
                            fh.seek(0)
                            res = self.call("sendAudio", data=data, files={"audio": fh}, _t=300)
                    elif kind == "o":
                        res = self.call("sendVoice", data=data, files={"voice": fh}, _t=300)
                    else:
                        data["supports_streaming"] = "true"
                        res = self.call("sendVideo", data=data, files={"video": fh}, _t=300)
                if not res.get("ok"):
                    log.warning("send failed: %s", res.get("description"))
                    self.say(chat, "حصلت مشكلة وأنا برفع الملف على تليجرام.")
        except Exception as e:
            log.info("fail %s: %s", url, e)
            self.say(chat, str(e) if isinstance(e, RuntimeError) else "حصلت مشكلة، جرب تاني.")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            if wait_id:
                try:
                    self.call("deleteMessage", data={"chat_id": chat, "message_id": wait_id})
                except Exception:
                    pass

    def safe(self, fn, arg):
        try:
            fn(arg)
        except Exception as e:
            log.warning("handler error: %s", e)

    def set_commands(self):
        base = [{"command": "start", "description": "ابدأ"}]
        for _ in range(6):
            try:
                self.call("setMyCommands", data={"commands": json.dumps(base)})
                for a in load_admins():
                    self.call("setMyCommands", data={"commands": json.dumps(base + [{"command": "admin", "description": "لوحة التحكم"}]),
                                                     "scope": json.dumps({"type": "chat", "chat_id": a})})
                self.call("setMyDescription", data={"description": DESC})
                self.call("setMyShortDescription", data={"short_description": SHORT_DESC})
                log.info("description set")
                log.info("commands set")
                return
            except Exception as e:
                log.warning("setMyCommands failed: %s", type(e).__name__)
                time.sleep(5)

    def run(self):
        offset = None
        threading.Thread(target=self.set_commands, daemon=True).start()
        try:
            un = (self.call("getMe").get("result") or {}).get("username")
            if un:
                BOTUN["v"] = un
        except Exception as ex:
            log.info("getMe failed: %s", type(ex).__name__)
        log.info("bot started as @%s", BOTUN["v"])
        while True:
            try:
                r = self.call("getUpdates", data={"timeout": 30, "offset": offset or 0, "allowed_updates": json.dumps(["message", "callback_query", "inline_query"])}, _t=45)
                for u in r.get("result", []):
                    offset = u["update_id"] + 1
                    if "message" in u:
                        threading.Thread(target=self.safe, args=(self.handle, u["message"]), daemon=True).start()
                    elif "inline_query" in u:
                        threading.Thread(target=self.safe, args=(self.handle_inline, u["inline_query"]), daemon=True).start()
                    elif "callback_query" in u:
                        threading.Thread(target=self.safe, args=(self.handle_cb, u["callback_query"]), daemon=True).start()
            except requests.RequestException:
                time.sleep(5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    token = load_token()
    if not token:
        sys.exit("حط التوكن في TELEGRAM_BOT_TOKEN أو في ملف .env")
    Bot(token).run()


