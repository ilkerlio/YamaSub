<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.png">
    <img src="docs/logo.png" width="400" alt="YamaSub">
  </picture>
</h1>

<p align="center">Anime için Türkçe altyazı, izleyicinin gerçekten kullandığı terimlerle.</p>

<p align="center">
  <a href="https://github.com/ilkerlio/YamaSub/actions/workflows/test.yml"><img src="https://github.com/ilkerlio/YamaSub/actions/workflows/test.yml/badge.svg" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-3776ab" alt="Python 3.12 | 3.13">
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-555" alt="macOS | Windows | Linux">
</p>

<p align="center"><a href="README.md">English</a> · <b>Türkçe</b></p>
<p align="center"><a href="BASLANGIC.md">Hızlı başlangıç</a> · <a href="https://github.com/ilkerlio/YamaSub/archive/refs/heads/main.zip">Kaynak kodu indir</a> · <a href="CHANGELOG.md">1.6.0 sürüm notları</a></p>

YamaSub, anime bölümünü Japonca konuşmadan Türkçe altyazıya çeviren masaüstü programı. Farkı terimlerde:
"nakama" mı "yoldaş" mı gibi tartışmalı karşılıkları LLM'e bırakmaz. Türk izleyicilerin forumlarda ve X'te
ne yazdığını, eski Türkçe çevirilerin ne kullandığını sayarak seçer.

Adı *yamabiko*'dan gelir: Japon efsanelerinde sesine yankıyla cevap veren dağ ruhu.

![YamaSub 1.6.0’da sahne inceleme, satır puanları ve ses dalgası](docs/studyo.png)

*Örnek sahne ve çevirilerle YamaSub 1.6.0. [İki dakikalık denemeyi aç](BASLANGIC.md).*

## Stüdyo araçları

- **Sahneye göre çevir.** Seçtiğin repliği komşu konuşmalar ve en fazla üç görüntü karesiyle incele. Önerileri karşılaştırıp uygulayacağın çeviriyi seç.
- **Tabela yazıları.** Durdurduğun karedeki yazıları görsel OCR ile oku. macOS’ta deneysel yerel OCR seçeneği de var.
- **Karakterler ve ses.** Konuşmacıya ad ve üslup notu ekle. Ses benzerliğini yerel olarak karşılaştır, proje içindeki eski çevirileri yeniden kullan.
- **Zamanlama ve denetim.** Ses dalgasında satır sınırlarını sürükle, repliği döngüde dinle ve hizalama önerisini incele. F8 ile işaretli satırları gez, kontrol raporunu dışa aktar.
- **Oturum.** Açık veya koyu tema seç, istek ve token sayılarını takip et. Birim fiyatları girdiğinde tahmini maliyeti görebilirsin.

<details>
<summary>Önceki arayüzle kısa çeviri demosu</summary>

![Tanıtım: bölümü aç, terimleri araştır, çevir, izle](docs/demo.gif)

*Gerçek arayüz, uydurma bir sahne ve hazır LLM yanıtlarıyla. Bekleme süreleri kesildi.*

</details>

![Opening yazısı ve iki kişilik satır](docs/satirlar.png)

## Özellikler

- **Ses tanıma:** Whisper ile zamanlı Japonca altyazı. Müziği kısıp dinler, yazısı çıkmayan konuşmaya ikinci kez bakar.
  Çok dilli videoda doğru ses parçasını seçer.
- **İki kişi konuşurken:** Kişileri sesinden ayırır. Araları kısaysa aynı altyazıda "-" ile alt alta, uzunsa ayrı
  altyazıda yazar.
- **Opening ve ending:** Üstte Latin harfli sözü, altta Türkçesi. İngilizce sözler çevrilmeden kalır.
- **Terim araştırma:** DonanımHaber, Kayıp Rıhtım, Techolay, AniList ve isteğe bağlı X verisi.
- **Eski çeviriler:** AniSub'daki insan çevirisi Türkçe altyazılarda ve kendi dosyalarında terimlerin kullanımını sayar.
- **Çeviri:** Sözlüğe bağlı LLM çevirisi, ardından hatalı satırlar için otomatik düzeltme turu.
- **Saygı ekleri:** ナミさん altyazıda "Nami-san" olarak kalır. Kod her satırı denetler, eksik eki tamamlatır.
- **Ücretsiz katmana uygun:** Bir bölüm 5-6 LLM isteği harcar. Model yoğunsa (503) hemen sıradakine geçer, düzelince
  geri döner.
- **Görünüm:** Font ve boyut .ass dosyasına yazılır, font dosyanın içine gömülür. Önizleme aynısını gösterir.
- **Video çıktısı:** Altyazıyı görüntüye gömer ya da ayrı parça olarak ekler, istenirse AI ile 1080p'ye büyütür.
- **Kontrol:** Eksik terim veya saygı eki, okuma hızı, uzun satır, çevrilmemiş metin ve "ses var ama yazı çıkmadı"
  uyarıları.
