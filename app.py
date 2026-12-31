import os,re,json,time,hmac,hashlib,secrets,threading
from pathlib import Path
from flask import Flask,request,session,jsonify
from google import genai
from google.genai import types

TK=os.environ.get('ADMIN_USER','PX05')
MK=os.environ['ADMIN_PASSWORD']  # bắt buộc đặt, không để mật khẩu trong mã
MODEL=os.environ.get('MODEL','gemini-3.8-flash')
GOC=Path(__file__).parent
DB=os.environ.get('DATABASE_URL')  # Postgres ngoài: tài liệu còn nguyên khi máy chủ khởi động lại
KHO=Path(os.environ.get('DATA_DIR',GOC/'data'))/'tailieu.json'
if DB:
    import psycopg
elif os.environ.get('RENDER'):
    raise SystemExit('Chưa đặt DATABASE_URL: trên Render tài liệu sẽ bị mất.')
else:
    KHO.parent.mkdir(parents=True,exist_ok=True)
QUYTAC=(GOC/'quytac.txt').read_text(encoding='utf-8')
app=Flask(__name__,static_folder='static')
app.config.update(SECRET_KEY=os.environ.get('SECRET_KEY') or secrets.token_hex(32),MAX_CONTENT_LENGTH=5_000_000,
  SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Strict',
  SESSION_COOKIE_SECURE=os.environ.get('HTTPS')=='1',PERMANENT_SESSION_LIFETIME=3600)
if os.environ.get('TRUST_PROXY')=='1':
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1)
ai=genai.Client()  # đọc GEMINI_API_KEY
khoa=threading.Lock(); luot={}; sai=[]

TOIDA_NGAY=int(os.environ.get('GIOI_HAN_NGAY','20'))  # số câu/ngày cho một địa chỉ mạng
dem={}
def loi(msg,ma): return jsonify(loi=msg),ma
def dia_chi():
    # trên Render, địa chỉ thật của người dùng nằm ở header CF-Connecting-IP
    return (os.environ.get('RENDER') and request.headers.get('CF-Connecting-IP')) or request.remote_addr
def qua_han(loai,toida,giay):
    k=(loai,dia_chi()); now=time.time()
    with khoa:
        ds=[t for t in luot.get(k,[]) if now-t<giay]; ds.append(now); luot[k]=ds
    return len(ds)>toida
def sql(lenh,ts=()):
    with psycopg.connect(DB,connect_timeout=15) as c:
        cur=c.execute(lenh,ts)
        return cur.fetchall() if cur.description else []
if DB: sql('CREATE TABLE IF NOT EXISTS tailieu(id text PRIMARY KEY, ten text NOT NULL, nd text NOT NULL)')
if DB: sql('CREATE TABLE IF NOT EXISTS luot(ngay text, ai text, so int NOT NULL, PRIMARY KEY(ngay,ai))')
def dem_ngay(them):
    ngay=time.strftime('%Y-%m-%d',time.gmtime(time.time()+7*3600))  # ngày theo giờ Việt Nam
    ai_hoi=hashlib.sha256((app.config['SECRET_KEY']+dia_chi()).encode()).hexdigest()[:24]
    if DB:
        return sql('INSERT INTO luot VALUES(%s,%s,%s) ON CONFLICT(ngay,ai) DO UPDATE SET so=luot.so+EXCLUDED.so RETURNING so',(ngay,ai_hoi,them))[0][0]
    with khoa:
        dem[ngay,ai_hoi]=dem.get((ngay,ai_hoi),0)+them
        return dem[ngay,ai_hoi]
def doc():
    if DB: return [{'id':i,'ten':t,'nd':n} for i,t,n in sql('SELECT id,ten,nd FROM tailieu ORDER BY ten')]
    return json.loads(KHO.read_text(encoding='utf-8')) if KHO.exists() else []
def ghi(ds):
    tam=KHO.with_suffix('.tmp'); tam.write_text(json.dumps(ds,ensure_ascii=False),encoding='utf-8'); tam.replace(KHO)
def luu_mot(ma,ten,nd):
    if DB:
        sql('INSERT INTO tailieu VALUES(%s,%s,%s) ON CONFLICT(id) DO UPDATE SET ten=EXCLUDED.ten, nd=EXCLUDED.nd',(ma,ten,nd))
    else:
        with khoa: ghi([d for d in doc() if d['id']!=ma]+[{'id':ma,'ten':ten,'nd':nd}])
