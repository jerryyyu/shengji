// GLSL used by world.js.
export const NOISE = `
float h11(float p){p=fract(p*.1031);p*=p+33.33;p*=p+p;return fract(p);}
float h21(vec2 p){vec3 q=fract(vec3(p.xyx)*.1031);q+=dot(q,q.yzx+33.33);return fract((q.x+q.y)*q.z);}
vec2 h22(vec2 p){vec3 q=fract(vec3(p.xyx)*vec3(.1031,.1030,.0973));q+=dot(q,q.yzx+33.33);return fract((q.xx+q.yz)*q.zy);}
float h31(vec3 p){p=fract(p*.1031);p+=dot(p,p.zyx+31.32);return fract((p.x+p.y)*p.z);}
float vn2(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(h21(i),h21(i+vec2(1,0)),f.x),mix(h21(i+vec2(0,1)),h21(i+vec2(1,1)),f.x),f.y);}
float vn3(vec3 p){vec3 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
 return mix(mix(mix(h31(i),h31(i+vec3(1,0,0)),f.x),mix(h31(i+vec3(0,1,0)),h31(i+vec3(1,1,0)),f.x),f.y),mix(mix(h31(i+vec3(0,0,1)),h31(i+vec3(1,0,1)),f.x),mix(h31(i+vec3(0,1,1)),h31(i+vec3(1,1,1)),f.x),f.y),f.z);}
float fbm(vec2 p){float a=.5,s=0.;for(int i=0;i<4;i++){s+=a*vn2(p);p=p*2.03+17.;a*=.5;}return s;}
`;