- **Oynatıcı:** Altyazıyı videonun üstünde gösterir, çalan satırı takip eder.
- **Seri hafızası:** Bir bölümde verilen terim kararı sonraki bölümlerde korunur.
- **Toplu işlem, proje kaydı, geri alma, otomatik kurtarma** ve değerlendirme raporu.

## Nasıl çalışır?

```
Video ──> ses parçası ──> opening / ending yeri ──────────────┐
   │          └──> müziği kıs ──> konuşma yerleri ──> Whisper ─┤
   │                                 kişileri ayır ──> satırlar ┤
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

Güncel kotaları hesabından kontrol et ([Google’ın açıklaması](https://ai.google.dev/gemini-api/docs/rate-limits)). İstek sayısı bölüm uzunluğu, kullanılan model ve düzeltme sayısına göre değişir. Bir modelin hakkı bitince program beklemeden sıradaki yedeğe geçer,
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

**Eski projeler.** YamaSub 1.6 önceki iki proje biçimini açar. Yeni .altyazi dosyaları v3 biçimindedir. Eski sürüme dönme ihtimalin varsa özgün dosyanın bir kopyasını sakla.

1. Anime adını yaz, videoyu aç.
2. **Hepsini yap**'a bas ya da terimleri kontrol etmek için önce **Terimleri araştır**.
3. **Kontrol** sekmesindeki satırlara bak, düzelt.
4. **Altyazıyı kaydet** veya **Dosya > Video oluştur**.

Kontrol sekmesindeki "ses var ama yazı çıkmadı" satırına tıklayınca orası çalar, çift tıklayınca oraya boş satır eklenir.

### Opening ve ending

Program şarkının yerini sırayla şuralardan bulur:

1. Önceki bölümlerle birebir aynı olan ses. Düzelttiğin sözler de sonraki bölüme hazır gelir.
2. Videodaki bölüm işaretleri (MKV chapter).
3. İzleyicilerin zamanları işaretlediği [AniSkip](https://api.aniskip.com/api-docs). Bunun için anime adını videoyu açmadan
   önce yaz, dosya adında da bölüm sayısı olsun.

Bulamazsa şarkının ilk satırını seçip **Satır > Opening veya ending olarak işaretle**'ye bas. Sözler ses tanımadan
gelir ve şarkıda yanlış duyma sık olur. Doğru sözler elindeyse aynı pencereye yapıştır (Japonca ya da Latin harfli),
program zamanları kendisi eşler. Sözler internetten indirilmez.

Font, boyut ve renk **Ayarlar > Şarkılar** sekmesinde. Başka bir font istersen bilgisayarına kurup listeden seç, o da
altyazı dosyasının içine gömülür.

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

1.4.0'da ses tanıma yeniden kuruldu. Aşağıdaki test, 12 ayrı sesle (VOICEVOX) seslendirilmiş 108 kısa replikten oluşuyor,
aralar 0,03 ile 3 saniye arasında. Ayar yaparken bu diyalog kullanılmadı:

| Ses | Hiç yazılmayan replik, 1.3.0 → 1.4.0 | İki kişiyi birleştiren altyazı, 1.3.0 → 1.4.0 |
|---|---|---|
| Müziksiz | 2 → 1 | 44 satırın 30'u → 103 satırın 0'ı |
| Müzik konuşmadan 5 dB kısık | 7 → 1 | 43 satırın 30'u → 101 satırın 0'ı |
| Müzik konuşmadan 3 dB yüksek | 46 → 4 | 33 satırın 17'si → 98 satırın 2'si |

Yüksek müzikte 1.3.0'ın yazmadığı 46 repliğin 42'sini Whisper hiç duymamıştı: önündeki konuşma algılayıcısı o yerleri
atıyordu. 1.4.0 bu yüzden müziği kısıyor ve konuşmayı başka bir modelle arıyor.

"-" ile ayrılan 62 satırın 1'inde aslında tek kişi konuşuyordu. Sesler yapay ve replikler rastgele sıralı olduğu için
gerçek bölümde sonuç farklı çıkabilir. Tek kişinin okuduğu beş gerçek kayıtta ise iyileşme yok: müziksiz ikisi de %4,5,
yüksek müzikte 1.3.0 %6,1, 1.4.0 %7,1 hata yaptı. Süre müziksiz bölümde yaklaşık %10 uzadı. Yüksek müzikte iki katını
geçti, çünkü eski sürüm o konuşmaların yarısını hiç dinlemiyordu.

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

- **Hepsini yap** ve toplu işlem görüntü göndermez. **Sahneye göre çevir** onayından sonra en fazla üç kareyi, yakın konuşmaları, ilgili terimleri ve karakter bilgilerini seçili ana servise gönderir. **Görsel OCR** tek kare gönderir. Görüntü istekleri yedek servise geçmez.
- **Yerel OCR** görüntüyü cihazda işler. Bu seçenek macOS’ta Apple Vision ve Swift komut satırı araçlarını gerektirir. Başarısız olursa buluta geçmez.
- Forum okuyucusu `robots.txt` kurallarına uyar, kendini açık bir User-Agent ile tanıtır, istekler arasında
  2 saniye bekler. Site reddederse engeli aşmaya çalışmaz.
- Site başına en fazla 4 konu, konu başına 5 sayfa okunur.
- Kullanıcı adları kaydedilmez. Yazılar diske yazılmaz, yalnızca sayılar ve terim kararları saklanır.
- Altyazı metni ve forumlardan kısa örnekler, ayarlanan LLM servisine gönderilir. Ses bilgisayarda işlenir.
- X araması ücretlidir, program her aramadan önce üst sınırı gösterip sorar.
- AniSub'a yalnızca uygulamalar için ayırdığı adresten, senin token'ınla bağlanır. Eski çevirilerin satırları
  çıktıya kopyalanmaz, yalnızca sayılır. LLM'e satırlar değil, sık geçen adların listesi gider.
- AniSkip'e yalnızca serinin MyAnimeList numarası ve bölüm sayısı gider.
- Bölümler arası şarkı hafızası için sesin kendisi değil, geri çevrilemeyen kısa bir izi ve senin düzelttiğin sözler
  bilgisayarda saklanır (son 24 bölüm).
- Yalnızca izleme hakkın olan içerikte kullan, telifli altyazıları depoya yükleme.

## Bilinen sınırlar

- Satır puanı kural tabanlıdır. Düşük puan inceleme gerektirebilir. Yüksek puan çevirinin anlamını doğrulamaz.
- Şarkı, bağırma ve üst üste konuşmada ses tanıma hata yapar.
- Ses karşılaştırması benzerlik ölçer. Aynı karakter fısıldayıp bağırdığında eşleşme zayıflayabilir. Önerilen karakter adını uygulamadan önce kontrol et.
- Kanjinin birden çok okunuşu varsa şarkının Latin harfli yazımı yanlış olabilir, satırda düzeltebilirsin.
- Üstünde konuşma olan opening'ler otomatik işaretlenmez.
- Mac'te ses tanıma işlemciyle çalışır.
- Büyütmenin hızı henüz gerçek bir Mac'te ölçülmedi.
- Eski çevirilerde Japonca aslı bulunmadığı için "arkadaş" gibi günlük sözlerin sayısı şişer, bunlar yarım sayılır.
- Taramalı (interlaced) DVD görüntüsü düzeltilmez.
- X ve AniSub bağlantıları yalnızca sahte sunucularla test edildi.
- Az bilinen animelerde forum kanıtı çıkmayabilir.
- Hazır İngilizce altyazıda saygı ekleri çoğu zaman yoktur, oradan çevrilirse geri getirilemez.
- "Abi", "arkadaş" gibi günlük sözler terimden bağımsız da yazılır, bunlar "tartışmalı" işaretlenir.
- Türkçe ek eşlemesi kural tabanlıdır, nadir ekleri kaçırabilir.

## Kod düzeni

| Dosya | Görev |
|---|---|
| `pipeline.py` | Adımları sırayla çalıştırır |
| `asr.py`, `media.py` | Ses tanıma, ses parçası, bölüm işaretleri ve gömülü altyazı |
| `vocals.py`, `voices.py` | Müziği konuşmadan ayırma, konuşma yerleri, kişi ayrımı |
| `lines.py` | Kelimelerden satır: cümle, nefes ve konuşan kişi sınırları |
| `songs.py`, `romaji.py` | Opening ve ending'in yeri, ses izi, söz eşleme, Latin harfli yazım |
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
| `scene.py`, `studio.py` | Sahne önerileri, OCR, çeviri hafızası, süre ve ses karşılaştırması |
| `gui/`, `cli.py` | Masaüstü arayüzü ve komut satırı |

## Testler

```
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
python -m pytest -q -rs
```

İnternet veya API anahtarı gerekmez. Sürümlerde nelerin değiştiği [CHANGELOG.md](CHANGELOG.md) dosyasında (İngilizce).

## Programla gelen parçalar

| Parça | Ne için | Lisans |
|---|---|---|
| [DINish](https://github.com/playbeing/dinish) | Konuşma fontu | SIL OFL 1.1 |
| Altyazi Masal | Şarkı fontu. Vernon Adams'ın [Smythe](https://fonts.google.com/specimen/Smythe) fontunun genişletilip kalınlaştırılmış hâli | SIL OFL 1.1 |
| [Spleeter](https://github.com/deezer/spleeter) | Müziği konuşmadan ayırma | MIT |
| [pyannote segmentation 3.0](https://huggingface.co/pyannote/segmentation-3.0) | Konuşma yerleri ve kişi değişimi | MIT |
| [3D-Speaker CAM++](https://github.com/modelscope/3D-Speaker) | İki repliği aynı kişi mi söylüyor? | Apache 2.0 |
| [Real-ESRGAN animevideov3](https://github.com/xinntao/Real-ESRGAN) | Büyütme | BSD-3-Clause |
| [ArtCNN](https://github.com/Artoriuz/ArtCNN) | Büyütme | MIT |

Lisans metinleri `yamasub/fontlar` ve `yamasub/modeller` klasörlerinde.
