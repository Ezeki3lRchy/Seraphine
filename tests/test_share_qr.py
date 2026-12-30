import hashlib
import unittest

from app.common.share_qr import qr_matrix


_PREFIX = 'https://share.example/s/'


class ShareQrTest(unittest.TestCase):
    def test_capacity_boundaries(self):
        for length, side in ((1, 29), (53, 29), (54, 37), (106, 37), (107, 49),
                             (192, 49), (193, 57), (271, 57)):
            with self.subTest(length=length):
                matrix = qr_matrix('a' * length)
                self.assertIsInstance(matrix, tuple)
                self.assertEqual(len(matrix), side)
                for row in matrix:
                    self.assertIsInstance(row, tuple)
                    self.assertEqual(len(row), side)
                    self.assertTrue(all(type(module) is bool for module in row))

    def test_requires_escaped_ascii_input_within_capacity(self):
        for value in ('', 'a' * 272, '你好', 'https://x/a b', 'https://x/a\n', '\x7f', b'a'):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    qr_matrix(value)

    def test_decodable_matrix_vectors(self):
        # Row-major fingerprints for fixtures decoded independently using
        # OpenCV QRCodeDetector with a four-module quiet zone.
        token = 'abcABC0123456789_.-'
        vectors = (
            ('http://192.0.2.12:9730/share/8d6f4d34',
             '58fcd7a60298a22790869dd39c69a011342842f1a5361d64764c4e1153659b79'),
            (_PREFIX + token * 3,
             '31cdef58a3092b0fcf2bef2b68bddafd84d4c48de21e628de2ec29f0bcea191d'),
            (_PREFIX + token * 7,
             '2eb1417b4414b4f5ca941c763e693af9897c7c8ead98b854dcadae98fae0959b'),
            ((_PREFIX + token * 20)[:271],
             '6373db668afeae81c24b71b93e8e7946c054caab37f5172e1a26a5501a361fb5'),
        )
        for text, fingerprint in vectors:
            with self.subTest(length=len(text)):
                bits = bytes(bit for row in qr_matrix(text) for bit in row)
                self.assertEqual(hashlib.sha256(bits).hexdigest(), fingerprint)
