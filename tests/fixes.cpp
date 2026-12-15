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
  puts("PASS fixes");
}
