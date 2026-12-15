// Menjalankan D1_probe.ino apa adanya terhadap Arduino palsu. Serial lewat stdin/stdout.
#include "Arduino.h"
#include "../../D1_probe/D1_probe.ino"

int main() {
  setup();
  for (;;) loop();
}
