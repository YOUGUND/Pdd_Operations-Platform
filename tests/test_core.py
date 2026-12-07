"""核心逻辑单元测试：签名、密码、日期、脱敏、指标计算。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import auth, pdd_api  # noqa: E402
from app.api import mask, parse_date  # noqa: E402


class SignTest(unittest.TestCase):
    def test_sign_known_value(self):
        params = {"type": "pdd.time.get", "client_id": "abc", "timestamp": "1700000000"}
        secret = "secret"
        raw = "secret" + "".join(f"{k}{params[k]}" for k in sorted(params)) + "secret"
        expected = hashlib.md5(raw.encode()).hexdigest().upper()
        self.assertEqual(pdd_api.sign(params, secret), expected)

    def test_sign_ignores_sign_and_none(self):
        base = {"a": "1", "b": "2"}
        with_extra = {"a": "1", "b": "2", "sign": "XXX", "c": None}
        self.assertEqual(pdd_api.sign(base, "s"), pdd_api.sign(with_extra, "s"))

    def test_sign_is_uppercase_32(self):
        sig = pdd_api.sign({"x": "1"}, "s")
        self.assertEqual(len(sig), 32)
        self.assertEqual(sig, sig.upper())


class PasswordTest(unittest.TestCase):
    def test_hash_and_verify(self):
        stored = auth.hash_password("hello12345")
        self.assertTrue(auth.verify_password("hello12345", stored))
        self.assertFalse(auth.verify_password("wrong", stored))

    def test_salt_differs(self):
        self.assertNotEqual(auth.hash_password("x" * 8), auth.hash_password("x" * 8))

    def test_bad_hash_format(self):
        self.assertFalse(auth.verify_password("x", "garbage"))


class DateTest(unittest.TestCase):
    def test_parse_date(self):
        self.assertEqual(str(parse_date("2026-03-05", None)), "2026-03-05")
        self.assertEqual(str(parse_date("2026-03-05T10:00:00", None)), "2026-03-05")

    def test_parse_date_bad(self):
        from app.api import ApiError

        with self.assertRaises(ApiError):
            parse_date("2026/03/05", None)


class MaskTest(unittest.TestCase):
    def test_mask(self):
        self.assertEqual(mask(""), "")
        self.assertEqual(mask("ab"), "ab***")
        self.assertNotIn("1234567890", mask("1234567890abcd"))


class TokenExpiryTest(unittest.TestCase):
    def test_valid_seconds(self):
        shop = {"token_expires_at": "2099-01-01T00:00:00Z"}
        self.assertGreater(pdd_api.token_valid_seconds(shop), 0)
        self.assertEqual(pdd_api.token_valid_seconds({"token_expires_at": None}), 0)
        self.assertEqual(pdd_api.token_valid_seconds({"token_expires_at": "bad"}), 0)


if __name__ == "__main__":
    unittest.main()
