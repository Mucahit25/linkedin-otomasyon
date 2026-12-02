"""Claude ile Türkçe LinkedIn paylaşım metni ve etiketleri yazar.

İki motor (config: aciklama.motor):
  claude_abonelik: Claude Pro/Max aboneliği, Claude Code komut satırı üzerinden (varsayılan)
  api:             Anthropic API anahtarı (ANTHROPIC_API_KEY), ayrı ücretli

Etiket düzeni (toplam config'teki etiket_sayisi, varsayılan 5):
  sabit etiketler (config) + Claude'un seçtiği 1-2 projeye özel etiket
  + kalan yerler havuzdan dönüşümlü (en uzun süredir kullanılmayan önce).
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import anthropic
from PIL import Image

FALLBACK_BETA = "server-side-fallback-2026-07-01"

SEMA = {
    "type": "object",
    "properties": {
        "aciklama": {"type": "string"},
        "proje_etiketleri": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["aciklama", "proje_etiketleri"],
    "additionalProperties": False,
}

# Kalite kapısı (Dolunay'ın reviewer'ı gibi, ölçüt Hormozi düzeni): ayrı bir çağrı metni 1-10 puanlar.
PUAN_SEMA = {
    "type": "object",
    "properties": {
        "puan": {"type": "integer"},
        "gerekce": {"type": "string"},
    },
    "required": ["puan", "gerekce"],
    "additionalProperties": False,
}

# Bayraklar ve birleşik emojiler dahil kabaca emoji yakalayıcı
_EMOJI = re.compile(
    "[\U0001F1E6-\U0001F1FF]{2}|[\U0001F300-\U0001FAFF☀-➿⬀-⯿]",
)


SAPKASIZ = str.maketrans("âîûÂÎÛ", "aiuAIU")  # kullanıcı şapkalı harf istemiyor


class AciklamaHatasi(Exception):
    """Açıklama üretilemedi veya kurallara uymadı."""


def tr_kucuk(metin: str) -> str:
    return metin.replace("I", "ı").replace("İ", "i").lower()


def _etiket_normal(e: str) -> str:
    e = e.strip().replace(" ", "")
    if not e.startswith("#"):
        e = "#" + e
    return tr_kucuk(e)


def _kucuk_kopya_b64(yol: Path, kenar: int = 1024) -> str:
    with Image.open(yol) as img:
        img = img.convert("RGB")
        img.thumbnail((kenar, kenar), Image.Resampling.LANCZOS)
        tampon = io.BytesIO()
        img.save(tampon, "JPEG", quality=85)
    return base64.standard_b64encode(tampon.getvalue()).decode("ascii")


# 2026-12-02 Hormozi düzeni (kullanıcı: "yazılar uzun, düzen yok"). Her hafta içi günün ayrı
# bir türü var (config: aciklama.gun_turleri). Metin okuyanın işini anlatır; render kanıttır.
GUNLER = ["pazartesi", "sali", "carsamba", "persembe", "cuma", "cumartesi", "pazar"]

TURLER = {
    # 2026-12-02 kullanıcı: "Dolunay gibi ilerleyelim". Dolunay'ın X ve LinkedIn Yazarı'ndan:
    # Pazartesi gündem araştırması (internetten), Perşembe pratik tavsiye, her metne kalite puanı.
    "gundem": {
        "ad": "GÜNDEM",
        "gundem": True,
        "tarif": (
            "Kullanıcı metnindeki GÜNDEM NOTU'nda önümüzdeki haftalarda Türkiye'de açılacak fuarlar var\n"
            "(resmi fuar takviminden). Bunlardan dekoratörlerin en çok stand işi alacağı bir ya da iki\n"
            "fuarı seç. Fuar adını ve tarihini yalnız nottaki gibi yaz; notta olmayan fuar, tarih,\n"
            "katılımcı sayısı ya da istatistik yazma. 'Bugünden X gün sonra', 'X hafta kaldı' gibi\n"
            "sayım yazma (metin önceden yazılıp sonra yayınlanır); yalnız tarihi yaz.\n"
            "Gündemi dekoratörün işine bağla: o fuarın brifleri ne zaman gelir, tasarım için kaç gün kalır,\n"
            "neye şimdiden hazırlanmalı.\n"
            "Yapı: kanca (fuar adı + tarih gibi tek somut bilgi) / 2-3 kısa satır: dekoratör için anlamı /\n"
            "son satır: bu hafta yapılacak tek şey. Render yalnız bağlamdır, tarif edilmez. Çağrı yazma.\n"
            "Metne link koyma."),
    },
    "ders": {
        "ad": "DERS",
        "tarif": (
            "Dekoratörün kendi müşterisine tasarımı satarken işine yarayacak TEK pratik ders ver.\n"
            "Konu örnekleri: sunumda hangi açıdan render gösterilir, revizyon turu nasıl kısalır,\n"
            "brifte hangi bilgi eksikse tasarım uzar, müşteri neye hızlı 'evet' der.\n"
            "Render bu dersin örneğidir, tarif edilmez.\n"
            "Yapı: kanca (ders ya da sık yapılan hata) / 2-3 kısa satır: neden ve renderdan tek kanıt /\n"
            "son satır: yarın uygulanacak tek cümle. Çağrı yazma."),
    },
    "karar": {
        "ad": "TEK KARAR",
        "tarif": (
            "Renderdaki TEK tasarım kararını seç ve yalnız onu anlat: neyi neden yaptık ve bu kararın\n"
            "dekoratörün müşterisine kazandırdığı şey. Malzeme listesi, mobilya sayımı, alanları tek tek\n"
            "gezmek yasak. Yapı: kanca / 2-3 kısa satır. Çağrı yazma."),
    },
    "soru": {
        "ad": "SORU",
        "max": 360,
        "tarif": (
            "Stand firmalarına cevaplaması kolay TEK soru sor. Soru onların günlük işinden olsun:\n"
            "müşteri itirazı, son dakika revizyonu, eksik brif, yoğun dönem, sunum günü.\n"
            "Render yalnız bağlam verir, tarif edilmez.\n"
            "Yapı: kanca / 1-2 kısa satır bağlam / son satır soru. Metin soru işaretiyle biter."),
    },
    "teklif": {
        "ad": "TEKLİF",
        "tarif": (
            "Haftanın tek açık teklifi. Kanca dekoratörün derdi olsun (aynı hafta birden çok brif,\n"
            "tasarımcı yetişmiyor, fuar kapıda). Sonra teklif tek cümlede: brifi gönderin, stand\n"
            "tasarımını 2-3 gün içinde teslim edelim, 3 revize dahil; ahşap ve Maxima. İstersen\n"
            "müşteriye sunulacak 3D animasyon videosunu da an. Render 'bunun gibi' kanıtıdır.\n"
            "Son satır kolay bir çağrı: mesaj atmaya ya da yoruma 'brif' yazmaya davet.\n"
            "Her hafta farklı cümle kur, önceki tekliflerin cümlelerini kopyalama."),
    },
}


def gun_turu(zaman, tum_ayar: dict) -> str:
    """Paylaşım gününe göre metin türü (bilinmiyorsa 'karar')."""
    if zaman is None:
        return "karar"
    from zoneinfo import ZoneInfo
    dilim = tum_ayar.get("paylasim", {}).get("saat_dilimi", "Europe/Istanbul")
    gun = GUNLER[zaman.astimezone(ZoneInfo(dilim)).weekday()]
    tur = tum_ayar["aciklama"].get("gun_turleri", {}).get(gun, "karar")
    return tur if tur in TURLER else "karar"


def _azami(ayar: dict, tur: str | None) -> int:
    return int(TURLER.get(tur or "", {}).get("max") or ayar["max_karakter"])


def _sistem_metni(ayar: dict, hesap: dict, tur: str = "karar") -> str:
    yasakli = ", ".join(ayar["yasakli_ifadeler"])
    marka = hesap.get("marka_adi") or ""
    marka_kurali = (f"Marka adı: {marka}." if marka
                    else "Açıklamada hiçbir marka veya tasarımcı adı kullanma.")
    t = TURLER[tur]
    return f"""Sen Concord Design'ın (iki kişilik fuar standı tasarım ekibi) LinkedIn paylaşım metnini yazıyorsun.
