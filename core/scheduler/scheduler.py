"""Core Background Scheduler and Deterministic Timers for CecioClaw."""

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, List, Optional
import uuid

from core.common import Paths

logger = logging.getLogger("cecioclaw.scheduler")


@dataclass
class TimerEntry:
    """Represents a scheduled deterministic timer."""

    id: str
    due_at: str  # ISO-formatted datetime string
    created_at: str  # ISO-formatted datetime string
    messaggio: str
    agente: str = "default"
    canale: str = "auto"
    chat_id: Optional[str] = None
    status: str = "pending"  # "pending", "completed", "cancelled"

    def to_dict(self) -> Dict[str, Any]:
        """Convert entry to dictionary for JSON serialization."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TimerEntry":
        """Reconstruct entry from dictionary."""
        return cls(
            id=data["id"],
            due_at=data["due_at"],
            created_at=data["created_at"],
            messaggio=data["messaggio"],
            agente=data.get("agente", "default"),
            canale=data.get("canale", "auto"),
            chat_id=data.get("chat_id"),
            status=data.get("status", "pending"),
        )


class BackgroundScheduler:
    """Asynchronous background scheduler for zero-token deterministic timers."""

    _instance: Optional["BackgroundScheduler"] = None

    def __init__(
        self,
        config: Optional[Any] = None,
        channel_manager: Optional[Any] = None,
        storage_path: Optional[Path] = None,
    ):
        self._config = config
        self._channel_manager = channel_manager
        self.storage_path = Path(storage_path or (Paths.sessions / "timers.json"))
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)

        self.timers: Dict[str, TimerEntry] = {}
        self._is_running = False
        self._tick_task: Optional[asyncio.Task] = None

        BackgroundScheduler._instance = self

    @classmethod
    def get_instance(cls) -> Optional["BackgroundScheduler"]:
        """Retrieve active singleton instance."""
        return cls._instance

    @property
    def is_running(self) -> bool:
        """True if the scheduler tick loop is currently running."""
        return self._is_running

    def set_channel_manager(self, channel_manager: Any) -> None:
        """Set or update ChannelManager instance."""
        self._channel_manager = channel_manager

    # -------------------------------------------------------------------------
    # Flexible Time Parser
    # -------------------------------------------------------------------------

    @staticmethod
    def parse_time(time_str: str, now: Optional[datetime] = None) -> datetime:
        """
        Parse relative duration or absolute time strings into timezone-aware datetime.

        Supported relative formats:
          - "in 10s", "in 30 secondi", "10s", "30s"
          - "in 5m", "in 15 minuti", "5m", "15 min"
          - "in 2h", "in 1 ora", "2h", "1h 30m"
          - "in 1d", "in 2 giorni", "1d"

        Supported absolute formats:
          - "19:00", "08:30", "19:00:00"
          - "alle 19:00", "oggi 19:00", "oggi alle 19:00"
          - "domani 08:30", "domani alle 08:30"
          - ISO strings: "2026-09-12T19:00:00", "2026-09-12 19:00"
          - Slash dates: "12/09/2026 19:00"
        """
        raw = time_str.strip()
        current_time = now or datetime.now().astimezone()
        tz = current_time.tzinfo

        # 1. Check relative durations
        # Match tokens like "in 5m", "10s", "in 1h 30m", "in 2 ore", "in 15 minuti"
        rel_text = raw.lower()
        if rel_text.startswith("in "):
            rel_text = rel_text[3:].strip()

        # Regular expressions for units
        days_m = re.findall(r'(\d+)\s*(?:d|gg|giorn[oi])\b', rel_text)
        hours_m = re.findall(r'(\d+)\s*(?:h|ore|ora)\b', rel_text)
        mins_m = re.findall(r'(\d+)\s*(?:m|min|minut[oi])\b', rel_text)
        secs_m = re.findall(r'(\d+)\s*(?:s|sec|second[oi])\b', rel_text)

        if days_m or hours_m or mins_m or secs_m:
            total_days = sum(int(x) for x in days_m)
            total_hours = sum(int(x) for x in hours_m)
            total_mins = sum(int(x) for x in mins_m)
            total_secs = sum(int(x) for x in secs_m)
            delta = timedelta(
                days=total_days,
                hours=total_hours,
                minutes=total_mins,
                seconds=total_secs,
            )
            if delta.total_seconds() > 0:
                return current_time + delta

        # 2. Try ISO or slash date parsing
        clean_raw = raw.strip()
        try:
            parsed = datetime.fromisoformat(clean_raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=tz)
            return parsed
        except ValueError:
            pass

        # Try European slash date: DD/MM/YYYY HH:MM or DD/MM/YYYY HH:MM:SS
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                parsed = datetime.strptime(clean_raw, fmt)
                return parsed.replace(tzinfo=tz)
            except ValueError:
                pass

        # 3. Handle absolute time of day ("domani ...", "oggi ...", "alle ...", "HH:MM")
        lower_raw = raw.lower().strip()
        is_tomorrow = "domani" in lower_raw
        if is_tomorrow:
            lower_raw = lower_raw.replace("domani", "").strip()

        if lower_raw.startswith("oggi"):
            lower_raw = lower_raw[4:].strip()
        if lower_raw.startswith("alle"):
            lower_raw = lower_raw[4:].strip()

        # Extract HH:MM[:SS]
        time_match = re.search(r'(\d{1,2})[:.](\d{2})(?:[:.](\d{2}))?', lower_raw)
        if time_match:
            hour = int(time_match.group(1))
            minute = int(time_match.group(2))
            second = int(time_match.group(3) or 0)

            target_date = current_time.date()
            if is_tomorrow:
                target_date += timedelta(days=1)

            target_dt = datetime(
                year=target_date.year,
                month=target_date.month,
                day=target_date.day,
                hour=hour,
                minute=minute,
                second=second,
                tzinfo=tz,
            )

            # If not explicitly marked as tomorrow and target_dt is in the past, schedule for tomorrow
            if not is_tomorrow and target_dt <= current_time:
                target_dt += timedelta(days=1)

            return target_dt

        raise ValueError(f"Formato orario non riconosciuto: '{time_str}'")

    # -------------------------------------------------------------------------
    # Atomic Persistence
    # -------------------------------------------------------------------------

    def _load_timers(self) -> None:
        """Load timers atomically from storage JSON file."""
        if not self.storage_path.exists():
            self.timers = {}
            return

        try:
            content = self.storage_path.read_text(encoding="utf-8")
            if not content.strip():
                self.timers = {}
                return
            data = json.loads(content)
            self.timers = {item["id"]: TimerEntry.from_dict(item) for item in data}
            logger.info("Loaded %d timers from %s", len(self.timers), self.storage_path)
        except Exception as e:
            logger.error("Failed to load timers from %s: %s", self.storage_path, e)
            self.timers = {}

    def _save_timers(self) -> None:
        """Save timers atomically to storage JSON file using temporary file replace."""
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = [t.to_dict() for t in self.timers.values()]
            encoded = json.dumps(data, indent=2, ensure_ascii=False)

            # Atomic write via temporary file in same folder
            with tempfile.NamedTemporaryFile(
                "w",
                dir=str(self.storage_path.parent),
                delete=False,
                encoding="utf-8",
                suffix=".tmp",
            ) as tf:
                tf.write(encoded)
                tf.flush()
                os.fsync(tf.fileno())
                temp_name = tf.name

            os.replace(temp_name, str(self.storage_path))
        except Exception as e:
            logger.error("Failed to save timers to %s: %s", self.storage_path, e)

    # -------------------------------------------------------------------------
    # Lifecycle: start, stop, tick loop, catch-up policy
    # -------------------------------------------------------------------------

    async def start(self) -> None:
        """Start scheduler, run catch-up policy on past timers, and begin tick loop."""
        if self._is_running:
            return

        self._load_timers()
        self._is_running = True

        # Run boot Catch-Up Policy for expired pending timers
        await self._run_catch_up_policy()

        self._tick_task = asyncio.create_task(self._tick_loop())
        logger.info("BackgroundScheduler started successfully.")

    async def stop(self) -> None:
        """Stop scheduler and cancel tick task."""
        self._is_running = False
        if self._tick_task and not self._tick_task.done():
            self._tick_task.cancel()
            try:
                await self._tick_task
            except asyncio.CancelledError:
                pass
            self._tick_task = None
        self._save_timers()
        logger.info("BackgroundScheduler stopped.")

    async def _run_catch_up_policy(self) -> None:
        """Catch-up Policy on boot: notify missed timers that expired while offline."""
        now = datetime.now().astimezone()
        updated = False

        for timer in list(self.timers.values()):
            if timer.status != "pending":
                continue
            try:
                due_dt = datetime.fromisoformat(timer.due_at)
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=now.tzinfo)
            except Exception:
                continue

            if due_dt <= now:
                time_str = due_dt.strftime("%H:%M")
                catchup_text = (
                    f"⏰ [Promemoria scaduto alle {time_str} mentre il sistema era offline]: "
                    f"{timer.messaggio}"
                )
                logger.warning("Catching up offline timer %s (due was %s)", timer.id, timer.due_at)
                await self._dispatch_timer(timer, override_text=catchup_text)
                timer.status = "completed"
                updated = True

        if updated:
            self._save_timers()

    async def _tick_loop(self) -> None:
        """Periodic high-precision tick loop (1 second interval)."""
        while self._is_running:
            try:
                await asyncio.sleep(1)
                now = datetime.now().astimezone()
                has_changes = False

                for timer in list(self.timers.values()):
                    if timer.status != "pending":
                        continue
                    try:
                        due_dt = datetime.fromisoformat(timer.due_at)
                        if due_dt.tzinfo is None:
                            due_dt = due_dt.replace(tzinfo=now.tzinfo)
                    except Exception as e:
                        logger.error("Invalid due_at for timer %s: %s", timer.id, e)
                        continue

                    if due_dt <= now:
                        logger.info("Triggering timer %s: '%s'", timer.id, timer.messaggio)
                        await self._dispatch_timer(timer)
                        timer.status = "completed"
                        has_changes = True

                if has_changes:
                    self._save_timers()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error in scheduler tick loop: %s", e)

    # -------------------------------------------------------------------------
    # Zero-Token Proactive Dispatching
    # -------------------------------------------------------------------------

    async def _dispatch_timer(self, timer: TimerEntry, override_text: Optional[str] = None) -> None:
        """Deliver frozen reminder directly via channel without LLM inference."""
        text = override_text or f"⏰ <b>Promemoria:</b> {timer.messaggio}"

        # Construct inline keyboard for Telegram
        # [💤 +5m] [💤 +15m] [💤 +1h] [✅ Fatto]
        reply_markup = None
        try:
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup

            keyboard = [
                [
                    InlineKeyboardButton("💤 +5m", callback_data=f"timer_snooze_{timer.id}_5"),
                    InlineKeyboardButton("💤 +15m", callback_data=f"timer_snooze_{timer.id}_15"),
                    InlineKeyboardButton("💤 +1h", callback_data=f"timer_snooze_{timer.id}_60"),
                    InlineKeyboardButton("✅ Fatto", callback_data=f"timer_done_{timer.id}"),
                ]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
        except ImportError:
            reply_markup = None

        if self._channel_manager:
            try:
                await self._channel_manager.send_proactive_message(
                    channel_name=timer.canale,
                    agent_name=timer.agente,
                    text=text,
                    chat_id=timer.chat_id,
                    reply_markup=reply_markup,
                )
            except Exception as e:
                logger.error("Failed to send proactive timer message for %s: %s", timer.id, e)
        else:
            # Fallback direct print
            print(f"\n{text}\n")

    # -------------------------------------------------------------------------
    # Public Management API
    # -------------------------------------------------------------------------

    def schedule_timer(
        self,
        quando: str,
        messaggio: str,
        agente: str = "default",
        canale: str = "auto",
        chat_id: Optional[str] = None,
    ) -> TimerEntry:
        """Schedule a new deterministic timer."""
        now = datetime.now().astimezone()
        due_dt = self.parse_time(quando, now=now)
        timer_id = f"tm_{uuid.uuid4().hex[:6]}"

        entry = TimerEntry(
            id=timer_id,
            due_at=due_dt.isoformat(),
            created_at=now.isoformat(),
            messaggio=messaggio.strip(),
            agente=agente,
            canale=canale,
            chat_id=str(chat_id) if chat_id else None,
            status="pending",
        )
        self.timers[entry.id] = entry
        self._save_timers()
        logger.info(
            "Scheduled timer %s for %s (%s) [agent=%s, channel=%s]",
            entry.id,
            entry.due_at,
            entry.messaggio,
            entry.agente,
            entry.canale,
        )
        return entry

    def cancel_timer(self, timer_id: str) -> bool:
        """Cancel and delete a timer by ID from memory and disk."""
        if timer_id in self.timers:
            del self.timers[timer_id]
            self._save_timers()
            logger.info("Cancelled and removed timer %s", timer_id)
            return True
        return False

    def snooze_timer(self, timer_id: str, minutes: int) -> Optional[TimerEntry]:
        """
        Postpone a timer mathematically without LLM inference.
        Sets due_at = now + timedelta(minutes=minutes) and persists to disk.
        """
        now = datetime.now().astimezone()
        timer = self.timers.get(timer_id)
        if not timer:
            return None

        new_due = now + timedelta(minutes=minutes)
        timer.due_at = new_due.isoformat()
        timer.status = "pending"
        self._save_timers()
        logger.info(
            "Snoozed timer %s by %d min to %s",
            timer.id,
            minutes,
            timer.due_at,
        )
        return timer

    def get_timer(self, timer_id: str) -> Optional[TimerEntry]:
        """Retrieve timer by ID."""
        return self.timers.get(timer_id)

    def get_active_timers(
        self,
        agente: Optional[str] = None,
        chat_id: Optional[str] = None,
    ) -> List[TimerEntry]:
        """List active pending timers, optionally filtered by agent or chat_id."""
        results: List[TimerEntry] = []
        for timer in self.timers.values():
            if timer.status != "pending":
                continue
            if agente and timer.agente != agente:
                continue
            if chat_id and timer.chat_id != str(chat_id):
                continue
            results.append(timer)

        # Sort chronologically by due_at
        results.sort(key=lambda t: t.due_at)
        return results
