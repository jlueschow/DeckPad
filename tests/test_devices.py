"""Tests für devices.detect_all ohne angeschlossene Hardware.  Start: python3 -m unittest discover tests"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import devices  # noqa: E402

VID = 0x0300
PID_03E = devices.AKP03E.product_id
PID_05 = devices.AKP05.product_id


def _entry(pid, serial, path, usage_page=devices.HID_USAGE_PAGE):
    return {"vendor_id": VID, "product_id": pid, "serial_number": serial,
            "path": path, "usage_page": usage_page}


def _fake(entries):
    """Ersetzt hid.enumerate(vid, pid) durch eine feste Liste."""
    return lambda vid, pid: [e for e in entries if e["vendor_id"] == vid and e["product_id"] == pid]


class DetectAllTest(unittest.TestCase):

    def test_two_models_keyed_by_serial(self):
        # Aufbau wie bei echten Geräten unter macOS: je zwei Einträge auf 0xFFA0 plus Tastatur-Schnittstelle
        found = devices.detect_all(_fake([
            _entry(PID_05, "A05SERIAL001", b"A"), _entry(PID_05, "A05SERIAL001", b"A"),
            _entry(PID_03E, "A03SERIAL001", b"B"), _entry(PID_03E, "A03SERIAL001", b"B"),
            _entry(PID_05, "A05SERIAL001", b"A2", usage_page=0x1),
            _entry(PID_03E, "A03SERIAL001", b"B2", usage_page=0x1),
        ]))
        self.assertEqual(sorted((d.profile.id, d.key, d.path) for d in found),
                         [("akp03e", "A03SERIAL001", b"B"), ("akp05", "A05SERIAL001", b"A")])

    def test_same_model_different_serials(self):
        found = devices.detect_all(_fake([
            _entry(PID_03E, "S1", b"P1"), _entry(PID_03E, "S2", b"P2"),
        ]))
        self.assertEqual([(d.key, d.path) for d in found], [("S1", b"P1"), ("S2", b"P2")])

    def test_same_model_same_serial_falls_back_to_numbering(self):
        found = devices.detect_all(_fake([
            _entry(PID_03E, "SAME", b"P1"), _entry(PID_03E, "SAME", b"P2"),
        ]))
        self.assertEqual([(d.key, d.path) for d in found], [("akp03e#1", b"P1"), ("akp03e#2", b"P2")])

    def test_missing_serial_falls_back(self):
        found = devices.detect_all(_fake([_entry(PID_05, None, b"P1"), _entry(PID_05, "  ", b"P2")]))
        self.assertEqual([d.key for d in found], ["akp05#1", "akp05#2"])

    def test_nothing_connected(self):
        self.assertEqual(devices.detect_all(_fake([])), [])

    def test_enumerate_error_is_skipped(self):
        def broken(vid, pid):
            if pid == PID_05:
                raise OSError("kaputt")
            return [_entry(PID_03E, "S1", b"P1")]
        self.assertEqual([d.key for d in devices.detect_all(broken)], ["S1"])


if __name__ == "__main__":
    unittest.main()
