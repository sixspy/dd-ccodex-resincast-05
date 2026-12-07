#!/usr/bin/env python3
"""resincast-05 并发双请求对打脚本的仓库根入口。

规范实现位于 ``scripts/race_rc_f05_empty_duel.py``（与五页走查驱动同目录）。
本 shim 仅为匹配题面给出的裸文件名 ``race_rc_f05_empty_duel.py`` 提供入口，
参数原样透传，例如：

    .venv/bin/python race_rc_f05_empty_duel.py
    .venv/bin/python race_rc_f05_empty_duel.py --base-url http://127.0.0.1:13711
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

_TARGET = Path(__file__).resolve().parent / "scripts" / "race_rc_f05_empty_duel.py"
sys.argv[0] = str(_TARGET)
runpy.run_path(str(_TARGET), run_name="__main__")
