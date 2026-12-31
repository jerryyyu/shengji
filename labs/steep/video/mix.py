import json,subprocess,numpy as np,soundfile as sf
S=json.load(open('sfx.json'));n=int((S['TOTAL']+.2)*24000);v=np.zeros(n,'f4')
for k,l in S['LINES'].items():
    a,_=sf.read(f'a_{k}.wav',dtype='float32');i=int(l['t']*24000);v[i:i+len(a)]+=a[:n-i]
sf.write('vo.wav',v,24000)
import math,os,collections
o=np.zeros((n*2+48000*6,2),'f4');cnt=collections.Counter()
G={'clink':1.0,'dealfar':1.0,'deal':1.0,'tap':1.2}
for t,k,a in S['SFX']:
    arg=a
    if isinstance(a,float) and not a.is_integer() and 'pour' not in k: arg=math.floor(a*2+.5)/2
    arg='null' if arg is None else (str(int(arg)) if float(arg).is_integer() else repr(arg))
    key=f'{k}_{arg}'; have=[q for q in range(3) if os.path.exists(f'ev/{key}_{q}.raw')]
    if not have: print('missing',key); continue
    e=np.fromfile(f'ev/{key}_{have[cnt[key]%len(have)]}.raw','<i2').reshape(-1,2).astype('f4')/32768; cnt[key]+=1
    i=int(max(0,t)*48000); o[i:i+len(e)]+=e*G.get(k,1)
o=o[:n*2]; print('sfx peak',abs(o).max()); (np.clip(o,-1,1)*32767).astype('<i2').tofile('sfx.raw')
r='-f s16le -ar 48000 -ac 2 -i'.split()
f="[0]aresample=48000,highpass=f=80,acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=2,pan=stereo|c0=c0|c1=c0,asplit=3[v][k1][k2];[1]volume=1.5[s];[s][k1]sidechaincompress=threshold=0.05:ratio=2.5:attack=5:release=120[s2];[2]volume=1.7[m];[m][k2]sidechaincompress=threshold=0.03:ratio=4:attack=20:release=350[m2];[v]volume=1.25[v2];[v2][s2][m2]amix=inputs=3:normalize=0,afade=t=out:st=%.2f:d=0.5,loudnorm=I=-14:TP=-1.5:LRA=9,aresample=48000[o]"%(S['TOTAL']-.5)
subprocess.run(['ffmpeg','-v','error','-y','-i','vo.wav',*r,'sfx.raw',*r,'amb.raw','-filter_complex',f,'-map','[o]','-t',str(S['TOTAL']),'mix.wav'],check=True)
