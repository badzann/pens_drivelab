"""Generate a deterministic 12-second internal fixture, including raw serial bytes."""
import csv
import json
import math
from pathlib import Path
from protocol import COLUMNS, encode

ROOT = Path(__file__).resolve().parent / "data" / "fixtures"

def generate(folder=ROOT):
    folder.mkdir(parents=True, exist_ok=True)
    speed = 1000.
    total = 0.
    previous = 0
    with (folder / "step.frames").open("wb") as wire, (folder / "step.csv").open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(COLUMNS)
        for n in range(600):
            sp = 2500 if n >= 150 else 1000
            speed += (sp - speed) * (1 - math.exp(-.02 / .45))
            total += speed * 800 * .02 / 60
            count = round(total)
            delta = count - previous
            previous = count
            rpm10 = round(delta * 37.5)
            duty = 550 if n >= 150 else 230
            flags = 8 | 16 | ((2 if n >= 150 else 1) << 6) | (256 if n == 150 else 0)
            row = [n,n*20000,1,2,0,sp,rpm10,rpm10,delta,duty,24000,280+duty//4,flags]
            writer.writerow(row)
            wire.write(encode("F", *row))
    metadata = {"schema_version":1,"proto_version":1,"source":"fixture","synthetic":True,
                "ts_ms":20,"cpr":800,"direction":"CW","rpm_ref":4000,
                "notes":"Artificial telemetry for GUI and parser checks. Illustrative output and supply values."}
    (folder / "step.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

if __name__ == "__main__":
    generate()

