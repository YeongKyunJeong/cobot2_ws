// 뇌와 로봇팔을 거리 함수로 만들어 빛을 비춰 그린다. 단위는 표지의 100픽셀, 카메라는 -z를 본다.
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>
#include <algorithm>
#include <random>
#include <string>
using namespace std;
struct V{float x,y,z;};
V operator+(V a,V b){return{a.x+b.x,a.y+b.y,a.z+b.z};} V operator-(V a,V b){return{a.x-b.x,a.y-b.y,a.z-b.z};}
V operator*(V a,float s){return{a.x*s,a.y*s,a.z*s};} V operator*(V a,V b){return{a.x*b.x,a.y*b.y,a.z*b.z};}
float dot(V a,V b){return a.x*b.x+a.y*b.y+a.z*b.z;} float len(V a){return sqrtf(dot(a,a));} V nrm(V a){return a*(1/len(a));}
float cl(float x,float a=0,float b=1){return x<a?a:x>b?b:x;} float mixf(float a,float b,float t){return a+(b-a)*t;} V mixv(V a,V b,float t){return a*(1-t)+b*t;}
float ss(float a,float b,float x){x=cl((x-a)/(b-a));return x*x*(3-2*x);}
float smin(float a,float b,float k){float h=cl(.5f+.5f*(b-a)/k);return mixf(b,a,h)-k*h*(1-h);}
const int NW=44; V K[NW]; float PH[NW]; V K2[NW]; const int G=230; const float GR=2.7f; vector<float> grid,gridB;
float waves(V p){V q=p+V{.10f*sinf(2.1f*p.y+1),.10f*sinf(2.3f*p.z+2),.10f*sinf(1.9f*p.x)};float s=0;for(int i=0;i<NW;i++)s+=cosf(dot(K[i],q)+PH[i]);return s*sqrtf(2.f/NW);}
float gridf(V p,const vector<float>&grid){float s=(G-1)/(2*GR);float x=cl((p.x+GR)*s,0,G-1.01f),y=cl((p.y+GR)*s,0,G-1.01f),z=cl((p.z+GR)*s,0,G-1.01f);int i=x,j=y,k=z;x-=i;y-=j;z-=k;
 auto g=[&](int a,int b,int c){return grid[((size_t)(k+c)*G+j+b)*G+i+a];};
 return mixf(mixf(mixf(g(0,0,0),g(1,0,0),x),mixf(g(0,1,0),g(1,1,0),x),y),mixf(mixf(g(0,0,1),g(1,0,1),x),mixf(g(0,1,1),g(1,1,1),x),y),z);}
float ell(V p,V r){V a{p.x/r.x,p.y/r.y,p.z/r.z},b{a.x/r.x,a.y/r.y,a.z/r.z};float k0=len(a),k1=len(b);return k0<1e-4f?-min(r.x,min(r.y,r.z)):k0*(k0-1)/k1;}
float capsule(V p,V a,V b,float r0,float r1){V pa=p-a,ba=b-a;float h=cl(dot(pa,ba)/dot(ba,ba));return len(pa-ba*h)-mixf(r0,r1,h);}
float cyl(V p,V c,V ax,float r,float h,float rd){V q=p-c;float y=dot(q,ax),x=len(q-ax*y);float dx=x-r+rd,dy=fabsf(y)-h+rd;return min(max(dx,dy),0.f)+hypotf(max(dx,0.f),max(dy,0.f))-rd;}
const V BC{2.98f,-3.42f,0}; float cy,sy,cp,sp;
V toBrain(V p){V q=p-BC;float y=q.y*cp+q.z*sp,z=-q.y*sp+q.z*cp;float x=q.x*cy+z*sy;z=-q.x*sy+z*cy;return{x,y,z};}
struct Hit{float d;int m;float f;};
// 뇌: 좌우 반구, 관자엽, 소뇌. 골은 파동 무늬가 0이 되는 곳이다.
Hit brain(V p,bool fine){V q=toBrain(p);float az=fabsf(q.z);V h{q.x,q.y,az};
 float c=ell(h-V{-.05f,.16f,.62f},{2.02f,1.42f,.98f}); c=smin(c,ell(h-V{-.95f,-.12f,.6f},{1.12f,1.08f,.86f}),.3f);
 float t=ell(h-V{-.28f,-.72f,.92f},{1.28f,.56f,.62f}); float lat=c-t; float d=smin(c,t,.07f);
 float cb=ell(h-V{1.36f,-1.0f,.40f},{.74f,.48f,.66f}); if(min(d,cb)>.35f)return{min(d,cb)-.2f,1,1};
 float f=fine?waves(q+V{0,0,q.z>0?0.f:7.f}):gridf(q,q.z>0?grid:gridB);
 float a=sqrtf(f*f+.004f); float bump=.185f*(1-expf(-1.5f*a))+.010f*sinf(q.x*11+3*sinf(q.y*5))*sinf(q.y*12+2*sinf(az*6)); d=d+.13f-bump; d=max(d,-(az-.035f)+0.f);
 (void)lat; float yy=q.y+.18f*q.x*q.x*.3f+.12f*sinf(q.x*1.7f); float w=fabsf(sinf(yy*27)); cb+=.035f-.05f*sqrtf(w+.01f);
 if(cb<d)return{cb,2,w}; return{d,1,f};}
