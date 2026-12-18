"""Read-only spectator for one local PPO training process."""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)
ORIGINS = {"http://127.0.0.1:5173", "http://localhost:5173"}
TAGS = {
    "eval/win_percentage", "eval/terminal_state_count", "eval/desync_percentage",
    "eval/mean_episode_reward", "rollout/reward/mean_episode_reward", "rollout/fps",
    "train/policy_gradient_loss", "train/value_loss", "train/total_steps",
}
active: Monitor | None = None


class Monitor:
    def __init__(self, name: str, env_id: str = "0"):
        self.name = name
        self.env_id = env_id
        self.run_id = uuid4().hex
        self.lock = threading.Lock()
        self.metrics: dict[str, deque[tuple[int, float]]] = {}
        self.frames: deque[dict[str, Any]] = deque(maxlen=96)
        self.models: deque[dict[str, Any]] = deque(maxlen=30)
        self.sequence = 0
        self.last_event = time.monotonic()
        self.last_frame: float | None = None
        self.dropped = 0
        self.server: ThreadingHTTPServer | None = None

    def scalar(self, tag: str, value: Any, step: Any) -> None:
        if tag not in TAGS or step is None:
            return
        try:
            number = float(value)
            # total_steps alone is recorded against rollout number.
            x = int(number if tag == "train/total_steps" else step)
        except (TypeError, OverflowError, ValueError):
            return
        if not math.isfinite(number) or x < 0:
            return
        with self.lock:
            series = self.metrics.setdefault(tag, deque(maxlen=180))
            if series and series[-1][0] == x:
                series.pop()
            series.append((x, number))
            self.last_event = time.monotonic()

    def saved(self, filename: str, steps: int) -> None:
        path = Path(filename)
        try:
            size = path.stat().st_size
        except OSError:
            return
        with self.lock:
            if self.models and self.models[-1]["file"] == path.name:
                self.models.pop()
            self.models.append({"file": path.name, "step": int(steps), "bytes": size})
            self.last_event = time.monotonic()

    def observe(self, contract: Any, action: Any, response: dict[str, Any], episode: str, reward: float) -> None:
        # Decode the simulator's own contract before noise and frame stacking.
        try:
            obs = response["obs"]
            meta = response["meta"]
            if len(obs) != len(contract.observations) or len(action) != len(contract.actions):
                raise ValueError("Environment contract mismatch")
            fields = {
                o.id: float(v) for o, v in zip(contract.observations, obs)
                if o.id in ("player_health_percent", "target_health_percent", "player_to_target_distance")
            }
            moves = {}
            for head, index in zip(contract.actions, action):
                if not 0 <= int(index) < len(head.actions):
                    raise ValueError("Invalid action")
                if int(index) != 0 or head.id == "attack":
                    moves[head.id] = head.actions[int(index)].description
            frame: dict[str, Any] = {
                "episode": str(episode), "tick": int(meta["episodeTicks"]),
                "moves": moves, "reward": float(reward),
                "hp": fields.get("player_health_percent"),
                "targetHp": fields.get("target_health_percent"),
                "distance": fields.get("player_to_target_distance"),
                "food": int(meta["foodCount"]) if "foodCount" in meta else None,
                "dealt": float(meta.get("damageDealt", 0)),
                "taken": float(meta.get("damageReceived", 0)),
                "result": response.get("terminalState"),
            }
            if any(isinstance(v, float) and not math.isfinite(v) for v in frame.values()):
                raise ValueError("Non-finite frame")
            with self.lock:
                self.sequence += 1
                self.frames.append(dict(frame, seq=self.sequence))
                self.last_frame = self.last_event = time.monotonic()
        except Exception:
            # Invalid telemetry must not interrupt a rollout.
            with self.lock:
                self.dropped += 1
                first = self.dropped == 1
            if first:
                logger.warning("Invalid spectator frame", exc_info=True)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            now = time.monotonic()
            return {
                "version": 1, "run": self.run_id, "name": self.name, "env": self.env_id,
                "age": now - self.last_event,
                "frameAge": None if self.last_frame is None else now - self.last_frame,
                "dropped": self.dropped, "frames": list(self.frames),
                "metrics": {k: list(v) for k, v in self.metrics.items()},
                "models": list(reversed(self.models)),
            }

    def listen(self, port: int) -> None:
        monitor = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                origin = self.headers.get("Origin")
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_address[1]}" or (
                    origin is not None and origin not in ORIGINS
                ):
                    self.send_error(403)
                    return
                if self.path != "/v1/live":
                    self.send_error(404)
                    return
                body = json.dumps(monitor.snapshot(), allow_nan=False, separators=(",", ":")).encode()
                self.send_response(200)
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True, name="ppo-spectator").start()

    def close(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def start(name: str) -> None:
    global active
    if os.getenv("PVP_LIVE") != "1":
        return
    monitor = Monitor(name, os.getenv("PVP_LIVE_ENV", "0"))
    try:
        monitor.listen(8765)
    except OSError:
        logger.exception("Spectator unavailable on port 8765. Continuing training.")
        return
    active = monitor
    logger.info("PPO spectator ready at http://127.0.0.1:8765/v1/live")


def stop() -> None:
    global active
    monitor, active = active, None
    if monitor:
        monitor.close()
