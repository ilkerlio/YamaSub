# Altyazı Asistanı

Anime bölümünü Japonca konuşmadan Türkçe altyazıya çeviren masaüstü programı. Farkı terimlerde:
"nakama" mı "yoldaş" mı gibi tartışmalı karşılıkları LLM'e bırakmaz. Türk izleyicilerin forumlarda ve X'te
ne yazdığını, eski Türkçe çevirilerin ne kullandığını sayarak seçer.

![Ana ekran](belgeler/ana-ekran.png)

## Özellikler

- **Ses tanıma:** Whisper ile zamanlı Japonca altyazı. Çok dilli videoda doğru ses parçasını seçer.
- **Terim araştırma:** DonanımHaber, Kayıp Rıhtım, Techolay, AniList ve isteğe bağlı X verisi.
- **Eski çeviriler:** AniSub'daki insan çevirisi Türkçe altyazılarda ve kendi dosyalarında terimlerin kullanımını sayar.
- **Çeviri:** Sözlüğe bağlı LLM çevirisi, ardından hatalı satırlar için otomatik düzeltme turu.
- **Saygı ekleri:** ナミさん altyazıda "Nami-san" olarak kalır. Kod her satırı denetler, eksik eki tamamlatır.
- **Ücretsiz katmana uygun:** Bir bölüm 5-6 LLM isteği harcar. Model yoğunsa (503) hemen sıradakine geçer, düzelince
  geri döner.
- **Görünüm:** Font ve boyut .ass dosyasına yazılır, font dosyanın içine gömülür. Önizleme aynısını gösterir.
- **Video çıktısı:** Altyazıyı görüntüye gömer ya da ayrı parça olarak ekler, istenirse AI ile 1080p'ye büyütür.
- **Kontrol:** Eksik terim veya saygı eki, okuma hızı, uzun satır ve çevrilmemiş metin uyarıları.
- **Oynatıcı:** Altyazıyı videonun üstünde gösterir, çalan satırı takip eder.
- **Seri hafızası:** Bir bölümde verilen terim kararı sonraki bölümlerde korunur.
- **Toplu işlem, proje kaydı, geri alma, otomatik kurtarma** ve değerlendirme raporu.

## Nasıl çalışır?

```
Video ──> ses parçası seçimi ──> Whisper ──> özgün satırlar ──┐
   └────> gömülü altyazı (istenirse) ─────────────────────────┤
                                                              ▼
AniList (adlar, forum) ─────────────────────────> LLM: terim adayları
Türkçe forumlar ──┐                                           │
X API (lang:tr) ──┼──> her karşılığı ek duyarlı say ──> çok kullanılanı seç
Eski çeviriler ───┘                                           │
                                                              ▼
                        LLM çeviri ──> kalite kontrolü ──> düzeltme turu ──> .ass / .srt
                                                                                │
                              video + AI büyütme (istenirse) + altyazı ──> .mp4 / .mkv
```

LLM yalnızca aday karşılıkları önerir. Seçim iki kanıta göre yapılır: izleyicilerin yazıları (tekrarlar ve alıntılar
çıkarılmış) ve eski çeviriler (her çevirmenin bir oyu var, çok bölüm çeviren tek ekip sonucu belirlemez). İkisi
çelişirse terim "tartışmalı", kanıt azsa "zayıf" işaretlenir ve son söz kullanıcının olur.

## Kurulum

