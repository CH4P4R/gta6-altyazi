# SPDX-License-Identifier: AGPL-3.0-only
"""Ekranın ortasındaki büyük başlıklar: "WASTED", "BUSTED", "MISSION PASSED", görev adı ve altındaki küçük satır.

Bunlar altyazı alanında değil, ekranın ortasında, büyük harflerle ve birkaç saniye görünür. Burada okunan satırlar
arasından başlık bulunur (`find`): ortada, büyük, kısa. Bilinen başlıklar sözlükten gelir (`fixed`); Türkçe, başlığın
yerinde, oyunun yazısının renginde çizilir (`ink`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from .metin import Reading, TextLine

# Bilinen büyük başlıklar (küçük harf anahtar) → Türkçe (büyük harf).
TITLE_TERMS: dict[str, str] = {
    "wasted": "ÖLDÜN",
    "busted": "YAKALANDIN",
    "you died": "ÖLDÜN",
    "arrested": "TUTUKLANDIN",
    "mission passed": "GÖREV BAŞARILI",
    "mission failed": "GÖREV BAŞARISIZ",
    "mission complete": "GÖREV TAMAMLANDI",
    "mission completed": "GÖREV TAMAMLANDI",
    "mission over": "GÖREV BİTTİ",
    "objective complete": "HEDEF TAMAMLANDI",
    "objective failed": "HEDEF BAŞARISIZ",
    "new objective": "YENİ HEDEF",
    "chapter complete": "BÖLÜM TAMAMLANDI",
    "heist complete": "SOYGUN TAMAMLANDI",
    "heist failed": "SOYGUN BAŞARISIZ",
    "job complete": "İŞ TAMAMLANDI",
    "job failed": "İŞ BAŞARISIZ",
    "checkpoint": "KONTROL NOKTASI",
    "checkpoint reached": "KONTROL NOKTASINA ULAŞILDI",
    "passed": "BAŞARILI",
    "failed": "BAŞARISIZ",
    "completed": "TAMAMLANDI",
    "complete": "TAMAMLANDI",
    "game saved": "OYUN KAYDEDİLDİ",
    "loading": "YÜKLENİYOR",
    "paused": "DURAKLATILDI",
    "new record": "YENİ REKOR",
    "personal best": "KİŞİSEL REKOR",
    "rank up": "RÜTBE ATLADIN",
    "level up": "SEVİYE ATLADIN",
    "out of time": "SÜRE DOLDU",
    "time's up": "SÜRE DOLDU",
    "times up": "SÜRE DOLDU",
}

MAIN_HEIGHT = 0.042           # büyük başlığın en az satır yüksekliği (ekran yüksekliğine oran)
SUB_HEIGHT = 0.02             # altındaki/üstündeki küçük satır
CENTER = 0.12                 # satırın ortası ekranın ortasına bu kadar yakın


@dataclass
class Title:
    lines: list[TextLine]
    main: int                  # büyük satırın sırası

    @property
    def key(self) -> str:
        return " | ".join(" ".join(ln.text.lower().split()) for ln in self.lines)


def _key(text: str) -> str:
    return " ".join("".join(c if c.isalnum() or c == "'" else " " for c in text.lower()).split())


def fixed(text: str) -> Optional[str]:
    """Bilinen başlığın Türkçesi ("WASTED" → "ÖLDÜN")."""
    return TITLE_TERMS.get(_key(text))


def _letters(text: str) -> int:
    return sum(1 for c in text if c.isalpha())


def _centered(ln: TextLine, slack: float = CENTER) -> bool:
    b = ln.box
    return b is not None and abs((b.left + b.right) / 2 - 0.5) <= slack


def find(reading: Reading) -> Optional[Title]:
    """Okunan satırlar içinden ortadaki büyük başlık ve ona yapışık küçük satırlar; yoksa None. PS5'in kendi Türkçe
    yazısı, uzun cümleler ve sayılardan oluşan satırlar başlık sayılmaz."""
    lines = [ln for ln in reading.lines if ln.box is not None and _letters(ln.text) >= 3
             and not any(c in "ğışĞİŞ" for c in ln.text)]
    mains = [ln for ln in lines if (ln.box.bottom - ln.box.top) >= MAIN_HEIGHT and _centered(ln)
             and len(ln.text.split()) <= 5 and not ln.text.rstrip().endswith((".", ",", "?"))
             and _letters(ln.text) >= sum(1 for c in ln.text if c.isdigit())]
    if not mains:
        return None
    main = max(mains, key=lambda ln: ln.box.bottom - ln.box.top)
    h = main.box.bottom - main.box.top
    group = [main]
    for ln in lines:
        if ln is main or not _centered(ln, CENTER + 0.04):
            continue
        lh = ln.box.bottom - ln.box.top
        near = min(abs(ln.box.top - main.box.bottom), abs(main.box.top - ln.box.bottom)) <= max(0.05, h * 1.2)
        if lh >= SUB_HEIGHT and near and len(ln.text.split()) <= 8:
            group.append(ln)
    group.sort(key=lambda ln: ln.box.top)
    return Title(group, group.index(main))


def ink(frame: np.ndarray, box, fill: tuple[int, int, int]) -> Optional[str]:  # noqa: ANN001
    """Başlığın yazı rengi ("#d02020" kırmızı WASTED): kutudaki zeminden en uzak piksellerin ortancası. Zeminle
    arasında yeterli fark yoksa None."""
    h, w = frame.shape[:2]
    x0, y0 = int(max(0.0, box.left) * w), int(max(0.0, box.top) * h)
    x1, y1 = int(min(1.0, box.right) * w), int(min(1.0, box.bottom) * h)
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    px = frame[y0:y1, x0:x1, :3].reshape(-1, 3).astype(np.float32)[:, ::-1]      # BGR → RGB
    d = np.abs(px - np.array(fill, np.float32)).mean(axis=1)
    far = px[d >= np.percentile(d, 85)]
    if not len(far) or float(np.percentile(d, 85)) < 70:
        return None
    r, g, b = (int(round(v)) for v in np.median(far, axis=0))
    return f"#{r:02x}{g:02x}{b:02x}"
