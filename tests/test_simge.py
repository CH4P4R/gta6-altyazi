"""Yazının içindeki oyun simgeleri (sahne/simge.py) ve mesaj kartının kopyası."""

import time

import cv2
import numpy as np

from altyazi.sahne import simge
from altyazi.sahne.simge import Icon, IconRef

NAVY = (48, 32, 30)          # BGR: #1e2030
CYAN = (200, 220, 40)


def tip_box():
    """GTA 6 ipucu kutusu gibi: lacivert kutu, beyaz yazı, satırların içinde camgöbeği simgeler."""
    img = np.full((360, 900, 3), (40, 110, 60), np.uint8)          # yeşil sahne
    cv2.rectangle(img, (40, 40), (860, 300), NAVY, -1)
    rows = []
    for i, text in enumerate(["Openly carrying weapons can be", "dangerous in Leonida. Manage",
                              "them at any weapon locker", "your vehicle's trunk"]):
        y = 100 + i * 52
        cv2.putText(img, text, (70, y), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 2, cv2.LINE_AA)
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 1.1, 2)
        rows.append((text, (60, y - th - 10, 70 + tw + 10, y + 12)))
    # "locker"in arkasında ve satır sonunda simge (okunan kutunun dışında)
    cv2.rectangle(img, (rows[2][1][2] + 8, rows[2][1][1] + 8), (rows[2][1][2] + 40, rows[2][1][3] - 6), CYAN, -1)
    cv2.circle(img, (rows[3][1][2] + 24, (rows[3][1][1] + rows[3][1][3]) // 2), 15, CYAN, -1)
    return img, rows


def test_icons_are_found_in_their_rows_and_box_colour_is_read():
    img, rows = tip_box()
    lh = float(np.median([b[3] - b[1] for _, b in rows]))
    found = simge.find(img, rows, lh)
    assert sorted(found) == [2, 3]
    assert all(len(v) == 1 and v[0].url.startswith("data:image/png;base64,") for v in found.values())
    assert found[2][0].box[0] > rows[2][1][2]                  # okunan kutunun sağında
    # beyaz yazı simge sayılmaz; renkli sahne zemini de
    assert simge.find(np.full((60, 400, 3), 255, np.uint8), [("Hello", (0, 0, 400, 60))], 40.0) == {}
    block = (60, rows[0][1][1], max(b[2] for _, b in rows), rows[-1][1][3])
    assert simge.box_fill(img, block, lh) == "#1e2030"
    # kutusuz yazı (renkli, desenli sahne): renk yok
    noisy = np.random.default_rng(1).integers(0, 255, img.shape, dtype=np.uint8)
    assert simge.box_fill(noisy, block, lh) is None


def test_junk_reading_of_the_icon_is_dropped_and_anchor_is_kept():
    clean, refs = simge.attach("your vehicle's trunk R", (0, 0, 400, 30), [Icon("u", (410, 0, 435, 30))])
    assert clean == "your vehicle's trunk"
    assert refs[0].anchor == "vehicle's trunk" and refs[0].frac == 1.0
    clean, refs = simge.attach("them at any weapon locker 27 and", (0, 0, 640, 30), [Icon("u", (520, 0, 545, 30))])
    assert clean == "them at any weapon locker and"
    assert refs[0].anchor == "weapon locker"
    # gerçek kısa sözcük atılmaz
    clean, _ = simge.attach("press it to go", (0, 0, 300, 30), [Icon("u", (310, 0, 330, 30))])
    assert clean == "press it to go"


def icons_of(text):
    return [ord(c) - simge.ICON_BASE for c in text if simge.ICON_CHARS.match(c)]


def test_icons_follow_the_turkish_word_of_their_anchor():
    tr = "Adrenalin aldığın hasarı geçici olarak azaltır ve dayanıklılığın ile odağın daha yavaş tükenir."
    out, urls = simge.place(tr, [IconRef("a", "stamina", 0.6), IconRef("b", "focus", 0.8)])
    assert urls == ["a", "b"]
    assert "dayanıklılığın  ile odağın  daha" in out
    tr = "Silahları açıkta taşımak Leonida'da tehlikeli olabilir. Onları silah dolabından ve aracının bagajından yönet"
    out, _ = simge.place(tr, [IconRef("a", "weapon locker", 0.8), IconRef("b", "vehicle's trunk", 1.0)])
    assert "dolabından  ve aracının bagajından  yönet" in out
    # noktalama simgeden sonra kalır
    out, _ = simge.place("Bunu bagajına, sonra git.", [IconRef("a", "trunk", 0.5)])
    assert out == "Bunu bagajına , sonra git."
    # karşılığı bulunamazsa İngilizcedeki oranına göre
    out, _ = simge.place("Bir iki üç dört.", [IconRef("a", "zzz", 0.5)])
    assert out == "Bir iki  üç dört."
    # paketteki tek sözcük çevirisi de kullanılır
    out, _ = simge.place("Kutuyu tezgâha bırak.", [IconRef("a", "counter", 0.2)], lookup=lambda t: "Tezgâh")
    assert out == "Kutuyu tezgâha  bırak."
    assert simge.strip("odak  daha") == "odak daha"


def test_pipeline_puts_icons_into_the_translation(tmp_path):
    from altyazi.pipeline import DisplayItem, Pipeline
    from altyazi.translate import Result

    shown = []
    p = Pipeline.__new__(Pipeline)
    p._stopped, p._lock, p.sink = False, __import__("threading").Lock(), type("S", (), {"show": lambda s, i: shown.append(i)})()
    p._current = {"yardim": (3, "x", 0)}
    p.cfg = type("C", (), {"ceviri": type("V", (), {"konusan_goster": True})()})()
    p.engine = type("E", (), {"lookup": lambda s, t: None})()
    base = DisplayItem(zone="yardim", rect=(0, 0, 0.3, 0.1), zone_rect=(0, 0, 0.36, 0.5), line_h=0.03,
                       english="Manage them at any weapon locker", text="", align="sol", anchor="ust", box_opacity=255,
                       font_scale=1.0, seq=3, refs=(IconRef("data:image/png;base64,AA==", "weapon locker", 1.0),),
                       fill="#1e2030")
    p._on_translation(base, time.perf_counter(), Result("Onları herhangi bir silah dolabında yönet", 2, "paket", 1.0))
    it = shown[0]
    assert it.text == "Onları herhangi bir silah dolabında yönet"
    assert it.rich == "Onları herhangi bir silah dolabında  yönet"
    assert it.icons == ("data:image/png;base64,AA==",) and it.fill == "#1e2030"


def test_message_card_copy_has_the_avatar_name_and_the_card_colour():
    from altyazi.sahne.izleyici import SceneWatcher
    from altyazi.sahne.metin import TextBox

    frame = np.full((1080, 1920, 3), (30, 60, 30), np.uint8)
    cv2.rectangle(frame, (1100, 760), (1800, 1000), (233, 230, 230), -1)      # açık gri kart
    cv2.circle(frame, (1160, 800), 26, (40, 180, 230), -1)                     # kişi resmi (sarı)
    cv2.circle(frame, (1160, 800), 10, (60, 60, 160), -1)
    boxes = [TextBox(1210 / 1920, 785 / 1080, 1270 / 1920, 815 / 1080)]
    for i, y in enumerate((840, 880, 920)):
        cv2.putText(frame, "Bad news. The Ganado was totaled", (1130, y + 24), cv2.FONT_HERSHEY_SIMPLEX, 0.9,
                    (40, 40, 40), 2, cv2.LINE_AA)
        boxes.append(TextBox(1130 / 1920, y / 1080, 1700 / 1920, (y + 30) / 1080))
    it = SceneWatcher._message_card("Cal", "Bad news.", "Kötü haber. Ganado yangında hurdaya döndü.", boxes, frame)
    assert it is not None
    j = it.to_json()
    assert j["fill"] == "#e6e6e9" and j["ink"] == "#1c1c1e" and j["head"] is True and j["side"] is True
    assert len(j["icons"]) == 1 and j["text"].startswith(" Cal\nKötü haber.")
    assert j["box"]["bottom"] <= 760 / 1080                                    # kartın üstünde
    assert j["box"]["left"] < 1140 / 1920                                      # resim de kopyada
    # zemini desenli kartta (tanınmayan) sade yazıya dönülür
    noisy = np.random.default_rng(2).integers(0, 255, frame.shape, dtype=np.uint8)
    assert SceneWatcher._message_card("Cal", "x", "y", boxes, noisy) is None


def test_overlay_painter_draws_icons_without_error():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QApplication

    from altyazi.overlay import Painter
    from altyazi.pipeline import DisplayItem

    QApplication.instance() or QApplication([])
    img, rows = tip_box()
    url = simge.crop_url(img, (rows[2][1][2] + 8, rows[2][1][1] + 8, rows[2][1][2] + 40, rows[2][1][3] - 6), 40)
    pt = Painter("Sans", False)
    pt.items["yardim"] = DisplayItem(zone="yardim", rect=(0.05, 0.1, 0.4, 0.2), zone_rect=(0, 0, 0.36, 0.5), line_h=0.03,
                                     english="x", text="silah dolabından yönet", rich="silah dolabından  yönet",
                                     icons=(url,), align="sol", anchor="ust", box_opacity=255, font_scale=1.0,
                                     fill="#1e2030")
    pt.overlay = [{"box": {"left": 0.5, "top": 0.5, "right": 0.9, "bottom": 0.65}, "line": 0.025,
                   "text": " Cal\nKötü haber.", "fill": "#e6e6e9", "ink": "#1c1c1e", "alpha": 0.95,
                   "side": True, "head": True, "icons": [url]}]
    out = QImage(960, 540, QImage.Format_ARGB32)
    out.fill(0)
    p = QPainter(out)
    pt.paint(p, QRectF(0, 0, 960, 540))
    p.end()
    # simgenin camgöbeği rengi kutunun içinde çizildi
    cyan = 0
    for x in range(0, 400, 2):
        for y in range(40, 120, 2):
            c = out.pixelColor(x, y)
            if c.blue() > 150 and c.green() > 150 and c.red() < 120:
                cyan += 1
    assert cyan > 5


def prompt_row(before, after, size=30):
    """Koyu zeminde "Hold [△] to enter the vehicle": tuş, beyaz halkanın içinde üçgen (yazı tanıma okuyamaz)."""
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size)
    im = Image.new("RGB", (900, 90), (30, 32, 48))
    d = ImageDraw.Draw(im)
    x, y = 20, 25
    d.text((x, y), before, font=font, fill="white")
    x += d.textlength(before + " ", font=font)
    r = int(size * 0.55)
    cx, cy = int(x + r), y + int(size * 0.6)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline="white", width=3)
    d.polygon([(cx, cy - r * 0.55), (cx - r * 0.5, cy + r * 0.35), (cx + r * 0.5, cy + r * 0.35)], outline="white")
    x = cx + r + d.textlength(" ", font=font)
    d.text((x, y), after, font=font, fill="white")
    x += d.textlength(after, font=font)
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR), (15, y - 4, int(x) + 5, y + int(size * 1.2)), (cx - r, cx + r)