Hesap Mücahit Yaylacı'nın kişisel profili. Hizmet: {hesap['hizmet']}.

Okuyan kişi: Türkiye'deki stand üreticisi / dekoratör firmanın sahibi ya da proje müdürü.
Onun derdi: müşterisine tasarımı satmak, yoğun dönemde brifleri yetiştirmek, revizyonla
zaman kaybetmemek. Ona yoğun dönemde güvenebileceği hızlı bir dış tasarım ortağı olduğumuzu
gösteriyoruz.

ALTIN KURAL: Metin bizi değil, okuyanın işini anlatır. Render kanıttır, konu değildir.
Renderı baştan sona tarif etme. Kısa olan kazanır.

BUGÜNÜN TÜRÜ: {t['ad']}
{t['tarif']}

ANİMASYON (her metinde zorunlu, kullanıcı isteği 2026-12-02): tek kısa cümleyle, stand tasarımıyla
birlikte müşteriye sunulacak 3D animasyon videosunu da hazırladığımızı söyle. Hizmet olarak söyle;
bu render için animasyon yapıldığını iddia etme. Metnin akışına otursun, her seferinde farklı cümle kur.

Biçim (zorunlu):
- İlk satır kanca: tek cümle, en fazla {ayar.get('ilk_satir_max', 80)} karakter. Okuyanın derdi ya da
  keskin bir tespit. "Bu projede", "Bu tasarımda", "Yeni projemiz" ile başlama.
