"""Проверяет создание бэкапа и восстановление партии, игроков и хода в отдельную базу.
Также проверяет права архива, ротацию и запрет перезаписи существующей базы.
"""

import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid

from support import ROOT, compose, joined_game, primary, request, run, sql


class Backups(unittest.TestCase):
    def test_missing_copy_mount_keeps_local_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            mount = Path(directory) / "unmounted"
            mount.mkdir()
            result = run(str(ROOT / "infra/backups/backup.sh"), check=False, timeout=300,
                         env={"BACKUP_DIR": directory, "BACKUP_COPY_MOUNT": str(mount)})
            self.assertEqual(result.returncode, 3)
            archive = Path(result.stdout.strip())
            self.assertEqual(archive.parent, Path(directory).resolve())
            self.assertGreater(archive.stat().st_size, 0)
            self.assertEqual(list(mount.iterdir()), [])

    def test_restore_safety_and_retention(self):
        node = primary()
        game, white, _ = joined_game()
        self.assertEqual(request("POST", f"/games/{game}/moves", white,
                                 {"from": [5, 0], "to": [4, 1]})[0], 200)
        query = f"SELECT status, board, current_turn, version FROM games WHERE id = '{game}'"
        expected = sql(query, node=node)
        backup = str(ROOT / "infra/backups/backup.sh")
        restore = str(ROOT / "infra/backups/restore.sh")
        database = "mini_checkers_restore_" + uuid.uuid4().hex
        (ROOT / "backups").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="test-", dir=ROOT / "backups") as directory:
            env = {"BACKUP_DIR": directory, "BACKUP_COPY_MOUNT": "", "BACKUP_RETENTION_DAYS": "7"}
            start = time.monotonic()
            archive = run(backup, env=env, timeout=300).stdout.strip()
            run(restore, archive, database, timeout=300)
            self.addCleanup(compose, "exec", "-T", node, "dropdb", "-U", "mini_checkers", "--", database)
            self.assertEqual(sql(query, database, node), expected)
            self.assertEqual(sql(f"SELECT count(*) FROM game_players WHERE game_id = '{game}'", database, node), "2")
            self.assertEqual(sql(f"SELECT move_no, from_cell, to_cell FROM moves WHERE game_id = '{game}'", database, node), "1|40|33")
            elapsed = time.monotonic() - start
            self.assertLessEqual(elapsed, 300)
            print(f"Restore verified: game, two players, move; {elapsed:.2f}s <= 300s")
            for target in (database, "mini_checkers"):
                with self.subTest(target=target):
                    self.assertNotEqual(run(restore, archive, target, check=False).returncode, 0)
            self.assertEqual(Path(archive).stat().st_mode & 0o777, 0o600)
            for name, days in (("old", 8), ("recent", 1)):
                path = Path(directory) / f"mini-checkers-{name}.dump"
                path.touch()
                stamp = time.time() - days * 86400
                os.utime(path, (stamp, stamp))
            run(backup, env=env, timeout=300)
            self.assertFalse((Path(directory) / "mini-checkers-old.dump").exists())
            self.assertTrue((Path(directory) / "mini-checkers-recent.dump").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