V J[5],AX; 
Hit arm(V p){if(p.y>-4.75f)return{p.y+5.1f,3,0};Hit r{1e9f,3,0};auto add=[&](float d,int m){if(d<r.d)r={d,m,0};};
 V o=AX*.0f;V L=AX*.21f;
 // 뇌줄기를 감싸는 받침
 add(cyl(p,J[0]+V{0,.20f,0},{0,1,0},.27f,.055f,.025f),3);add(cyl(p,J[0]+V{0,.105f,0},{0,1,0},.235f,.04f,.01f),5);add(cyl(p,J[0]+V{0,-.01f,0},{0,1,0},.25f,.08f,.03f),3);
 for(int i=1;i<4;i++){float R=i==1?.30f:i==2?.265f:.19f,H=i==1?.34f:i==2?.36f:.24f;
  add(cyl(p,J[i],AX,R,H,.045f),3);add(cyl(p,J[i]+AX*(H+.012f),AX,R*.80f,.03f,.02f),4);add(cyl(p,J[i]+AX*(H+.03f),AX,R*.42f,.03f,.015f),3);add(cyl(p,J[i]+AX*(H-.075f),AX,R+.006f,.012f,.004f),5);}
 float b=capsule(p,J[0],J[1],.2f,.2f);add(b,3);
 V a1=J[1]-L*.35f,b1=J[2]-L*.35f;V u=nrm(b1-a1);float l1=capsule(p,a1,b1,.215f,.18f);l1=smin(l1,cyl(p,a1+u*.42f,u,.24f,.09f,.03f),.05f);add(l1,3);
 V m1=mixv(a1,b1,.62f);add(cyl(p,m1,u,.1965f,.014f,.004f),4);
 V a2=J[2]+L*.25f,b2=J[3]-L*.1f;V v=nrm(b2-a2);float l2=capsule(p,a2,b2,.17f,.135f);l2=smin(l2,cyl(p,a2+v*.40f,v,.195f,.08f,.03f),.05f);add(l2,3);add(cyl(p,mixv(a2,b2,.66f),v,.1505f,.012f,.004f),4);
 // 손과 펜
 V n=nrm(J[4]-J[3]);float T=len(J[4]-J[3]);add(cyl(p,J[3]+n*.2f,n,.105f,.06f,.02f),4);
 V sd=nrm(V{n.y,-n.x,0});for(float s:{-1.f,1.f})add(capsule(p,J[3]+n*.24f+sd*(s*.085f),J[3]+n*.40f+sd*(s*.058f),.032f,.022f),4);
 add(cyl(p,J[3]+n*((T-.17f+.1f)/2),n,.056f,(T-.17f-.1f)/2,.01f),6);
 V q=p-J[4];float h=dot(q,n*-1.f),rr=len(q-n*(-h));float co=max((rr-cl(h,0,.19f)*.29f)*.973f,max(-h,h-.19f));add(co,7);
 return r;}
