"""Paket aynası: GameTranslator'ın BOM'lu düz sözlük paketi uygulamanın biçimine çevrilir."""

import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import paket_aynasi  # noqa: E402

from altyazi.packs import key, load  # noqa: E402


def test_flat_bom_pack_is_converted(tmp_path):
    flat = {"Press any button to continue": "Devam etmek için herhangi bir tuşa basın", "Empty": " "}
    raw = b"\xef\xbb\xbf" + json.dumps(flat, ensure_ascii=False).encode("utf-8")
    gz = paket_aynasi.without_bom(gzip.compress(raw), "final-fantasy-vii-rebirth")
    assert paket_aynasi.entries_of(gz) == ("Final Fantasy VII Rebirth", 1)
    path = tmp_path / "final-fantasy-vii-rebirth.json.gz"
    path.write_bytes(gz)
    pack = load(path)
    assert pack.entries[key("Press any button to continue")] == "Devam etmek için herhangi bir tuşa basın"


def test_normal_pack_untouched():
    d = {"title": "X", "entries": {"0123456789abcdef": "Merhaba"}}
    gz = gzip.compress(json.dumps(d).encode("utf-8"))
    assert paket_aynasi.without_bom(gz, "x") == gz


def test_merge_prefers_first_pack():
    gt = {"title": "Grand Theft Auto VI", "entries": {"aaaaaaaaaaaaaaaa": "GT", "bbbbbbbbbbbbbbbb": "GT2"}}
    cs = {"title": "GTA 6", "version": 7, "entries": {"aaaaaaaaaaaaaaaa": "CS", "cccccccccccccccc": "CS3"},
          "segments": {"dddddddddddddddd": "parça"}}
    gz = paket_aynasi.merged(gzip.compress(json.dumps(gt).encode()), gzip.compress(json.dumps(cs).encode()))
    d = json.loads(gzip.decompress(gz))
    assert d["entries"] == {"aaaaaaaaaaaaaaaa": "GT", "bbbbbbbbbbbbbbbb": "GT2", "cccccccccccccccc": "CS3"}
    assert d["segments"] == {"dddddddddddddddd": "parça"} and d["title"] == "Grand Theft Auto VI"
    assert paket_aynasi.entries_of(gz) == ("Grand Theft Auto VI", 4)


def test_bad_turkish_lines_are_removed():
    assert paket_aynasi.bad_turkish("Get in the car, we have to go now")
    assert paket_aynasi.bad_turkish("Gel buraya hemen. Gel buraya hemen.")
    assert not paket_aynasi.bad_turkish("Arabaya bin, hemen gitmemiz gerek.")
    assert not paket_aynasi.bad_turkish("Okay.")
    d = {"title": "GTA", "entries": {"aaaaaaaaaaaaaaaa": "Arabaya bin.", "bbbbbbbbbbbbbbbb": "What are you doing with this"}}
    gz, n = paket_aynasi.cleaned(gzip.compress(json.dumps(d).encode()))
    assert n == 1 and list(json.loads(gzip.decompress(gz))["entries"]) == ["aaaaaaaaaaaaaaaa"]


def test_failed_source_keeps_previous_packs_but_not_couchsubs(tmp_path, monkeypatch):
    prev = {"packs": [{"id": "gta-6", "title": "Grand Theft Auto VI", "entries": 9, "source": "GameTranslator"},
                      {"id": "pool-gta-6", "title": "ek", "entries": 3, "source": "CouchSubs"}]}

    def fake_get(url, tries=3):
        if url == paket_aynasi.OWN_INDEX:
            return json.dumps(prev).encode()
        assert "couchsubs" not in url, "CouchSubs'a istek gitmez"
        raise OSError("yanıt yok")

    monkeypatch.setattr(paket_aynasi, "get", fake_get)
    assert paket_aynasi.main(tmp_path) == 0
    ids = [p["id"] for p in json.loads((tmp_path / "index.json").read_text())["packs"]]
    assert ids == ["gta-6"]
