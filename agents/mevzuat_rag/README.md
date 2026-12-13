# PROJECT KAMU — RAG API v2.0

نظام RAG للبحث في القوانين التركية باستخدام ChromaDB + Gemma.

## الملفات

| الملف | الوظيفة |
|---|---|
| `rechunk.py` | إعادة تقسيم النصوص على حدود المواد + overlap |
| `ingest_chunks.py` | تحويل الـ chunks إلى embeddings وحفظها في ChromaDB |
| `rag_service.py` | البحث + Cache + Streaming + History |
| `app.py` | FastAPI endpoints |
| `config.py` | إعدادات من `.env` |
| `schemas.py` | نماذج البيانات |

## التشغيل لأول مرة

```bash
# 1. تثبيت المكتبات
pip install -r requirements.txt

# 2. إعادة تقسيم الـ chunks بشكل ذكي (موصى به)
python rechunk.py

# 3. عدّل CHUNKS_DIR في .env
# CHUNKS_DIR=data/chunks_v2

# 4. بناء الـ index
python ingest_chunks.py

# 5. تشغيل الـ API
python app.py
```

## الـ Endpoints

| Method | Path | الوظيفة |
|---|---|---|
| GET | `/health` | حالة النظام وعدد الـ chunks |
| POST | `/query` | سؤال عادي مع Cache وHistory |
| POST | `/query/stream` | سؤال بـ Streaming (token by token) |
| GET | `/cache/stats` | إحصائيات الـ cache |
| DELETE | `/cache/clear` | تفريغ الـ cache |
| GET | `/docs` | Swagger UI |

## أمثلة

### سؤال عادي
```json
POST /query
{
  "question": "TCK 86. madde nedir?",
  "top_k": 5
}
```

### سؤال مع تاريخ المحادثة
```json
POST /query
{
  "question": "Peki cezası ne kadar?",
  "top_k": 5,
  "history": [
    {"role": "user",      "content": "TCK 86. madde nedir?"},
    {"role": "assistant", "content": "Madde 86, kasten yaralama..."}
  ]
}
```

### Streaming
```bash
curl -N -X POST http://localhost:8000/query/stream \
  -H "Content-Type: application/json" \
  -d '{"question": "Kasten yaralama cezası nedir?"}'
```

## إعدادات `.env`

```env
CHUNKS_DIR=data/chunks_v2
CHROMA_DB_DIR=chroma_db
CHROMA_COLLECTION=project_laws
EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
LLM_SERVER_URL=http://127.0.0.1:8080/v1
LLM_MODEL=google_gemma-3-4b-it-Q8_0.gguf
TOP_K=5
MAX_DISTANCE=0.75
INGEST_BATCH_SIZE=64
API_HOST=0.0.0.0
API_PORT=8000
```

## Evren çağrı sınırları ve OCR olmadan bağlantı kontrolü

Hukukçu modunda belge yüklemeleri ve belge takip soruları tek bir `POST /process`
isteğinde yürütülür. Evrak Analizi, gerekiyorsa Mevzuat RAG ve kaynak doğrulaması
tamamlandığında yanıt aynı istekten döner.

Sohbet istemcisi her isteğe ayrı bir `X-Client-Request-ID` ve gizli
`X-Cancellation-Token` ekler. `POST /process/{client_request_id}/cancel` için
aynı gizli anahtar gerekir. `/events` iptal talebini ve yerel işlemin
sonlandığını bildirir. Yerel OCR, çalışan yerel çağrı döndüğünde durur.
Evren HTTP bağlantısı kapatılır. Uzak sunucudaki üretimin durduğu teyit edilemez.

RAG çağrıları `evren_runtime.py` üzerinden yürür. SDK'nin kendi retry'ı kapalıdır;
yalnızca aşağıdaki sınırlı politika uygulanır. Ayarlar süreç başlarken okunur;
değişiklikten sonra backend yeniden başlatılmalıdır.

