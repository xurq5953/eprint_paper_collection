import unittest

from eprint_flow.config import ENV_PATH
from eprint_flow.paths import (
    ARCHIVED,
    AI_PROMPT,
    DATA_DIR,
    INTEREST_DIRECTION,
    LOCAL_DIR,
    LOGS_DIR,
    RAW_PAPERS,
    REVIEW_CANDIDATES,
    REVIEW_STATE,
    SELECTED,
)


class PathsTests(unittest.TestCase):
    def test_runtime_state_lives_under_local(self):
        runtime_paths = [
            ENV_PATH,
            DATA_DIR,
            LOGS_DIR,
            RAW_PAPERS,
            REVIEW_CANDIDATES,
            REVIEW_STATE,
            SELECTED,
            ARCHIVED,
            AI_PROMPT,
            INTEREST_DIRECTION,
        ]
        for path in runtime_paths:
            with self.subTest(path=path):
                self.assertTrue(path == LOCAL_DIR or LOCAL_DIR in path.parents)


if __name__ == "__main__":
    unittest.main()
