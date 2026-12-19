from tempfile import TemporaryDirectory

import pytest


def pytest_configure(config):
    # 测试收集时导入 astrbot.api 就会初始化宿主配置和数据库。
    root = TemporaryDirectory()
    config.add_cleanup(root.cleanup)
    patch = pytest.MonkeyPatch()
    patch.setenv("ASTRBOT_ROOT", root.name)
    config.add_cleanup(patch.undo)
