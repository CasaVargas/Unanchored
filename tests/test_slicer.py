import struct
import unittest

from tools.slicer import ENGINE, slice_stl, validate


def cube(size=20):
    data=bytearray(80)+struct.pack('<I',12)
    for axis in range(3):
        for side in [0,1]:
            def point(i,j):
                p=[side*size,i*size,j*size]
                return p[axis:]+p[:axis]
            a,b,c,d=point(0,0),point(1,0),point(1,1),point(0,1)
            for tri in [(a,b,c),(c,d,a)]:
                data+=struct.pack('<12fH',0,0,0,*sum(tri if side else tri[::-1],[]),0)
    return data


class SlicerTests(unittest.TestCase):
    def test_inputs(self):
        with self.assertRaises(ValueError):
            slice_stl(b"not STL", "0.20", "15", False)
        with self.assertRaises(ValueError):
            slice_stl(cube(), "0.20", "99", False)

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            validate(b";LAYER:0")

    @unittest.skipUnless(ENGINE.is_file(), "Requires Mac Cura")
    def test_m5_cube(self):
        job = slice_stl(cube(), "0.20", "15", False)
        self.assertIn(b";LAYER_COUNT:100\n", job)
        self.assertIn(b"M109 S210", job)
        self.assertIn(b"M190 S60", job)
        self.assertIn(b";TYPE:FILL", job)
        with self.assertRaises(ValueError):
            validate(job.replace(b";MAXX:", b";MAXX:999"))
