"""Dolunay düzeni (2026-12-02): Pazartesi gündem (fuar takvimi), Perşembe tavsiye, kalite kapısı."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
import yaml

import aciklama
import gundem
from aciklama import AciklamaHatasi, PUAN_SEMA, aciklama_yaz, gun_turu
from conftest import KOK

METIN = ("Ocak'taki fuarlar için brifler bu hafta gelmeye başlar.\n\n"
         "Yoğun dönemde tasarımcı yetişmezse sunum gecikir.\n\n"
         "Şimdiden bir dış tasarım ortağı belirleyin, sunuma 3D animasyon videosunu da ekleyin.\n\n"
         "Bu hafta elinizdeki brifleri fuar tarihine göre sıralayın.")

SAYFA = """
<li class="" startdate="06.01.2027" enddate="09.01.2027" data-year="2027" data-faircenter="istanbul">
 <div class="info"><h5 data-pdf-name="ICFE International Carpet and Flooring Expo">ICFE</h5>
 <span><img src="Assets/img/icons/calendar-icon.svg">06.01.2027 / 09.01.2027</span>
 <span><img class="js-convert-svg" src="Assets/img/icons/pin-icon.svg">İstanbul Fuar Merkezi</span></div></li>
<li class="" startdate="19.01.2027" enddate="23.01.2027" data-year="2027" data-faircenter="istanbul">
 <h5 data-pdf-name="IIFF2027 &#8211; Uluslararası İstanbul Mobilya Fuarı">x</h5>
 <span><img src="Assets/img/icons/pin-icon.svg">Tüyap Fuar ve Kongre Merkezi</span></li>
<li class="" startdate="06.04.2027" enddate="08.04.2027" data-year="2027" data-faircenter="dubai">
 <h5 data-pdf-name="Dubai WoodShow">x</h5><span><img src="Assets/img/icons/pin-icon.svg">DWTC</span></li>
<li class="" startdate="02.12.2026" enddate="05.12.2026" data-year="2026" data-faircenter="istanbul">
 <h5 data-pdf-name="Plast Eurasia İstanbul">x</h5><span><img src="Assets/img/icons/pin-icon.svg">Tüyap</span></li>
"""


def _ayar():
    return yaml.safe_load((KOK / "config.yaml").read_text(encoding="utf-8"))


def _sahte(monkeypatch, puanlar, metinler=None, notu="GÜNDEM: ICFE 06.01.2027"):
    """Claude çağrısını taklit eder: puanlama çağrısına sıradaki puanı, yazıma sıradaki metni verir."""
    cagrilar = []
    puanlar = list(puanlar)
    metinler = list(metinler or [METIN, METIN + "\n\nKısa ve net."])

    def cagir(model, sistem, gorseller, kullanici_metni, sema=None):
        cagrilar.append({"puan": sema is PUAN_SEMA, "metin": kullanici_metni, "sistem": sistem})
        if sema is PUAN_SEMA:
            p = puanlar.pop(0)
            if p is None:
                raise AciklamaHatasi("çöktü")
            return {"puan": p, "gerekce": "kanca zayıf"}
        return {"aciklama": metinler.pop(0) if len(metinler) > 1 else metinler[0],
                "proje_etiketleri": ["#ahşapstand"]}

    monkeypatch.setattr(aciklama, "_abonelik_cagir", cagir)
    monkeypatch.setattr(gundem, "gundem_notu", lambda gun, ileri=60, sayfa=None: notu)
    return cagrilar


PAZARTESI = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)
PERSEMBE = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)


def test_pazartesi_gundem_persembe_tavsiye():
    ayar = _ayar()
    assert gun_turu(PAZARTESI, ayar) == "gundem"
    assert gun_turu(PERSEMBE, ayar) == "ders"


def test_fuar_takvimi_ayiklanir_yalniz_turkiye_ve_yaklasanlar():
    fuarlar = gundem.yaklasan_fuarlar(date(2026, 12, 7), 60, sayfa=SAYFA)
    assert [f["ad"] for f in fuarlar] == [
        "ICFE International Carpet and Flooring Expo",
        "IIFF2027 – Uluslararası İstanbul Mobilya Fuarı"]
    notu = gundem.gundem_notu(date(2026, 12, 7), 60, sayfa=SAYFA)
    assert "06.01.2027 - 09.01.2027, İstanbul Fuar Merkezi" in notu and "Dubai" not in notu


def test_takvim_okunamazsa_bos_not():
    assert gundem.gundem_notu(date(2026, 12, 7), 60, sayfa="<html></html>") == ""


def test_gundem_notu_yaziciya_ve_puanlayiciya_gider(monkeypatch):
    cagrilar = _sahte(monkeypatch, [8])
    s = aciklama_yaz([], None, [], [], _ayar(), zaman=PAZARTESI)
    yazim = [c for c in cagrilar if not c["puan"]][0]
    puanlama = [c for c in cagrilar if c["puan"]][0]
    assert "GÜNDEM NOTU" in yazim["metin"] and "ICFE" in puanlama["sistem"]
    assert s["tur"] == "gundem" and s["puan"] == 8 and s["kaynaklar"] == [gundem.KAYNAK]


def test_takvim_yoksa_pazartesi_tavsiyeye_doner(monkeypatch):
    _sahte(monkeypatch, [8], notu="")
    s = aciklama_yaz([], None, [], [], _ayar(), zaman=PAZARTESI)
    assert s["tur"] == "ders" and s["kaynaklar"] == []


def test_esik_alti_bir_kez_yeniden_yazilir_iyisi_kalir(monkeypatch):
    _sahte(monkeypatch, [5, 8])
    s = aciklama_yaz([], None, [], [], _ayar(), zaman=PERSEMBE)
    assert s["puan"] == 8 and s["aciklama"].endswith("Kısa ve net.")


def test_iki_deneme_de_zayifsa_gonderi_hazirlanmaz(monkeypatch):
    _sahte(monkeypatch, [4, 3])
    with pytest.raises(AciklamaHatasi, match="kalite"):
        aciklama_yaz([], None, [], [], _ayar(), zaman=PERSEMBE)


def test_puanlayici_cokerse_gonderi_durmaz(monkeypatch):
    _sahte(monkeypatch, [None])
    s = aciklama_yaz([], None, [], [], _ayar(), zaman=PERSEMBE)
    assert s["puan"] is None and "animasyon" in s["aciklama"]