| Ortam değişkeni | Varsayılan | İzin verilen aralık |
|---|---:|---:|
| `EVREN_CONNECT_TIMEOUT_SECONDS` | 10 | 0.1–30 |
| `EVREN_REQUEST_TIMEOUT_SECONDS` | 90 | 1–180 |
| `EVREN_TOTAL_TIMEOUT_SECONDS` | 120 | 1–240 |
| `EVREN_MAX_RETRIES` | 1 | 0–2 ek deneme |
| `EVREN_EXPERT_MAX_TOKENS` | 4096 | Belgesiz raporlar için 1024–8192 |
| `EVREN_DOCUMENT_MAX_TOKENS` | 8192 | Belge çağrısı başına istenen çıktı bütçesi |
| `EVREN_DOCUMENT_CONTEXT_TOKENS` | Tanımsız | Sağlayıcıdaki dağıtımın doğrulanmış bağlam kapasitesi |
| `EVREN_DOCUMENT_TOKENIZER_PATH` | Tanımsız | Aynı modele ait yerel tokenizer.json yolu |
| `EVREN_EXPERT_GENERATION_TIMEOUT_SECONDS` | 180 | 5–300 sn |
| `EVREN_EXPERT_QUERY_TIMEOUT_SECONDS` | 20 | 1–60 sn |
| `BILTEK_EXPERT_PIPELINE_TIMEOUT_SECONDS` | Belgesiz sorularda 360 sn | 5–600 sn |
| `BILTEK_EXPERT_VALIDATION_TIMEOUT_SECONDS` | Belgesiz sorularda 40 sn | 1–300 sn |

Toplam süre bütçesi bir LLM çağrısının denemelerini ve beklemelerini kapsar;
OCR, analiz veya bütün `/process` akışının süresi değildir. HTTP kaynaklarını
kapatmak için normal çağrıda en fazla 1, streaming'de en fazla 2 ek saniye ayrılır.
Akıştan veri çıktıktan sonra istek tekrar oynatılmaz. Servisin `Retry-After`
beklemesi kalan bütçeye sığmıyorsa yeni deneme yapılmaz.

Belgesiz Hukukçu Modu rapor üretimi (`rag_answer`) tek denemede aşama bütçesi
ile kalan pipeline süresinden küçük olanı kullanır.
Expert üst sınırı açıkça yapılandırılmadığında mevcut `EVREN_TOTAL_TIMEOUT_SECONDS`
ayarı da sınır olarak uygulanır. Bağlantı ve üretim timeout'ları ayrı ölçülür.

Hukukçu Modu'nda yüklenen belge ve aynı belgeye yönelik takip sorularında
tarayıcı ve sunucu toplam süre sınırı uygulamaz. Belge analizi, mevzuat
yanıtı (`document_legal`) ve anlamsal doğrulama, modelin yanıtı tamamlamasını
bekler. Bağlantı için `EVREN_CONNECT_TIMEOUT_SECONDS`, bağlantı havuzundan
yer alma ve isteği gönderme için `EVREN_REQUEST_TIMEOUT_SECONDS` geçerlidir.
Kullanıcı işlemi durdurabilir. Yerel OCR, çalışan çağrı döndüğünde durur.

Hukukçu Modu okunabilen belgeyi tek istekte, gerçek sayfa sınırları ve
kaynak kimlikleriyle gönderir. Kaynak işaretleri ayrı model istekleri başlatmaz.
Doğrulama aşamasında alıntı, madde, sayfa ve sayısal değer denetiminden geçen
bulgular aynı belgeyle yeniden karşılaştırılır. Dış mevzuat istenirse ilgili
mevzuat hükümleri de doğrulanır. Sonuç tek rapordur.

8192, uygulamanın istediği çıktı miktarıdır. Hizmetin kesin sınırı dağıtım
ayarlarına bağlıdır. Bağlam kapasitesi yapılandırıldığında uygulama metin,
şema, çıktı bütçesi ve ileti biçimi için yer ayırır. Yerel tokenizer verilmezse
UTF-8 baytı başına bir token ayrılır. Bu ihtiyatlı hesap gerçekte sığabilecek
bir metni de reddedebilir. Kapasite tanımsızsa metin eksiltilmeden gönderilir
ve sunucu hataları ile bitiş nedeni kontrol edilir. Sağlayıcının bildirimsiz
girdi kesintilerini önlemek için dağıtımın gerçek kapasitesini ve eşleşen
tokenizer dosyasını yapılandırın. Eksik sayfa, kesilmiş çıktı ve başarısız
doğrulama tam rapor olarak saklanmaz.

