import importlib
from pathlib import Path


def test_group_filter(tmp_path, monkeypatch):
    # AstrBot writes its own configuration relative to the process directory.
    project = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(project.parent))
    monkeypatch.chdir(tmp_path)
    plugin = importlib.import_module(project.name + ".main")
    from astrbot.core.platform.astr_message_event import AstrMessageEvent
    from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
    from astrbot.core.platform.message_type import MessageType
    from astrbot.core.platform.platform_metadata import PlatformMetadata

    adapter = PlatformMetadata("aiocqhttp", "OneBot", "local")
    msg = AstrBotMessage()
    msg.type = MessageType.GROUP_MESSAGE
    msg.group_id = "111"
    msg.self_id = "222"
    msg.sender = MessageMember("333", "测试")
    msg.message_id = "123"
    msg.message = []
    listener = plugin.MentionFilter()

    def accepts(text):
        msg.raw_message = {
            "post_type": "message",
            "message": [{"type": "text", "data": {"text": text}}],
        }
        event = AstrMessageEvent(text, msg, adapter, "111")
        return listener.filter(event, {"wake_prefix": ["!"]})

    assert not accepts("普通聊天")
    assert not accepts("开黑来人吗")
    assert accepts("开黑来人")
    assert accepts("!来人 帮助")
    assert not accepts("/来人 帮助")
    msg.raw_message = {"post_type": "notice", "notice_type": "group_decrease"}
    assert listener.filter(
        AstrMessageEvent("", msg, adapter, "111"), {"wake_prefix": ["!"]}
    )
    msg.group_id = ""
    assert not accepts("开黑来人")