def xoa_mot(ma):
    if DB: sql('DELETE FROM tailieu WHERE id=%s',(ma,))
    else:
        with khoa: ghi([d for d in doc() if d['id']!=ma])

@app.get('/')
def trang(): return app.send_static_file('index.html')

@app.post('/api/login')
def login():
    if qua_han('login',5,900): return loi('Thử quá nhiều lần, chờ 15 phút.',429)
    j=request.get_json(silent=True) or {}
    now=time.time()
    with khoa: sai[:]=[t for t in sai if now-t<3600]
    if len(sai)>=20: return loi('Đăng nhập tạm khoá, thử lại sau.',429)
    dung_tk=hmac.compare_digest(str(j.get('u','')).encode(),TK.encode())
    dung_mk=hmac.compare_digest(str(j.get('mk','')).encode(),MK.encode())
    if not (dung_tk and dung_mk):
        sai.append(now); return loi('Sai tên đăng nhập hoặc mật khẩu.',401)
    session['admin']=True; session.permanent=True; return jsonify(ok=True)

@app.post('/api/logout')
def logout(): session.clear(); return jsonify(ok=True)

@app.get('/api/tailieu')
def xem():
    if not session.get('admin'): return loi('Cần đăng nhập.',401)
    return jsonify(doc())

@app.post('/api/tailieu')
def luu():
    if not session.get('admin'): return loi('Cần đăng nhập.',401)
    j=request.get_json(silent=True) or {}
    ten,nd=str(j.get('ten','')).strip(),str(j.get('nd','')).strip()
    if not ten or not nd: return loi('Thiếu tên hoặc nội dung.',400)
    luu_mot(str(j.get('id') or secrets.token_hex(8)),ten,nd)
    return jsonify(ok=True)

@app.delete('/api/tailieu/<ma>')
def xoa(ma):
    if not session.get('admin'): return loi('Cần đăng nhập.',401)
    xoa_mot(ma)
    return jsonify(ok=True)

def tim(q):
    tu=[w for w in re.split(r'\W+',q.lower()) if len(w)>1]
    cap=[a+' '+b for a,b in zip(tu,tu[1:])]; ds=[]
    for d in doc():
        for i in range(0,len(d['nd']),2500):
            s=d['nd'][i:i+3000]; l=(d['ten']+' '+s).lower()
            ds.append((sum(w in l for w in tu)+3*sum(c in l for c in cap),d['ten'],s))
    ds.sort(key=lambda x:-x[0])
    return '\n---\n'.join(f'[Văn bản: {t}]\n{s}' for _,t,s in ds[:8])

@app.post('/api/hoi')
def hoi():
    if qua_han('hoi',10,60): return loi('Bạn hỏi quá nhanh, vui lòng chờ một phút.',429)
    j=request.get_json(silent=True) or {}
    q=str(j.get('q','')).strip()[:1000]
    if not q: return loi('Chưa có câu hỏi.',400)
    if not doc(): return jsonify(tl='Kho chưa có tài liệu. Đề nghị quản trị viên cập nhật.')
    if dem_ngay(1)>TOIDA_NGAY: return loi(f'Ông/bà, anh/chị đã hỏi đủ {TOIDA_NGAY} câu hôm nay. Mời quay lại vào ngày mai.',429)
    truoc=[h for h in (j.get('hist') or [])[-4:] if isinstance(h,dict)]
    lich='\n'.join(f"Hỏi: {str(h.get('q',''))[:500]}\nĐáp: {str(h.get('a',''))[:600]}" for h in truoc)
    cu=str(truoc[-1].get('q',''))[:500] if truoc else ''
    try:
        r=ai.models.generate_content(model=MODEL,
          contents=f'TRÍCH ĐOẠN:\n{tim(cu+" "+q)}\n\nHỘI THOẠI TRƯỚC:\n{lich}\n\nCÂU HỎI: {q}',
          config=types.GenerateContentConfig(system_instruction=QUYTAC,max_output_tokens=4000))
    except Exception as e:
        app.logger.exception('Lỗi API')
        dem_ngay(-1)  # lỗi hệ thống thì không tính lượt
        ma=f"{getattr(e,'code','kết nối')} {getattr(e,'status','') or ''}".strip()
        return loi(f'Hệ thống đang bận, vui lòng thử lại. (mã lỗi: {ma})',502)
    return jsonify(tl=r.text or 'Chưa tạo được câu trả lời, vui lòng hỏi lại ngắn gọn hơn.')

if __name__=='__main__':
    from waitress import serve
    serve(app,host='0.0.0.0',port=int(os.environ.get('PORT','8000')))
