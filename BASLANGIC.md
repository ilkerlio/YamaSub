# YamaSub 1.6.0

[Türkçe README](README.tr.md) · [English README](README.md) · [Sürüm notları](CHANGELOG.md)

## Kurulum

Kaynak kodu [ZIP olarak indir](https://github.com/ilkerlio/YamaSub/archive/refs/heads/main.zip) ve arşivi aç.
İlk kurulumda Python 3.12 veya 3.13 ve internet bağlantısı gerekir.

| Sistem | Proje klasöründe çalıştır |
| --- | --- |
| macOS | Terminal’de `bash calistir.command` |
| Windows | `calistir.bat` dosyasına çift tıkla |
| Linux | `python3 -m venv .venv`, ardından `.venv/bin/python -m pip install -r requirements.txt` ve `.venv/bin/python main.py` |

## İki dakikalık deneme

1. **Aç** ile ornek klasöründeki **ornek.srt** dosyasını seç. Aynı adlı örnek video da açılır. API anahtarı gerekmez.
2. Bir repliğin Türkçe sütununa çift tıkla ve çevirini yaz. **Sesi yükle** ile dalgayı göster. Mor sınırları sürükleyerek süreyi değiştir. **Döngü** ile aynı aralığı tekrar izle.
3. **Hizala** yakındaki konuşma ve görüntü kesimlerine bakar. Öneriyi onaylamadan önce milisaniye farklarını incele. Düzenlemeleri Mac’te Cmd+Z ile geri alabilirsin.
4. **Sahne** sekmesini aç. **Karakter ve üslup** ile konuşmacıya ad ver. Başka bir tek kişilik replikte **Sesi karşılaştır** ile yerel CAM++ modelini deneyebilirsin. Önce bir karakteri elle etiketle. Eşleşme puanı yalnızca ses benzerliğini gösterir.
5. **İncelenecekler** filtresi ve **F8** ile uyarıları sırayla aç. **Araçlar → Kontrol raporunu kaydet** ile düz metin raporu çıkar. **Dosya → Projeyi kaydet** ile düzenlenebilir bir proje sakla.

![Sahne görünümü](docs/studyo.png)

## Sahne ve tabela çevirisi

**Ayarlar → LLM** bölümüne kullandığın servisin adresini ve anahtarını gir. **Stüdyo** sekmesinden görüntü ve JSON kabul eden bir model seç. Boş bırakırsan ana model kullanılır. Görsel istekler OpenAI uyumlu chat completions biçimini kullanır.

- **Sahneye göre çevir** seçilen replikten en fazla üç kare, yakın konuşmalar, ilgili terimler ve karakter bilgilerini onayından sonra ana servise gönderir. Çeviriler yan yana gelir. Önerinin başlığına tıkla ve **Seçimi uygula** düğmesine bas. Ton veya konuşmacı tahminini ayrı onaylayabilirsin.
- **Görsel OCR** durdurulan karedeki yazıyı okuyup çevirmesi için modele bir görüntü gönderir. Seçtiğin tabela, seçili replik süresince üst yazı olur. **Tabela yazısı** ile düzenle veya sil. Konum için ASS önerilir. SRT ve VTT konumu oynatıcıya bağlıdır.
- **Yerel OCR** Mac’te Swift komut satırı araçları ve Apple Vision ile çalışmayı dener. Deneyseldir. Görüntüyü bu cihazda işler. Metni doğrudan düzenleyebilirsin. Kullanılamazsa otomatik olarak bulut servisine geçmez.
- **Alternatif çeviri üret** sadece metin kullanır. Normal çeviri modelini ve ayarlı yedekleri kullanabilir. **Çeviri hafızası** ise bu projede aynı konuşmacının aynı sözünü arar ve API kullanmaz.

Görsel işlemler seçili konuşma satırında çalışır. Toplu işlem ve **Hepsini yap** otomatik olarak kare göndermez. Görsel isteklerde yedek servis veya HTTP yönlendirmesi kullanılmaz. Uzak servise yalnızca paylaşmaya yetkili olduğun içeriği gönder. API ücretlerini sağlayıcın belirler.

## Puanları yorumlama

- **Puan** 100’den başlayan bir kontrol göstergesidir. Eksik terim, fazla okuma hızı, zaman çakışması ve zayıf kaynaklar puanı düşürür. Anlam doğruluğu yüzdesi vermez. İşaretin üstüne gelerek nedeni gör.
- **Türkçe kaynak desteği** seçilen karşılığı Türkçe izleyici gönderilerinde veya eski çevirilerde en az bir defa geçen farklı terimleri sayar. **Tutarlılık** ise ilgili satırlarda o karşılığın ne sıklıkta kullanıldığını gösterir.
- **Oturum** ana penceredeki tamamlanmış LLM işlemlerini sayar. Maliyet tahmini için Stüdyo ayarlarına bir milyon giriş ve çıkış tokenı başına USD tarifelerini gir. Aynı birim fiyat tüm modeller için kullanılır. X ve toplu işlem dahil değildir. GPU verisi sunulmuyorsa “Ölçüm yok” görünür.

## Eski projeler

1.6 sürümü eski .altyazi dosyalarını okur. Yeni bilgiler için dosya biçimi v3 oldu. Eski bir proje ilk kez kaydedilirken yeni ad önerilir. 1.5 sürümünde çalışmaya devam edeceksen eski dosyayı sakla. İki sürüm aynı ayar ve kurtarma klasörünü kullanır. Aynı anda ikisini açma.