// The wet window: rain on the glass, swaying bamboo and the lane behind.
export const GLASS_V = `varying vec3 vW;varying vec2 vP;void main(){vec4 w=modelMatrix*vec4(position,1.);vW=w.xyz;vP=w.xy;gl_Position=projectionMatrix*viewMatrix*w;}`;
export const GLASS_F = `
uniform sampler2D tSky,tWarm,tBamboo;uniform float uT,uRain,uClear,uDawn,uWarm,uWind,uFlash;uniform vec3 uSky,uPlate;uniform vec4 uGust;varying vec3 vW;varying vec2 vP;
${NOISE}
// Height of water on the glass. Fixed beads plus runners that slide down their own column.
float beads(vec2 p,float s,float seed,float keep){vec2 q=p*s,i=floor(q);float m=0.;
 vec2 r=h22(i+seed);float on=step(1.-keep,h21(i+seed*3.1));vec2 c=.5+(r-.5)*.62;float rad=mix(.10,.32,r.x*r.y+.15);
 vec2 d=(q-i-c)*vec2(1.,.82);m=max(0.,1.-dot(d,d)/(rad*rad));return sqrt(m)*rad*on/s;}
float runner(vec2 p){float s=3.1;vec2 q=vec2(p.x*s,p.y*.42);float i=floor(q.x),r=h11(i+7.);float sp=.05+.09*r;float y=q.y+uT*sp+r*9.;float j=floor(y),f=fract(y);
 float k=h21(vec2(i,j));if(k>.55*uRain)return 0.;float head=.18+.5*smoothstep(0.,1.,fract(uT*.03+k*7.))*0.;
 float wob=(vn2(vec2(p.y*3.+k*40.,i))-.5)*.42;float x=fract(q.x)-.5-wob*.8-(r-.5)*.3;float yy=(f-head)/.42;
 float d=1.-(x*x/(s*s)*900.+max(-yy,yy*.55)*max(-yy,yy*.55)*620.);float m=sqrt(max(0.,d))*.030;
 float tr=smoothstep(.95,.2,f)*step(head,f);float tl=fract(p.y*11.+k*5.)-.5;float t2=1.-(x*x/(s*s)*4200.+tl*tl*9.);return max(m,sqrt(max(0.,t2))*.013*tr);}
float water(vec2 p){float k=clamp(uRain*1.2,0.,1.);float dn=smoothstep(.30,.72,vn2(p*1.7+3.))*.9+.1;float h=beads(p,15.,1.,(.30*k+.10*(1.-k)*uClear)*dn);h=max(h,beads(p+3.7,31.,5.,.16*k*dn));h=max(h,beads(p+1.3,7.5,9.,.12*k));return max(h,runner(p)*k);}
vec3 lane(vec3 ro,vec3 rd){float t=(-60.-ro.z)/rd.z;vec3 p=ro+rd*t;vec2 a=vec2(p.x,p.y-3.)/64.;vec2 uv=vec2(.5+(a.x*uPlate.x+uPlate.y)/2.6,.5+(a.y*uPlate.x+uPlate.z)/1.3);
 // hanging lanterns drift with the gusts
 float sw=0.;for(int i=0;i<4;i++){float cx=i==0?.247:i==1?.372:i==2?.741:.857;vec2 d=uv-vec2(cx,.445);float m=smoothstep(.026,.012,abs(d.x))*smoothstep(-.075,-.05,d.y)*smoothstep(.055,.0,d.y);sw+=m*(.05-d.y)*.075*sin(uT*1.3+float(i)*1.9)*uWind;}
 uv.x+=sw;uv=clamp(uv,.001,.999);vec3 A=texture2D(tSky,uv).rgb;A*=A;vec3 B=texture2D(tWarm,uv).rgb;B=B*B*3.;
 // someone still up, crossing behind the paper now and then
 float cyc=fract(uT/47.),px=mix(.752,.852,smoothstep(.30,.62,cyc)*1.25-.12);vec2 q=(uv-vec2(px,.37))*vec2(2.,1.);float body=min(length(q-vec2(0.,.052+.002*sin(uT*5.)))-.019,length(vec2(q.x,max(abs(q.y+.035)-.05,0.)))-.028);
 float win=step(.770,uv.x)*step(uv.x,.836)*step(.295,uv.y)*step(uv.y,.482);B*=1.-.72*win*smoothstep(.012,-.008,body);
 float fl=1.+.05*sin(uT*7.+uv.x*90.)*sin(uT*3.1+uv.x*31.);
 float up=smoothstep(.70,.95,uv.y);vec3 c=A*uSky*(1.+uFlash*7.)+B*uWarm*fl;
 // stars and moon once the rain has gone
 float sky=smoothstep(.735,.80,uv.y);vec2 g=uv*vec2(260.,130.),gi=floor(g);float st=step(.985,h21(gi))*smoothstep(.10,.0,length(fract(g)-.5))*(.6+.4*sin(uT*2.+h21(gi)*40.));c+=sky*st*uClear*.5;
 vec2 mo=(uv-vec2(.600,.835))*vec2(2.,1.);float md=length(mo);c+=uClear*(vec3(1.,.95,.82)*1.7*smoothstep(.034,.031,md)*(.82+.18*vn2(uv*95.))+vec3(.55,.62,.8)*.42*exp(-md*11.));
 // sunrise at the end of the lane
 {vec2 s=(uv-vec2(.512,.765))*vec2(2.,1.);float d=length(s*vec2(.55,1.));float up=smoothstep(.735,.80,uv.y);c=mix(c,c*vec3(1.05,.80,.72),uDawn*(1.-up));c+=uDawn*up*(vec3(1.9,.74,.24)*exp(-d*2.6)+vec3(.55,.20,.16)*exp(-(uv.y-.76)*11.));c+=uDawn*vec3(1.5,.62,.20)*exp(-d*d*60.)*.8;c=mix(c,vec3(5.,3.3,1.7),uDawn*(1.-smoothstep(.044,.050,length((uv-vec2(.512,.815))*vec2(2.,1.)))));}
 return c;}
void main(){vec3 ro=cameraPosition,rd=normalize(vW-ro);vec2 p=vP;float e=.004;float h=water(p),hx=water(p+vec2(e,0.)),hy=water(p+vec2(0.,e));vec2 n=vec2(h-hx,h-hy)/e;float w=smoothstep(.0005,.004,h);
 vec3 r2=normalize(rd+vec3(n*vec2(1.,1.)*.55*w,0.));if(w>.0)r2.y=mix(r2.y,-r2.y*.4+.02,w*.35);vec3 c=lane(ro,r2);
 // rain falling between the glass and the far eaves
 float rr=0.;for(int i=0;i<3;i++){float f=float(i),s=26.+f*22.;vec2 q=vec2((rd.x/-rd.z)*s+(rd.y/-rd.z)*s*.05*(1.+uGust.x),(rd.y/-rd.z)*(2.2+f)+uT*(4.6-f*.8));float id=h11(floor(q.x)+f*31.);q.y+=id*13.;float cy=h21(vec2(floor(q.x),floor(q.y)));float x=abs(fract(q.x)-.5);rr+=step(.62,cy)*smoothstep(.10,.0,x)*smoothstep(0.,.25,fract(q.y))*smoothstep(.6,.25,fract(q.y))*(.5-.12*f);}
 c+=rr*uRain*(uSky*.35+vec3(.10,.06,.03)*uWarm*.35)*(1.-w);
 // two stands of bamboo close to the glass
 for(int i=0;i<2;i++){float f=float(i);float z=-7.6-f*1.2,t=(z-ro.z)/r2.z;vec3 b=ro+r2*t;vec2 uv=i==0?vec2((b.x+7.6)/5.4,(b.y+1.6)/5.4):vec2(1.-(b.x-2.9)/5.0,(b.y+1.9)/5.6);
  float gust=uWind*(.55+.45*sin(uT*.43+f*2.)+uGust.x);float hgt=clamp(uv.y,0.,1.);uv.x-=(.022*gust*sin(uT*1.1+f*1.7+hgt*1.4)+.012*gust)*hgt*hgt*1.6;uv+=vec2(sin(uT*3.7+uv.y*21.+uv.x*9.),cos(uT*3.1+uv.x*23.))*.0016*gust;
  if(uv.x>.002&&uv.x<.998&&uv.y>.002&&uv.y<.998){vec4 t4=texture2D(tBamboo,uv);vec3 bc=t4.r*t4.r*vec3(.62,.80,.42)*uSky*(1.7+uFlash*8.)+t4.g*t4.g*vec3(1.,.72,.34)*.22;c=mix(c,bc,smoothstep(.25,.75,t4.a)*step(uv.x,.985));}}
 // the glass itself: a faint film, bright rims on the drops, reflected lamplight
 c=c*(.90+.10*(1.-w))+w*max(0.,n.y*.5+.2)*(uSky*.45+vec3(.35,.19,.08)*.10);c+=vec3(1.,.62,.3)*.006*smoothstep(3.,0.,p.y);
 gl_FragColor=vec4(c,1.);}`;