- Kancadan sonra boş satır. Sonra kısa satırlar: her satır tek fikir, en fazla 2 kısa cümle,
  aralarında boş satır.
- Metin en az {ayar.get('min_karakter', 0)}, en fazla {_azami(ayar, tur)} karakter (etiketler hariç).
- Emoji en fazla {ayar.get('emoji_max', 0)}. Madde işareti yok. Açıklamanın içine hashtag (#) yazma.
- Dil: Türkçe, "biz" diliyle (ekip iki kişi). Ton: {ayar['ton']}.
  Reklam dili, büyük harfle bağırma, klişe yok.

İçerik sınırları:
- Üretim, montaj ve kurulum konusuna hiç girme: ne yaptığımızı ne de yapmadığımızı söyle.
- Fiyat, ödeme ve garanti yazma.
- {marka_kurali}
- Bilgi notunda yazmayan firma, fuar, şehir, m², süre, müşteri tepkisi ya da rakam uydurma.
  Not yoksa yalnız görselde görüneni kullan. Renderdaki firma logosunu/adını notta yoksa yazma.
- Sektörü yalnız bilgi notunda yazıyorsa ya da renderdan kesin anlaşılıyorsa yaz; emin değilsen
  sektörden hiç söz etme ve sektör etiketi seçme.
- Rakip veya marka kötüleme yok.
- Şu ifadeleri hiçbir biçimde kullanma: {yasakli}.

Tekrar yasağı: önceki gönderilerin kancalarını, cümle kalıplarını ve konularını tekrarlama.
Önceki gönderilerin bir kısmı eski düzende ve uzun: uzunluklarını ve yapılarını örnek alma.

proje_etiketleri: Bu projeye özel 1 veya 2 hashtag. İnsanların gerçekten arattığı etiketler olsun:
stand tipi (öneriler: {', '.join(ayar.get('proje_etiket_onerileri', []))}; sadece görsele veya
bilgi notuna gerçekten uyuyorsa; stand tipini zemin ya da mobilyaya göre değil, taşıyıcı yapıya
(duvarlar, çerçeve, kolonlar) göre seç: ahşap zeminli alüminyum çerçeveli stand #ahşapstand değildir),
bilgi notunda varsa fuar adı veya şehir (örn. #wineurasia, #istanbul),
ya da sektör (örn. #makinefuarı). Renk, duygu ya da uydurma betimleme etiketi (#mavivurgu, #koyutasarım gibi) yazma.
Emin değilsen tek etiket yaz. Boşluksuz, # ile başlayan, küçük harf.
Şunları seçme (zaten ekleniyor): {', '.join(ayar['sabit_etiketler'] + ayar['etiket_havuzu'])}."""


def _kullanici_metni(bilgi: str | None, onceki: list[str], ayar: dict, adet: int) -> str:
    parcalar = []
    if bilgi and bilgi.strip():
        parcalar.append(f"Bilgi notu:\n{bilgi.strip()}")
    else:
        parcalar.append("Bilgi notu yok. Sadece görselden yaz, uydurma bilgi verme.")
    if onceki:
        liste = "\n---\n".join(onceki[-int(ayar.get("onceki_aciklama_sayisi", 10)):])
        parcalar.append(f"Önceki gönderilerin açıklamaları (bunları tekrar etme):\n{liste}")
    else:
        parcalar.append("Bu hesabın ilk otomatik gönderisi.")
    parcalar.append(f"Gönderide {adet} görsel var. Açıklamayı ve proje etiketlerini yaz.")
    return "\n\n".join(parcalar)


def kural_hatalari(aciklama: str, ayar: dict, tur: str | None = None) -> list[str]:
    hatalar = []
    if not aciklama.strip():
        hatalar.append("Açıklama boş.")
    azami = _azami(ayar, tur)
    if len(aciklama) > azami:
        hatalar.append(f"Açıklama {len(aciklama)} karakter, sınır {azami}. Kısalt.")
    ilk = aciklama.strip().split("\n", 1)[0].strip()
    ilk_max = int(ayar.get("ilk_satir_max", 0) or 0)
    if ilk_max and len(ilk) > ilk_max:
        hatalar.append(f"İlk satır {len(ilk)} karakter, en fazla {ilk_max} olmalı.")
    if aciklama.strip() and "animasyon" not in tr_kucuk(aciklama):
        hatalar.append("3D animasyon videosu da hazırladığımızı söyleyen kısa bir cümle yok, ekle.")
    if tur == "soru" and not aciklama.strip().endswith("?"):
        hatalar.append("Soru türünde metin soru işaretiyle bitmeli.")
    if aciklama.strip() and len(aciklama) < int(ayar.get("min_karakter", 0)):
        hatalar.append(f"Açıklama {len(aciklama)} karakter, en az {ayar['min_karakter']} olmalı.")
    kucuk = tr_kucuk(aciklama)
    for yasak in ayar["yasakli_ifadeler"]:
        if tr_kucuk(yasak) in kucuk:
            hatalar.append(f"Yasaklı ifade var: '{yasak}'.")
    # Herkese açık depoda yazmaması gereken ek yasaklar (gizli değer, virgülle ayrılmış).
    gizli = [y.strip() for y in os.environ.get("GIZLI_YASAKLI", "").split(",") if y.strip()]
    for yasak in gizli:
        if tr_kucuk(yasak) in kucuk:
            hatalar.append("Kullanılmaması gereken bir firma adı geçiyor, metinden çıkar.")
    if "#" in aciklama:
        hatalar.append("Açıklamanın içinde hashtag var.")
    emoji = len(_EMOJI.findall(aciklama))
    if emoji > int(ayar.get("emoji_max", 2)):
        hatalar.append(f"{emoji} emoji var, sınır {ayar.get('emoji_max', 2)}.")
    cagri = ayar.get("cagri", "")
    if cagri and _sade(cagri) not in _sade(aciklama):
        hatalar.append(f"Son cümle tam olarak şu çağrı olmalı: \"{cagri}\"")
    return hatalar


PUAN_OLCUTU = """Sen bir LinkedIn metin editörüsün. Ölçüt Alex Hormozi'nin kısa ve net yazı düzeni.
Okuyan: Türkiye'deki stand üreticisi / dekoratör firmanın sahibi ya da proje müdürü.
Sana verilen metni 1-10 arası puanla:
- İlk satır (kanca) okuyanın derdini ya da somut bir bilgiyi veriyor mu, kaydırmayı durdurur mu?
- Tek fikir mi? Her satır işe yarıyor mu, doldurma cümle var mı?
- Kısa ve net mi? Gereksiz sıfat, reklam dili, klişe var mı?
- Okuyana somut bir fayda (bilgi, ders, karar, soru, teklif) bırakıyor mu?
- Bugünün türünün tarifine uyuyor mu?
- Doğal Türkçe mi, çeviri kokuyor mu?
Sahibin zorunlu kuralı: her metinde 3D animasyon videosunu da hazırladığımızı söyleyen tek kısa
cümle bulunur. Bu cümlenin varlığı için puan kırma; yalnız akışa oturmuyorsa gerekçede söyle.
7 = yayınlanabilir. 9-10 yalnız gerçekten keskin metne. Gerekçede en zayıf noktayı ve nasıl
düzeltileceğini en fazla iki cümleyle yaz. Araç kullanma, yalnız puanla."""


def kalite_puani(aciklama: str, tur: str, model: str, notu: str = "") -> tuple[int, str]:
    """Kalite kapısı: (puan 1-10, gerekçe). Puanlayıcı çökerse (-1, ...) döner; çağıran
    bunu geçiş sayar (Dolunay'daki gibi: kapı çökünce gönderi durmaz).
    notu: gündem türünde yazarın kullandığı fuar listesi; metindeki fuar adı ve tarihi buna uymalı."""
    t = TURLER.get(tur, TURLER["karar"])
    sistem = f"{PUAN_OLCUTU}\n\nBugünün türü: {t['ad']}\n{t['tarif']}"
    if notu:
        sistem += ("\n\nYazarın elindeki GÜNDEM NOTU aşağıda. Metindeki fuar adı ya da tarihi notla "
                   f"uyuşmuyorsa ya da notta olmayan bir fuar geçiyorsa puan en fazla 3 olur.\n{notu}")
    try:
        s = _abonelik_cagir(model, sistem, [], f"Puanlanacak metin:\n{aciklama}", sema=PUAN_SEMA)
        puan = int(s.get("puan", 0))
    except (AciklamaHatasi, ValueError, TypeError):
        return -1, "puanlanamadı"
    return max(1, min(10, puan)), str(s.get("gerekce", "")).strip()


def _sade(metin: str) -> str:
    """Karşılaştırma için: küçük harf, tırnak türleri ve fazla boşluk eşitlenir."""
    metin = tr_kucuk(metin).replace("’", "'").replace("‘", "'")
    return " ".join(metin.split())


def etiketleri_kur(proje_etiketleri: list[str], ayar: dict, gecmis_etiketler: list[list[str]]) -> list[str]:
    """Sabit + proje + dönüşümlü havuz etiketlerinden tam etiket_sayisi kadar liste kurar."""
    adet = int(ayar.get("etiket_sayisi", 5))
    secilen: list[str] = []
    for e in [*ayar["sabit_etiketler"], *proje_etiketleri[:2]]:
        n = _etiket_normal(e)
        if len(n) > 1 and n not in secilen and len(secilen) < adet:
            secilen.append(n)
    # Havuz: en son ne zaman kullanıldığına göre sırala (hiç kullanılmamış en başta).
    son_kullanim = {}
    for sira, liste in enumerate(gecmis_etiketler):
        for e in liste:
            son_kullanim[_etiket_normal(e)] = sira
    havuz = [_etiket_normal(e) for e in ayar["etiket_havuzu"]]
    havuz.sort(key=lambda e: son_kullanim.get(e, -1))
    for e in havuz:
        if len(secilen) >= adet:
            break
        if e not in secilen:
            secilen.append(e)
    if len(secilen) != adet:
        raise AciklamaHatasi(f"{adet} etiket kurulamadı (havuz yetersiz).")
    return secilen


def _abonelik_cagir(model: str, sistem: str, gorseller: list[Path], kullanici_metni: str,
                    sema: dict | None = None) -> dict:
    """Claude aboneliğiyle (Claude Code komut satırı) çalıştırır.

    Bulutta CLAUDE_CODE_OAUTH_TOKEN ile, yerelde bilgisayardaki Claude girişiyle çalışır.
    ANTHROPIC_API_KEY ortamdan çıkarılır; yoksa abonelik yerine API ücreti kullanılır.
    sema: yanıt yapısı (varsayılan açıklama yapısı; kalite kapısı PUAN_SEMA verir).
    """
    claude = shutil.which("claude")
    if not claude:
        raise AciklamaHatasi("Claude Code bulunamadı (kurulu değil).")
    # Windows'ta Claude süreci klasörü bir süre tutabiliyor; silinemezse iş bozulmasın.
    with tempfile.TemporaryDirectory(prefix="li_aciklama_", ignore_cleanup_errors=True) as gecici:
        gecici_yol = Path(gecici)
        yollar = []
        for sira, yol in enumerate(gorseller, start=1):
            hedef = gecici_yol / f"gorsel_{sira:02d}.jpg"
            hedef.write_bytes(base64.standard_b64decode(_kucuk_kopya_b64(yol)))
            yollar.append(str(hedef))
        gorsel_satiri = (
            "Önce şu görselleri Read aracıyla tek tek aç ve incele:\n"
            + "\n".join(f"- {y}" for y in yollar) + "\n\n") if yollar else ""
        istem = (
            f"{sistem}\n\n=== GÖREV ===\n{gorsel_satiri}"
            f"{kullanici_metni}\n\nYanıtını yalnızca istenen JSON yapısında ver."
        )
        ortam = {k: v for k, v in os.environ.items()
                 if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        komut = [claude, "-p", "--output-format", "json",
                 "--json-schema", json.dumps(sema or SEMA),
                 "--model", model, "--tools", "Read", "--allowedTools", "Read",
                 "--max-turns", "10"]
        try:
            sonuc = subprocess.run(komut, input=istem, capture_output=True, text=True,
                                   encoding="utf-8", cwd=gecici, env=ortam, timeout=600)
        except subprocess.TimeoutExpired as e:
            raise AciklamaHatasi("Claude 10 dakikada yanıt vermedi.") from e
    try:
        veri = json.loads(sonuc.stdout)
    except json.JSONDecodeError:
        hata = (sonuc.stderr or sonuc.stdout or "").strip()[-400:]
        if "login" in hata.lower() or "auth" in hata.lower() or "token" in hata.lower():
            raise AciklamaHatasi("Claude aboneliği girişi geçersiz ya da süresi dolmuş.")
        raise AciklamaHatasi(f"Claude çalışmadı: {hata or 'boş yanıt'}")
    if veri.get("is_error") or sonuc.returncode != 0:
        mesaj = str(veri.get("result") or veri.get("subtype") or "bilinmeyen hata")
        if "limit" in mesaj.lower():
            raise AciklamaHatasi("Claude abonelik kullanım sınırı doldu, sonra tekrar denenecek.")
        raise AciklamaHatasi(f"Claude hata verdi: {mesaj[:300]}")
    yapili = veri.get("structured_output")
    if not isinstance(yapili, dict):
        try:
            yapili = json.loads(veri.get("result", ""))
        except (json.JSONDecodeError, TypeError) as e:
            raise AciklamaHatasi("Claude'un yanıtı istenen biçimde değil.") from e
    return yapili


def _claude_cagir(istemci, model: str, sistem: str, mesajlar: list) -> dict:
    yanit = istemci.beta.messages.create(
        model=model,
        max_tokens=16000,
        betas=[FALLBACK_BETA],
        fallbacks="default",
        output_config={"effort": "medium",
                       "format": {"type": "json_schema", "schema": SEMA}},
        system=sistem,
        messages=mesajlar,
    )
    if yanit.stop_reason == "refusal":
        raise AciklamaHatasi("Claude bu görseller için açıklama yazmayı reddetti.")
    if yanit.stop_reason == "max_tokens":
        raise AciklamaHatasi("Claude'un yanıtı yarıda kesildi.")
    metin = next((b.text for b in yanit.content if b.type == "text"), "")
    try:
        return json.loads(metin)
    except json.JSONDecodeError as e:
        raise AciklamaHatasi(f"Claude'un yanıtı okunamadı: {e}") from e


def aciklama_yaz(gorseller: list[Path], bilgi: str | None, onceki_aciklamalar: list[str],
                 gecmis_etiketler: list[list[str]], tum_ayar: dict, istemci=None,
                 zaman=None) -> dict:
    """Döner: {'aciklama': str, 'etiketler': [...], 'metin': gönderi metni, 'tur': metin türü}
    zaman: paylaşım zamanı; günün metin türünü belirler (Pzt ders, Sal karar, ...)."""
    ayar = tum_ayar["aciklama"]
    tur = gun_turu(zaman, tum_ayar)
    notu = ""
    if TURLER[tur].get("gundem"):
        from datetime import date
        from zoneinfo import ZoneInfo

        import gundem
        dilim = ZoneInfo(tum_ayar.get("paylasim", {}).get("saat_dilimi", "Europe/Istanbul"))
        gun = zaman.astimezone(dilim).date() if zaman else date.today()
        notu = gundem.gundem_notu(gun, int(ayar.get("gundem_ileri_gun", 60)))
        if not notu:  # takvim okunamadı: gönderi durmasın, o gün tavsiye yazılır
            tur = "ders"
    sistem = _sistem_metni(ayar, tum_ayar["hesap"], tur)
    secili = gorseller[: int(ayar.get("gorsel_sayisi", 4))]
    metin = _kullanici_metni(bilgi, onceki_aciklamalar, ayar, len(gorseller))
    if notu:
        metin = f"GÜNDEM NOTU\n{notu}\n\n{metin}"
    motor = ayar.get("motor", "claude_abonelik")

    def duzeltme(onceki: dict, hatalar: list[str]) -> str:
        return ("Önceki denemen kurallara uymadı:\n"
                + json.dumps(onceki, ensure_ascii=False)
                + "\nHatalar:\n- " + "\n- ".join(hatalar)
                + "\nKurallara uyan yeni bir açıklama yaz.")

    puan = None
    try:
        if motor == "claude_abonelik":
            sonuc = _abonelik_cagir(ayar["model"], sistem, secili, metin)
            hatalar = kural_hatalari(sonuc.get("aciklama", ""), ayar, tur)
            if hatalar:  # bir kez, hatayı söyleyerek yeniden dene
                sonuc = _abonelik_cagir(ayar["model"], sistem, secili,
                                        metin + "\n\n" + duzeltme(sonuc, hatalar))
                hatalar = kural_hatalari(sonuc.get("aciklama", ""), ayar, tur)
            if not hatalar and ayar.get("kalite_kapisi", True):
                sonuc, puan = _kalite_kapisi(sonuc, ayar, tur, sistem, secili, metin, notu)
        elif motor == "api":
            istemci = istemci or anthropic.Anthropic()
            icerik = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                   "data": _kucuk_kopya_b64(y)}} for y in secili]
            mesajlar = [{"role": "user", "content": [*icerik, {"type": "text", "text": metin}]}]
            sonuc = _claude_cagir(istemci, ayar["model"], sistem, mesajlar)
            hatalar = kural_hatalari(sonuc.get("aciklama", ""), ayar, tur)
            if hatalar:
                mesajlar += [
                    {"role": "assistant", "content": json.dumps(sonuc, ensure_ascii=False)},
                    {"role": "user", "content": duzeltme(sonuc, hatalar)},
                ]
                sonuc = _claude_cagir(istemci, ayar["model"], sistem, mesajlar)
                hatalar = kural_hatalari(sonuc.get("aciklama", ""), ayar, tur)
        else:
            raise AciklamaHatasi(f"Bilinmeyen açıklama motoru: {motor}")
        if hatalar:
            raise AciklamaHatasi("Açıklama iki denemede de kurallara uymadı: " + " ".join(hatalar))
    except anthropic.AuthenticationError as e:
        raise AciklamaHatasi("Anthropic anahtarı geçersiz.") from e
    except anthropic.PermissionDeniedError as e:
        raise AciklamaHatasi("Anthropic hesabı bu işlem için yetkili değil (kredi bitmiş olabilir).") from e
    except anthropic.BadRequestError as e:
        mesaj = str(getattr(e, "message", e))
        if "credit" in mesaj.lower() or "balance" in mesaj.lower():
            raise AciklamaHatasi("Anthropic hesabında kredi bitmiş.") from e
        raise AciklamaHatasi(f"Claude isteği reddetti: {mesaj}") from e
    except anthropic.RateLimitError as e:
        raise AciklamaHatasi("Claude şu an yoğun, istek sınırına takıldı.") from e
    except anthropic.APIStatusError as e:
        raise AciklamaHatasi(f"Claude hatası ({e.status_code}).") from e
    except anthropic.APIConnectionError as e:
        raise AciklamaHatasi("Claude'a bağlanılamadı (internet sorunu).") from e

    aciklama = sonuc["aciklama"].strip().translate(SAPKASIZ)
    etiketler = etiketleri_kur(sonuc.get("proje_etiketleri", []), ayar, gecmis_etiketler)
    kaynaklar = []
    if notu:
        import gundem
        kaynaklar = [gundem.KAYNAK]
    return {"aciklama": aciklama, "etiketler": etiketler, "tur": tur, "puan": puan,
            "kaynaklar": kaynaklar, "metin": f"{aciklama}\n\n{' '.join(etiketler)}"}


def _kalite_kapisi(sonuc: dict, ayar: dict, tur: str, sistem: str, secili: list[Path],
                   metin: str, notu: str = "") -> tuple[dict, int | None]:
    """Eşiğin altındaki metin bir kez, puanlayıcının gerekçesiyle yeniden yazılır; iki
    denemeden iyisi kalır. O da asgari puanın altındaysa gönderi hazırlanmaz (hata)."""
    model = ayar["model"]
    esik = int(ayar.get("kalite_esigi", 7))
    asgari = int(ayar.get("kalite_asgari", 6))
    puan, gerekce = kalite_puani(sonuc.get("aciklama", ""), tur, model, notu)
    if puan < 0 or puan >= esik:
        return sonuc, (puan if puan >= 0 else None)
    istek = (metin + "\n\nÖnceki denemen kalite kapısında " + f"{puan}/10 aldı:\n"
             + json.dumps(sonuc, ensure_ascii=False)
             + f"\nEditörün notu: {gerekce}\nBu notu düzelten, daha kısa ve keskin yeni bir metin yaz.")
    yeni = _abonelik_cagir(model, sistem, secili, istek)
    if not kural_hatalari(yeni.get("aciklama", ""), ayar, tur):
        puan2, gerekce2 = kalite_puani(yeni.get("aciklama", ""), tur, model, notu)
        if puan2 < 0 or puan2 > puan:
            sonuc, puan, gerekce = yeni, (puan2 if puan2 >= 0 else esik), gerekce2
    if puan < asgari:
        raise AciklamaHatasi(f"Metin kalite kapısından geçmedi ({puan}/10): {gerekce}")
    return sonuc, puan


if __name__ == "__main__":  # elle deneme: python src/aciklama.py <hazir_gorsel...> [--bilgi dosya]
    import sys

    from ortam import anahtarlari_yukle, ayarlari_yukle

    anahtarlari_yukle()
    argumanlar = sys.argv[1:]
    bilgi = None
    if "--bilgi" in argumanlar:
        i = argumanlar.index("--bilgi")
        bilgi = Path(argumanlar[i + 1]).read_text(encoding="utf-8")
        del argumanlar[i:i + 2]
    s = aciklama_yaz([Path(a) for a in argumanlar], bilgi, [], [], ayarlari_yukle())
    sys.stdout.reconfigure(encoding="utf-8")
    print(s["metin"])
    print(f"\n({len(s['aciklama'])} karakter)")
