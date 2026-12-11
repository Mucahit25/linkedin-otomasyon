"""Kalite kapısı (Dolunay'ın sisteminden, 2026-12-02) ve Hormozi gün düzeni."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import anthropic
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

    def cagir(ayar, sistem, gorseller, kullanici_metni, sema=None, efor=None, istemci=None):
        if sema is PUAN_SEMA:
            p = puanlar.pop(0)
            if p is None:
                raise AciklamaHatasi("çöktü")
            return {"puan": p, "gerekce": "kanca zayıf"}
        return {"aciklama": metinler.pop(0) if len(metinler) > 1 else metinler[0],
                "proje_etiketleri": ["#ahşapstand"]}

    monkeypatch.setattr(aciklama, "_cagir", cagir)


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


# --- 2026-12-11: önce Claude API, olmazsa abonelik yedeği ---

class _SahteIstemci:
    """Claude API istemcisini taklit eder; giden isteği saklar."""

    def __init__(self, yanitlar):
        self.yanitlar = list(yanitlar)
        self.istekler = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.istekler.append(kw)
        y = self.yanitlar.pop(0)
        if isinstance(y, Exception):
            raise y
        return y


def _yanit(veri, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop,
                           content=[SimpleNamespace(type="text", text=json.dumps(veri, ensure_ascii=False))])


def test_api_istegi_dogru_kurulur():
    ayar = _ayar()["aciklama"]
    assert ayar["motor"] == "api" and ayar["model"] == "claude-opus-5-5"
    ist = _SahteIstemci([_yanit({"aciklama": METIN, "proje_etiketleri": []})])
    s = aciklama._cagir(ayar, "sistem", [], "metin", istemci=ist)
    assert s["aciklama"] == METIN
    kw = ist.istekler[0]
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert kw["betas"] == [aciklama.FALLBACK_BETA]
    assert kw["output_config"]["effort"] == "medium"
    assert kw["output_config"]["format"]["schema"] is aciklama.SEMA
    assert "temperature" not in kw and kw["messages"][-1]["role"] == "user"


def test_puanlama_dusuk_eforla_api_den(monkeypatch):
    ayar = _ayar()["aciklama"]
    ist = _SahteIstemci([_yanit({"puan": 8, "gerekce": "iyi"})])
    puan, _ = aciklama.kalite_puani(METIN, "karar", ayar, ist)
    assert puan == 8 and ist.istekler[0]["output_config"]["effort"] == "low"
    assert ist.istekler[0]["output_config"]["format"]["schema"] is PUAN_SEMA


def test_api_olmazsa_abonelik_yedegi(monkeypatch):
    ayar = _ayar()["aciklama"]
    ist = _SahteIstemci([anthropic.AnthropicError("kredi yok")])
    cagrilar = []

    def abonelik(model, sistem, gorseller, kullanici_metni, sema=None):
        cagrilar.append(model)
        return {"aciklama": METIN, "proje_etiketleri": []}

    monkeypatch.setattr(aciklama, "_abonelik_cagir", abonelik)
    assert aciklama._cagir(ayar, "s", [], "m", istemci=ist)["aciklama"] == METIN
    assert cagrilar == ["claude-opus-5-5"]


def test_yedek_kapaliysa_api_hatasi_yukari_cikar(monkeypatch):
    ayar = dict(_ayar()["aciklama"], yedek_abonelik=False)
    ist = _SahteIstemci([anthropic.AnthropicError("kredi yok")])
    monkeypatch.setattr(aciklama, "_abonelik_cagir", lambda *a, **k: pytest.fail("yedek çağrılmamalı"))
    with pytest.raises(aciklama.ApiHatasi):
        aciklama._cagir(ayar, "s", [], "m", istemci=ist)


def test_red_aboneligi_denemez(monkeypatch):
    ayar = _ayar()["aciklama"]
    ist = _SahteIstemci([SimpleNamespace(stop_reason="refusal", content=[])])
    monkeypatch.setattr(aciklama, "_abonelik_cagir", lambda *a, **k: pytest.fail("yedek çağrılmamalı"))
    with pytest.raises(AciklamaHatasi, match="reddetti"):
        aciklama._cagir(ayar, "s", [], "m", istemci=ist)


def test_abonelik_motoru_api_yi_hic_cagirmaz(monkeypatch):
    ayar = dict(_ayar()["aciklama"], motor="claude_abonelik")
    ist = _SahteIstemci([])
    monkeypatch.setattr(aciklama, "_abonelik_cagir",
                        lambda model, sistem, g, m, sema=None: {"aciklama": METIN, "proje_etiketleri": []})
    assert aciklama._cagir(ayar, "s", [], "m", istemci=ist)["aciklama"] == METIN
    assert ist.istekler == []
