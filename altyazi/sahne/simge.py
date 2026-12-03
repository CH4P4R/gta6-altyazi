# SPDX-License-Identifier: AGPL-3.0-only
"""Yazının içindeki oyun simgeleri (ipucu kutusundaki silah dolabı, bagaj, dayanıklılık simgesi; mesaj kartındaki kişi
resmi) Türkçede de yerinde dursun.

GTA 6'nın ipucu kutusu "Manage them at any weapon locker [simge] and your vehicle's trunk [simge]" gibi yazıların içine
renkli simgeler koyar. Simge yazı tanımada okunamaz ya da çöp harf olur ("trunk R"), hazır paketlerin Türkçesinde de
yoktur. Burada:
  1. Okunan satırların içindeki renkli simgeler görüntüden bulunur ve küçük PNG olarak kesilir (`find`).
  2. Simgenin yerindeki çöp okuma ("R", "27", "©") İngilizceden atılır; simgenin hemen önündeki sözcük (bağlandığı ad:
     "weapon locker", "stamina") ve satırdaki yeri saklanır.
  3. Türkçe gelince simge, o sözcüğün Türkçesinin hemen arkasına konur ("silah dolabından [simge] ve"); karşılığı
     bulunamazsa İngilizcedeki oranına en yakın sözcük sonuna (`place`).
Türkçe metinde simge, U+E000'dan başlayan özel kullanım karakteridir: U+E000 + i, `icons[i]` resmidir (data URL).
TV, OBS sayfası ve bilgisayar katmanı bu karakterin yerine resmi çizer.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

ICON_BASE = 0xE000
MAX_ICONS = 32
ICON_CHARS = re.compile("[-]")
_WORD = re.compile(r"[A-Za-zÀ-ÿĞğİıŞşÇçÖöÜü'’-]+")

# Simgenin bağlandığı İngilizce adların Türkçesi (hazır paketlerdeki karşılıklarıyla). Anahtar küçük harf.
ICON_TERMS: dict[str, tuple[str, ...]] = {
    "weapon locker": ("silah dolabı", "dolap"),
    "locker": ("dolap", "dolabı"),
    "trunk": ("bagaj",),
    "vehicle's trunk": ("bagaj",),
    "stamina": ("dayanıklılık", "dayanıklılığın", "stamina"),
    "focus": ("odak", "odağın"),
    "health": ("sağlık", "can"),
    "armor": ("zırh",),
    "body armor": ("zırh",),
    "adrenaline": ("adrenalin",),
    "special ability": ("özel yetenek",),
    "stash bag": ("zula çantası", "çanta"),
    "stash bags": ("zula çantası", "çanta"),
    "stash": ("zula",),
    "cash": ("nakit", "para"),
    "money": ("para",),
    "ammo": ("mermi", "cephane"),
    "ammunition": ("mermi", "cephane"),
    "map": ("harita",),
    "phone": ("telefon",),
    "wanted level": ("aranma",),
    "store": ("mağaza", "dükkân"),
    "shop": ("dükkân", "mağaza"),
    "atm": ("atm", "bankamatik"),
    "garage": ("garaj",),
    "safehouse": ("güvenli ev", "ev"),
    "hideout": ("sığınak",),
    "vehicle": ("araç", "araba"),
    "car": ("araba", "araç"),
    "boat": ("tekne",),
    "bike": ("motosiklet", "bisiklet"),
    "radio": ("radyo",),
    "gps": ("gps",),
    "waypoint": ("işaret", "hedef"),
    "objective": ("hedef", "görev"),
    "mission": ("görev",),
    "food": ("yiyecek", "yemek"),
    "drink": ("içecek",),
    "medkit": ("ilk yardım",),
    "lockpick": ("maymuncuk",),
    "binoculars": ("dürbün",),
    "flashlight": ("fener",),
    "camera": ("kamera",),
    "contacts": ("rehber", "kişiler"),
    "messages": ("mesajlar",),
    "loadout": ("teçhizat", "yük"),
}

# Simgenin yerinde okunabilen ve gerçek sözcük olmayan kısa parçalar dışında tutulacak gerçek kısa sözcükler.
_REAL_SHORT = {"a", "i", "an", "to", "of", "in", "on", "at", "is", "it", "be", "or", "up", "we", "go", "do", "no", "so",
               "my", "me", "us", "by", "as", "if", "ok", "he", "am", "and", "the", "you", "for"}


@dataclass
class Icon:
    """Görüntüden kesilmiş simge. `box`: alan resmindeki yeri (piksel), `url`: PNG data URL."""

    url: str
    box: tuple[int, int, int, int]


@dataclass
class IconRef:
    """Bir metnin içindeki simge: resmi, bağlandığı İngilizce ad (simgenin önündeki 1-2 sözcük) ve metindeki yeri (0-1)."""

    url: str
    anchor: str = ""
    frac: float = 1.0
    words: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------- görüntüden simge bulma
def find(img: np.ndarray, rows: list[tuple[str, tuple[int, int, int, int]]], line_h: float) -> dict[int, list[Icon]]:
    """Satırların içindeki renkli simgeler: {satır sırası: [Icon, ...]} (soldan sağa). `img` BGR alan resmi, satır
    kutuları o resmin pikselleri. Beyaz/gri yazı simge sayılmaz; yalnız doygun renkli (camgöbeği, sarı, yeşil…),
    satır boyunda, kare benzeri lekeler."""
    import cv2

    out: dict[int, list[Icon]] = {}
    if img is None or img.size == 0 or not rows:
        return out
    h_img, w_img = img.shape[:2]
    lh = max(6.0, float(line_h))
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = ((hsv[..., 1] > 95) & (hsv[..., 2] > 115)).astype(np.uint8)
    k = max(1, int(round(lh * 0.12)))
    mask = cv2.dilate(mask, np.ones((k, k), np.uint8))
    claimed: list[tuple[int, int, int, int]] = []          # aynı simge iki satıra (yan yana okunmuş parçalara) yazılmasın
    for i, (_text, (x0, y0, x1, y1)) in enumerate(rows):
        bx0 = max(0, int(x0 - lh * 0.6))
        bx1 = min(w_img, int(x1 + lh * 2.6))                 # satırın sonundaki simge çoğu zaman okunan kutunun dışında
        by0, by1 = max(0, int(y0)), min(h_img, int(y1))
        if bx1 - bx0 < 4 or by1 - by0 < 4:
            continue
        band = mask[by0:by1, bx0:bx1]
        if band.mean() > 0.45:                                # renkli zemin (pembe sahne): simge aranmaz
            continue
        ref = _ground(img, mask, (max(0, int(x0)), by0, min(w_img, int(x1)), by1))
        if ref is None:
            continue
        # Oyunun kutusu satırın sonundan biraz ileride biter: ötesindeki (renkli) sahne simge sanılmasın
        edge = _box_end(img, ref[0], by0, by1, int(x1), bx1)
        band = band[:, :max(1, edge - bx0)].copy()
        n, _lab, stats, _c = cv2.connectedComponentsWithStats(band, connectivity=8)
        found = []
        for j in range(1, n):
            cx, cy, cw, ch, area = stats[j]
            if not (lh * 0.42 <= ch <= lh * 1.6 and lh * 0.35 <= cw <= lh * 2.4):
                continue
            if area / float(cw * ch) < 0.14:                 # ince çizgi / dağınık nokta simge değil
                continue
            ax0, ay0 = bx0 + cx, by0 + cy
            # simge yazının kutusunun içindedir: çevresi satırın zemini renginde (kutunun dışındaki sahne değil)
            m = max(2, int(lh * 0.3))
            ring = _ground(img, mask, (max(0, ax0 - m), max(0, ay0 - m // 2), min(w_img, ax0 + cw + m),
                                       min(h_img, ay0 + ch + m // 2)), hole=(ax0, ay0, ax0 + cw, ay0 + ch))
            if ring is None or ring[1] > 22 or float(np.abs(ring[0] - ref[0]).mean()) > 35:
                continue
            found.append((ax0, ay0, ax0 + cw, ay0 + ch))
        found = sorted(b for b in found if not any(_overlap(b, c) > 0.4 for c in claimed))
        claimed += found
        icons = []
        for b in found[:4]:
            url = crop_url(img, b, lh)
            if url:
                icons.append(Icon(url, b))
        if icons:
            out[i] = icons
    return out


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / max(1, small)


def _box_end(img: np.ndarray, ref: np.ndarray, y0: int, y1: int, start: int, stop: int) -> int:
    """Satırın sağında kutunun bittiği sütun: zemin rengine (ref) benzeyen piksel kalmayan ilk sütunlar. Simgenin
    sütunlarında simgenin üstünde ve altında kutu zemini görünür, o yüzden simge kutuyu bitirmez."""
    if stop <= start:
        return stop
    strip = img[y0:y1, start:stop, :3].astype(np.float32)
    near = (np.abs(strip - ref).mean(axis=2) < 45).mean(axis=0)     # sütunda zemine benzeyen piksel oranı
    run = max(4, int((y1 - y0) * 0.3))                              # simgeler arası boşluk kutuyu bitirmez
    bad = 0
    for i, v in enumerate(near):
        bad = bad + 1 if v < 0.08 else 0
        if bad >= run:
            return start + i - run + 1
    return stop


def _ground(img: np.ndarray, mask: np.ndarray, box: tuple[int, int, int, int],
            hole: tuple[int, int, int, int] | None = None):
    """Bölgenin zemin rengi ve dağınıklığı (renkli simge ve parlak yazı pikselleri dışarıda): (ortanca, std) ya da None."""
    x0, y0, x1, y1 = box
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    px = img[y0:y1, x0:x1, :3].astype(np.float32)
    keep = mask[y0:y1, x0:x1] == 0
    if hole is not None:
        hx0, hy0, hx1, hy1 = hole
        keep[max(0, hy0 - y0):max(0, hy1 - y0), max(0, hx0 - x0):max(0, hx1 - x0)] = False
    px = px[keep]
    if len(px) < 8:
        return None
    lum = px @ np.array([0.114, 0.587, 0.299], np.float32)
    px = px[lum <= np.percentile(lum, 55)]                # yazının parlak harfleri atılır
    if len(px) < 6:
        return None
    return np.median(px, axis=0), float(px.std(axis=0).mean())


def crop_url(img: np.ndarray, box: tuple[int, int, int, int], line_h: float, height: int = 48) -> Optional[str]:
    """Kutunun resmini biraz payla kesip `height` boyuna getirir; PNG data URL."""
    import cv2

    h_img, w_img = img.shape[:2]
    pad = max(1, int(line_h * 0.08))
    x0, y0, x1, y1 = (max(0, box[0] - pad), max(0, box[1] - pad), min(w_img, box[2] + pad), min(h_img, box[3] + pad))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    crop = img[y0:y1, x0:x1]
    scale = height / float(crop.shape[0])
    crop = cv2.resize(crop, (max(1, int(round(crop.shape[1] * scale))), height),
                      interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
    ok, png = cv2.imencode(".png", crop)
    if not ok:
        return None
    return "data:image/png;base64," + base64.b64encode(png.tobytes()).decode("ascii")


def box_fill(img: np.ndarray, box: tuple[int, int, int, int], line_h: float) -> Optional[str]:
    """Yazının durduğu oyun kutusunun rengi ("#1e2030"): yazı bloğunun hemen çevresindeki dört şeritten tek renk
    olanların (yazı kenarı ve sahne karışmamış) ortancası. Sahnenin üstünde kutusuz duran yazıda None."""
    h_img, w_img = img.shape[:2]
    x0, y0, x1, y1 = (int(v) for v in box)
    m = max(2, int(line_h * 0.22))
    calm = []
    for (a, b, c, d) in ((x0, y0 - m, x1, y0), (x0, y1, x1, y1 + m), (x0 - m, y0, x0, y1), (x1, y0, x1 + m, y1)):
        a, b, c, d = max(0, a), max(0, b), min(w_img, c), min(h_img, d)
        if c - a < 2 or d - b < 2:
            continue
        px = img[b:d, a:c, :3].reshape(-1, 3).astype(np.float32)
        lum = px @ np.array([0.114, 0.587, 0.299], np.float32)
        px = px[lum <= np.percentile(lum, 90)]           # şeride taşan yazı kenarları atılır
        if len(px) >= 8 and float(px.std(axis=0).mean()) <= 12.0:
            calm.append(np.median(px, axis=0))
    if not calm:
        return None
    b, g, r = (int(round(v)) for v in np.median(np.array(calm), axis=0))
    return f"#{r:02x}{g:02x}{b:02x}"


# ---------------------------------------------------------------------------- İngilizceyi temizleme ve bağlama
def _is_junk(token: str) -> bool:
    t = token.strip(".,;:!?\"'()[]{}")
    if not t:
        return True
    if not any(c.isalpha() for c in t):
        return True                                       # "27", "©", "@", "(o)"
    return len(t) <= 2 and t.lower() not in _REAL_SHORT    # "R", "Gs"


def attach(text: str, row_box: tuple[int, int, int, int], icons: list[Icon]) -> tuple[str, list[IconRef]]:
    """Satırın metninden simgelerin yerindeki çöp okumayı atar; her simge için IconRef (bağlandığı sözcükler, metindeki
    oranı). Simgenin metindeki yeri satır kutusundaki x konumundan kestirilir ve sözcük sınırına oturtulur."""
    tokens = text.split()
    refs: list[IconRef] = []
    if not icons:
        return text, refs
    x0, _y0, x1, _y1 = row_box
    width = max(1.0, float(x1 - x0))
    total = max(1, len(text))
    drop: set[int] = set()
    cuts: list[tuple[int, Icon]] = []
    for icon in icons:
        cx = (icon.box[0] + icon.box[2]) / 2.0
        frac = min(1.0, max(0.0, (cx - x0) / width))
        pos = frac * total
        # sözcük sınırı: kaçıncı sözcükten sonra
        acc, cut = 0, len(tokens)
        for k, tok in enumerate(tokens):
            mid = acc + len(tok) / 2.0
            if pos < mid:
                cut = k
                break
            acc += len(tok) + 1
        # simgenin yerine okunmuş çöp (hemen solundaki ya da sağındaki tek parça)
        for k in (cut - 1, cut):
            if 0 <= k < len(tokens) and k not in drop and _is_junk(tokens[k]):
                drop.add(k)
                break
        cuts.append((cut, icon))
    kept_index = {}
    kept = []
    for k, tok in enumerate(tokens):
        kept_index[k] = len(kept)
        if k not in drop:
            kept.append(tok)
    kept_index[len(tokens)] = len(kept)
    clean = " ".join(kept)
    for cut, icon in cuts:
        n = kept_index.get(cut, len(kept))
        before = [w.strip(".,;:!?\"'()") for w in kept[max(0, n - 2):n]]
        before = [w for w in before if w]
        anchor = " ".join(before[-2:]).lower()
        refs.append(IconRef(icon.url, anchor=anchor, frac=n / max(1, len(kept)), words=before))
    return clean, refs


def block_refs(block_text: str, rows: list[tuple[str, list[IconRef]]]) -> list[IconRef]:
    """Paragrafa giren satırların simgeleri, paragraf metnindeki oranlarıyla (yedek yerleştirme için)."""
    out: list[IconRef] = []
    total = max(1, len(block_text.split()))
    start = 0
    for text, refs in rows:
        n_words = len(text.split())
        idx = block_text.find(text)
        if idx >= 0:
            start = len(block_text[:idx].split())
        for r in refs:
            out.append(IconRef(r.url, r.anchor, frac=min(1.0, (start + r.frac * n_words) / total), words=list(r.words)))
        start += n_words
    return out


# ---------------------------------------------------------------------------- Türkçeye yerleştirme
_SOFT = {"k": "ğ", "p": "b", "t": "d", "ç": "c", "g": "ğ"}


def _tr_lower(s: str) -> str:
    return s.replace("I", "ı").replace("İ", "i").lower()


def _stems(term: str) -> list[str]:
    """Türkçe ad için arama kökleri: ek alınca yumuşayan son ünsüz ve düşen son ünlü hesaba katılır
    ("odak" → "odak", "odağ"; "dolabı" → "dolab")."""
    w = _tr_lower(term.split()[-1]) if term.split() else ""
    if len(w) < 2:
        return []
    out = [w]
    if w[-1] in _SOFT:
        out.append(w[:-1] + _SOFT[w[-1]])
    if len(w) >= 5 and w[-1] in "ıiuüae":
        out.append(w[:-1])
    if len(w) >= 8:
        out.append(w[:-2])
    return [s for s in dict.fromkeys(out) if len(s) >= 3]


def _turkish_terms(ref: IconRef, lookup: Optional[Callable[[str], Optional[str]]]) -> list[str]:
    terms: list[str] = []
    keys = []
    if ref.anchor:
        keys.append(ref.anchor)
        parts = ref.anchor.split()
        if len(parts) > 1:
            keys.append(parts[-1])
    for key in keys:
        terms += list(ICON_TERMS.get(key, ()))
    if lookup is not None:
        for key in keys:
            try:
                got = lookup(key) or lookup(key.title())
            except Exception:  # noqa: BLE001
                got = None
            if got and len(got.split()) <= 3:
                terms.append(got.strip(" .!"))
    return [t for t in dict.fromkeys(terms) if t]


def place(tr: str, refs: list[IconRef], lookup: Optional[Callable[[str], Optional[str]]] = None) -> tuple[str, list[str]]:
    """Türkçeye simgeleri koyar: (simge karakterli metin, resimler). Her simge bağlandığı adın Türkçesinin arkasına,
    bulunamazsa İngilizcedeki oranına en yakın sözcük sonuna gelir. Sözcüğün arkasındaki noktalama simgeden sonra
    kalır ("dolabından [simge] ve", "odak [simge] daha")."""
    refs = refs[:MAX_ICONS]
    if not refs or not tr.strip():
        return tr, []
    words = tr.split()
    lowered = [_tr_lower(w.strip(".,;:!?\"'()…")) for w in words]
    after: dict[int, list[int]] = {}
    used: set[int] = set()
    for i, ref in enumerate(refs):
        spot = None
        for term in _turkish_terms(ref, lookup):
            for stem in _stems(term):
                hits = [k for k, w in enumerate(lowered) if w.startswith(stem) and k not in used]
                if hits:
                    # İngilizcedeki yerine en yakın geçiş
                    spot = min(hits, key=lambda k: abs((k + 1) / len(words) - ref.frac))
                    break
            if spot is not None:
                break
        if spot is None:
            spot = max(0, min(len(words) - 1, int(round(ref.frac * len(words))) - 1))
            if any(spot == s for s in used):
                spot = min(len(words) - 1, spot + 1)
        used.add(spot)
        after.setdefault(spot, []).append(i)
    out = []
    for k, w in enumerate(words):
        marks = "".join(chr(ICON_BASE + i) for i in after.get(k, []))
        if marks:
            m = re.match(r"^(.*?)([.,;:!?…]*)$", w)
            core, punct = (m.group(1), m.group(2)) if m else (w, "")
            if not core:
                core, punct = w, ""
            out.append(f"{core} {' '.join(marks)}{punct}")
        else:
            out.append(w)
    return " ".join(out), [r.url for r in refs]


def strip(text: str) -> str:
    """Simge karakterlerini atar (simge çizemeyen çıkışlar ve günlük için)."""
    return re.sub(r"\s{2,}", " ", ICON_CHARS.sub("", text)).strip()
