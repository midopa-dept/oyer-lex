# `python -m unittest tests.test_x` 로 부를 때도 `support` 를 찾게 한다.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
