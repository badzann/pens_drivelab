#include <cassert>
#include <cstdio>
#include <string>
#include <vector>
#include "../firmware/DriveLab/drivelab_core.h"
using namespace dl;
static Ack call(Core& c,std::initializer_list<const char*> parts){
  std::vector<char*> args;
  for (auto s:parts) args.push_back(const_cast<char*>(s));
  return c.onCommand(0,args[0],args.data()+1,args.size()-1);
}
static void step(Core& c,unsigned now,int rpm){c.onHeartbeat(now);c.tick(now,rpm);}
int main(){
  for (int mode=0;mode<5;++mode) {
    Core c; assert(!call(c,{"HELLO","1"}).code);
    assert(!call(c,{"MODE",std::to_string(mode).c_str()}).code);
    assert(!call(c,{"GAINS","0.6","1","0.01"}).code);
    assert(!call(c,{"SP","1000"}).code);
    if(!mode)assert(!call(c,{"PWM","150"}).code);
    assert(!call(c,{"START"}).code);
    for(int t=20;t<=1800;t+=20)step(c,t,0);
    assert(c.u10>0 && c.u10<=150);
    assert(!call(c,{"DIR","1"}).code);
    step(c,1820,4000); assert(c.st==ST_REVERSING && c.dir==0);
    for(int t=1840;t<2500;t+=20)step(c,t,0);
    assert(c.st==ST_RUNNING && c.dir==1);
    assert(!call(c,{"STOP"}).code);
    for(int t=2500;t<2800;t+=20)step(c,t,0);
    assert(c.st==ST_IDLE && !c.u10);
  }
  Core c; call(c,{"HELLO","1"});call(c,{"PWM","150"});call(c,{"START"});
  c.tick(1100,0);assert(c.st==ST_FAULT && c.fault==FLT_COMM && !c.remote);
  call(c,{"HELLO","1"});assert(!call(c,{"CLEAR"}).code);
  call(c,{"START"});for(int t=0;t<250;t+=20)step(c,t,-1000);
  assert(c.fault==FLT_SIGN);
  for(int fault=3; fault<=9; ++fault){
    Core m;call(m,{"HELLO","1"});call(m,{"CAL","UMAX","500"});call(m,{"CAL","ILIM","1000"});
    call(m,{"PWM","400"});call(m,{"START"});
    if(fault==FLT_REV) call(m,{"DIR","1"});
    for(unsigned t=20;t<6500 && m.st!=ST_FAULT;t+=20){
      m.onHeartbeat(t);
      int rpm=fault==FLT_STALL?0:(fault==FLT_SIGN?-1000:1000);
      m.tick(t,rpm,fault==FLT_LOW?15:(fault==FLT_HIGH?30:24),fault==FLT_CURRENT?1500:0,fault==FLT_LATE);
    }
    assert(m.fault==fault);
    assert(call(m,{"START"}).code==ACK_FAULT_ACTIVE);
    for(unsigned t=6500;t<7000;t+=20)m.tick(t,0,24,0,false);
    assert(!m.u10);assert(!call(m,{"CLEAR"}).code && m.st==ST_IDLE);
  }
  {  // D2.1: batas duty bisa diubah saat RUNNING, kunci CAL lain tetap IDLE saja
    Core c; call(c,{"HELLO","1"}); call(c,{"PWM","150"}); call(c,{"START"});
    for(unsigned t=20;t<=400;t+=20) step(c,t,1000);
    assert(c.st==ST_RUNNING && c.u10==150);
    assert(!call(c,{"CAL","UMAX","250"}).code && c.limit==250);
    assert(!call(c,{"PWM","250"}).code); step(c,420,1000); assert(c.u10==250);
    assert(!call(c,{"CAL","UMAX","100"}).code); step(c,440,1000); assert(c.u10==100);
    assert(call(c,{"CAL","CPR","900"}).code==ACK_WRONG_STATE);
    assert(call(c,{"CAL","UMAX","1001"}).code==ACK_OUT_OF_RANGE && c.limit==100);
    Core p; call(p,{"HELLO","1"}); call(p,{"MODE","1"}); call(p,{"GAINS","5","0","0"});
    call(p,{"SP","1000"}); call(p,{"START"});
    for(unsigned t=20;t<=1600;t+=20) step(p,t,1000);
    assert(p.u10==150);                                   // jenuh di batas awal
    assert(!call(p,{"CAL","UMAX","300"}).code); step(p,1620,1000); assert(p.u10==300);
  }
  puts("PASS batas duty diubah saat RUNNING (D2.1)");
  {  // D2.1: pengukur PWM dari tepi pin D3
    PwmMeter m; uint16_t n; uint32_t per, hi;
    m.edge(50,false);                                     // turun tanpa naik sebelumnya: diabaikan
    for(uint32_t k=0;k<=10;++k){ m.edge(1000+k*1000+(k&1),true); if(k<10) m.edge(1000+k*1000+300,false); }
    m.take(n,per,hi); assert(n==10 && per==1000 && hi==300);
    m.take(n,per,hi); assert(n==0 && per==0 && hi==0);    // tidak ada tepi: kosong
    m.edge(11300,false); m.edge(60000,true);              // jeda 49 ms (PWM diam) bukan periode
    m.edge(60250,false); m.edge(61000,true); m.edge(61250,false); m.edge(62000,true);
    m.take(n,per,hi); assert(n==2 && per==1000 && hi==250);
  }
  puts("PASS pengukur PWM: periode, high, jeda");
  {  // D2.1: tombol lokal D26 baru dianggap ditekan setelah 30 ms stabil
    Debounce b;
    assert(!b.update(true,1000));                          // lonjakan derau 1 sampel
    assert(!b.update(false,1001));
    for(uint32_t t=2000;t<2029;++t) assert(!b.update(true,t));
    assert(b.update(true,2030));                           // tekanan asli
    assert(b.update(false,2035));                          // lepas juga disaring
    assert(!b.update(false,2065));
    assert(!b.update(true,4294967290u) && b.update(true,24));  // aman saat millis() wrap
  }
  puts("PASS debounce tombol lokal");
  { // D26 saat remote IDLE: perintah tertunda tidak boleh menyalakan motor.
    Core c; call(c,{"HELLO","1"}); call(c,{"PWM","100"});
    c.localStop(true);
    c.localStop(false);
    assert(call(c,{"START"}).code==ACK_LOCKED);
    assert(call(c,{"TEST","BEGIN","BENCH"}).code==ACK_LOCKED);
    assert(call(c,{"TEST","BEGIN","ID"}).code==ACK_LOCKED);
    step(c,20,0); assert(c.st==ST_IDLE && !c.testing && c.u10==0);
    assert(!call(c,{"STOP"}).code);
    assert(!call(c,{"START"}).code);
    step(c,40,0); assert(c.st==ST_RUNNING && c.u10>0);
    c.localStop(true);
    assert(!call(c,{"STOP"}).code);
    step(c,60,0); assert(c.st==ST_IDLE && c.u10==0);
    assert(call(c,{"START"}).code==ACK_LOCKED);
    assert(call(c,{"TEST","BEGIN","ID"}).code==ACK_LOCKED);
    c.localStop(false);
    assert(!call(c,{"TEST","BEGIN","ID"}).code);
    c.localStop(true); c.localStop(false);
    step(c,80,0); assert(!c.testing && c.st==ST_IDLE);
    assert(!call(c,{"ABORT"}).code);
    assert(call(c,{"START"}).code==ACK_LOCKED);
    call(c,{"BYE"}); call(c,{"HELLO","1"});
    assert(!call(c,{"START"}).code);
  }
  puts("PASS STALL, OVERCURRENT, UNDERVOLT, OVERVOLT, ENC_SIGN, REV_TIMEOUT, OVERRUN and clear");
  puts("PASS 5 modes, limit, reverse, stop, watchdog, sign");
}