float stem(V p){return capsule(p,J[0]+V{-.12f,1.1f,-.15f},J[0]+V{0,.2f,0},.36f,.215f)+.008f*sinf(atan2f(p.z,p.x-J[0].x)*9);}
Hit scene(V p,bool fine=false){Hit a=brain(p,fine),b=arm(p);float s=stem(p);if(s<a.d)a={smin(s,a.d,.08f),8,0};return a.d<b.d?a:b;}
V normal(V p){const float e=.004f;V k[4]={{1,-1,-1},{-1,-1,1},{-1,1,-1},{1,1,1}};V n{0,0,0};for(V&q:k)n=n+q*scene(p+q*e,true).d;return nrm(n);}
float shadow(V p,V l,float k){float r=1,t=.05f;for(int i=0;i<110&&t<5;i++){float d=scene(p+l*t).d;r=min(r,.5f+.5f*k*d/t);if(r<0)return 0;t+=cl(d*.45f,.012f,.25f);}r=cl(r);return r*r*(3-2*r);}
float occ(V p,V n){float o=0,s=1;for(int i=1;i<=6;i++){float h=.012f+.055f*i;o+=(h-scene(p+n*h).d)*s;s*=.78f;}return cl(1-1.35f*o);}
// 스튜디오 조명판이 비친 모습
V env(V d,float rough){float b=.05f+rough*.35f;V c=mixv({.012f,.022f,.055f},{.09f,.13f,.24f},ss(-.6f,1,d.y));
 auto box=[&](V n,float w){return ss(1-w-b,1-w+b,dot(d,nrm(n)));};c=c+V{2.6f,2.5f,2.35f}*box({-.75f,.8f,.55f},.13f);c=c+V{.35f,.75f,1.9f}*box({.95f,.15f,-.15f},.2f);c=c+V{.5f,.6f,.8f}*box({.2f,-.2f,1.f},.03f);return c;}
float ggx(V n,V v,V l,float a){V h=nrm(v+l);float nh=max(dot(n,h),0.f),nl=max(dot(n,l),0.f),nv=max(dot(n,v),.05f);float a2=a*a,d=nh*nh*(a2-1)+1;float k=a/2;return a2/(3.1416f*d*d)*nl/(4*(nl*(1-k)+k)*(nv*(1-k)+k));}
V shade(V p,Hit h){V n=normal(p),v{0,0,1};Hit H=scene(p,true);int m=h.m;float ao=occ(p,n);
 V key=nrm({-.72f,.85f,.75f}),rim=nrm({.95f,.25f,-.35f}),top=nrm({.35f,1,-.25f});
 V alb{.8f,.8f,.8f};float rough=.4f,f0=.04f,metal=0;V emi{0,0,0};
 if(m==1){alb={.74f,.665f,.63f};rough=.36f;float g=expf(-powf(H.f/.42f,2));alb=mixv(alb,{.30f,.27f,.40f},g*.75f);
  V s=J[0]+V{-.1f,.7f,.5f};float ds=len((p-s)*V{.8f,1,.75f});float r=ss(2.35f,.35f,ds);float line=expf(-powf(H.f/.085f,2));float pulse=.45f+.55f*powf(.5f+.5f*sinf(ds*5.2f+p.x*2),2);
  emi=mixv({.12f,.42f,1.5f},{.55f,.95f,1.7f},line*r)*(line*r*pulse*2.6f)+V{.03f,.10f,.38f}*(g*r*.8f);}
 if(m==2){alb=mixv({.34f,.31f,.42f},{.78f,.75f,.75f},ss(0,.75f,H.f));rough=.42f;}
 if(m==8){alb={.72f,.68f,.68f};rough=.38f;}
 if(m==3){alb={.84f,.86f,.90f};rough=.2f;f0=.055f;}
 if(m==4){alb={.035f,.042f,.06f};rough=.28f;f0=.06f;}
 if(m==5){alb={.05f,.12f,.3f};emi={.25f,.75f,2.6f};}
 if(m==6){alb={.02f,.025f,.045f};rough=.12f;f0=.08f;}
 if(m==7){alb={.95f,.66f,.24f};rough=.24f;metal=1;}
 float nk=dot(n,key);float sh=nk>-.2f?shadow(p+n*.03f,key,9):0;float sr=dot(n,rim)>0?shadow(p+n*.03f,rim,10):0;
 float wrap=(m==1||m==2||m==8)?.22f:0;float dk=cl((nk+wrap)/(1+wrap));
 V kc{1.62f,1.47f,1.28f},rc{.55f,1.15f,3.0f};V L=kc*(dk*mixf(.04f,1,sh))+rc*(cl(dot(n,rim))*sr*.95f)+V{.35f,.45f,.75f}*(cl(dot(n,top))*ao*.5f);
 L=L+mixv({.035f,.05f,.10f},{.13f,.17f,.28f},.5f+.5f*n.y)*ao;
 V col=alb*L*((1-metal)*mixf(.55f,1,ao)*.62f);
 if(wrap>0)col=col+V{.30f,.07f,.06f}*(cl(.45f-fabsf(nk))*sh*.35f);
 V F=mixv({f0,f0,f0},alb,metal);float a=rough*rough;col=col+F*kc*(ggx(n,v,key,a)*sh*2.2f)+F*rc*(ggx(n,v,rim,a)*sr*2.f);
 V rd=n*(2*n.z)-v;float fr=powf(1-cl(n.z),5);V Fr=F+(V{1,1,1}-F)*(fr*(1-rough)*.8f);col=col+Fr*env(rd,rough)*(ao*(wrap>0?.55f:1.f));
 return col+emi;}
