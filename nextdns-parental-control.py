import re
import json
import asyncio
import urllib.request
import urllib.error
from typing import Type
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from mautrix.util.config import BaseProxyConfig, ConfigUpdateHelper
from mautrix.util.async_db import UpgradeTable, Connection
from maubot import Plugin, MessageEvent
from maubot.handlers import command

_UNIT_SECONDS = {
    's': 1, 'sec': 1, 'secs': 1, 'second': 1, 'seconds': 1,
    'm': 60, 'min': 60, 'mins': 60, 'minute': 60, 'minutes': 60,
    'h': 3600, 'hr': 3600, 'hrs': 3600, 'hour': 3600, 'hours': 3600,
    'd': 86400, 'day': 86400, 'days': 86400,
    'w': 604800, 'week': 604800, 'weeks': 604800,
}

_PATTERN = re.compile(r'([+-]?\d+(?:\.\d*)?)\s*([A-Za-z]+)')

upgrade_table = UpgradeTable()

@upgrade_table.register(description="Initial revision")
async def upgrade_v1(conn: Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS nextdns_scheduled (
          id           bigserial PRIMARY KEY,
          action       text NOT NULL,
          created_by   text NOT NULL,
          scheduled_at timestamptz     NOT NULL,
          created_at   timestamptz     NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_nextdns_scheduled_at
            ON nextdns_scheduled (scheduled_at);
        """
    )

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
        helper.copy("text_schedule")
        helper.copy("text_error")
        helper.copy("text_enabled")
        helper.copy("text_disabled")


class NextDNSParentalControl(Plugin):
    async def start(self) -> None:
        self.config.load_and_update()
        try:
            loop = asyncio.get_running_loop()
            self._sched_task = loop.create_task(self._scheduler_loop(self.handle_scheduled_action))
        except RuntimeError:
            self._sched_task = None

    def get_command_name(self) -> str:
        return self.config["command_prefix"]

    def get_command_help(self) -> str:
        return f"Control NextDNS parental controls. Subcommands: {self.get_subcommand_list()}."

    def get_subcommand_list(self) -> str:
        on = self.config["text_action_on"]
        off = self.config["text_action_off"]
        status = self.config["text_action_status"]
        return f"`{on}`, `{off}`, `{status}`"

    @command.new(name=get_command_name, help=get_command_help)
    @command.argument("subcommand", pass_raw=True, required=True)
    async def handle_command(self, evt: MessageEvent, subcommand: str) -> None:
        if evt.sender not in self.config["whitelist"]:
            return
        parts = [subcommand] if ' ' not in subcommand else subcommand.split(' ', 1)
        subcommand = parts[0].strip().lower()

        try:
            action = self.get_action_from_str(subcommand)
        except ValueError:
            action = None
            await evt.reply("❓ Unknown subcommand. Available: {}.".format(self.get_subcommand_list()))
            return

        match action:
            case "on":
                await self.handle_command_toggle(evt, enable=True)
            case "off":
                await self.handle_command_toggle(evt, enable=False)
            case "status":
                await self.handle_command_status(evt)
            case _:
                await evt.reply("❓ Unknown subcommand. Available: {}.".format(self.get_subcommand_list()))
        if len(parts) > 1:
            until = parts[1].strip().lower()
            await self.handle_command_schedule(evt, action=action, until=until)

    async def handle_command_schedule(self, evt: MessageEvent, action: str, until: str) -> None:
        q = "INSERT INTO nextdns_scheduled (action, scheduled_at, created_by) VALUES ($1, $2, $3)"
        # !nextdns-parental-control off 1h -> turn on in 1 hour
        # !nextdns-parental-control on 30m -> turn off in 30 minutes
        # i.e., invert the action
        if action == "on":
            action = "off"
        elif action == "off":
            action = "on"
        when_utc = self.scheduled_at_from_now(until)
        action_text = f"text_action_{action}"
        await self.database.execute(q, action, when_utc, evt.sender)
        await evt.reply(self.config["text_schedule"].format(self.config[action_text], until))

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

    @classmethod
    def get_db_upgrade_table(cls) -> UpgradeTable | None:
        return upgrade_table

    def get_action_from_str(self, action: str) -> str:
        action = action.lower()
        if action == self.config["text_action_on"].lower():
            return "on"
        elif action == self.config["text_action_off"].lower():
            return "off"
        elif action == self.config["text_action_status"].lower():
            return "status"
        else:
            raise ValueError(f"Unknown action: {action}")

    def scheduled_at_from_now(self, text: str, now: datetime | None = None) -> datetime:
        """
        Convert a human duration to an aware UTC datetime: now + duration.
        """
        if now is None:
            now = datetime.now(timezone.utc)
        elif now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        delta = self.parse_duration(text)
        if delta.total_seconds() < 0:
            raise ValueError("Duration must be non-negative")
        return now + delta

    def parse_duration(self, text: str) -> timedelta:
        """
        Parse strings like '1h', '30m', '2d 3h', '1h30m', '45s', '1.5h', '90 minutes'.
        Returns a timedelta. Raises ValueError on bad input or unknown units.
        """
        parts = _PATTERN.findall(text)
        if not parts:
            raise ValueError(f"Could not parse duration: {text!r}")

        total_seconds = 0.0
        for value, unit in parts:
            unit = unit.lower()
            if unit not in _UNIT_SECONDS:
                raise ValueError(f"Unknown unit: {unit!r}")
            total_seconds += float(value) * _UNIT_SECONDS[unit]

        return timedelta(seconds=total_seconds)


    async def start_scheduler(self):
        if not self._sched_task or self._sched_task.done():
            self._sched_task = asyncio.create_task(self._scheduler_loop(self.handle_scheduled_action))

    async def stop_scheduler(self):
        if self._sched_task:
            self._sched_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._sched_task

    async def _scheduler_loop(self, handler):
        # Checks every minute; grabs due rows and runs handler(action, scheduled_at)
        while True:
            rows = await self.database.fetch("""
                WITH due AS (
                  DELETE FROM nextdns_scheduled
                  WHERE scheduled_at <= now()
                  RETURNING action, scheduled_at
                )
                SELECT action, scheduled_at
                FROM due
                ORDER BY scheduled_at
            """)
            for r in rows:
                try:
                    await handler(r["action"], r["scheduled_at"])
                except Exception as e:
                    # Minimal error handling; keep going
                    print("[nextdns-parental-control] scheduled tasks handler error:", e)
            await asyncio.sleep(60)

    async def handle_scheduled_action(self, action: str, scheduled_at: datetime) -> None:
        try:
            enable = True if action == "on" else False
            self.toggle(enable)
            print(f"[nextdns-parental-control] executed scheduled action '{action}' at {scheduled_at.isoformat()}")
        except Exception as e:
            print(f"[nextdns-parental-control] error executing scheduled action '{action}' at {scheduled_at.isoformat()}: {e}")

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
