import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, "..", "src"))
for p in (SRC, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)
import tfx  # noqa: E402,F401
