import unittest

import tokenometer
from tokenometer.cli import main


class SmokeTest(unittest.TestCase):
    def test_version_is_set(self):
        self.assertRegex(tokenometer.__version__, r"^\d+\.\d+\.\d+")

    def test_main_without_args_returns_zero(self):
        self.assertEqual(main([]), 0)


if __name__ == "__main__":
    unittest.main()
