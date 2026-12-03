# SPDX-License-Identifier: AGPL-3.0-only
"""Ekrandaki yazıları kendiliğinden çevirir: oyundaki telefon, harita görev kartı, telefona gelen mesaj ve arama kartı.

Nino Game Translator'ın (yunusdemirbag/nino-game-translator, AGPL-3.0) Mac uygulamasındaki watchPhone / showMapCard /
ScreenHints mantığının Python karşılığıdır. Altyazı hattını bekletmez: her şey arka planda, kendi iş parçacığında ve
seyrek (0,6-1,5 sn'de bir) yapılır. Türkçeler TV'ye `screen` olayıyla `overlay` olarak gider (altyazıyı silmez):

- Telefon (sohbet): telefonun yanında dikey mesajlaşma paneli, her mesaj kendi balonunda, oyundaki sırayla.
- Telefon (uygulama: banka, haber): her yazının hemen altında sade Türkçe.
- Harita: seçili görevin kartının Türkçesi kartın hemen altında (yer yoksa üstünde), kart gibi.
- Mesaj kartı: Türkçesi kartın hemen üstünde, gönderenin adıyla, kutusuz; arama kartı: "Paradise Taxi aranıyor…".
"""

from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import numpy as np

from . import baslik, harita, mesaj, telefon
from .ekran import ScreenItem
from .metin import Reading, TextBox, TextLine

log = logging.getLogger(__name__)

MAP_KEYS = {"recenter", "2d view", "3d view", "add marker", "set destination", "close menu"}
# Harita ekranındaki sabit yazılar (tuşlar ve sol listenin başlıkları): yapay zekâya sorulmaz.
MAP_LABELS = {"recenter": "ORTALA", "2d view": "2B GÖRÜNÜM", "3d view": "3B GÖRÜNÜM", "add marker": "İŞARET EKLE",
              "remove marker": "İŞARETİ KALDIR", "set destination": "HEDEF BELİRLE",
              "remove destination": "HEDEFİ KALDIR", "close menu": "MENÜYÜ KAPAT", "story": "HİKÂYE",
              "optional": "İSTEĞE BAĞLI", "jason only": "SADECE JASON", "lucia only": "SADECE LUCIA",
              "side activities": "YAN ETKİNLİKLER", "activities": "ETKİNLİKLER", "businesses": "İŞLETMELER",
              "properties": "MÜLKLER", "stores": "MAĞAZALAR", "services": "HİZMETLER", "legend": "LEJANT",
              "zoom": "YAKINLAŞTIR", "back": "GERİ", "select": "SEÇ", "scroll": "KAYDIR", "filter": "FİLTRE",
              "waypoint": "YOL İŞARETİ", "quick gps": "HIZLI GPS"}
_MAP_LABELS_NS = {k.replace(" ", ""): v for k, v in MAP_LABELS.items()}   # okumada boşluk kaybolabiliyor ("2DVIEW")


def map_label(text: str) -> str | None:
    k = normalize(text)
    return MAP_LABELS.get(k) or _MAP_LABELS_NS.get(k.replace(" ", ""))
CALL_STATUS = {"calling...": "aranıyor…", "calling…": "aranıyor…", "calling": "aranıyor…",
               "incoming call": "arıyor…", "incoming call...": "arıyor…"}
MAP_TERMS = [("KAPALI TUTULMASI", "DEPOSU"), ("Kapalı Tutulması", "Deposu"), ("kapalı tutulması", "deposu"),
             ("işaretli faturaların", "işaretli banknotların"), ("işaretli faturalar", "işaretli banknotlar"),
             ("işaretli fatura", "işaretli banknot"), ("narkotik", "uyuşturucu"), ("NARKOTİK", "UYUŞTURUCU")]
PLACE_WORDS = {"CUSTOMS", "AUTO", "SHOP", "BAR", "CLUB", "MOTORS", "GARAGE", "CARE", "SPEEDWAY", "DINER", "CAFE",
               "GRILL", "MOTEL", "HOTEL", "STORE", "MART", "LOUNGE", "SALOON", "TACKLE", "ANCHOR", "MARINA",
               "AMMU-NATION", "BARBER", "TATTOO", "PAWN"}
BUSINESS = ["distributor", "shop", "store", "dive bar", " bar", "restaurant", "dealer", "club", "diner", "garage",
            "convenience", "wholesaler", "boutique", "salon", "motel", "hotel", "bodega"]
_ICON = re.compile(r"[←-⇿⌀-➿⬀-⯿-]")


def normalize(s: str) -> str:
    """Nino'nun TextMatch.normalize'ı: küçük harf, harf/rakam dışı boşluk, tek boşluk."""
    return " ".join("".join(c if c.isalnum() else " " for c in s.lower()).split())


def without_icons(text: str) -> str:
    return " ".join(_ICON.sub(" ", text).split())


def wrap(text: str, width: float, line: float) -> list[str]:
    """Yazıyı verilen genişliğe (ekran oranı) böler; harf genişliği satır yüksekliğinin ~0,5'i (16:9)."""
    per_line = max(12, int(width / max(0.004, line * 0.5 * 9 / 16)))
    out, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > per_line:
            out.append(cur)
            cur = ""
        cur = word if not cur else cur + " " + word
    if cur:
        out.append(cur)
    return out or [text]


def is_place_name(title: str, description: str = "") -> bool:
    """Kart başlığı dükkân/mekân adıysa ("RIDEOUT CUSTOMS") çevrilmez; "DIŞARIDAN GELEN GÜMRÜK" gibi saçma çıkıyordu."""
    about = description.lower()
    if any(b in about for b in BUSINESS):
        return True
    words = title.upper().split()
    return any(w in PLACE_WORDS for w in words) or (title.upper().startswith("THE ") and len(words) <= 4)


def map_terms(text: str) -> str:
    for a, b in MAP_TERMS:
        text = text.replace(a, b)
    return text


def tr_upper(text: str) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper()


