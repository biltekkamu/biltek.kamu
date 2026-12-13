import os,sys,json,hashlib,time
from pathlib import Path
d=Path(__file__).resolve().parent
sys.path.insert(0,str(Path.cwd()))
os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",ANONYMIZED_TELEMETRY="False",PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",EVREN_MODEL="gemma3:4b",EVREN_BASE_URL="http://127.0.0.1:11435/v1",EVREN_API_KEY="offline")
import pymupdf as fitz
def pdf(name,pages):
 path=d/(name+'.pdf')
 if path.exists():return
 doc=fitz.open()
 for page in pages:
  p=doc.new_page()
  assert p.insert_textbox((36,36,560,808),page,fontsize=11,fontname='arial',fontfile='C:/Windows/Fonts/arial.ttf')>0
 doc.save(path)
pdf('talimat',[
"""ARŞİV ERİŞİM TALİMATI
Madde 1 – Bu talimatın amacı araştırmacıların arşiv kayıtlarına erişimini düzenlemektir. Yalnızca bu talimatın ekindeki envanterde bulunan kayıtlar kapsamdadır.
Madde 2 – Araştırmacı, başvuru formunu imzalayarak arşiv birimine verir. Formda araştırmanın amacı ve kayıt kodu bulunur. Kod eksikse birim başvuruyu tamamlanmak üzere iade eder.
Madde 3 – Arşiv birimi eksiksiz başvuruyu aldıktan sonra 12 iş günü içinde yazılı cevap verir. İade edilen başvuruda bu süre, eksikler giderilip form yeniden teslim edildiğinde başlar.
Madde 4 – Erişim izni yalnızca inceleme salonunda geçerlidir. İzin, kaydın kopyalanması veya yayımlanması hakkını vermez.""",
*["EK – KAYIT ENVANTERİ\n"+"\n".join(f"Kayıt kodu A{i} | {['Harita','Fotoğraf','Plan'][i%3]} koleksiyonu | Kuzey arşivi | Sıra {i}" for i in range(a,a+34)) for a in (1,35,69)],
"""İSTİSNALAR VE SONUÇLAR
Madde 5 – Koruma altındaki asıllar inceleme salonuna çıkarılmaz. Araştırmacıya sadece dijital kopya ekrandan gösterilir. Bu istisna kopya alma izni sağlamaz.
Madde 6 – İzinsiz çoğaltma tespit edilirse erişim izni geri alınır. Arşiv birimi gerekçeyi başvurana yazılı olarak bildirir.
Geçici Madde 1 – Yürürlük tarihinden önce yapılmış başvurularda cevap süresi 20 iş günüdür. Bu başvurularda Madde 3 uyarınca belirlenen 12 iş günlük süre uygulanmaz.
Madde 7 – Talimat duyuru tarihinde yürürlüğe girer."""])
pdf('sozlesme',["""BAKIM SÖZLEŞMESİ
Madde 1 – Yüklenici cihazları her ay kontrol eder ve kontrol tutanağını teslim eder.
Madde 2 – Tutanak imzalanmadan ücret ödenmez. Kurum, eksik tutanağı düzeltme için yükleniciye iade eder."""])
pdf('karar',["""KURUL KARARI
Konu: Kütüphane çalışma düzeni
Kurul, sınav haftasında okuma salonunun cumartesi günü açık tutulmasına karar vermiştir. Ödünç verme birimi bu uygulamanın dışındadır. Müdürlük yeni saatleri panoda ilan eder."""])
from backend.app import app
from fastapi.testclient import TestClient
import agents.evrak_analiz.agent as agent
original=agent.invoke_structured
def record(*a,**kw):
 r=original(*a,**kw)
 if isinstance(r,dict) and r.get("raw"):
  (d/(sys.argv[1]+'-'+path.stem+'-raw.txt')).write_text(str(r['raw'].content),encoding="utf8")
 return r
agent.invoke_structured=record
q="Bu belgeyi ayrıntılı açıkla. Önemli hükümleri, koşulları, istisnaları ve sonuçlarını birbiriyle ilişkilendir."
with TestClient(app) as c:
 for name in sys.argv[2:]:
  path=d/name
  data=path.read_bytes()
  print('START',name,flush=True)
  r=c.post('/process',files={'file':(name,data)},data={'mode':'expert','question':q})
  j=r.json()
  out=d/(sys.argv[1]+'-'+path.stem)
  out.with_suffix('.json').write_text(json.dumps(dict(status=r.status_code,sha256=hashlib.sha256(data).hexdigest(),question=q,result=j),ensure_ascii=False,indent=2),encoding='utf8')
  answer=(j.get('rag') or {}).get('answer') or j.get('detail') or ''
  out.with_suffix('.md').write_text(answer,encoding='utf8')
  print(r.status_code,j.get('document_review'),answer,flush=True)
