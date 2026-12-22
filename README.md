# Altyazı Asistanı

Anime bölümünü Japonca konuşmadan Türkçe altyazıya çeviren masaüstü programı. Farkı terimlerde:
"nakama" mı "yoldaş" mı gibi tartışmalı karşılıkları LLM'e bırakmaz, Türk izleyicilerin forumlarda
ve X'te gerçekte ne kullandığını sayarak seçer.

![Ana ekran](belgeler/ana-ekran.png)

## Özellikler

- **Ses tanıma:** Whisper ile zamanlı Japonca altyazı. Çok dilli videoda doğru ses parçasını seçer.
- **Terim araştırma:** DonanımHaber, Kayıp Rıhtım, Techolay, AniList ve isteğe bağlı X verisi.
- **Çeviri:** Sözlüğe bağlı LLM çevirisi, ardından hatalı satırlar için otomatik düzeltme turu.
- **Saygı ekleri:** ナミさん altyazıda "Nami-san" olarak kalır. Kod her satırı denetler, eksik eki tamamlatır.
- **Ücretsiz katmana uygun:** Bir bölüm 5-6 LLM isteği harcar. Model yoğunsa veya günlük hakkı bittiyse yedeğe geçer.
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
Forum dosyası ────┘                                           │
                                                              ▼
                        LLM çeviri ──> kalite kontrolü ──> düzeltme turu ──> .srt / .ass
```

LLM yalnızca aday karşılıkları önerir. Seçim, tekrarlar ve alıntılar çıkarıldıktan sonra Türkçe
yazılardaki kullanım sayısına göre yapılır. Kanıt azsa terim "zayıf" işaretlenir ve karar
kullanıcıya bırakılır.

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
Flash modelleri günde 20, Flash-Lite modelleri günde 500 istek. Kendi sınırlarını AI Studio'da görebilirsin
([Google'ın açıklaması](https://ai.google.dev/gemini-api/docs/rate-limits)).

350 satırlık bir bölüm 5-6 istek harcar. Bir modelin hakkı bitince program beklemeden sıradaki yedeğe geçer,
hepsi biterse hakların ne zaman yenileneceğini söyler.

Yarıda kalan iş kaybolmaz. Ana pencerede projeyi kaydedip sonra **Çevir** ile sürdürebilirsin. Toplu işlem ve
komut satırı ise ses tanıma sonucunu ve gelen satırları videonun yanındaki `ad.yarim.altyazi` dosyasında saklar,
yeniden başlatınca oradan devam eder. Bölümü sıfırdan işlemek için bu dosyayı sil.

## Kullanım

1. Anime adını yaz, videoyu aç.
2. **Hepsini yap**'a bas ya da terimleri kontrol etmek için önce **Terimleri araştır**.
3. **Kontrol** sekmesindeki satırlara bak, düzelt.
4. **Altyazıyı kaydet**.

Denemek için `ornek/ornek.srt` dosyasını aç, **Terimler > Forum dosyası ekle** ile `ornek_forum.txt`'yi ekle.

Komut satırı:

```
python main.py forum "One Piece"
python main.py cevir bolum1.mkv bolum2.mkv --anime "One Piece"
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

Çeviri için **Araçlar > Değerlendirme raporu** aynı bölümü sözlüksüz ve sözlüklü çevirir; terim
tutarlılığını ve insan çevirisi verilirse chrF2 puanını raporlar.

## Veri ve gizlilik

- Forum okuyucusu `robots.txt` kurallarına uyar, kendini açık bir User-Agent ile tanıtır, istekler arasında
  2 saniye bekler. Site reddederse engeli aşmaya çalışmaz.
- Site başına en fazla 4 konu, konu başına 5 sayfa okunur.
- Kullanıcı adları kaydedilmez. Yazılar diske yazılmaz, yalnızca sayılar ve terim kararları saklanır.
- Altyazı metni ve forumlardan kısa örnekler, ayarlanan LLM servisine gönderilir. Ses bilgisayarda işlenir.
- X araması ücretlidir, program her aramadan önce üst sınırı gösterip sorar.
- Yalnızca izleme hakkın olan içerikte kullan, telifli altyazıları depoya yükleme.

## Bilinen sınırlar

- Şarkı, bağırma ve üst üste konuşmada ses tanıma hata yapar. Kimin konuştuğunu ayırt etmez.
- Mac'te ses tanıma işlemciyle çalışır.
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
| `terms.py` | Türkçe ek eşleme, sayma ve karar |
| `honorifics.py` | Japonca saygı eklerini bulma ve çeviride arama |
| `translate.py`, `llm.py`, `quality.py` | Çeviri, düzeltme turu, kalite kuralları |
| `glossary.py`, `project.py`, `subs.py` | Seri sözlüğü, proje dosyası, altyazı dosyaları |
| `evaluate.py` | CER, chrF2 ve rapor |
| `gui/`, `cli.py` | Masaüstü arayüzü ve komut satırı |

Testler: `pip install -r requirements-dev.txt && pytest`