def map_cover(m, tr: str, color, label: bool = False) -> ScreenItem | None:  # noqa: ANN001
    """Haritadaki bir yazının yerinde Türkçesi: yazının çevresindeki zeminin rengiyle örtülür (yazının kendisinden
    değil, kenarlarından ölçülür); zemin koyuysa beyaz, açıksa koyu yazı. Sağ alttaki tuş yazıları haritanın üstünde
    durduğu için koyu yarı saydam kutuda beyaz yazılır."""
    if not tr:
        return None
    b = m.box
    pad_x, pad_y = 0.004, 0.005
    if label:
        fill, ink, alpha = (29, 31, 42), "#ffffff", None
    else:
        points = []
        for f in (0.08, 0.3, 0.5, 0.7, 0.92):
            x = b.left + (b.right - b.left) * f
            points += [(x, b.top - pad_y * 1.4), (x, b.bottom + pad_y * 1.4)]
        points += [(b.left - pad_x * 1.6, (b.top + b.bottom) / 2)]
        found = sorted((c for c in (color(x, y) for x, y in points) if c is not None),
                       key=lambda c: c[0] * 299 + c[1] * 587 + c[2] * 114)
        if not found:
            return None
        fill = found[len(found) // 2]
        light = (fill[0] * 299 + fill[1] * 587 + fill[2] * 114) // 1000 > 140
        ink, alpha = ("#1c1c1e" if light else "#f5f5f7"), None
    item = ScreenItem(m.text, tr, TextBox(b.left - pad_x, b.top - pad_y, b.right + pad_x * (6 if label else 2),
                                          b.bottom + pad_y), m.line_height)
    item.fill = "#%02x%02x%02x" % (int(fill[0]), int(fill[1]), int(fill[2]))
    item.ink = ink
    item.alpha = alpha
    return item


class SceneWatcher:
    """offer(frame) her karede çağrılır (hemen döner). Türkçeler değişince on_items(liste) çağrılır (boş: hepsi kalktı).

    read_lines(img) -> [(metin, (x0, y0, x1, y1) img piksel), ...] ; translate(metin, tür, bağlam) -> Türkçe | None
    """

    PHONE_EVERY, PHONE_EVERY_SHOWN, SCREEN_EVERY, TRACK_EVERY = 0.6, 1.5, 1.5, 0.25
    MESSAGE_STALE = 3.0

    def __init__(self, read_lines: Callable[[np.ndarray], list], translate: Callable[..., str | None],
                 on_items: Callable[[list[ScreenItem]], None], lookup: Callable[[str], str | None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.read_lines, self.translate, self.on_items = read_lines, translate, on_items
        self.lookup = lookup or (lambda _t: None)
        self.now = clock
        self.pool = ThreadPoolExecutor(3, thread_name_prefix="sahne")
        self.tr_pool = ThreadPoolExecutor(2, thread_name_prefix="sahne-ceviri")
        self.lock = threading.Lock()
        self.enabled = True
        self.phone_mode = "yan"                       # yan: telefonun yanında mesaj paneli (Nino) | ust: balonların üstünde
        self.map_mode = "ust"                         # ust: haritanın yazıları yerinde | alt: kart altında
        self.tracker = telefon.Tracker()
        # telefon
        self.phone_items: list[ScreenItem] = []
        self.phone_base: tuple[TextBox, list[ScreenItem]] | None = None
        self.phone_key = self.phone_pending = ""
        self.phone_busy = self.track_busy = False
        self.phone_last = self.phone_seen = self.track_last = 0.0
        self.phone_shift = (0.0, 0.0)
        self.phone_shift_seen: tuple[float, float] | None = None
        self.phone_anchors: dict[str, float] = {}
        self.phone_memory: dict[str, str] = {}
        self.phone_texts: list[str] = []
        self.phone_panel_box: TextBox | None = None
        self.phone_misses = 0              # telefonun art arda bulunamadığı okuma sayısı (karanlıkta bir iki kare kaçar)
        # harita ve mesaj kartı
        self.map_items: list[ScreenItem] = []
        self.map_key = ""
        self.map_memory: dict[str, list[str]] = {}
        self.map_seen_until = 0.0
        self.map_missing = 0
        self.message_items: list[ScreenItem] = []
        self.message_key = self.message_pending = ""
        self.message_seen = 0.0
        # ekranın ortasındaki büyük başlık (WASTED, MISSION PASSED, görev adı)
        self.title_items: list[ScreenItem] = []
        self.title_key = self.title_pending = ""
        self.title_missing = 0
        self.title_memory: dict[str, str] = {}
        self.screen_busy = False
        self.screen_last = 0.0
        self.last_frame: np.ndarray | None = None
        self._sent: list[dict] | None = None

    # ------------------------------------------------------------------ dış arayüz
    @property
    def items(self) -> list[ScreenItem]:
        return self.phone_items + self.map_items + self.message_items + self.title_items

    def phone_box(self) -> TextBox | None:
        """Telefon açıksa ekranı (altyazı hattı telefonun içindeki yazıyı altyazı sanmasın)."""
        return self.phone_panel_box if self.phone_items else None

    def is_phone_text(self, english: str) -> bool:
        """Altyazı okumasında telefondaki yazılardan biri görüldüyse altyazı değildir."""
        if not self.phone_items:
            return False
        key = normalize(english)
        return bool(key) and any(key in normalize(t) or normalize(t) in key for t in self.phone_texts if len(t) > 5)

    def offer(self, frame: np.ndarray) -> None:
        if not self.enabled:
            return
        t = self.now()
        self.last_frame = frame
        if self.message_items and t - self.message_seen > self.MESSAGE_STALE:
            self.message_items = []
            self.message_key = self.message_pending = ""
            self._emit()
        if not self.phone_busy and t - self.phone_last > (self.PHONE_EVERY_SHOWN if self.phone_items else self.PHONE_EVERY):
            self.phone_last, self.phone_busy = t, True
            self.pool.submit(self._guard, self._watch_phone, frame, "phone_busy")
        elif self.phone_items and not self.track_busy and t - self.track_last > self.TRACK_EVERY:
            self.track_last, self.track_busy = t, True
            self.pool.submit(self._guard, self._track_phone, frame, "track_busy")
        if not self.screen_busy and t - self.screen_last > self.SCREEN_EVERY:
            self.screen_last, self.screen_busy = t, True
            self.pool.submit(self._guard, self._watch_screen, frame, "screen_busy")

    def reset(self) -> None:
        self.phone_items, self.map_items, self.message_items, self.title_items = [], [], [], []
        self.phone_base = None
        self.phone_key = self.phone_pending = self.map_key = self.message_key = self.message_pending = ""
        self.title_key = self.title_pending = ""
        self._emit()

    def _guard(self, fn, frame, flag: str) -> None:  # noqa: ANN001
        try:
            fn(frame)
        except Exception:  # noqa: BLE001
            log.exception("Ekran yazıları okunamadı")
        finally:
            setattr(self, flag, False)

    def _emit(self) -> None:
        js = [it.to_json() for it in self.items]
        with self.lock:
            if js == self._sent:
                return
            self._sent = js
        try:
            self.on_items(self.items)
        except Exception:  # noqa: BLE001
            log.exception("Ekran yazıları gönderilemedi")

    # ------------------------------------------------------------------ okuma
    def _reading(self, img: np.ndarray, region: TextBox | None = None, max_width: int = 0) -> Reading:
        """Bölgenin yazı satırları, kare koordinatında (0-1)."""
        h, w = img.shape[:2]
        x0 = y0 = 0
        crop = img
        if region is not None:
            x0, y0 = int(max(0, region.left) * w), int(max(0, region.top) * h)
            x1, y1 = int(min(1, region.right) * w), int(min(1, region.bottom) * h)
            if x1 - x0 < 8 or y1 - y0 < 8:
                return Reading([])
            crop = img[y0:y1, x0:x1]
        scale = 1.0
        if max_width and crop.shape[1] > max_width:
            import cv2
            scale = max_width / crop.shape[1]
            crop = cv2.resize(crop, (max_width, int(crop.shape[0] * scale)), interpolation=cv2.INTER_AREA)
        lines = []
        for text, (a, b, c, d) in self.read_lines(np.ascontiguousarray(crop[..., :3])):
            box = TextBox((x0 + a / scale) / w, (y0 + b / scale) / h, (x0 + c / scale) / w, (y0 + d / scale) / h)
            lines.append(TextLine(text, box))
        lines.sort(key=lambda ln: (ln.box.top, ln.box.left))
        return Reading(lines)

    # ------------------------------------------------------------------ telefon
    def _clear_phone(self) -> None:
        self.phone_items = []
        self.phone_base = None
        self.phone_key = self.phone_pending = ""
        self._emit()

    def _watch_phone(self, frame: np.ndarray) -> None:
        if self.now() < self.map_seen_until or self.map_items:
            if self.phone_items:
                self._clear_phone()
            return
        panel = self.tracker.locate(frame)
        if panel is None:
            # Karanlık sahnede telefon bir iki okumada bulunamayabiliyor; çeviri hemen silinip yeniden çizilmesin
            # (gidip gelme). Telefon gerçekten indirildiyse iki okumada (~1-2 sn) kalkar.
            self.phone_misses += 1
            if self.phone_items and self.phone_misses >= 2 and self.now() - self.phone_seen > 1.2:
                self._clear_phone()
            return
        self.phone_misses = 0
        self.phone_panel_box = panel.box
        reading = self._reading(frame, panel.box)
        if any(normalize(ln.text) in MAP_KEYS for ln in reading.lines):
            if self.phone_items:
                self._clear_phone()
            return
        thread = telefon.messages(reading, panel) if telefon.is_thread(reading, panel) else []
        chat = any(telefon.is_sentence(m.text) for m in thread)
        msgs = thread if chat else ([] if telefon.is_message_list(reading) else telefon.app_lines(reading, panel))
        if not msgs:
            if self.phone_items and self.now() - self.phone_seen > 1.2:
                self._clear_phone()
            return
        self.phone_seen = self.now()
        key = "|".join(f"{normalize(m.text)}@{int((m.box.top - panel.box.top) * 60)}" for m in msgs)
        if key == self.phone_key:
            return
        if self.phone_items and self._same_phone_screen(msgs, panel):
            self.phone_key = key                  # aynı ekranın biraz farklı okunuşu (oyun durdu, ışık oynadı):
            return                                # balonlar yeniden çevrilip değişmesin
        if self.phone_base is not None and self.phone_items:     # sohbet kaydırıldıysa eski Türkçeler hemen kalkar
            now = {normalize(m.text): m.box.top - panel.box.top for m in msgs}
            keys = [normalize(it.source) for it in self.phone_base[1] if not it.backdrop]
            common = [k for k in keys if k in now]
            moved = any(abs(self.phone_anchors.get(k, now[k]) - now[k]) > 0.02 for k in common)
            if moved or len(common) * 2 < len(keys):
                self.phone_items, self.phone_base, self.phone_key = [], None, ""
                self._emit()
        if key != self.phone_pending:                 # aynı okuma iki kez görülünce çevrilir (kaydırma bitsin)
            self.phone_pending = key
            return
        memory = dict(self.phone_memory)

        def remembered(text: str) -> str | None:
            k = normalize(text)
            if len(k.split()) < 5:
                return memory.get(k)
            hits = [(kk, v) for kk, v in memory.items() if kk == k or kk.startswith(k + " ") or kk.endswith(" " + k)]
            return max(hits, key=lambda kv: len(kv[0]))[1] if hits else None

        # Ekranın dibinde cümlesi bitmemiş son mesaj ve üstte baştan kesik ilk mesaj, tamamı görünene kadar çevrilmez
        if chat and msgs and remembered(msgs[-1].text) is None:
            last = msgs[-1]
            if last.box.bottom > panel.box.bottom - 0.06 and last.box.height > last.line_height * 1.8 \
                    and not last.text.rstrip().endswith(tuple(".!?…\")")):
                msgs = msgs[:-1]
        if chat and len(msgs) > 1 and remembered(msgs[0].text) is None and msgs[0].text[:1].islower():
            msgs = msgs[1:]
        if not msgs:
            return
        texts = [telefon.glossary(m.text) or self.lookup(m.text) or remembered(m.text) or "" for m in msgs]
        missing = [i for i, t in enumerate(texts) if not t]
        futures = {i: self.tr_pool.submit(self.translate, msgs[i].text, "mesaj" if chat else "arayuz",
                                          [(m.text, "") for m in msgs[max(0, i - 3):i]] if chat else [])
                   for i in missing}
        for i, fut in futures.items():
            try:
                tr = without_icons(fut.result(timeout=25) or "").strip()
            except Exception:  # noqa: BLE001
                tr = ""
            texts[i] = tr
            if tr:
                self.phone_memory[normalize(msgs[i].text)] = tr
        if len(self.phone_memory) > 600:
            self.phone_memory.clear()
        color = telefon.lifted_sampler(frame, panel)

        def lines(text: str, width: float, line: float) -> tuple[int, int]:
            w = wrap(text, width, line)
            return len(w), max(len(x) for x in w)
        if chat:
            if self.phone_mode == "ust":
                # Telefonun kendi ekranında: her mesajın Türkçesi balonun tam üstünde, balonun renginde (eğik
                # telefonda eğik); TV'de telefon sanki Türkçeymiş gibi görünür
                items = telefon.covers(msgs, texts, panel.angle, color=color)
            else:
                items = telefon.side_bubbles(msgs, texts, panel, chat=True, title=telefon.title_text(reading, panel),
                                             color=color, lines=lines)
        elif self.phone_mode == "ust":
            items = telefon.app_bubbles(msgs, texts, panel, color=color)
        else:
            # Banka, taksi, haber gibi uygulamalar da mesajlar gibi telefonun yanında, telefon boyunda bir panelde:
            # başlık en üstte, her satır telefondaki yerinde ve kendi zemininin renginde.
            head, head_tr = telefon.title_text(reading, panel), None
            if head:
                k = normalize(head)
                for m, t in zip(msgs, texts):
                    if normalize(m.text) == k and t:
                        head_tr = t
                if head_tr is None:
                    head_tr = telefon.glossary(head) or self.lookup(head) or self.phone_memory.get(k)
                if head_tr is None and len(k) > 2:
                    try:
                        head_tr = without_icons(self.translate(head, "arayuz", []) or "").strip() or None
                    except Exception:  # noqa: BLE001
                        head_tr = None
                    if head_tr:
                        self.phone_memory[k] = head_tr
            body = [(m, t) for m, t in zip(msgs, texts) if not head or normalize(m.text) != normalize(head)]
            items = telefon.side_bubbles([m for m, _ in body], [t for _, t in body], panel, chat=False,
                                         title=head_tr or head, color=color, lines=lines) if body else []
            if not items:
                items = telefon.app_bubbles(msgs, texts, panel, color=color)
        anchor = panel.box
        if self.phone_base is not None:              # telefon elde az oynadıysa panel yerinde kalır
            old = self.phone_base[0]
            dx = (panel.box.left + panel.box.right - old.left - old.right) / 2
            dy = (panel.box.top + panel.box.bottom - old.top - old.bottom) / 2
            if abs(dx) < 0.05 and abs(dy) < 0.05:
                items = telefon.shifted(items, -dx, -dy)
                anchor = old
        self.phone_items = items
        self.phone_texts = [m.text for m in msgs]
        self.phone_anchors = {normalize(m.text): m.box.top - panel.box.top for m in msgs}
        self.phone_base = (anchor, items)
        self.phone_shift, self.phone_shift_seen = (0.0, 0.0), None
        self.phone_key, self.phone_pending = key, ""
        shown = [it for it in items if not it.backdrop]
        log.info("telefon: %d yazı%s%s", len(shown),
                 f" ({shown[0].source[:40]} → {shown[0].translation[:40]})" if shown else "", "" if chat else " · uygulama")
        self._emit()

    def _same_phone_screen(self, msgs, panel) -> bool:  # noqa: ANN001
        """Ekrandaki mesajlar öncekilerle aynı mı: sayıları ve yerleri aynı, her biri öncekine %88+ benziyor."""
        old = self.phone_texts
        if not old or len(old) != len(msgs):
            return False
        from rapidfuzz import fuzz
        for m, prev in zip(msgs, old):
            if fuzz.ratio(normalize(m.text), normalize(prev)) < 88:
                return False
            anchor = self.phone_anchors.get(normalize(prev))
            if anchor is not None and abs(anchor - (m.box.top - panel.box.top)) > 0.02:
                return False
        return True

    def _track_phone(self, frame: np.ndarray) -> None:
        """Türkçeler balonların üstündeyken telefon elde sallanır: yalnız telefonun yeri bulunur, örtüler kaydırılır."""
        base = self.phone_base
        if base is None or not self.phone_items:
            return
        found = telefon.find(frame)
        if found is None or self.phone_base is not base:
            return
        b, f = base[0], found.box
        dx = (f.left + f.right - b.left - b.right) / 2
        dy = (f.top + f.bottom - b.top - b.bottom) / 2
        sx, sy = self.phone_shift
        if not (abs(dx - sx) > 0.009 or abs(dy - sy) > 0.012) or abs(dx) >= 0.08 or abs(dy) >= 0.08:
            self.phone_shift_seen = None
            return
        seen = self.phone_shift_seen
        if seen is None or abs(seen[0] - dx) >= 0.008 or abs(seen[1] - dy) >= 0.011:
            self.phone_shift_seen = (dx, dy)
            return
        self.phone_shift_seen = None
        self.phone_shift = ((seen[0] + dx) / 2, (seen[1] + dy) / 2)
        self.phone_items = telefon.shifted(base[1], *self.phone_shift)
        self._emit()

    # ------------------------------------------------------------------ harita ve mesaj kartı
    TITLE_REGION = TextBox(0.12, 0.22, 0.88, 0.72)    # ortadaki büyük başlık (WASTED, MISSION PASSED)
    KEYS_REGION = TextBox(0.78, 0.66, 1.0, 1.0)       # haritanın tuş listesi ("RECENTER", "SET DESTINATION")
    CARD_REGION = TextBox(0.50, 0.40, 1.0, 1.0)        # telefona gelen mesaj/arama kartı (sağ alt)

    def _watch_screen(self, frame: np.ndarray) -> None:
        """Ucuz önce: yalnız haritanın tuş listesinin yeri okunur; harita açıksa bütün ekran (kart için)."""
        keys = self._reading(frame, self.KEYS_REGION)
        map_open = sum(1 for ln in keys.lines if normalize(ln.text) in MAP_KEYS) >= 2 or \
            (self.map_items and self.map_missing == 0 and harita.is_map_screen(keys))
        reading = self._reading(frame, max_width=1280) if map_open else \
            Reading([]) if self.phone_items else self._reading(frame, self.CARD_REGION, max_width=960)
        if map_open and harita.is_map_screen(reading):
            self.map_seen_until = self.now() + 8
            self.map_missing = 0
            card = harita.find(reading)
            if self.map_mode == "ust":
                # Küçültülmüş tam ekran okumasında küçük yazıların boşlukları kayboluyor ("GatherChemicalsforKyle"):
                # sol liste ve kart kendi yerinden tam çözünürlükte yeniden okunur.
                left = self._reading(frame, TextBox(0.0, 0.0, 0.31, 1.0))
                extra: list = []
                if card is not None:
                    b = card.box
                    # kartın altındaki tuş ("△ OPEN BUCKME") da okunsun diye alan biraz aşağı uzar
                    near = self._reading(frame, TextBox(max(0.0, b.left - 0.05), max(0.0, b.top - 0.06),
                                                        min(1.0, b.right + 0.15), min(1.0, b.bottom + 0.12)))
                    sharp = harita.find(near)
                    card = sharp or card
                    extra = [ln for ln in near.lines if ln.box is not None and ln.box.left > 0.31
                             and not (ln.box.left >= self.KEYS_REGION.left and ln.box.top >= self.KEYS_REGION.top)]
                self._map_in_place(Reading(left.lines + keys.lines + extra), card, frame)
            elif card is not None:
                self._show_map_card(card, frame)
            elif self.map_items:
                self.map_items, self.map_key = [], ""
                self._emit()
            return
        if self.map_items:
            self.map_missing += 1
            if self.map_missing >= 2:                 # sekme geçişinde bir okumada tanınmayabilir
                self.map_items, self.map_key = [], ""
                self._emit()
        if self.phone_items:
            if self.title_items:
                self._clear_title()
            return
        self._watch_title(frame)
        card = Reading([ln for ln in reading.lines if ln.box and ln.box.left > 0.5 and ln.box.top > 0.4])
        if card.lines:
            self._message(card, frame)

    # ------------------------------------------------------------------ ortadaki büyük başlık
    def _clear_title(self) -> None:
        self.title_items = []
        self.title_key = self.title_pending = ""
        self.title_missing = 0
        self._emit()

    def _watch_title(self, frame: np.ndarray) -> None:
        """Ortadaki büyük başlık yerinde Türkçe. Bilinen başlık ("WASTED") hemen, diğerleri (görev adı) iki okumada
        aynı görülünce çevrilir; sahnedeki bir tabela bir kerelik okumayla başlık sanılmasın. Başlık kaybolunca kalkar."""
        found = baslik.find(self._reading(frame, self.TITLE_REGION, max_width=640))
        if found is None:
            if self.title_items:
                self.title_missing += 1
                if self.title_missing >= 2:
                    self._clear_title()
            self.title_pending = ""
            return
        self.title_missing = 0
        key = found.key
        if key == self.title_key:
            return
        known = baslik.fixed(found.lines[found.main].text)
        if not known and key != self.title_pending:
            self.title_pending = key                  # bir sonraki okumada da görülürse çevrilir
            return
        self.title_pending = ""
        color = telefon.sampler(frame)
        items: list[ScreenItem] = []
        for ln in found.lines:
            text = ln.text.strip()
            upper = text == text.upper()
            tr = baslik.fixed(text) or self.title_memory.get(text)
            if not tr:
                tr = self._map_tr(text.title() if upper else text, upper)
                if tr:
                    self.title_memory[text] = tr
            if not tr or normalize(tr) == normalize(text):
                continue
            h = ln.box.bottom - ln.box.top
            it = map_cover(telefon.Message(text, ln.box, h), tr, color)
            if it is None:
                continue
            fill = tuple(int(it.fill[i:i + 2], 16) for i in (1, 3, 5))
            it.ink = baslik.ink(frame, ln.box, fill) or it.ink
            it.alpha = 0.94
            # Türkçe İngilizceden uzunsa kutu ortadan iki yana genişler (başlık ortalı kalır)
            ratio = len(tr) / max(1, len(text))
            if ratio > 1.0:
                cx, half = (it.box.left + it.box.right) / 2, (it.box.right - it.box.left) / 2 * min(1.8, ratio)
                it.box = TextBox(max(0.0, cx - half), it.box.top, min(1.0, cx + half), it.box.bottom)
            items.append(it)
        self.title_key = key
        if items or self.title_items:
            self.title_items = items
            self._emit()

    def _map_in_place(self, reading: Reading, card, frame: np.ndarray) -> None:  # noqa: ANN001
        """Harita ekranının yazıları yerinde Türkçe: soldaki liste ve başlıkları, seçili görevin kartı, sağ alttaki
        tuşlar. Her yazının kendi zemininin renginde örtülür (oyunun Türkçe sürümü gibi)."""
        from . import menu
        from .metin import ButtonPrompts, letter_count
        msgs: list[telefon.Message] = []
        kinds: list[str] = []
        fixed: dict[int, str] = {}                     # sabit çevirisi olan yazılar (kart etiketi)
        for ln in reading.lines:
            b = ln.box
            if b is None:
                continue
            raw = ln.text.strip()
            # "2D VIEW": menü temizliği baştaki "2D"yi simge sanıp atıyordu; sabit etiket önce ham yazıyla aranır
            text = raw if map_label(ln.text) else menu.clean(ln.text)
            k = normalize(text)
            if not k:
                continue
            if card is not None and b.top >= card.box.top - 0.01 and b.bottom <= card.box.bottom + 0.01 \
                    and b.left >= card.box.left - 0.01:
                lab = harita.card_label(raw)
                if lab:                               # kartın etiketi ("GOAL $1,400 / $5,000"): yalnız "GOAL" örtülür
                    word, tr = lab
                    share = 1.0 if len(word) >= len(raw) else min(1.0, len(word) / len(raw) * 1.15)
                    fixed[len(msgs)] = tr
                    msgs.append(telefon.Message(word, TextBox(b.left, b.top, b.left + (b.right - b.left) * share,
                                                              b.bottom), b.bottom - b.top))
                    kinds.append("kartetiket")
                continue                              # kartın satırları aşağıda kart olarak örtülür
            # Tuş ipucu ("△ OPEN BUCKME", kartın altında): tuş simgesi görünür kalır, yalnız yazısı Türkçe örtülür
            tokens = raw.split()
            lead_icon = len(tokens) > 1 and ButtonPrompts.is_icon(tokens[0])
            action = " ".join(tokens[1:]) if lead_icon else raw
            under_card = card is not None and 0 <= b.top - card.box.bottom < 0.12 \
                and b.left < card.box.right and card.box.left - 0.05 < b.right
            if b.left > 0.31 and not map_label(raw) and (lead_icon or under_card) and action == action.upper() \
                    and letter_count(action) >= 3 and len(action.split()) <= 4:
                h_ = b.bottom - b.top
                left_ = b.left + min((b.right - b.left) * 0.45, h_ * 1.3) if lead_icon else b.left
                msgs.append(telefon.Message(action, TextBox(left_, b.top, b.right, b.bottom), h_))
                kinds.append("tus")
                continue
            if map_label(text):
                msgs.append(telefon.Message(text, b, b.bottom - b.top))
                kinds.append("etiket")
            elif b.right <= 0.31 and b.top > 0.03 and letter_count(text) >= 3 and not any(c in "ğışĞİŞ" for c in text):
                msgs.append(telefon.Message(text, b, b.bottom - b.top))       # sol listedeki görev adı
                kinds.append("baslik" if text == text.upper() else "liste")
        title_tr = body_tr = None
        if card is not None and card.sentences and not any(c in "ğışĞİŞ" for c in " ".join(card.sentences)):
            if card.title and card.title_box is not None:
                # Büyük harfli başlıkta boşluklar okunmayabiliyor ("ROBVICKI'SBOSS"); soldaki listede seçili görev
                # aynı addır: oradan alınır.
                ns = normalize(card.title).replace(" ", "")
                same = next((m.text for m, kd in zip(msgs, kinds) if kd == "liste"
                             and normalize(m.text).replace(" ", "") == ns), None)
                if same:
                    card.title = same
                if is_place_name(card.title, " ".join(card.sentences)):
                    title_tr = card.title
                else:
                    title_tr = self._map_tr(card.title.title(), upper=True)
            # Açıklama tek parça çevrilir (Türkçe cümle akıcı kalır); başında oyun simgesi olan cümle ("ⓘ Family
            # Savings will earn interest") ayrı çevrilir ve simgesi görünür kalacak şekilde örtülür.
            groups = self._card_groups(card)
            futs = [self.tr_pool.submit(self._map_tr, " ".join(t)) for t, _b, _i in groups]
            body_parts = []
            for (t, gb, icon), f in zip(groups, futs):
                try:
                    body_parts.append((" ".join(t), gb, icon, f.result(timeout=25) or ""))
                except Exception:  # noqa: BLE001
                    body_parts.append((" ".join(t), gb, icon, ""))
            body_tr = " ".join(p[3] for p in body_parts if p[3]) or None
        key = "|".join(normalize(m.text) for m in msgs) + "#" + (normalize(" ".join(card.sentences)) if card else "")
        if key == self.map_key and self.map_items:
            return
        futures = {}
        texts: list[str] = []
        for idx, (m, kind) in enumerate(zip(msgs, kinds)):
            k = normalize(m.text)
            if idx in fixed:
                texts.append(fixed[idx])
            elif kind == "etiket":
                texts.append(map_label(m.text) or "")
            else:
                cached = self.map_memory.get("satir:" + k)
                if cached is not None:
                    texts.append(cached[0])
                else:
                    texts.append("")
                    upper = kind in ("baslik", "tus")
                    futures[len(texts) - 1] = (k, kind, self.tr_pool.submit(
                        self._map_tr, m.text.title() if upper else m.text, upper))
        for i, (k, _kind, fut) in futures.items():
            try:
                texts[i] = fut.result(timeout=25) or ""
            except Exception:  # noqa: BLE001
                texts[i] = ""
            if texts[i]:
                self.map_memory["satir:" + k] = [texts[i]]
        color = telefon.sampler(frame)
        items = [it for it in (map_cover(m, t, color, (kind == "etiket" and m.box.left > 0.6) or kind == "tus")
                               for m, t, kind in zip(msgs, texts, kinds))
                 if it is not None]
        if card is not None and body_tr and card.body_box is not None:
            card_items = []
            if title_tr and card.title_box is not None:
                card_items.append(map_cover(telefon.Message(card.title, card.title_box,
                                                            card.title_box.bottom - card.title_box.top), title_tr, color))
            for src, gb, icon, tr in body_parts:
                if not tr:
                    continue
                if icon:                              # simge (ⓘ) görünür kalsın: örtü yazının başından başlar
                    gb = TextBox(gb.left + min((gb.right - gb.left) * 0.3, card.line_height * 1.35), gb.top,
                                 gb.right, gb.bottom)
                card_items.append(map_cover(telefon.Message(src, gb, card.line_height), map_terms(tr), color))
            card_items = [it for it in card_items if it is not None]
            items += card_items
            try:
                fr = harita.frame(card.box, frame)            # Türkçe kartın dışına taşmasın
            except Exception:  # noqa: BLE001
                fr = None
            if fr is not None:
                for it in card_items:
                    if it.box.left >= fr.left - 0.01 and it.box.right > fr.right - 0.003:
                        it.box = TextBox(it.box.left, it.box.top, max(it.box.left + 0.05, fr.right - 0.003), it.box.bottom)
        self.map_key = key
        self.map_items = items
        if items:
            log.info("harita: %d yazı yerinde Türkçe%s", len(items),
                     f" (kart: {card.title or card.sentences[0][:30]})" if card is not None and card.sentences else "")
        self._emit()

    @staticmethod
    def _card_groups(card) -> list[tuple[list[str], TextBox, bool]]:  # noqa: ANN001
        """Kart cümleleri örtü gruplarına: simgeyle başlayan cümle tek başına, aradaki simgesiz cümleler birlikte."""
        boxes = list(getattr(card, "sentence_boxes", []) or [])
        leads = list(getattr(card, "icon_lead", []) or [])
        if len(boxes) != len(card.sentences) or len(leads) != len(card.sentences):
            return [(list(card.sentences), card.body_box, False)]
        groups: list[tuple[list[str], TextBox, bool]] = []
        for text, box, icon in zip(card.sentences, boxes, leads):
            if icon or not groups or groups[-1][2]:
                groups.append(([text], box.copy(), icon))
            else:
                groups[-1][0].append(text)
                groups[-1] = (groups[-1][0], groups[-1][1].union(box), False)
        return groups

    def _map_tr(self, text: str, upper: bool = False) -> str:
        if map_label(text):
            return map_label(text)
        tr = telefon.glossary(text) or self.lookup(text)
        if not tr:
            try:
                tr = self.translate(text, "arayuz", []) or ""
            except Exception:  # noqa: BLE001
                tr = ""
        tr = without_icons(tr).strip()
        return tr_upper(tr) if upper and tr else map_terms(tr)

    def _show_map_card(self, card, frame: np.ndarray) -> None:  # noqa: ANN001
        whole = " ".join([card.title, *card.sentences])
        if any(c in "ğışĞİŞ" for c in whole) or not card.sentences:
            return                                    # PS5'in kendi Türkçe bildirimi
        if (not card.title and card.box.left > 0.6 and card.box.top < 0.32) or card.box.top < 0.1:
            return                                    # PS5 bildirimi, üstteki sekme şeridi
        key = normalize(whole) + f"@{int(card.box.top * 50)}"
        if key == self.map_key:
            return
        self.map_key = key
        lines = self.map_memory.get(key)
        if lines is None:
            if self.map_items:
                self.map_items = []
                self._emit()
            lines = []
            if card.title:
                tr = without_icons(self.translate(card.title.title(), "arayuz", []) or "").strip()
                if tr:
                    lines.append(tr_upper(tr))
            for s in card.sentences:
                tr = without_icons(self.translate(s, "arayuz", []) or "").strip()
                if tr:
                    lines.append(map_terms(tr))
            if not lines or self.map_key != key:
                return
            self.map_memory[key] = lines
        lines = [map_terms(x) for x in lines]
        if card.title and lines and is_place_name(card.title, " ".join(card.sentences)):
            lines[0] = card.title
        self.map_items = [self._place_map_card(card, lines, frame)]
        log.info("harita kartı: %s → %s", whole[:50], " / ".join(lines)[:80])
        self._emit()

    def _place_map_card(self, card, lines: list[str], frame: np.ndarray) -> ScreenItem:  # noqa: ANN001
        line = min(max(card.line_height, 0.02), 0.032) * 0.85
        fr = None
        try:
            fr = harita.frame(card.box, frame)
        except Exception:  # noqa: BLE001
            fr = None
        if fr is None:
            fr = TextBox(card.box.left - 0.015, card.box.top - 0.02, card.box.right + 0.015, card.box.bottom + 0.02)
        char_w = line * 0.42 * 9 / 16
        longest = max((len(x) for x in lines), default=10)
        width = min(fr.right - fr.left, longest * char_w + 0.035)
        rows = sum(1 if i == 0 else max(1, int(np.ceil(len(t) * char_w / max(0.01, width - 0.03))))
                   for i, t in enumerate(lines))
        height = line * rows * 1.32 + 0.022
        below, above = 0.97 - (fr.bottom + 0.012), fr.top - 0.012 - 0.02
        top = fr.bottom + 0.012
        if height > below:
            if height <= above or above > below:
                if height > above:
                    line *= (above - 0.022) / (height - 0.022)
                    height = above
                top = fr.top - 0.012 - height
            else:
                line *= (below - 0.022) / (height - 0.022)
                height = below
        left = max(fr.left, card.box.left - 0.014)
        return ScreenItem(source=" ".join([card.title, *card.sentences]), translation="\n".join(lines),
                          box=TextBox(left, top, left + width, top + height), line_height=line, card=True)

    def _message(self, card: Reading, frame: np.ndarray | None = None) -> None:
        call = mesaj.call(card)
        if call is not None:
            self.message_seen = self.now()
            name, status = call
            key = "arama:" + name + status
            if key == self.message_key:
                return
            self.message_key, self.message_pending = key, ""
            tr = CALL_STATUS.get(status.lower().strip(), status) if status else ""
            self.message_items = [self._call_item(name, tr, [ln.box for ln in card.lines if ln.box])] if tr else []
            self._emit()
            return
        if mesaj.is_list(card) or not mesaj.is_card(card):
            return
        self.message_seen = self.now()
        name, body = mesaj.parts(card)
        key = normalize(body)
        if not key or key == self.message_key:
            return
        if key != self.message_pending:
            self.message_pending = key
            return
        self.message_key = key
        tr = without_icons(self.lookup(body) or self.translate(body, "mesaj", []) or "").strip()
        if not tr:
            return
        boxes = [ln.box for ln in card.lines if ln.box]
        item = None
        if frame is not None:
            try:
                item = self._message_card(name, body, tr, boxes, frame)
            except Exception:  # noqa: BLE001
                log.debug("mesaj kartı kopyası çizilemedi", exc_info=True)
        self.message_items = [item or self._message_item(name, body, tr, boxes)]
        log.info("mesaj: %s: %s → %s", name, body[:40], tr[:40])
        self._emit()

    @staticmethod
    def _message_card(name: str, body: str, tr: str, boxes: list[TextBox], frame: np.ndarray) -> ScreenItem | None:
        """Mesaj kartının Türkçe kopyası, kartın hemen üstünde: oyunun kartıyla aynı zemin rengi, solda gönderenin
        resmi (kartın kendisinden kesilir), kalın ad, altında Türkçe mesaj. Kartın zemini tek renk değilse None
        (sade yazıya dönülür)."""
        from . import simge
        if len(boxes) < 2:
            return None
        h, w = frame.shape[:2]
        name_box, body_boxes = boxes[0], boxes[1:]
        left = min(b.left for b in body_boxes)
        right = max(b.right for b in body_boxes)
        top, bottom = min(b.top for b in body_boxes), max(b.bottom for b in body_boxes)
        px = frame[int(top * h):max(int(top * h) + 1, int(bottom * h)), int(left * w):max(int(left * w) + 1, int(right * w)), :3]
        px = px.reshape(-1, 3).astype(np.float32)
        if len(px) < 50:
            return None
        lum = px @ np.array([0.114, 0.587, 0.299], np.float32)
        light = float(np.median(lum)) >= 110                # açık kart (koyu yazı) ya da koyu kart (açık yazı)
        ground = px[lum >= np.percentile(lum, 55)] if light else px[lum <= np.percentile(lum, 45)]
        if len(ground) < 30 or float(ground.std(axis=0).mean()) > 22:
            return None
        b_, g_, r_ = (int(round(v)) for v in np.median(ground, axis=0))
        fill = f"#{r_:02x}{g_:02x}{b_:02x}"
        ink = "#1c1c1e" if (r_ * 299 + g_ * 587 + b_ * 114) / 1000 >= 140 else "#ffffff"
        # Gönderenin resmi adın solunda (sol kenarı mesajın sol kenarıyla hizalı): kart zemininden farklı piksellerin
        # sıkı kutusu kesilir
        nh = max(0.01, name_box.bottom - name_box.top)
        icons, av_left = None, left
        sx0, sx1 = int(max(0.0, left - nh * 0.3) * w), int(max(0.0, name_box.left - nh * 0.12) * w)
        sy0, sy1 = int(max(0.0, name_box.top - nh * 0.7) * h), int(min(1.0, name_box.bottom + nh * 0.7) * h)
        if sx1 - sx0 > 6 and sy1 - sy0 > 6:
            area = frame[sy0:sy1, sx0:sx1, :3].astype(np.float32)
            diff = np.abs(area - np.array([b_, g_, r_], np.float32)).mean(axis=2) > 40
            ys, xs = np.nonzero(diff)
            if len(xs) > 0.08 * diff.size:
                bx0, bx1 = sx0 + int(np.percentile(xs, 1)), sx0 + int(np.percentile(xs, 99)) + 1
                by0, by1 = sy0 + int(np.percentile(ys, 1)), sy0 + int(np.percentile(ys, 99)) + 1
                if bx1 - bx0 >= nh * h * 0.6 and by1 - by0 >= nh * h * 0.6:
                    url = simge.crop_url(frame[..., :3], (bx0, by0, bx1, by1), nh * h * 0.4, height=56)
                    if url:
                        icons, av_left = [url], min(left, bx0 / w)
        line = min(max(b.height for b in body_boxes), 0.034)
        card_left = av_left
        width = max(right, name_box.right) - card_left
        pad = line * 0.55
        # Türkçenin kaç satır tutacağı: harf genişliği yazı boyunun ~yarısı (yazı satır yüksekliğinin 0,9'u)
        per_line = max(12, int((width - pad) * w / (line * h * 0.9 * 0.5)))
        rows, cur = 0, 0
        for word in tr.split():
            if cur and cur + 1 + len(word) > per_line:
                rows, cur = rows + 1, len(word)
            else:
                cur = cur + (1 if cur else 0) + len(word)
        rows += 1 if cur else 0
        height = line * 1.25 + line * 1.08 * max(1, rows) + 2 * pad
        card_top = name_box.top - nh * 0.7
        it_top = card_top - height - 0.012
        if it_top < 0.0:                                    # üstte yer yoksa kartın altına
            it_top = min(1.0 - height, bottom + 0.02)
        head = ("\ue000 " if icons else "") + name
        return ScreenItem(source=body, translation=head + "\n" + tr,
                          box=TextBox(card_left - pad, it_top, min(1.0, card_left + width + pad), it_top + height),
                          line_height=line, fill=fill, ink=ink, alpha=0.95, side=True, icons=icons, head=True)

    @staticmethod
    def _message_item(name: str, body: str, tr: str, boxes: list[TextBox]) -> ScreenItem:
        left = min((b.left for b in boxes), default=0.5)
        right = max((b.right for b in boxes), default=0.9)
        top = min((b.top for b in boxes), default=0.7)
        line = min(boxes[1].height if len(boxes) > 1 else 0.03, 0.032) * 0.8
        wrapped = wrap(tr, max(0.2, right - left), line)
        height = line * (len(wrapped) + 1) * 1.3
        it_top = max(0.0, top - height - 0.02)
        return ScreenItem(source=body, translation="\n".join([name, *wrapped]),
                          box=TextBox(left, it_top, max(right, left + 0.2), it_top + height), line_height=line, plain=True)

    @staticmethod
    def _call_item(name: str, status: str, boxes: list[TextBox]) -> ScreenItem:
        left = min((b.left for b in boxes), default=0.1)
        right = max((b.right for b in boxes), default=0.4)
        top = min((b.top for b in boxes), default=0.8)
        line = min(boxes[0].height if boxes else 0.03, 0.032) * 0.8
        height = line * 1.3
        it_top = max(0.0, top - height - 0.035)
        return ScreenItem(source=name, translation=f"{name} {status}",
                          box=TextBox(left, it_top, max(right, left + 0.2), it_top + height), line_height=line,
                          plain=True, italic=True)
