import csv
import tempfile
import unittest
from pathlib import Path
from dataclasses import astuple
from make_fixture import generate
from protocol import Fast, Stream, COLUMNS, decode, encode

GOLD = b"$F,1042,20840312,1,4,0,2000,19875,19875,1325,448,24010,512,0*58\n"

class ProtocolTests(unittest.TestCase):
    def test_gold(self):
        row = decode(GOLD)
        self.assertEqual(row.pv10,19875)
        self.assertEqual(encode("F",*astuple(row)), GOLD)
        for line in (b"$A,17,OK,0*5F\n",b"$C,17,SP,2000*68\n",
                     b"$C,18,GAINS,1.2000,0.0800,0.0200*23\n"):
            message = decode(line)
            self.assertEqual(encode(message.kind,*message.args), line)

    def test_chunks_and_recovery(self):
        stream = Stream()
        data = b"junk$unfinished" + GOLD.replace(b"*58",b"*00") + b"$"+b"x"*121 + GOLD.replace(b"\n",b"\r\n")
        parsed = []
        for byte in data:
            parsed.extend(stream.feed(bytes([byte])))
        self.assertEqual(parsed,[decode(GOLD)])
        self.assertEqual(stream.rejected,3)

    def test_invalid_fields(self):
        for frame in (encode("F",1), encode("I","PDL",2,"v",1,20,800,3500,4000,20),
                      encode("F",0,0,1,2,0,2000,0,0,0,1001,24000,300,0)):
            with self.assertRaises(ValueError):
                decode(frame)

    def test_w_frame(self):
        for args in ((100, 1000, 150, 0, 38), (0, 0, 0, 1, 255)):
            message = decode(encode("W", *args))
            self.assertEqual((message.kind, message.args), ("W", tuple(map(str, args))))
        for args in ((1, 1000, 1001, 0, 0), (0, 1000, 0, 0, 0), (1, 1000, 1, 2, 0),
                     (1, 1000, 1, 0, 256), (1, 1000, 1, 0)):
            with self.assertRaises(ValueError):
                decode(encode("W", *args))

    def test_fixture_matches_csv(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            generate(folder)
            stream = Stream()
            rows = stream.feed((folder/"step.frames").read_bytes())
            with (folder/"step.csv").open() as file:
                reader = csv.reader(file)
                self.assertEqual(next(reader),COLUMNS)
                self.assertEqual([tuple(map(int,r)) for r in reader],[astuple(r) for r in rows])
            self.assertEqual((len(rows),stream.rejected),(600,0))
            self.assertEqual(rows[150].sp,2500)
            self.assertEqual(rows[-1].t_us,11980000)

if __name__ == "__main__":
    unittest.main()

