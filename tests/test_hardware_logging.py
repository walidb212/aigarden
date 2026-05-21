import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hardware.logging_utils import format_hardware_log, log_hardware_event, reset_hardware_log_state


class HardwareLoggingTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.log_path = Path(self.tmpdir.name) / "aigarden.log"
        reset_hardware_log_state()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_format_hardware_log_uses_expected_tags(self):
        spi_line = format_hardware_log("SPI", "MCP3008 init OK", channel=0)
        cal_line = format_hardware_log("CAL", "calibration applied", dry_raw=900, wet_raw=300)
        pump_line = format_hardware_log("PUMP", "blocked by read_only_mode", requested_ml=30)

        self.assertIn("[SPI] MCP3008 init OK", spi_line)
        self.assertIn("channel=0", spi_line)
        self.assertIn("[CAL] calibration applied", cal_line)
        self.assertIn("[PUMP] blocked by read_only_mode", pump_line)

    def test_log_hardware_event_writes_single_deduped_line(self):
        with patch.dict("os.environ", {"AIGARDEN_LOG_FILE": str(self.log_path)}, clear=False):
            wrote_first = log_hardware_event("SPI", "MCP3008 init OK", dedupe_key="spi_init", channel=0)
            wrote_second = log_hardware_event("SPI", "MCP3008 init OK", dedupe_key="spi_init", channel=0)

        self.assertTrue(wrote_first)
        self.assertFalse(wrote_second)
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("[SPI] MCP3008 init OK", lines[0])


if __name__ == "__main__":
    unittest.main()