Probe sıfır retrieval kaynağıyla kısa sentetik soru gönderir; `/process` metin
soruları query transformation, retrieval/rerank ve kaynaklı cevap üretimi yapar.
OCR, sınıflandırma, evrak analizi, routing ve validation metin-soru yolunda çalışmaz.
Bu nedenle probe başarısı gerçek kaynaklı cevabın aynı sürede üretileceğini göstermez.
`evren_parameters` model, kaynak sayısı ve güvenli üretim ayarlarını;
`evren_attempt_start` etkin deneme ve kalan süreyi loglar. Giriş tokenları
yanıt alınmadan bilinmiyorsa `unknown` yazılır; karakter sayısı token sayısı diye
sunulmaz. Yanıt alındığında provider usage tokenları ayrıca loglanır.

HTTP 200 tek başına kaynaklı rapor üretildiğini kanıtlamaz. Yeni
`process_complete` logundaki `answer_present` ve `sources` alanları boş retrieval
sonucunu ayırt eder. Bunlar hukuki doğruluk veya raporun eksiksizliğini kanıtlamaz.
Timeout hata mesajları rapor alanından ayrı `role=alert` hata kartında gösterilir;
kaynak/resmi yazı/rapor kopyalama aksiyonları hata kartında gizlenir.

### Aşama bazında canlı tanı

`storage/diagnostics/evren_requests.log` artık INFO seviyesindeki güvenli runtime
ve API olaylarını da dönen dosyada saklar (1 MB, iki yedek). `pipeline_id`, bir
`/process` isteğini completion kimlikleriyle eşler. `query_transform`,
`history_compression`, `rag_answer` ve `document_legal` ayrı kaydedilir. Deadline satırı
aşamayı içerir. Eski terminal çıktısı dosyaya yazılmamışsa geriye dönük kurtarılmaz.
Expert yanıtta `finish_reason=length` artık 502 hatasıdır: kesilmiş içerik
başarılı rapor olarak kaydedilmez. Vatandaş yanıtı davranışı korunur.

Hukukçu Modu'nda belgeye ilişkin hukuki sorular, seçili belge bilgileri ve açık atıflarla
doğrudan yerel arama yapar.
Atıf kontrolü başarısız olursa ilgili kaynakta eşleşen bağımsız hukuki paragraflar
korunur ve rapora bir kapsam notu eklenir. Kullanılabilir paragraf yoksa mevzuat
sonucunun doğrulanamadığı bildirilir ve belgeyi okuma aşamasında elde edilen bulgular korunur.

OCR veya orkestratörün diğer modellerini yüklemeden, yerel önbellekteki RAG
modelleriyle aynı kamuya açık kısa soruyu karşılaştırmak için:

```powershell
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.diagnose_evren --live
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.diagnose_evren --live --stream-only --max-tokens 2048
```

Bu komutlar gerçek Evren isteği yapar; ilk komut bağlantı/kaynaksız/kaynaklı,
ikincisi kaynaklı streaming ölçümüdür. Deneme başına retry kapalıdır. Sonuçlar
`storage/diagnostics/evren-*/results.json` içinde içerik taşımayan sayısal
ölçümlerdir. Non-stream süre, bağlantı/TLS tamamlanma süreleri ve stream ilk
token süresi ayrı tutulur. Streaming başlıklarının açılması tamamlanmış rapor
olarak loglanmaz. Bu araç `/process` HTTP endpoint'ini başlatmaz; üretimdeki
`run_real_rag` fonksiyonunu AST'den aynen çalıştırıp aynı generation girdisini
kurar. Hukuki yanıt doğruluğunu onaylamaz ve UI streaming'ini etkinleştirmez.

### Expert rapor kalitesi

Konu ve Yönetici Özeti temel bölümlerdir. Diğer bölümler, ilgili ve kaynaklarla
desteklenen içerik bulunduğunda eklenir. Uzunluk soru ve kaynaklara göre belirlenir.
Konu başlığına göre bulunan
hükümlere ek olarak hybrid aramada ilişkili kaynaklar aranır. Rapor üretimi
kısa sorularda da çalışır.

