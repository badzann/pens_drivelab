// Regresi hasil review: STALL pada batas default 15%, MODE->OL tanpa lompatan, pesan PWM.
#include <cassert>
#include <cstdio>
#include <string>
#include <vector>
#include "../firmware/DriveLab/drivelab_core.h"
using namespace dl;
static Ack call(Core& c,std::initializer_list<const char*> parts){
  std::vector<char*> args; for (auto s:parts) args.push_back(const_cast<char*>(s));
  return c.onCommand(0,args[0],args.data()+1,args.size()-1);
}
static void step(Core& c,unsigned now,int rpm){c.onHeartbeat(now);c.tick(now,rpm);}
int main(){
  { // rotor macet pada batas default (15%) harus memicu STALL
    Core c; assert(!call(c,{"HELLO","1"}).code);
    assert(!call(c,{"PWM","150"}).code); assert(!call(c,{"START"}).code);
    unsigned t=20; for(;t<=4000;t+=20)step(c,t,0);
    assert(c.st==ST_FAULT && c.fault==FLT_STALL);
  }
  { // PI -> OL saat RUNNING: u tidak melompat ke nilai lama
    Core c; assert(!call(c,{"HELLO","1"}).code);
    assert(!call(c,{"MODE","2"}).code); assert(!call(c,{"GAINS","0.5","2","0"}).code);
    assert(!call(c,{"SP","100"}).code); assert(!call(c,{"START"}).code);
    unsigned t=20; for(;t<=1000;t+=20)step(c,t,1000);
    int before=c.u10; assert(!call(c,{"MODE","0"}).code);
    step(c,t,1000); assert(c.u10==before);
  }
  { Core c; assert(!call(c,{"HELLO","1"}).code); Ack a=call(c,{"PWM","151"}); assert(a.code==ACK_OUT_OF_RANGE); }
  { // UMAX turun saat ramp awal dan saat STOPPING.
    Core c; call(c,{"HELLO","1"}); call(c,{"PWM","150"}); call(c,{"START"});
    for(unsigned t=20;t<=120;t+=20)step(c,t,1000);
    assert(c.u10==120);
    assert(!call(c,{"CAL","UMAX","20"}).code);
    step(c,140,1000); assert(c.u10==20);
    assert(!call(c,{"CAL","UMAX","150"}).code);
    step(c,160,1000); assert(c.u10==20);  // perintah lama tidak muncul kembali
    call(c,{"PWM","150"});
    for(unsigned t=180;t<=400;t+=20)step(c,t,1000);
    assert(c.u10==150);
    call(c,{"STOP"});
    assert(!call(c,{"CAL","UMAX","30"}).code);
    step(c,420,1000); assert(c.u10<=30);
    step(c,440,0); assert(c.st==ST_IDLE && c.u10==0);
  }
  { // CAL lalu MODE sebelum tick berikutnya, tanpa perintah PWM lanjutan.
    Core c; call(c,{"HELLO","1"}); call(c,{"MODE","1"}); call(c,{"GAINS","5","0","0"});
    call(c,{"SP","1000"}); call(c,{"START"});
    for(unsigned t=20;t<=1600;t+=20)step(c,t,1000);
    assert(c.u10==150);
    assert(!call(c,{"CAL","UMAX","50"}).code);
    assert(!call(c,{"MODE","0"}).code);
    for(unsigned t=1620;t<=1700;t+=20){step(c,t,1000); assert(c.u10==50);}
    call(c,{"CAL","UMAX","150"}); step(c,1720,1000); assert(c.u10==50);
    call(c,{"CAL","UMAX","0"}); step(c,1740,1000); assert(c.u10==0);
  }
  puts("PASS fixes");
}
