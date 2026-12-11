"""Tests für talentpreview.py ohne Talent und ohne Netz.  Start: python3 -m unittest discover tests"""

import base64
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import talent  # noqa: E402
import talentpreview  # noqa: E402


def message(ident="abc"):
    buf = io.BytesIO()
    Image.new("RGB", (203, 114), (10, 200, 10)).save(buf, "JPEG")
    return json.dumps({"uuid": ident, "thumbBase64Image": base64.b64encode(buf.getvalue()).decode()}).encode()


class PreviewTest(unittest.TestCase):

    def test_thumbnail_is_stored_per_scene(self):
        p = talentpreview.Preview(lambda: None, "Admin", lambda: "")
        p.feed(message())
        p.feed(message())
        p.feed(b'{"other": 1}')
        self.assertEqual(p.image("abc").size, (203, 114))
        self.assertEqual((p.revision("abc"), p.revision("xyz")), (2, 0))

    def test_client_frames_are_masked_and_server_frames_split(self):
        self.assertEqual(talentpreview.frame(b"ping", mask=b"\0\0\0\0"), b"\x81\x84\0\0\0\0ping")
        buf = bytearray(b"\x81\x02hi\x81\x05par")
        self.assertEqual(talentpreview.split_frames(buf), [(True, 1, b"hi")])
        self.assertEqual(bytes(buf), b"\x81\x05par")

    def test_missing_password_is_not_retried_as_login(self):
        p = talentpreview.Preview(lambda: "h", "Admin", lambda: "")
        with self.assertRaises(talentpreview.LoginRejected):
            p._login("h")

    def test_live_key_image_has_key_size(self):
        data = talent.render_live(Image.new("RGB", (203, 114)), "Tail 1", "bad", 112, 180, True)
        self.assertEqual(Image.open(io.BytesIO(data)).size, (112, 112))


if __name__ == "__main__":
    unittest.main()
