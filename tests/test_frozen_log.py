"""A frozen macOS build must leave its signed resources intact, even during the self-test."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.common import platform
from app.common.logger import Logger


class LogLocationTest(unittest.TestCase):
    def test_mac_bundle_does_not_receive_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            config, bundle = root / 'profile', root / 'Seraphine.app' / 'Contents' / 'Frameworks'
            bundle.mkdir(parents=True)
            with patch.object(platform, 'IS_MACOS', True), patch.object(sys, 'frozen', True, create=True), \
                    patch.dict(os.environ, SERAPHINE_CONFIG_DIR=str(config)), patch('os.getcwd', return_value=str(bundle)):
                log = Logger('LocalSmokeTest')
                try:
                    self.assertFalse((bundle / 'log').exists())
                    self.assertEqual(Path(log.logger.handlers[-1].baseFilename).parent, config / 'log')
                    self.assertEqual(Path(log.directory), config / 'log')
                finally:
                    handler = log.logger.handlers[-1]
                    log.logger.removeHandler(handler)
                    handler.close()
