#define DRIVELAB_D2_FIXTURE
#include "Arduino.h"
#include "../../DriveLab/DriveLab.ino"
int main(){setup(); for(;;){loop();fixtureUs+=250;usleep(120);}}
