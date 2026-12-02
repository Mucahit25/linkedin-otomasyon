# LinkedIn otomatik paylaşım (Concord Design)

> **Render eklemek:** Bilgisayarda `LinkedIn_Paylasim/Renderlari_Buraya_At` klasörüne at.
> Birden fazla görsel tek gönderide olsun istiyorsan bir alt klasöre koy. İstersen klasöre
> `bilgi.txt` ekle (fuar, şehir, m², ahşap/modüler). Firma adını yalnız bilgi notuna yazarsan kullanır.
>
> **Gerisi otomatik:** Bilgisayar her gün (ve her açılışta) yeni renderları GitHub'a gönderir.
> GitHub hemen ve her sabah çalışır: görseli kendi oranıyla (yatay, bulanıksız) hazırlar, logoyu ekler, LinkedIn metnini yazar,
> hafta içi her güne 1 paylaşım olacak şekilde Buffer'da **planlar**, sana mail atar.
> Onay gerekmez (2026-12-02'den beri). Hiçbir render iki kez paylaşılmaz.

## Saatler (config.yaml > paylasim)
Pzt 09-10, Sal 08:30-09:30, Çar 12-13, Per 08:30-09:30, Cum 10-11 (İstanbul). Haftada 5.

## Kurallar
- Hedef kitle: stand üreticisi / dekoratör firmalar. Metin "biz" dili, 150-500 karakter, 3 etiket.
- Hormozi + Dolunay düzeni (2026-12-02; kullanıcı: "yazılar uzun, düzen yok", sonra "Dolunay gibi ilerleyelim"):
  her gün ayrı tür. Pzt GÜNDEM (Tüyap fuar takviminden önümüzdeki 60 günün fuarları, `src/gundem.py`;
  takvim okunamazsa o gün DERS), Sal TEK KARAR, Çar SORU (en fazla 360 karakter), Per DERS (tek pratik tavsiye),
  Cum TEKLİF. Dolunay'ın "X ve LinkedIn Yazarı"ndan alındı: gündem araştırması + kalite kapısı.
- Kalite kapısı: ayrı bir Claude çağrısı her metni 1-10 puanlar (ölçüt Hormozi kısalığı). 7 altı bir kez
  yeniden yazılır, iyisi kalır; yine 6 altıysa o gönderi hazırlanmaz ve mail gelir. Puan ve kaynak
  önizleme mailinde ve kayıtta görünür. Bu bilgisayardaki Claude'da internet araması yok, bu yüzden
  gündem kaynağı Tüyap'ın herkese açık takvimi (anahtar, hesap ve ücret yok).
  İlk satır en fazla 80 karakterlik kanca, emoji yok, sabit kapanış cümlesi yok.
  Metin okuyanın işini anlatır, render kanıttır. Haftalık ölçüm ve karar kuralı: MUSTERI_RUTINI.md.
- Üretim konusu ne vaat ne inkar edilir. Kullanıcının çalıştığı firmanın adı asla geçmez
  (yasaklı ifadelerde ayrıca kapı var).
- Onay modu KAPALI (2026-12-02, kullanıcı: "artık onaya gerek yok"): gönderiler Buffer'da doğrudan planlanır.
  Yeniden açmak: `onay_modu: true`.
- Metinler arka arkaya aynı kalıba düşmesin: açılış türü değişir, "küçük bir not" gibi kalıplar
  yasak, sektör yalnız bilgi notunda ya da görselde kesinse yazılır (2026-11-23 ilk taslaklarda
  hepsi aynı kalıptaydı, düzeltildi).
- Herkese açık depoya yazılmaması gereken ek yasaklı kelimeler `GIZLI_YASAKLI` gizli değerinde.

## Teknik not
- Kaynak Instagram_Otomasyon'dan uyarlandı (aynı akış). Depo: GitHub `Mucahit25/linkedin-otomasyon` (public,
  Buffer görselleri raw.githubusercontent adresinden çeker).
- `_yerel/renderlari_gonder.py`: yerel klasör -> depo `linkedin-otomasyon/renderlar/` (API, git yok).
  Windows Görev Zamanlayıcı: "LinkedIn renderlari gonder" (her gün 10:00 + oturum açılışı).
  Kayıt `_yerel/yuklenenler.json`, günlük `_yerel/renderlari_gonder.log`.
- Kod güncelleme: `_yerel/github_yukle.py "mesaj [skip ci]"` (kayit/, hazir/, renderlar/ ASLA gönderilmez).
- Gizli değerler: `_yerel/gizli_yukle.py BUFFER_API_KEY CLAUDE_CODE_OAUTH_TOKEN GMAIL_ADRES GMAIL_UYGULAMA_SIFRESI BILDIRIM_EPOSTA`.
- Elle çalıştırma: `_yerel/calistir_bekle.ps1 [-Deneme] [-EnFazla N]`.
- Testler: `cd linkedin-otomasyon && ..\.venv\Scripts\python.exe -m pytest`.
