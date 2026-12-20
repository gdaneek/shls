"""Проверка отдельных ключей, ротации и отзыва во временном CA."""

from pathlib import Path
import tempfile
import unittest

from support import ROOT, run


class Certificates(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tls = Path(directory.name)
        self.pki("init")

    def pki(self, *args):
        run(ROOT / "infra/tls/pki.sh", *args, env={"TLS_DIR": str(self.tls), "LC_ALL": "C"})

    def verify(self, host, cert, *, error=None):
        check = run("openssl", "verify", "-CAfile", self.tls / "ca.crt", "-CRLfile", self.tls / "ca.crl",
                    "-crl_check", "-purpose", "sslserver", "-verify_hostname", host, cert,
                    check=False, env={"LC_ALL": "C"})
        if error:
            self.assertNotEqual(check.returncode, 0)
            self.assertIn(error, check.stderr)
        else:
            self.assertEqual(check.returncode, 0, check.stderr)

    def test_service_identities(self):
        keys = set()
        for name in ("frontend", "grafana", "graylog", "game-api"):
            cert = self.tls / name / "server.crt"
            self.verify(name, cert)
            keys.add(run("openssl", "x509", "-in", cert, "-pubkey", "-noout").stdout)
            if name != "game-api":
                self.verify("game-api", cert, error="hostname mismatch")
        self.assertEqual(len(keys), 4)
        self.assertFalse((self.tls / "haproxy").exists())
        run("openssl", "verify", "-CAfile", self.tls / "ca.crt", "-verify_ip", "10.10.1.20",
            self.tls / "frontend/server.crt")
        # A matching name alone is insufficient.
        other = self.tls / "other"
        run(ROOT / "infra/tls/pki.sh", "init", env={"TLS_DIR": str(other)})
        self.verify("game-api", other / "game-api/server.crt", error="unable to get local issuer")

    def test_rotate_and_revoke(self):
        current = self.tls / "game-api/server.crt"
        old = current.resolve()
        frontend = (self.tls / "frontend").resolve()
        ca = (self.tls / "ca.crt").read_bytes()
        self.pki("init")
        self.assertEqual(current.resolve(), old)
        self.pki("rotate", "game-api")
        self.assertNotEqual(current.resolve(), old)
        self.assertEqual((self.tls / "frontend").resolve(), frontend)
        self.assertEqual((self.tls / "ca.crt").read_bytes(), ca)
        self.verify("game-api", old)
        self.pki("revoke", old.parent.name)
        self.pki("crl")
        self.verify("game-api", old, error="certificate revoked")
        self.verify("game-api", current)
        self.verify("localhost", frontend / "server.crt")


if __name__ == "__main__":
    unittest.main()
