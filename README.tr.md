# JeaxLiveSubtitles

[English](README.md)

Bilgisayarda çalan sesi dinleyip çevirisini ekranda iki satırlık altyazı olarak gösteren Windows uygulaması.
Ücretsizdir; API anahtarı ve hesap istemez. 44 altyazı dili, 12 arayüz dili vardır.

## Kurulum

[JeaxLiveSubtitles-Setup.exe](https://github.com/jeaxwdd/LiveSubtitles/releases/latest/download/JeaxLiveSubtitles-Setup.exe) dosyasını indirip çalıştırın. Tek dosyadır, yönetici izni istemez.
Kaldırmak için Windows'un **Uygulamalar** listesini kullanın.

- Windows 10/11, 64 bit
- İlk başlatmada konuşma tanıma modeli indirilir (75-145 MB); yarıda kesilirse kaldığı yerden sürer. Sonrasında tanıma internetsiz çalışır.
- Sessiz kurulum: `JeaxLiveSubtitles-Setup.exe --silent [--dir KLASÖR] [--no-shortcuts]`

## Kullanım

Arayüz Windows'un diliyle açılır; **Ayarlar > Uygulamanın dili**'nden değiştirilir.

1. Bir video açın, **Çeviriyi başlat**'a basın.
2. Altyazının yeri için mini ekrandaki sarı kutuyu sürükleyin; kenarından çekince genişler.
   **Altyazı > Ekranda sürükle** ile doğrudan ekranda da taşıyabilirsiniz, çift tıklayınca biter.
3. Çevirinin nerede yapılacağını seçin:

| Mod | Ne yapar |
| --- | --- |
| Otomatik | Dil paketi kuruluysa bilgisayarda, değilse webde çevirir |
| Web | Google, olmazsa MyMemory. **Konuşma metni bu servislere gider** (ses gitmez) |
| Çevrimdışı | Metin bilgisayardan çıkmaz; Modeller sayfasından dil paketi gerekir |

| Kısayol | İşlev |
| --- | --- |
| `Ctrl+Alt+Shift+S` | Çeviriyi başlat / durdur |
| `Ctrl+Alt+Shift+H` | Altyazıyı göster / gizle |
| `Ctrl+Alt+Shift+D` | Tek / çift altyazı |
| `Ctrl+Alt+Shift+P` | Kullanım profilini değiştir |
| `Ctrl+Alt+Shift+R` | Altyazı konumunu sıfırla |

## Hangi modeli indirmeli?

| Bilgisayar | Konuşma tanıma | Çeviri |
| --- | --- | --- |
| Ayrı ekran kartı (6 GB+) ve 16 GB RAM | **En iyi** (Whisper large-v3-turbo, 2,9 GB) | Dil paketi |
| Diğerleri | **Otomatik** (Whisper base veya tiny) | Dil paketi |

İngilizce ↔ Türkçe paketi OPUS-MT tc-big'dir (yaklaşık 470 MB), diğer çiftler Argos'tur. Paketi olmayan diller webde çevrilir.

Cümle sonları ses yüksekliğine göre değil, konuşma algılayıcıyla (Silero) bulunur; müzik altında ve kısık videoda da çalışır.
Konuşulan dil video içinde değişebilir.

Birden fazla ses: sırayla konuşanlar ayrı ayrı yazılır, arkadaki kısık ses ayıklanır. Aynı anda ve eşit yükseklikte
konuşanlardan baskın olan yazılır; güvenilmeyen metin gösterilmez.

## Performans

- Çevirirken normalin biraz üstünde öncelikle ve sınırlı sayıda thread'le çalışır, durunca geri çekilir. İşlemci doluyken düşük öncelik altyazıyı iki kat geciktiriyordu.
- "Cümle bitmeden göster" açıkken altyazı konuşma sürerken çıkar ve cümle bitince düzeltilir. Kapatınca işlemci yükü azalır.
- Gecikme (Ryzen 5 5500 + RX 6700 XT, "En iyi" model, dil paketi kurulu): konuşma başlayınca ilk yazı ortalama 1 sn, düzeltilmiş cümle 0,9 sn. Konuşma tanınmadan çevrilemeyeceği için sıfır olamaz.
- Altyazı yokken altyazı penceresi tamamen gizlenir.
- Model bilgisayara göre seçilir; "Otomatik"te bilgisayar yetişemezse daha küçük modele geçilir.
- "En iyi" modelin ağır kısmı ekran kartında çalışır: CUDA 12 kurulu NVIDIA'da CUDA, diğerlerinde DirectML. Yaklaşık 1,3 GB ekran kartı belleği ve 1,5 GB RAM kullanır; çeviri durduktan 90 sn sonra ikisi de bırakılır. Kart yetmezse veya hata verirse "Temel" ile sürer.
- Tam ekran (exclusive) oyunların üstünde altyazı görünmez; kenarlıksız pencere modunu kullanın.

## Geliştirme

```bat
launcher.bat                  kaynaktan çalıştırır (Python 3.10+)
python tests\test_core.py     testler
build.bat                     uygulamayı ve kurulum EXE'sini derler
```

| Dosya | Görev |
| --- | --- |
| `jeaxlive/audio_capture.py` | Sistem sesini yakalar, konuşmayı algılar, parçalara böler |
| `jeaxlive/pipeline.py` | Parça → yazı → çeviri; çeviri ayrı thread'lerde, sıra korunur |
| `jeaxlive/engines.py` | Whisper, yerel OPUS/Argos modelleri, web çevirisi |
| `jeaxlive/overlay.py` | Altyazı penceresi ve konumu |
| `jeaxlive/ui.py`, `widgets.py`, `i18n.py` | Panel, bileşenler/animasyonlar, metinler |
| `locales/*.txt` | Arayüz metinleri; her satır `tr.txt`'deki aynı satırın çevirisidir |
| `setup/setup_wizard.py` | Kurulum ve kaldırma |

Ayarlar `%USERPROFILE%\.jeaxlive\config.user.json`, hata günlüğü aynı klasördeki `jeaxlive.log` dosyasındadır.

## Lisans

[MIT](LICENSE). Modellerin ve kütüphanelerin lisansları: [THIRD_PARTY.md](THIRD_PARTY.md).
