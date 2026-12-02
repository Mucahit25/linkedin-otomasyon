"""Pazartesi "gündem" gönderisi için yaklaşan fuarlar (Dolunay'ın X ve LinkedIn Yazarı'ndaki
araştırma adımının karşılığı, 2026-12-02).

Kaynak: Tüyap'ın herkese açık fuar takvimi (Tüyap ve diğer organizatörlerin İstanbul fuarları).
Ücretsiz, hesap ve anahtar gerektirmez. Sayfa okunamazsa boş liste döner; çağıran o gün
gündem yerine tavsiye türüne geçer (gönderi durmaz).
"""
from __future__ import annotations

import html
import re
from datetime import date, datetime, timedelta

import requests

KAYNAK = "https://www.tuyap.com.tr/fuar-takvimi"

_LI = re.compile(r'<li[^>]*\bstartdate="(\d{2}\.\d{2}\.\d{4})"[^>]*\benddate="(\d{2}\.\d{2}\.\d{4})"'
                 r'([^>]*)>(.*?)</li>', re.S)
_AD = re.compile(r'data-pdf-name="([^"]+)"')
_YER = re.compile(r'pin-icon\.svg">\s*([^<]+)<')
_MERKEZ = re.compile(r'data-faircenter="([^"]*)"')
_TURKIYE = {"istanbul", "konya", "adana", "bursa", "denizli", "diyarbakir", "eskisehir", "izmir", "ankara"}


def _tarih(metin: str) -> date:
    return datetime.strptime(metin, "%d.%m.%Y").date()


def fuarlari_ayikla(sayfa: str) -> list[dict]:
    fuarlar = []
    for bas, bit, nitelik, govde in _LI.findall(sayfa):
        ad = _AD.search(govde)
        if not ad:
            continue
        yer = _YER.search(govde)
        merkez = _MERKEZ.search(nitelik)
        fuarlar.append({
            "ad": html.unescape(ad.group(1)).strip(),
            "baslangic": _tarih(bas),
            "bitis": _tarih(bit),
            "yer": html.unescape(yer.group(1)).strip() if yer else "",
            "sehir": (merkez.group(1) if merkez else "").strip().lower(),
        })
    return fuarlar


def yaklasan_fuarlar(gun: date, ileri_gun: int = 60, sayfa: str | None = None,
                     zaman_asimi: int = 20) -> list[dict]:
    """`gun`den sonraki `ileri_gun` içinde Türkiye'de başlayan fuarlar, tarihe göre sıralı."""
    if sayfa is None:
        try:
            yanit = requests.get(KAYNAK, headers={"User-Agent": "Mozilla/5.0"}, timeout=zaman_asimi)
            yanit.raise_for_status()
            yanit.encoding = "utf-8"
            sayfa = yanit.text
        except requests.RequestException:
            return []
    son = gun + timedelta(days=ileri_gun)
    secilen = [f for f in fuarlari_ayikla(sayfa)
               if gun <= f["baslangic"] <= son and f["sehir"] in _TURKIYE]
    tekil = {(f["ad"], f["baslangic"]): f for f in secilen}
    return sorted(tekil.values(), key=lambda f: f["baslangic"])


def gundem_notu(gun: date, ileri_gun: int = 60, sayfa: str | None = None) -> str:
    """Claude'a verilecek gündem notu; fuar bulunamazsa boş metin."""
    fuarlar = yaklasan_fuarlar(gun, ileri_gun, sayfa)[:12]
    if not fuarlar:
        return ""
    satirlar = [f"- {f['ad']}: {f['baslangic']:%d.%m.%Y} - {f['bitis']:%d.%m.%Y}, {f['yer']}"
                for f in fuarlar]
    return (f"Gündem notu (kaynak: {KAYNAK}, okunma tarihi {date.today():%d.%m.%Y}).\n"
            f"Önümüzdeki {ileri_gun} günde Türkiye'de açılacak fuarlar:\n" + "\n".join(satirlar))
