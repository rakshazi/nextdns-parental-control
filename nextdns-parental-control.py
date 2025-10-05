import json
import urllib.request
import urllib.error
from typing import Type
from mautrix.util.config import BaseProxyConfig, ConfigUpdateHelper
from maubot import Plugin, MessageEvent
from maubot.handlers import command


class Config(BaseProxyConfig):
    def do_update(self, helper: ConfigUpdateHelper) -> None:
        helper.copy("whitelist")
        helper.copy("command_prefix")
        helper.copy("url")
        helper.copy("api_key")
        helper.copy("profile_id")
        helper.copy("categories")
        helper.copy("text_action_on")
        helper.copy("text_action_off")
        helper.copy("text_action_status")
        helper.copy("text_toggle")
        helper.copy("text_status")
        helper.copy("text_error")
        helper.copy("text_enabled")
        helper.copy("text_disabled")


class NextDNSParentalControl(Plugin):
    async def start(self) -> None:
        self.config.load_and_update()

    def get_command_name(self) -> str:
        return self.config["command_prefix"]

    def get_command_help(self) -> str:
        on = self.config["text_action_on"]
        off = self.config["text_action_off"]
        status = self.config["text_action_status"]
        return f"Control NextDNS parental controls. Subcommands: `{on}`, `{off}`, `{status}`."

    @command.new(name=get_command_name, help=get_command_help)
    @command.argument("subcommand", pass_raw=True, required=True)
    async def handle_command(self, evt: MessageEvent, subcommand: str) -> None:
        if evt.sender not in self.config["whitelist"]:
            return
        on = self.config["text_action_on"]
        off = self.config["text_action_off"]
        status = self.config["text_action_status"]
        # split only if there are extra args after the subcommand
        subcommand = (subcommand if ' ' not in subcommand else subcommand.split(' ', 1)[0]).strip().lower()
        if subcommand == on.lower():
            await self.handle_command_toggle(evt, enable=True)
        elif subcommand == off.lower():
            await self.handle_command_toggle(evt, enable=False)
        elif subcommand == status.lower():
            await self.handle_command_status(evt)
        else:
            await evt.reply("❓ Unknown subcommand. Available: `{}`, `{}`, `{}`.".format(on, off, status))

    async def handle_command_toggle(self, evt: MessageEvent, enable: bool) -> None:
        try:
            result = self.toggle(enable)
            status = self.config["text_enabled"] if enable else self.config["text_disabled"]
            categories = ", ".join(self.config["categories"])

            await evt.reply(self.config["text_toggle"].format(status, categories))
        except Exception as e:
            await evt.reply(self.config["text_error"].format(e))

    async def handle_command_status(self, evt: MessageEvent) -> None:
        try:
            status = self.get_status()['data']
            formatted = "\n{}".format("\n".join(
                f"* {cat['id']}: {self.config['text_enabled'] if cat['active'] else self.config['text_disabled']}"
                for cat in status
            ))
            await evt.reply(self.config["text_status"].format(formatted))
        except Exception as e:
            await evt.reply(self.config["text_error"].format(e))

    @classmethod
    def get_config_class(cls) -> Type[BaseProxyConfig]:
        return Config

    def _make_request(self, method: str, path: str, data: dict | None = None) -> dict:
        url = f"{self.config['url'].rstrip('/')}/{path.lstrip('/')}"
        headers = {
            "Content-Type": "application/json",
            "X-Api-Key": self.config["api_key"],
        }

        req = urllib.request.Request(
            url=url,
            data=json.dumps(data).encode("utf-8") if data else None,
            headers=headers,
            method=method
        )

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read().decode("utf-8")
                parsed = json.loads(body) if body else {}

                if "errors" in parsed and parsed["errors"]:
                    raise Exception(f"NextDNS user error: {json.dumps(parsed['errors'], indent=2)}")

                return parsed

        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode("utf-8")
                parsed = json.loads(body)
                if "errors" in parsed:
                    raise Exception(f"NextDNS client error: {json.dumps(parsed['errors'], indent=2)}")
                raise Exception(f"HTTP {e.code}: {body}")
            except json.JSONDecodeError:
                raise Exception(f"HTTP {e.code}: {e.reason}")

        except urllib.error.URLError as e:
            raise Exception(f"Network error: {e.reason}")

    def get_status(self) -> dict:
        """Return the current status of parental control categories."""
        return self._make_request(
            method="GET",
            path=f"profiles/{self.config['profile_id']}/parentalControl/categories"
        )

    def toggle(self, enabled: bool) -> dict:
        """Toggle configured parental control categories while preserving all others."""
        # Step 1: Fetch current categories
        current = self.get_status()
        all_categories = current.get("data", [])

        # Step 2: Update only the configured ones
        toggle_set = set(self.config["categories"])
        for cat in all_categories:
            if cat.get("id") in toggle_set:
                cat["active"] = enabled

        # Step 3: Send full updated list
        payload = {"categories": all_categories}
        return self._make_request(
            method="PATCH",
            path=f"profiles/{self.config['profile_id']}/parentalControl",
            data=payload
        )
