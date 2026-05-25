"""Discover and run all project unit tests using standard unittest."""
import unittest
import sys
import os

if __name__ == "__main__":
    # Ensure stdout/stderr output formatting
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

    # Discover tests
    loader = unittest.TestLoader()
    start_dir = os.path.dirname(os.path.abspath(__file__))
    suite = loader.discover(start_dir, pattern="test_*.py")

    # Run tests
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    # Return exit code based on test success
    sys.exit(not result.wasSuccessful())
