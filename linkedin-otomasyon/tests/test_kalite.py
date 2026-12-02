"""Kalite kapısı (Dolunay'ın sisteminden, 2026-12-02) ve Hormozi gün düzeni."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
import yaml

import aciklama
from aciklama import AciklamaHatasi, PUAN_SEMA, TURLER, aciklama_yaz, gun_turu
from conftest import KOK

METIN = ("Revizyon turunu kısaltmanın yolu brifte saklı.\n\n"
         "Ölçü, ürün listesi ve bütçe eksikse ilk tasarım hep tahmine dayanır.\n\n"
         "Sunuma 3D animasyon videosunu da ekleyin, müşteri standı fuardan önce gezsin.\n\n"
         "Yarın ilk brifte bu üç bilgiyi baştan isteyin.")


def _ayar():
    return yaml.safe_load((KOK / "config.yaml").read_text(encoding="utf-8"))


def _sahte(monkeypatch, puanlar, metinler=None):
    """Claude çağrısını taklit eder: puanlama çağrısına sıradaki puanı, yazıma sıradaki metni verir."""
    puanlar = list(puanlar)
    metinler = list(metinler or [METIN, METIN + "\n\nKısa ve net."])

    def cagir(model, sistem, gorseller, kullanici_metni, sema=None):
        if sema is PUAN_SEMA:
            p = puanlar.pop(0)
            if p is None:
                raise AciklamaHatasi("çöktü")
            return {"puan": p, "gerekce": "kanca zayıf"}
        return {"aciklama": metinler.pop(0) if len(metinler) > 1 else metinler[0],
                "proje_etiketleri": ["#ahşapstand"]}

    monkeypatch.setattr(aciklama, "_abonelik_cagir", cagir)


PAZARTESI = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)
PERSEMBE = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)


def test_hormozi_gun_duzeni():
    ayar = _ayar()
    assert gun_turu(PAZARTESI, ayar) == "ders"
    assert gun_turu(PERSEMBE, ayar) == "karar"
    assert "gundem" not in TURLER


def test_esik_ustu_ilk_metin_kalir(monkeypatch):
    _sahte(monkeypatch, [8])
    s = aciklama_yaz([], None, [], [], _ayar(), zaman=PAZARTESI)
    assert s["puan"] == 8 and s["aciklama"] == METIN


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
