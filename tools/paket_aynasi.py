"""Hazır çeviri paketlerini kendi GitHub sürümümüze ('paketler') toplar.

    python tools/paket_aynasi.py ÇIKTI_KLASÖRÜ

Kaynaklar: CouchSubs'ın paket sunucusu (GTA 6 dahil; https://github.com/yorulmazsinan/couchsubs, AGPL-3.0) ve
GameTranslator'ın paket deposu (https://gitlab.com/sefflex/GameTranslator). Her paket indirilir, doğrulanır,
.json.gz olarak yazılır ve index.json üretilir. GitHub Actions (paketler.yml) bunu her gün çalıştırıp sürüme yükler.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

COUCHSUBS = "https://couchsubs-packs.enmera.workers.dev/v1/packs"
GAMETRANSLATOR = "https://gitlab.com/sefflex/GameTranslator/-/raw/main/yamalar/"     # eski yer (yedek)
# GameTranslator 1.8.50'den (23 Kas 2026) beri paketler kendi sunucusunda: GET /v1/packs, GET /v1/packs/{id} (gzip)
GT_SERVER = "https://gametranslator-packs.gametranslator-pool.workers.dev/v1/packs"
GT_PACKS = ["gta-v", "red-dead-redemption-2", "mafia-the-old-country", "watch-dogs", "call-of-duty-modern-warfare-2019",
            "assassins-creed-shadows", "elden-ring", "death-stranding-2", "final-fantasy-vii-rebirth",
            "final-fantasy-vii-remake", "marvels-spider-man-2", "death-stranding-directors-cut"]


def get(url: str, tries: int = 3) -> bytes:
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "gta6-altyazi-paketler"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except OSError as e:
            if i == tries - 1:
                raise
            print("  tekrar:", url, e)
            time.sleep(5 * (i + 1))
    raise RuntimeError(url)


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def without_bom(gz: bytes, pid: str = "") -> bytes:
    """Paketi uygulamanın biçimine getirir. Bazı GameTranslator paketleri (final-fantasy-vii-rebirth) UTF-8 BOM ile
    başlıyor ve düz {"İngilizce": "Türkçe"} sözlüğü; anahtarlar uygulamanın satır özetine (packs.key) çevrilir."""
    raw = gzip.decompress(gz)
    bom = raw[:3] == b"\xef\xbb\xbf"
    d = json.loads(raw.decode("utf-8-sig"))
    if isinstance(d, dict) and "entries" not in d and "segments" not in d and d \
            and all(isinstance(v, str) for v in d.values()):
        from altyazi.packs import key
        entries = {}
        for en, tr in d.items():
            k = key(en)
            if k and tr.strip():
                entries[k] = tr
        roman = {"ii", "iii", "iv", "vi", "vii", "viii", "ix", "xi", "xii", "xvi"}
        title = " ".join(w.upper() if w in roman else w.capitalize() for w in pid.split("-"))
        return gzip.compress(json.dumps({"id": pid, "title": title, "entries": entries}, ensure_ascii=False)
                             .encode("utf-8"), 9)
    return gzip.compress(raw[3:], 9) if bom else gz


def merged(first_gz: bytes, second_gz: bytes) -> bytes:
    """İki paketi birleştirir: aynı satırda ilk paketin Türkçesi kalır."""
    a = json.loads(gzip.decompress(first_gz).decode("utf-8-sig"))
    b = json.loads(gzip.decompress(second_gz).decode("utf-8-sig"))
    out = dict(b)
    out.update({k: v for k, v in a.items() if k not in ("entries", "segments")})
    for section in ("segments", "entries"):
        both = dict(b.get(section) or {})
        both.update(a.get(section) or {})
        if both:
            out[section] = both
    return gzip.compress(json.dumps(out, ensure_ascii=False).encode("utf-8"), 9)


_EN_WORDS = frozenset("the and you your with this that what are for have get don't i'm it's we they gonna was is "
                      "not just can will".split())
_TR_CHARS = frozenset("çğıöşüÇĞİÖŞÜ")


def bad_turkish(tr: str) -> bool:
    """Paketteki bozuk Türkçe: İngilizce kalmış ya da aynı cümle iki kez okunmuş (ör. "Gel buraya. Gel buraya.")."""
    words = tr.lower().split()
    if len(words) >= 5 and not (_TR_CHARS & set(tr)) and sum(w.strip(".,!?") in _EN_WORDS for w in words) * 3 >= len(words):
        return True
    n = len(words)
    return n >= 4 and n % 2 == 0 and words[: n // 2] == words[n // 2:]


def cleaned(gz: bytes) -> tuple[bytes, int]:
    """Paketten bozuk Türkçe satırları atar; (yeni paket, atılan satır sayısı)."""
    d = json.loads(gzip.decompress(gz).decode("utf-8-sig"))
    removed = 0
    for section in ("entries", "segments"):
        sec = d.get(section)
        if isinstance(sec, dict):
            bad = [k for k, v in sec.items() if isinstance(v, str) and bad_turkish(v)]
            for k in bad:
                del sec[k]
            removed += len(bad)
    if not removed:
        return gz, 0
    return gzip.compress(json.dumps(d, ensure_ascii=False).encode("utf-8"), 9), removed


def entries_of(gz: bytes) -> tuple[str, int]:
    d = json.loads(gzip.decompress(gz).decode("utf-8-sig"))
    n = len(d.get("entries") or {}) + len(d.get("segments") or {})
    return str(d.get("title") or ""), n


# 2 Aralık 2026'dan beri CouchSubs'ın paket sunucusu aynamıza HTTP 403 veriyor. Bunu "otomatik kopyalanmak
# istemiyoruz" diye kabul ediyoruz: sunucularına artık istek gönderilmez (engeli aşmaya çalışılmaz). Açıkça izin
# verirlerse PAKET_COUCHSUBS=1 ortam değişkeniyle yeniden açılır.
USE_COUCHSUBS = os.environ.get("PAKET_COUCHSUBS") == "1"
OWN_INDEX = "https://github.com/CH4P4R/gta6-altyazi/releases/download/paketler/index.json"


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    index: dict[str, dict] = {}
    # Önceki listemiz: bir kaynak bu sefer yanıt vermezse paket listeden düşmesin (dosyası sürüm sayfasında duruyor)
    try:
        previous = {p["id"]: p for p in json.loads(get(OWN_INDEX).decode("utf-8")).get("packs") or []}
    except Exception as e:  # noqa: BLE001
        print("Önceki paket listesi alınamadı:", e)
        previous = {}
    # 1) CouchSubs (yalnız açıkça izin verilirse; bkz. USE_COUCHSUBS)
    cat = []
    if USE_COUCHSUBS:
        try:
            cat = json.loads(get(COUCHSUBS).decode("utf-8")).get("packs") or []
        except Exception as e:  # noqa: BLE001
            print("CouchSubs listesi alınamadı:", e)
    for p in cat:
        pid = p.get("id", "")
        try:
            raw = get(f"{COUCHSUBS}/{pid}")
            if hashlib.sha256(raw).hexdigest() != str(p.get("sha256", "")).lower():
                print("  SHA tutmadı, atlandı:", pid)
                continue
            gz = raw if raw[:2] == b"\x1f\x8b" else gzip.compress(raw, 9)
            (out / f"{pid}.json.gz").write_bytes(gz)
            index[pid] = {"id": pid, "title": p.get("title") or pid, "entries": int(p.get("entries") or 0),
                          "version": p.get("version", 0), "auto": bool(p.get("auto")), "source": "CouchSubs",
                          "sha256": hashlib.sha256(gz).hexdigest(), "size": len(gz)}
            print("CouchSubs:", pid, index[pid]["entries"])
        except Exception as e:  # noqa: BLE001
            print("  indirilemedi:", pid, e)
    # 2) GameTranslator'ın kendi paket sunucusu (yalnız Türkçe paketler; CouchSubs'ta da olan oyun birleştirilir)
    try:
        gt = json.loads(get(GT_SERVER).decode("utf-8")).get("packs") or []
    except Exception as e:  # noqa: BLE001
        print("GameTranslator paket sunucusu listesi alınamadı:", e)
        gt = []
    for p in gt:
        pid = str(p.get("id", ""))
        if not pid or str(p.get("lang") or "tr").lower() != "tr":
            continue
        try:
            raw = get(f"{GT_SERVER}/{pid}")
            if p.get("sha256") and hashlib.sha256(raw).hexdigest() != str(p["sha256"]).lower():
                print("  SHA tutmadı, atlandı:", pid)
                continue
            gz = without_bom(raw if raw[:2] == b"\x1f\x8b" else gzip.compress(raw, 9), pid)
            title, n = entries_of(gz)
            if pid in index:
                # Aynı oyun CouchSubs'ta da var (GTA 6, GTA V, RDR2...): tek pakette birleşir; GameTranslator'ın satırı
                # önce gelir, onda olmayanlar CouchSubs'tan tamamlanır.
                cs_n = index[pid]["entries"]
                gz = merged(gz, (out / f"{pid}.json.gz").read_bytes())
                _, total = entries_of(gz)
                (out / f"{pid}.json.gz").write_bytes(gz)
                index[pid].update({"entries": total, "source": "GameTranslator + CouchSubs",
                                   "sha256": hashlib.sha256(gz).hexdigest(), "size": len(gz)})
                print(f"GameTranslator sunucusu: {pid} {n} (CouchSubs {cs_n}) -> birleşik {total}")
                continue
            (out / f"{pid}.json.gz").write_bytes(gz)
            index[pid] = {"id": pid, "title": p.get("title") or title or pid, "entries": int(p.get("entries") or n),
                          "version": p.get("version", 1), "auto": False, "source": "GameTranslator",
                          "sha256": hashlib.sha256(gz).hexdigest(), "size": len(gz)}
            print("GameTranslator sunucusu:", pid, index[pid]["entries"])
        except Exception as e:  # noqa: BLE001
            print("  indirilemedi:", pid, e)
    # 3) GameTranslator'ın eski deposu (sunucuda olmayanlar için yedek)
    for pid in GT_PACKS:
        if pid in index:
            continue
        try:
            raw = get(GAMETRANSLATOR + pid + ".json")
            gz = without_bom(gzip.compress(raw, 9), pid)
            title, n = entries_of(gz)
            (out / f"{pid}.json.gz").write_bytes(gz)
            index[pid] = {"id": pid, "title": title or pid, "entries": n, "version": 1, "auto": False,
                          "source": "GameTranslator", "sha256": hashlib.sha256(gz).hexdigest(), "size": len(gz)}
            print("GameTranslator:", pid, n)
        except Exception as e:  # noqa: BLE001
            print("  indirilemedi:", pid, e)
    # Bu sefer alınamayan GameTranslator paketleri önceki sürümleriyle listede kalır (CouchSubs'tan gelenler kalmaz)
    for pid, info in previous.items():
        if pid not in index and "CouchSubs" not in str(info.get("source", "")):
            index[pid] = info
            print("Önceki sürüm korundu:", pid)
    if not index:
        print("Hiç paket alınamadı")
        return 1
    # Bozuk Türkçe satırlar (İngilizce kalmış, iki kez okunmuş) bütün paketlerden atılır
    for pid, info in index.items():
        path = out / f"{pid}.json.gz"
        if not path.exists():
            continue                                   # önceki sürümden korunan paket: dosyası sürüm sayfasında
        gz, removed = cleaned(path.read_bytes())
        if removed:
            path.write_bytes(gz)
            info.update({"entries": entries_of(gz)[1], "sha256": hashlib.sha256(gz).hexdigest(), "size": len(gz)})
            print(f"Temizlik: {pid} {removed} bozuk satır atıldı")
    packs = sorted(index.values(), key=lambda p: (bool(p.get("auto")), str(p.get("title", ""))))
    (out / "index.json").write_text(json.dumps({"updated": int(time.time()), "packs": packs}, ensure_ascii=False,
                                               indent=1), encoding="utf-8")
    print(f"{len(packs)} paket hazır")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "paketler-cikti")))
