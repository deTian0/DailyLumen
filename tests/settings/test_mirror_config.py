"""v1.105.0 本地镜像配置：Settings 默认值 / env 覆盖 / config 门面 / ingest 切换。"""
import os
import unittest

from review_tool import config
from review_tool.pipeline.ingest import resolve_input_dir
from review_tool.settings import DEFAULT_LOCAL_MIRROR_DIR, load_settings


class TestMirrorSettings(unittest.TestCase):
    def test_default_is_empty_and_portable(self):
        self.assertEqual(DEFAULT_LOCAL_MIRROR_DIR, "")
        s = load_settings(env_path="", environ={}, apply_to_environ=False)
        self.assertEqual(s.local_mirror_dir, "")

    def test_env_overrides(self):
        s = load_settings(
            env_path="", environ={"DAILYLUMEN_LOCAL_MIRROR_DIR": "D:/custom/vault"},
            apply_to_environ=False,
        )
        self.assertEqual(s.local_mirror_dir, "D:/custom/vault")

    def test_production_env_aliases_work_without_environ_map(self):
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            env_file = os.path.join(d, ".env")
            with open(env_file, "wb") as f:
                f.write(
                    b"DAILYLUMEN_DB_PATH=custom/test.db\n"
                    b"DAILYLUMEN_HISTORY_SRC=custom/hist\n"
                    b"DAILYLUMEN_LOCAL_MIRROR_DIR=custom/vault\n"
                    b"CLICKUP_TIMEOUT_S=\n"
                )
            clean_env = {
                k: v for k, v in os.environ.items()
                if k not in (
                    "DAILYLUMEN_DB_PATH",
                    "DAILYLUMEN_HISTORY_SRC",
                    "DAILYLUMEN_LOCAL_MIRROR_DIR",
                    "CLICKUP_TIMEOUT_S",
                )
            }
            with mock.patch.dict(os.environ, clean_env, clear=True):
                s = load_settings(env_path=env_file, apply_to_environ=False)
            self.assertTrue(s.db_path.endswith(os.path.join("custom", "test.db")))
            self.assertEqual(s.history_src_dir, "custom/hist")
            self.assertTrue(s.local_mirror_dir.endswith(os.path.join("custom", "vault")))

    def test_api_keys_hidden_in_repr(self):
        s = load_settings(
            env_path="",
            environ={
                "KEEPSTRONG_API_KEY": "ks_secret_123",
                "CLICKUP_API_KEY": "pk_secret_456",
                "WEREAD_API_KEY": "wrk-secret-789",
                "DEEPSEEK_API_KEY": "sk-secret-000",
            },
            apply_to_environ=False,
        )
        r = repr(s)
        for secret in ("ks_secret_123", "pk_secret_456", "wrk-secret-789", "sk-secret-000"):
            self.assertNotIn(secret, r)

    def test_config_facade_exposes_mirror_dirs(self):
        self.assertEqual(config.MIRROR_DIR, config.SETTINGS.local_mirror_dir)
        self.assertEqual(config.MIRROR_INPUT_DIR,
                         os.path.join(config.MIRROR_DIR, "每日复盘"))

    def test_ingest_input_dir_switch(self):
        self.assertEqual(resolve_input_dir([]), config.INPUT_DIR)
        self.assertEqual(resolve_input_dir(["--overwrite"]), config.INPUT_DIR)
        self.assertEqual(resolve_input_dir(["--mirror"]), config.MIRROR_INPUT_DIR)
        self.assertEqual(resolve_input_dir(["--mirror", "--prune-tracks"]),
                         config.MIRROR_INPUT_DIR)


if __name__ == "__main__":
    unittest.main()