export const POST_V = `varying vec2 v;void main(){v=uv;gl_Position=vec4(position.xy,0.,1.);}`;
// First downsample keeps only what is out of focus in alpha, so near things never bleed into the blur.
export const DOWN0_F = `uniform sampler2D t,d;uniform vec2 px;uniform vec4 foc;varying vec2 v;
float lin(float z){return foc.z*foc.w/(foc.w-z*(foc.w-foc.z));}
void main(){vec4 s=vec4(0.);for(int i=0;i<4;i++){vec2 o=vec2(i%2,i/2)*2.-1.;vec2 u=v+o*px;vec3 c=min(texture2D(t,u).rgb,vec3(14.));float k=smoothstep(foc.x,foc.y,lin(texture2D(d,u).r));s+=vec4(c*(k+.0001),k+.0001);}gl_FragColor=s*.25;}`;
export const DOWN1_F = `uniform sampler2D t;uniform vec2 px;varying vec2 v;void main(){vec4 s=vec4(0.);for(int i=0;i<4;i++){vec2 o=vec2(i%2,i/2)*2.-1.;s+=min(texture2D(t,v+o*px),vec4(14.));}gl_FragColor=s*.25;}`;
export const BLUR_F = `uniform sampler2D t;uniform vec2 dir;varying vec2 v;void main(){vec4 s=texture2D(t,v)*.1964;s+=(texture2D(t,v+dir*1.41)+texture2D(t,v-dir*1.41))*.2969;s+=(texture2D(t,v+dir*3.29)+texture2D(t,v-dir*3.29))*.0945;s+=(texture2D(t,v+dir*5.18)+texture2D(t,v-dir*5.18))*.0104;gl_FragColor=s;}`;
// Bokeh: a disc of taps on the half-size far layer.
export const BOKEH_F = `uniform sampler2D t;uniform vec2 px;uniform float rad;varying vec2 v;void main(){vec4 s=texture2D(t,v);float w=1.;for(int i=0;i<28;i++){float a=float(i)*2.39996,r=sqrt((float(i)+.5)/28.);vec4 c=texture2D(t,v+vec2(cos(a),sin(a))*r*rad*px);float k=1.+dot(c.rgb,vec3(.6));s+=c*k;w+=k;}gl_FragColor=s/w;}`;
export const FINAL_F = `uniform sampler2D t,d,far,b1,b2;uniform vec4 foc;uniform float uT,dof,vig,expo,fade;uniform vec3 grade;varying vec2 v;
float lin(float z){return foc.z*foc.w/(foc.w-z*(foc.w-foc.z));}
float h(vec2 p){vec3 q=fract(vec3(p.xyx)*.1031);q+=dot(q,q.yzx+33.33);return fract((q.x+q.y)*q.z);}
vec3 tone(vec3 x){ // filmic curve on a mix of channels and peak, so warm light keeps its hue
 vec3 a=(x*(2.51*x+.03))/(x*(2.43*x+.59)+.14);float p=max(x.r,max(x.g,x.b));float q=(p*(2.51*p+.03))/(p*(2.43*p+.59)+.14);return clamp(mix(a,x/max(p,1e-4)*q,.35),0.,1.);}
void main(){vec3 c=texture2D(t,v).rgb;float k=smoothstep(foc.x,foc.y,lin(texture2D(d,v).r))*dof;vec4 f=texture2D(far,v);c=mix(c,f.rgb/max(f.a,1e-4),smoothstep(0.,.35,k));
 vec3 bl=texture2D(b1,v).rgb*.55+texture2D(b2,v).rgb*.45;c+=(bl-c*.0)*.045;
 c*=expo;vec2 q=(v-.5)*vec2(1.,.92);c*=1.-vig*smoothstep(.12,.72,dot(q,q)*1.6);c=tone(c*.92);c=pow(c,vec3(1./2.2));float l=dot(c,vec3(.3,.59,.11));c=mix(c,c*grade,1.-l);
 c+=(h(v*vec2(1733.,977.)+fract(uT)*91.)-.5)*.022*(1.-l*.6);gl_FragColor=vec4(c*fade,1.);}`;
