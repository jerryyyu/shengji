import sys, json, re, numpy as np, onnxruntime as ort, soundfile as sf
from kokoro_onnx.tokenizer import Tokenizer
V=sys.argv[1]; SPEED=float(sys.argv[2]); OUT=sys.argv[3]
# id, text. {spoken|shown} overrides a word's phonemes via [..]
L=json.load(open('script.json'))
tk=Tokenizer(); s=ort.InferenceSession('kk/ts.onnx'); print([i.name for i in s.get_inputs()],[o.name for o in s.get_outputs()])
if V.endswith('.bin'): vo=np.fromfile(V,dtype=np.float32).reshape(-1,1,256)
else: vo=np.load('kk/voices.bin')[V]
from kokoro_onnx.config import DEFAULT_VOCAB as VOC
SAY={'Shengji':'ʃˈʌŋʤˌi','Shengji,':'ʃˈʌŋʤˌi,','Shengji.':'ʃˈʌŋʤˌi.'}
res=[]
for ln in L:
    ws=ln['say'].replace('~','\u00a0').replace('Sheng Ji','Sheng\u00a0Ji').split(' '); full=tk.phonemize(' '.join(ws).replace('Sheng\u00a0Ji','Banana').replace('\u00a0',' ').replace('Shengji','Banana'),'en-us')
    full=re.sub(r'b[ɐə]nˈ[æɑ]ː?nə','ʃˈʌŋʤˈi',full)
    ids=[c for c in full if c in VOC]; tok=[0]+[VOC[c] for c in ids]+[0]
    r=s.run(None,{s.get_inputs()[0].name:np.array([tok],dtype=np.int64),'style':vo[len(ids)].reshape(1,256).astype(np.float32),'speed':np.array([ln.get('speed',1)*SPEED],dtype=np.float32)})
    a=r[0].reshape(-1); d=r[1].reshape(-1).astype(float); u=len(a)/d.sum(); st=np.concatenate([[0],np.cumsum(d)])*u/24000
    words=[];cur=None
    for i,c in enumerate(ids):
        if c==' ': cur=None; continue
        if c in ',.?!:;—': continue
        if cur is None: cur=[st[i+1],st[i+2]]; words.append(cur)
        cur[1]=st[i+2]
    on=np.where(np.abs(a)>.01)[0]; a0,a1=on[0],on[-1]
    cut=max(0,a0-240); end=min(len(a),a1+1400); a=a[cut:end].copy(); a[-600:]*=np.linspace(1,0,600)
    sf.write(f"{OUT}_{ln['id']}.wav",a,24000)
    ok='' if len(words)==len(ws) else f'  !! {len(words)} vs {len(ws)} {full}'
    res.append(dict(id=ln['id'],say=ws,dur=len(a)/24000,words=[[max(0,x-cut/24000),y-cut/24000] for x,y in words])); print(ln['id'],round(len(a)/24000,2),full if ln['id']=='hook' else '',ok)
json.dump(res,open(OUT+'.json','w')); print('total',sum(r['dur'] for r in res))
