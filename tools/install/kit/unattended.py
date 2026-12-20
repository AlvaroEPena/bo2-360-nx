"""Builds bo2-360-nx for Windows without questions ("Unattended build.cmd" runs this). Options, exit codes and the
result file: source/tools/install/unattended_build.py and source/docs/unattended.md."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "source", "tools", "install"))
import unattended_build  # noqa: E402

sys.exit(unattended_build.main(sys.argv[1:] + ["--kit", HERE]))