Tekrarlanan expert stil/kaynak talimatları sadeleştirilmiştir; vatandaş promptu
korunur. Son sayısal atıf kontrolü metadata ile modelin gördüğü ilk 1800
karakterlik kaynak kesitindeki açık kanun/madde kimliklerini birlikte kullanır.
Örtüşen chunk'ta metadata Madde 145 olsa da görünür metindeki Madde 146/147
kabul edilir. Ek/Geçici madde türleri ayrı tutulur. Kimliği kaynaklarda bulunmayan
atıflar `source_mismatch` 502 ile reddedilir; başarısız içerik başarılı rapor
olarak kaydedilmez. Bu kontrol bütün hukuki iddiaların anlamını doğrulamaz.

Canlı A/B aracı aynı retrieval sonucunu tek çalışma boyunca sabit tutar:

```powershell
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.benchmark_expert --live
```

Önceki kodun iki snapshot'ı gerekir (`--before-service`, `--before-workflow`).
Bu çalışma dizininde bunlar `storage/diagnostics/concise-ab/` altındadır.
Eski/2048, kısa/2048 ve kısa/1536 çağrıları tek denemeyle yapılır. Kaynak
fingerprint'i her sonuçta kayıtlıdır; farklı çalışmalarda retrieval sonucu
değişebilir. `metadata_only_unmatched_*` yalnız metadata eşleşmesidir;
metindeki diğer maddeleri kapsayan asıl denetim `source_identity_check` alanıdır.
Eski sonuç dosyalarındaki `unsupported_*` alanları da yalnız metadata kontrolüdür.
Sonuçlar içerik taşımayan ölçümler olarak `storage/diagnostics/concise-ab-*/` içine
yazılır. HTTP sonucu gerçek Evren çağrısı yapan izole ASGI `/process` fixture'ına
aittir; telemetry/dashboard yan etkileri ve OCR model kurulumu devre dışıdır.
Bir denemedeki hızlanma genel gecikme veya hukuki doğruluk garantisi değildir.

Timeout 504, istek sınırı 429, bağlantı/geçici servis hatası 503, servis tarafından
reddedilen diğer istekler 502 ve güvenli Türkçe açıklamayla döner. Stream başladıktan
sonra HTTP durum kodu değiştirilemez; hata halinde yeni token/protokol eklenmeden
bağlantı kesilir. Başarılı yanıt ve kaynak şemaları korunur.

Yeni Evren ölçüm logları yalnızca yerel istek kimliği, süre, deneme sayısı, bağlantı/okuma timeout
aşaması, mesaj/karakter sayısı, UTF-8 JSON boyutu, çıktı bütçesi ve varsa gerçek
kullanım tokenlarını içerir. JSON bayt sayısı bir token veya bağlam kapasitesi
ölçümü değildir. Bu katman anahtar, belge metni ve upstream hata gövdesini loglamaz.

Proje kökünden çalıştırılan aşağıdaki kontrol OCR/RAG modellerini yüklemez ve
varsayılan olarak tamamen çevrimdışıdır:

```powershell
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.check_evren --max-tokens 1536
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.check_evren --simulate timeout
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.check_evren --simulate truncated
```

`timeout` simülasyonu hata çıkışı; `truncated` simülasyonu eksik bölüm veya
`finish_reason=length` nedeniyle sıfırdan farklı çıkış kodu üretmelidir.

Gerçek bağlantı kontrolü **yalnızca `--live` açıkça verilirse** yapılır. Bu kontrol
sentetik, kaynaksız bir soru gönderir; gerçek belge ile gecikme veya hukuki doğruluk
testinin yerini tutmaz. Önce 1536 ile başlayıp `finish_reason`, `sections_complete`,
token kullanımı ve süreyi inceleyin. Kesilme varsa aynı soruyu 2048 ile karşılaştırın:

```powershell
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.check_evren --live --max-tokens 1536
.\.venv\Scripts\python.exe -B -m agents.mevzuat_rag.check_evren --live --max-tokens 2048
```

Teşhis aracı yalnızca RAG'nin Evren istemcisini ölçer. Yüklenen belgenin anlaşılması ve
semantik doğrulama kendi aşama bütçelerini kullanır. Gerçek gateway'in çıktı sınırı
ve sağlayıcı gecikmesinin nedeni ayrıca ölçülmelidir.
