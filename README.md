# BTC rejim paneli

Makro likidite ve kripto konumlanma göstergelerini tek sayfada toplayan, kendi kendini güncelleyen statik bir site.
Sunucu gerekmez: veriyi GitHub Actions 6 saatte bir çeker, site GitHub Pages'te ücretsiz yayınlanır.

## Göstergeler

| Gösterge | Kaynak |
|---|---|
| ABD getiri eğrisi (10Y − 3A) | FRED: DGS10, DGS3MO |
| CME BTC primi (yıllık ve ham) | Velo anahtarı varsa: CME ön ay kontratı / Coinbase spot, her iş günü 21:00 UTC. Yoksa: Yahoo Finance BTC=F / BTC-USD (yaklaşık) |
| 3 ay sabit vadeli baz − 3A bono *(yalnızca Velo ile)* | Velo `3m_basis_ann`, FRED: DGS3MO |
| Spot BTC ETF net akışı (günlük, 5 iş günü, kümülatif) | Farside Investors |
| CME primi − ABD 3Y (ve − 3A) | yukarıdaki + FRED: DGS3, DGS3MO |
| Stablecoin arzı ve 30 günlük değişim | DefiLlama |
| Fed net likiditesi (WALCL − TGA − RRP) ve 13 haftalık değişim | FRED |
| High-yield spread | FRED: BAMLH0A0HYM2 |
| 10Y reel faiz | FRED: DFII10 |
| Geniş dolar endeksi ve 3 aylık değişim | FRED: DTWEXBGS |
| Perp funding (yıllık) ve DVOL | Deribit public API |
| Coinbase primi (7g ort.) | Coinbase, Binance (data-api.binance.vision) |
| SSR, MVRV, BTC fiyatı | CoinMetrics community API |

**Bileşik skorlar** (her bileşen kendi son 2 yılına göre z-skoru, ±3 ile sınırlı):
- *Likidite rüzgârı*: net likidite değişimi (+), stablecoin büyümesi (+), HY spread (−), reel faiz (−), dolar değişimi (−)
- *Kaldıraç ısısı*: CME primi (+), funding (+), MVRV (+)

Ağırlıkları ve bileşenleri `scripts/fetch.py` içindeki `LIQ_PARTS` / `HEAT_PARTS` listelerinden değiştirebilirsin.

## Kurulum (yaklaşık 5 dakika)

1. GitHub'da yeni bir depo aç (public olursa Pages ücretsiz).
2. Bu klasörün içeriğini depoya yükle (`.github` klasörü dahil). Web arayüzünden "Add file → Upload files" ile sürükleyip bırakabilirsin.
3. Depoda **Settings → Pages → Build and deployment → Source: GitHub Actions** seç.
4. **Actions** sekmesinde "Veriyi guncelle ve yayinla" iş akışını aç ve **Run workflow** de.
5. *(İsteğe bağlı)* Velo API anahtarın varsa: **Settings → Secrets and variables → Actions → New repository secret**, adı `VELO_API_KEY`, değeri anahtarın.
6. Birkaç dakika sonra site `https://<kullanıcı-adın>.github.io/<depo-adı>/` adresinde yayında olur. Sonrasında kendiliğinden 6 saatte bir güncellenir.

## Yerelde denemek

```bash
python3 scripts/fetch.py          # site/data/data.json oluşturur
cd site && python3 -m http.server # http://localhost:8000
```
(`index.html`'i çift tıklayıp açarsan tarayıcı veri dosyasını okumayı engeller; yerel sunucu gerekir.)

## Bilinmesi gerekenler

- **CME primi:** Velo ile her gün vadesine en az 7 gün kalan en yakın CME kontratı seçilir (Velo'nun kendi tanımı: ön ay kontratı, Coinbase spota göre). Vade, Velo kontrat listesinde varsa oradan, yoksa kontrat adındaki ay kodundan (ayın son cuması) alınır. Velo çağrısı hata verirse otomatik olarak Yahoo'ya düşülür ve hata "Veri uyarıları"nda görünür. Actions çıktısında `Velo futures sütunları` ve `Velo CME BTC kontratları` satırları yazdırılır; bir sorun olursa bu satırlar yeterli.
- **Farside:** Tablo HTML'den okunur, sayfa yapısı değişirse ayrıştırma bozulabilir. Farside sayfasında "All rights reserved" ibaresi var: kişisel kullanım için sorun olmaz, siteyi herkese açık yayınlayacaksan kaynak göstermek (sayfada zaten yazıyor) ve gerekirse Farside'dan izin almak iyi olur. Farside zaman zaman bot korumasıyla GitHub sunucularını engelleyebilir; o durumda önceki veri korunur.
- Yahoo bazen GitHub sunucularını geçici olarak engelleyebilir. Bir kaynak çökerse diğerleri çalışmaya devam eder, o göstergenin önceki verisi korunur ve sayfanın altında "Veri uyarıları" altında listelenir.
- Binance ana API'si ABD IP'lerini engellediği için (GitHub sunucuları ABD'de) herkese açık `data-api.binance.vision` aynası kullanılır.
- Global M2 ve ETF akışları için güvenilir ücretsiz bir API olmadığından eklenmedi; kaynağın varsa `fetch.py`'ye yeni bir fonksiyon, `META`'ya bir satır ve `index.html`'deki `CARDS` listesine bir anahtar eklemen yeterli.
- Yatırım tavsiyesi değildir.
