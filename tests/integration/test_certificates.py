"""Проверяет локальный выпуск, замену и отзыв сертификата для localhost."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


PKI = Path(__file__).resolve().parents[2] / "infra" / "tls" / "pki.sh"


class Certificates(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tls = Path(directory.name)

    def command(self, *args, check=True):
        result = subprocess.run(args, cwd=self.tls, env=os.environ | {"TLS_DIR": str(self.tls), "LC_ALL": "C"},
                                capture_output=True, text=True, timeout=30)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def identity(self):
        serial = self.command("openssl", "x509", "-in", "runtime/server.crt", "-noout", "-serial").stdout
        public_key = self.command("openssl", "pkey", "-in", "runtime/server.key", "-pubout").stdout
        certificate_key = self.command("openssl", "x509", "-in", "runtime/server.crt", "-noout", "-pubkey").stdout
        self.assertEqual(public_key, certificate_key)
        return serial.strip().removeprefix("serial="), public_key

    def verify(self, certificate, check=True):
        return self.command("openssl", "verify", "-CAfile", "ca.crt", "-CRLfile", "ca.crl", "-crl_check",
                            "-purpose", "sslserver", "-verify_hostname", "localhost", certificate, check=check)

    def test_init_rotate_and_revoke(self):
        self.command(PKI, "init")
        original_serial, original_key = self.identity()
        ca = (self.tls / "ca.crt").read_bytes()
        old_cert = self.tls / "old.crt"
        old_cert.write_bytes((self.tls / "runtime/server.crt").read_bytes())
        self.command(PKI, "init")
        self.assertEqual(self.identity(), (original_serial, original_key))
        self.assertEqual((self.tls / "ca.crt").read_bytes(), ca)

        self.command(PKI, "rotate")
        serial, key = self.identity()
        self.assertNotEqual(serial, original_serial)
        self.assertNotEqual(key, original_key)
        self.assertEqual((self.tls / "ca.crt").read_bytes(), ca)
        self.verify(old_cert)
        self.verify("runtime/server.crt")

        for attempt in (1, 2):
            with self.subTest(revocation=attempt):
                self.command(PKI, "revoke", original_serial)
                revoked = self.verify(old_cert, check=False)
                self.assertNotEqual(revoked.returncode, 0)
                self.assertIn("error 23 at 0 depth lookup: certificate revoked", revoked.stderr)
                self.verify("runtime/server.crt")


if __name__ == "__main__":
    unittest.main()
