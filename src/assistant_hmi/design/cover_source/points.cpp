// 표지의 뇌 겉면에서 점을 뽑아 web/brain.bin으로 만든다. 공부 화면의 음성 표시(web/voice.js)가 쓴다.
// 실행: g++ -O3 -fopenmp design/cover_source/points.cpp -o /tmp/points && /tmp/points > web/brain.bin
// 점마다 부호 있는 1바이트 7개: 위치 xyz(/50), 바깥 방향 xyz(/127), 골에 가까운 정도(0~127)
#define main draw_cover
#include "scene.cpp"
#undef main
int main(){
 cy=cp=1;sy=sp=0;mt19937 r(40);normal_distribution<float>N;uniform_real_distribution<float>U(0,6.2832f),R(0,1);
 for(int i=0;i<NW;i++){V d=nrm({N(r)*1.0f,N(r)*.9f,N(r)});K[i]=d*(9.4f+.9f*N(r));PH[i]=U(r);}   // 표지와 같은 주름
 auto at=[](V q){return brain(q+BC,true);};
 vector<V> kept;
 for(int tries=0;kept.size()<5200&&tries<4000000;tries++){
  V d=nrm({N(r),N(r),N(r)}),p=d*3.f+V{0,-.1f,(d.z>0?.25f:-.25f)};Hit h{1,1,1};
  for(int k=0;k<200&&(h=at(p)).d>.003f;k++)p=p-d*(h.d*.5f);
  if(h.d>.003f)continue;
  float line=h.m==2?1-cl(h.f*1.6f):expf(-powf(h.f/.16f,2));   // 골을 따라 촘촘하게, 나머지는 드물게
  if(R(r)>.07f+.93f*line)continue;
  float gap=h.m==2?.05f:mixf(.10f,.036f,line);bool near=false;
  for(V&q:kept)if(len(q-p)<gap){near=true;break;}
  if(near)continue;
  const float e=.02f;V k[4]={{1,-1,-1},{-1,-1,1},{-1,1,-1},{1,1,1}},n{0,0,0};for(V&q:k)n=n+q*at(p+q*e).d;n=nrm(n);
  kept.push_back(p);
  signed char o[7]={(signed char)(p.x*50),(signed char)(p.y*50),(signed char)(p.z*50),(signed char)(n.x*127),(signed char)(n.y*127),(signed char)(n.z*127),(signed char)(line*127)};
  fwrite(o,1,7,stdout);}
 fprintf(stderr,"%zu점\n",kept.size());}