Python 3.12 veya 3.13 gerekir ([python.org](https://www.python.org/downloads/)). Daha yeni sürümlerde
bazı paketler henüz yok.

| | Çalıştır | Tek başına uygulama üret |
|---|---|---|
| macOS | Terminal'e `bash ` yaz, `calistir.command` dosyasını sürükle | aynı şekilde `app_olustur.command` |
| Windows | `calistir.bat` | `exe_olustur.bat` |
| Linux | `pip install -r requirements.txt && python main.py` | |

**Araçlar > Ayarlar**'dan bir LLM API key'i gir (Gemini, OpenAI uyumlu servisler veya yerelde Ollama).
Anahtarlar Anahtar Zinciri'nde ya da Windows Kimlik Bilgisi Yöneticisi'nde saklanır.

### Ücretsiz Gemini ile

Ücretsiz katmanda günlük istek sayısı modele göre değişir. Aralık 2026'da geliştiricilerin bildirdiği sınırlar:
Flash modelleri günde 20, Flash-Lite modelleri 500, Gemma 4 modelleri 14.400 istek. Kendi sınırlarını AI Studio'da
görebilirsin ([Google'ın açıklaması](https://ai.google.dev/gemini-api/docs/rate-limits)).

350 satırlık bir bölüm 5-6 istek harcar. Bir modelin hakkı bitince program beklemeden sıradaki yedeğe geçer,
hepsi biterse hakların ne zaman yenileneceğini söyler.

**503 hatası** Google'ın o modelde yer kalmadığını söyler, sorun sende değildir. Program yoğun modeli kısa süre
dinlendirip hemen sıradakini dener. Bütün modeller yoğunsa 15 dakikaya kadar bekler. Google'a tamamen bağlı kalmamak
için Ayarlar'dan ikinci bir servis ekleyebilirsin, örneğin OpenRouter'daki ücretsiz modeller.

Yarıda kalan iş kaybolmaz. Ana pencerede projeyi kaydedip sonra **Çevir** ile sürdürebilirsin. Toplu işlem ve
komut satırı ise ses tanıma sonucunu ve gelen satırları videonun yanındaki `ad.yarim.altyazi` dosyasında saklar,
yeniden başlatınca oradan devam eder. Bölümü sıfırdan işlemek için bu dosyayı sil.

### Eski Türkçe çeviriler

[AniSub](https://anisub.co) uygulamalara resmî bir API sunuyor. Ücretsiz hesap açıp
[Ayarlar > API Tokenları](https://anisub.co/ayarlar/api) sayfasından token al, **Araçlar > Ayarlar > Topluluk verisi**
sekmesine yapıştır. Program serinin en fazla 6 altyazısını indirir, yapay zekâ çevirilerini atlar, satırları
bilgisayarda saklar ve aynı seri için bir ay yeniden sormaz.

Elindeki dosyaları **Terimler > Eski Türkçe çeviri ekle** ile ver (.srt, .ass, .zip, .rar).

## Kullanım

1. Anime adını yaz, videoyu aç.
2. **Hepsini yap**'a bas ya da terimleri kontrol etmek için önce **Terimleri araştır**.
3. **Kontrol** sekmesindeki satırlara bak, düzelt.
4. **Altyazıyı kaydet** veya **Dosya > Video oluştur**.

### Video oluşturma ve 1080p

| Model | Ne yapar | Ne zaman |
|---|---|---|
| Real-ESRGAN animevideov3 | Sıkıştırma bozukluklarını siler, çizgileri keskinleştirir. Yavaştır | 480p ve eski videolar |
| ArtCNN C4F32 | Çizimi değiştirmeden büyütür. Çok daha hızlıdır | Temiz 720p videolar |

Büyütme bilgisayarda yapılır, video hiçbir yere gönderilmez. Mac'te CoreML ile ekran kartını veya Neural Engine'i
kullanır. Uzun işe başlamadan **10 saniyelik deneme**'ye bas: kaliteyi görürsün, bölümün toplam süresini hesaplar.

Denemek için `ornek/ornek.srt` dosyasını aç, **Terimler > Forum dosyası ekle** ile `ornek_forum.txt`'yi ekle.

Komut satırı:

```
python main.py forum "One Piece"
python main.py cevir bolum1.mkv bolum2.mkv --anime "One Piece"
python main.py video bolum1.mkv bolum2.mkv --1080p
```

## Ölçümler

Ses tanıma, beş gerçek Japonca kayıttan oluşan 58 saniyelik testte (karakter hata oranı, düşük olan iyi):

| Model | CER | Ad ipucuyla CER | Süre (2 çekirdekli sunucu) |
|---|---|---|---|
| base | %21,2 | %31,8 | 6 sn |
| small | %13,1 | %8,1 | 13 sn |
| **large-v3-turbo** (sıkıştırılmış kopya) | **%4,5** | %10,1 | 34 sn |

Karakter adlarını Whisper'a ipucu vermek yalnızca `small` modelde işe yaradı. `large-v3-turbo` sessizliğe
uydurma ad ekledi, `base` satır atladı. Bu yüzden özellik varsayılan olarak kapalı.

Örnek küçük ve kayıtlar haber/okuma tarzında: anime sesinde (müzik, bağırma) hata daha yüksek olur.

Saygı eki tespiti, [BSD](https://github.com/tsuruoka-lab/BSD) derlemindeki 24 bin iş diyaloğu cümlesinde:
rastgele seçilen 100 tespitin 100'ü gerçekten kişi adıydı, İngilizcesinde Mr, Ms veya -san geçen 612 cümlenin
588'inde ek bulundu. たくさん "çok", ちゃんと "düzgünce" ve 行くんだ "gidiyorum" gibi benzer sözler elenir.

Yoğun sunucuya dayanıklılık, 350 satırlık bölümle 300'er benzetimde (gerçek Gemini değil, taklit sunucu):

| Flash modellerinin yoğun olduğu süre | 1.2.0 biten iş | 1.3.0 biten iş | 1.3.0 ortanca süre |
|---|---|---|---|
| %60 | %99 | %100 | 81 sn |
| %85 | %91 | %100 | 172 sn |
| %95 | %85 | %100 | 179 sn |

Büyütme, 480p'ye küçültülüp sıkıştırılmış tek bir anime karesinde aslıyla karşılaştırıldı (PSNR, yüksek olan aslına
yakın): Lanczos 31,3 dB, ArtCNN 32,3 dB, Real-ESRGAN 28,7 dB. Real-ESRGAN çizgileri yeniden çizdiği için aslından
uzaklaşır ama göze daha temiz görünür.

Çeviri için **Araçlar > Değerlendirme raporu** aynı bölümü sözlüksüz ve sözlüklü çevirir; terim
tutarlılığını ve insan çevirisi verilirse chrF2 puanını raporlar.

## Veri ve gizlilik

- Forum okuyucusu `robots.txt` kurallarına uyar, kendini açık bir User-Agent ile tanıtır, istekler arasında
  2 saniye bekler. Site reddederse engeli aşmaya çalışmaz.
- Site başına en fazla 4 konu, konu başına 5 sayfa okunur.
- Kullanıcı adları kaydedilmez. Yazılar diske yazılmaz, yalnızca sayılar ve terim kararları saklanır.
- Altyazı metni ve forumlardan kısa örnekler, ayarlanan LLM servisine gönderilir. Ses bilgisayarda işlenir.
- X araması ücretlidir, program her aramadan önce üst sınırı gösterip sorar.
- AniSub'a yalnızca uygulamalar için ayırdığı adresten, senin token'ınla bağlanır. Eski çevirilerin satırları
  çıktıya kopyalanmaz, yalnızca sayılır. LLM'e satırlar değil, sık geçen adların listesi gider.
- Yalnızca izleme hakkın olan içerikte kullan, telifli altyazıları depoya yükleme.

## Bilinen sınırlar

- Şarkı, bağırma ve üst üste konuşmada ses tanıma hata yapar. Kimin konuştuğunu ayırt etmez.
- Mac'te ses tanıma işlemciyle çalışır.
- Büyütmenin hızı henüz gerçek bir Mac'te ölçülmedi.
- Eski çevirilerde Japonca aslı bulunmadığı için "arkadaş" gibi günlük sözlerin sayısı şişer, bunlar yarım sayılır.
- Taramalı (interlaced) DVD görüntüsü düzeltilmez.
- Az bilinen animelerde forum kanıtı çıkmayabilir.
- Hazır İngilizce altyazıda saygı ekleri çoğu zaman yoktur, oradan çevrilirse geri getirilemez.
- "Abi", "arkadaş" gibi günlük sözler terimden bağımsız da yazılır, bunlar "tartışmalı" işaretlenir.
- Türkçe ek eşlemesi kural tabanlıdır, nadir ekleri kaçırabilir.

## Kod düzeni

| Dosya | Görev |
|---|---|
| `pipeline.py` | Adımları sırayla çalıştırır |
| `asr.py`, `media.py` | Ses tanıma, ses parçası ve gömülü altyazı |
| `models.py` | Ses modelini ilerleme göstererek, kaldığı yerden devam ederek indirir |
| `forums.py`, `sources.py` | Forumlar, X, AniList, dosyadan içe aktarma |
| `oldsubs.py` | Eski Türkçe çeviriler: AniSub, arşiv açma, sık geçen adlar |
| `terms.py` | Türkçe ek eşleme, sayma ve karar |
| `honorifics.py` | Japonca saygı eklerini bulma ve çeviride arama |
| `translate.py`, `llm.py`, `quality.py` | Çeviri, düzeltme turu, kalite kuralları |
| `glossary.py`, `project.py`, `subs.py` | Seri sözlüğü, proje dosyası, altyazı dosyaları |
| `style.py` | Altyazının font ve boyutu, fontu .ass içine gömme |
| `video.py`, `upscale.py` | Altyazılı video, AI ile büyütme |
| `evaluate.py` | CER, chrF2 ve rapor |
| `gui/`, `cli.py` | Masaüstü arayüzü ve komut satırı |

Testler: `pip install -r requirements-dev.txt && pytest`

## Programla gelen parçalar

[DINish](https://github.com/playbeing/dinish) (SIL OFL 1.1), [Real-ESRGAN animevideov3](https://github.com/xinntao/Real-ESRGAN)
(BSD-3-Clause) ve [ArtCNN](https://github.com/Artoriuz/ArtCNN) (MIT). Lisansları `altyazi/fontlar` ve
`altyazi/modeller` klasörlerinde.
