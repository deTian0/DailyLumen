"""P9.3: backup encrypt / decrypt round-trip."""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest

from review_tool.pipeline import backup_cli
from review_tool.storage import backup_crypto as bc
from review_tool.storage.db import fetch_by_date, open_db, upsert


def _have_crypto() -> bool:
    try:
        import cryptography  # noqa: F401

        return True
    except ImportError:
        return False


@unittest.skipUnless(_have_crypto(), "cryptography optional extra missing")
class TestBackupCrypto(unittest.TestCase):
    def test_roundtrip_and_bad_passphrase(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "a.db")
            enc = os.path.join(tmp, "a.db.enc")
            out = os.path.join(tmp, "b.db")
            Path = __import__("pathlib").Path
            Path(src).write_bytes(b"sqlite-bytes-hello")
            bc.encrypt_file(src, enc, "correct-horse")
            self.assertTrue(bc.is_encrypted_file(enc))
            bc.decrypt_file(enc, out, "correct-horse")
            self.assertEqual(Path(out).read_bytes(), b"sqlite-bytes-hello")
            with self.assertRaises(ValueError):
                bc.decrypt_file(enc, os.path.join(tmp, "bad.db"), "wrong-pass")

    def test_cli_encrypt_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "reviews.db")
            bdir = os.path.join(tmp, "backups")
            with open_db(db, init=True) as conn:
                upsert(conn, {"date": "2099-03-01", "sleep_h": 7.0, "summary": "enc"})
                conn.commit()
            env = "DL_TEST_BACKUP_PW"
            os.environ[env] = "unit-test-passphrase"
            try:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = backup_cli.main_backup([
                        "--db", db, "--out", bdir, "--source", "enc",
                        "--encrypt", "--passphrase-env", env,
                    ])
                self.assertEqual(rc, 0, buf.getvalue())
                encs = [n for n in os.listdir(bdir) if n.endswith(".db.enc")]
                self.assertEqual(len(encs), 1)
                # mutate db then restore
                with open_db(db) as conn:
                    upsert(conn, {"date": "2099-03-01", "sleep_h": 1.0}, overwrite=True)
                    conn.commit()
                enc_path = os.path.join(bdir, encs[0])
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc2 = backup_cli.main_restore([
                        enc_path, "--db", db, "--backup-dir", bdir,
                        "--yes", "--passphrase-env", env,
                    ])
                self.assertEqual(rc2, 0, out.getvalue())
                with open_db(db) as conn:
                    row = fetch_by_date(conn, "2099-03-01")
                    self.assertEqual(row["sleep_h"], 7.0)
            finally:
                os.environ.pop(env, None)


if __name__ == "__main__":
    unittest.main()
