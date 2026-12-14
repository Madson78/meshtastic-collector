"""Тесты бота: регистр команд и выбор чатов для ответа."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bot


def make_config(broadcast=True, channels=False, private=False, **overrides):
    config = {
        "enabled": True,
        "enabled_in_broadcast": True,
        "enabled_in_channels": True,
        "enabled_in_private": True,
        "rules": {
            "status": {
                "enabled": True,
                "response_template": "ok {uptime}",
                "reply_in_broadcast": broadcast,
                "reply_in_channels": channels,
                "reply_in_private": private,
            },
        },
    }
    config.update(overrides)
    return bot._normalize_bot_config(config)


class BotCommandTests(unittest.TestCase):
    def test_normalize_merges_case_duplicates_and_adds_targets(self):
        config = bot._normalize_bot_config({
            "rules": {
                "ping": {"enabled": True, "response_template": "a"},
                "Ping": {"enabled": False, "response_template": "b"},
                "STATUS": {"enabled": True},
            }
        })
        rules = config["rules"]
        self.assertIn("ping", rules)
        self.assertNotIn("Ping", rules)
        self.assertEqual(sum(1 for name in rules if name.casefold() == "status"), 1)
        for rule in rules.values():
            self.assertIn("reply_in_broadcast", rule)
            self.assertIn("reply_in_channels", rule)
            self.assertIn("reply_in_private", rule)

    def test_command_is_case_insensitive_and_broadcast_replies_to_broadcast(self):
        config = make_config()
        message = {"text": "StAtUs.", "from_id": "!abc", "to_id": "broadcast", "channel": 0}
        with mock.patch.object(bot, "load_bot_config", return_value=config), \
             mock.patch.object(bot, "get_bot_uptime", return_value="1м"), \
             mock.patch.object(bot, "send_broadcast_message") as send_broadcast, \
             mock.patch.object(bot, "send_private_message") as send_private:
            result = bot.process_message(message)
        self.assertTrue(result)
        send_broadcast.assert_called_once()
        send_private.assert_not_called()

    def test_rule_target_blocks_other_chat_types(self):
        config = make_config(broadcast=False, channels=True)
        message = {"text": "status", "from_id": "!abc", "to_id": "broadcast", "channel": 0}
        with mock.patch.object(bot, "load_bot_config", return_value=config), \
             mock.patch.object(bot, "send_broadcast_message") as send_broadcast:
            result = bot.process_message(message)
        self.assertIsNone(result)
        send_broadcast.assert_not_called()

    def test_all_three_targets_are_independent(self):
        config = make_config(broadcast=True, channels=True, private=True)
        for message, name in (
            ({"text": "status", "from_id": "!abc", "to_id": "broadcast", "channel": 0}, "send_broadcast_message"),
            ({"text": "status", "from_id": "!abc", "to_id": "#2", "channel": 2}, "send_channel_message"),
            ({"text": "status", "from_id": "!abc", "to_id": "!abc", "channel": 0}, "send_private_message"),
        ):
            with mock.patch.object(bot, "load_bot_config", return_value=config), \
                 mock.patch.object(bot, "get_bot_uptime", return_value="1м"), \
                 mock.patch.object(bot, name) as send:
                self.assertTrue(bot.process_message(message))
                send.assert_called_once()

    def test_channel_and_private_targets(self):
        config = make_config(broadcast=False, channels=True)
        with mock.patch.object(bot, "load_bot_config", return_value=config), \
             mock.patch.object(bot, "get_bot_uptime", return_value="1м"), \
             mock.patch.object(bot, "send_channel_message") as send_channel:
            result = bot.process_message({
                "text": "status", "from_id": "!abc", "to_id": "#2", "channel": 2
            })
        self.assertTrue(result)
        send_channel.assert_called_once()

        config = make_config(broadcast=False, private=True)
        with mock.patch.object(bot, "load_bot_config", return_value=config), \
             mock.patch.object(bot, "get_bot_uptime", return_value="1м"), \
             mock.patch.object(bot, "send_private_message") as send_private:
            result = bot.process_message({
                "text": "status", "from_id": "!abc", "to_id": "!abc", "channel": 0
            })
        self.assertTrue(result)
        send_private.assert_called_once()

    def test_set_rule_target_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = os.path.join(tmp, "bot_config.json")
            with open(config_path, "w") as f:
                json.dump({"enabled": True, "rules": {"status": {
                    "enabled": True,
                    "reply_in_broadcast": True,
                    "reply_in_channels": False,
                    "reply_in_private": False,
                }}}, f)
            with mock.patch.object(bot, "BOT_CONFIG_FILE", config_path):
                result = bot.set_rule_target("STATUS", "private", True)
                self.assertTrue(result["ok"])
                with open(config_path) as f:
                    saved = json.load(f)
            rule = saved["rules"]["status"]
            self.assertTrue(rule["reply_in_broadcast"])
            self.assertFalse(rule["reply_in_channels"])
            self.assertTrue(rule["reply_in_private"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