def test_button_icon_of_a_prompt_is_cut_from_the_row():
    img, box, (l, r) = prompt_row("Hold", "to enter the vehicle")
    lh = box[3] - box[1]
    for text in ("Hold to enter the vehicle", "Hold @ to enter the vehicle"):     # okunmamış ya da çöp okunmuş
        found = simge.find_buttons(img, [(text, box)], lh, [0])
        assert list(found) == [0] and len(found[0]) == 1
        b = found[0][0].box
        assert abs(b[0] - l) <= 4 and abs(b[2] - r) <= 4                       # tam tuşun yeri
    clean, refs = simge.attach_buttons("Hold @ to enter the vehicle", found[0])
    assert clean == "Hold to enter the vehicle"
    assert refs[0].button and refs[0].anchor == "hold"
    # tuşsuz satırda tuş uydurulmaz
    plain = np.full_like(img, (30, 32, 48))
    cv2.putText(plain, "Hold to enter the vehicle", (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    assert simge.find_buttons(plain, [("Hold to enter the vehicle", box)], lh, [0]) == {}


def test_button_goes_before_the_turkish_verb():
    ref = [IconRef("u", "hold", 0.2, ["Hold"], button=True)]
    cases = {
        "Araca binmek için basılı tut.": "Araca binmek için  basılı tut.",
        "Araca binmek için düğmeyi basılı tutun.": "Araca binmek için  basılı tutun.",
        "Araca bin": "Araca  bin",
    }
    for tr, want in cases.items():
        assert simge.place(tr, ref)[0] == want
    assert simge.place("Siper almak için tuşuna bas", [IconRef("u", "press", 0.2, button=True)])[0] == \
        "Siper almak için  bas"
    assert simge.place("Bırakmak için bırak", [IconRef("u", "release", 0.2, button=True)])[0] == \
        "Bırakmak için  bırak"


def test_pipeline_keeps_a_prompt_whose_button_was_found():
    """Tuşu görüntüden bulunan ipucu atlanmaz; Türkçesinde tuş fiilin önünde durur."""
    from altyazi.pipeline import DisplayItem, Pipeline
    from altyazi.translate import Result

    shown = []
    p = Pipeline.__new__(Pipeline)
    p._stopped, p._lock, p.sink = False, __import__("threading").Lock(), type("S", (), {"show": lambda s, i: shown.append(i)})()
    p._current = {"altyazi": (4, "x", 0)}
    p.cfg = type("C", (), {"ceviri": type("V", (), {"konusan_goster": True})()})()
    p.engine = type("E", (), {"lookup": lambda s, t: None})()
    base = DisplayItem(zone="altyazi", rect=(0.3, 0.8, 0.7, 0.85), zone_rect=(0, 0.7, 1, 1), line_h=0.03,
                       english="Hold to enter the vehicle", text="", align="orta", anchor="alt", box_opacity=160,
                       font_scale=1.0, seq=4, refs=(IconRef("data:image/png;base64,AA==", "hold", 0.2, button=True),))
    p._on_translation(base, time.perf_counter(), Result("Araca binmek için basılı tut", 2, "claude", 1.0))
    assert shown[0].rich == "Araca binmek için  basılı tut"
