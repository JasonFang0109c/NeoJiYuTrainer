# SPDX-License-Identifier: GPL-3.0-or-later
"""允许通过 ``python -m NeoJiYuTrainerUI.Gui`` 启动图形界面。"""

import sys

from NeoJiYuTrainerUI.Gui.Application import main

if __name__ == "__main__":
    sys.exit(main())