// 뇌를 yaw만큼 돌린다. 로봇팔과 빛은 그대로다.
void turn(float yaw){float pit=.36f;cy=cosf(yaw);sy=sinf(yaw);cp=cosf(pit);sp=sinf(pit);}
// 표지의 x0~x1, y0~y1을 그린다.
vector<float> draw(float S,int AA,int x0,int y0,int x1,int y1){int W=(x1-x0)*S+.5f,Hh=(y1-y0)*S+.5f;vector<float> o((size_t)W*Hh*4);
 #pragma omp parallel for schedule(dynamic,4)
 for(int y=0;y<Hh;y++)for(int x=0;x<W;x++){V s{0,0,0};float al=0;
  for(int i=0;i<AA*AA;i++){float px=x0/100.f+(x+(i%AA+.5f)/AA)/(100*S),py=-y0/100.f-(y+(i/AA+.5f)/AA)/(100*S);if(py>-1.2f||py<-8.2f)break;V p{px,py,3.2f};float t=0;
   for(int k=0;k<170&&t<6.5f;k++){Hit h=scene(p);if(h.d<.0012f){V q=shade(p,h);q={min(q.x,6.f),min(q.y,6.f),min(q.z,6.f)};s=s+q;al+=1;break;}float st=h.d*.62f;p.z-=st;t+=st;}}
  float*q=&o[((size_t)y*W+x)*4];float n=AA*AA;q[0]=s.x/n;q[1]=s.y/n;q[2]=s.z/n;q[3]=al/n;}
 return o;}
// 사용법: scene still|spin 배율 화소당표본 [장면수 건너뛸간격]. 결과(실수 RGBA)는 표준 출력으로 보낸다.
int main(int c,char**a){string mode=a[1];float S=atof(a[2]);int AA=atoi(a[3]);turn(.42f);
 AX=nrm({.50f,.20f,.84f});J[0]={3.42f,-5.36f,.35f};J[1]={3.46f,-5.86f,.40f};J[2]={5.42f,-6.10f,.40f};J[3]={5.86f,-7.36f,.40f};J[4]={5.48f,-8.04f,.62f};
 mt19937 r(40);normal_distribution<float>N;uniform_real_distribution<float>U(0,6.2832f);
 for(int i=0;i<NW;i++){V d=nrm({N(r)*1.0f,N(r)*.9f,N(r)});K[i]=d*(9.4f+.9f*N(r));PH[i]=U(r);}
 grid.resize((size_t)G*G*G);gridB=grid;
 #pragma omp parallel for
 for(int k=0;k<G;k++)for(int j=0;j<G;j++)for(int i=0;i<G;i++){float s=2*GR/(G-1);V p{i*s-GR,j*s-GR,k*s-GR};size_t n=((size_t)k*G+j)*G+i;grid[n]=waves(p);gridB[n]=waves(p+V{0,0,7.f});}
 if(mode!="spin"){auto o=draw(S,AA,0,0,640,900);fwrite(o.data(),4,o.size(),stdout);return 0;}
 int n=atoi(a[4]),step=atoi(a[5]);
 for(int i=0;i<n;i+=step){turn(.42f+6.2831853f*i/n);auto o=draw(S,AA,55,120,605,610);fwrite(o.data(),4,o.size(),stdout);}
}
