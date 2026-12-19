"""Ротация сертификата и проверка отзыва в отдельном временном CA."""

from pathlib import Path
import tempfile
import unittest

from support import ROOT, run


class Certificates(unittest.TestCase):
    def test_init_rotate_and_revoke(self):
        with tempfile.TemporaryDirectory() as directory:
            tls = Path(directory)
            pki = ROOT / "infra/tls/pki.sh"
            env = {"TLS_DIR": directory, "LC_ALL": "C"}
            current = tls / "runtime/server.crt"
            old = tls / "old.crt"
            verify = ("openssl", "verify", "-CAfile", tls / "ca.crt", "-CRLfile", tls / "ca.crl",
                      "-crl_check", "-purpose", "sslserver", "-verify_hostname", "localhost")

            run(pki, "init", env=env)
            old.write_bytes(current.read_bytes())
            serial = run("openssl", "x509", "-in", old, "-noout", "-serial").stdout.strip().removeprefix("serial=")
            run(pki, "rotate", env=env)
            run(*verify, old)
            run(*verify, current)
            run(pki, "revoke", serial, env=env)
            revoked = run(*verify, old, check=False, env=env)
            self.assertNotEqual(revoked.returncode, 0)
            self.assertIn("certificate revoked", revoked.stderr)
            run(*verify, current)


if __name__ == "__main__":
    unittest.main()
