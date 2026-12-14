"""Animal-study page data: probe list and status-log notes."""

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from animal_study import (  # noqa: E402
    ANIMAL_PRESSURE_1,
    ANIMAL_PRESSURE_2,
    ANIMAL_STUDY_STEPS,
    NASAL_DISPLAY,
    NASAL_SOURCE_LABEL,
    animal_study_temperature_sources,
)
from status_event_logger import StatusEventLogger  # noqa: E402


class AnimalStudySourceTests(unittest.TestCase):
    def test_tip_catheter_animals_and_nasal_from_reserve_1(self) -> None:
        sources = animal_study_temperature_sources(
            [
                "Tip",
                "Cartrige Out",
                "Catheter In",
                "Catheter Out",
                "Animal 1",
                "Animal 2",
                "Animal 3",
                "Animal 4",
                "Reserve 1",
                "Reserve 2",
            ],
            catheter_in_label="Catheter In",
        )
        self.assertEqual(
            [display for display, _source in sources],
            [
                "Tip",
                "Catheter In",
                "Animal 1",
                "Animal 2",
                "Animal 3",
                "Animal 4",
                NASAL_DISPLAY,
            ],
        )
        self.assertEqual(sources[-1], (NASAL_DISPLAY, NASAL_SOURCE_LABEL))
        self.assertEqual(ANIMAL_PRESSURE_1, "Animal Pressure 1")
        self.assertEqual(ANIMAL_PRESSURE_2, "Animal Pressure 2")
        self.assertEqual(len(ANIMAL_STUDY_STEPS), 3)


class AnimalStudyStatusLogTests(unittest.TestCase):
    def test_comment_and_step_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            logger = StatusEventLogger(
                {"logging": {"directory": folder}},
                session_start=datetime(2026, 8, 19, 12, 58, 0),
            )
            self.assertTrue(logger.start_logging())
            logger.log(
                event="animal_comment",
                severity="info",
                message="Transducer zeroed",
            )
            logger.log(
                event="animal_step",
                severity="info",
                message=f"Step 1 acknowledged: {ANIMAL_STUDY_STEPS[0]}",
            )
            logger.stop_logging()
            path = Path(logger.get_log_file_path() or "")
            with path.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        notes = [row for row in rows if row["event"].startswith("animal_")]
        self.assertEqual(notes[0]["event"], "animal_comment")
        self.assertEqual(notes[0]["message"], "Transducer zeroed")
        self.assertEqual(notes[1]["event"], "animal_step")
        self.assertIn("fluoroscopy", notes[1]["message"].lower())


if __name__ == "__main__":
    unittest.main()
