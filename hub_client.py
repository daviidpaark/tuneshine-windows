import asyncio
import hashlib
import io
import json
import logging
from typing import Optional, Dict, Any, Tuple
import httpx
from PIL import Image, ImageOps

logger = logging.getLogger("tuneshine-windows.client")

HUB_SOURCE = "windows"


def convert_to_tuneshine_webp(raw_image_bytes: bytes) -> bytes:
    """Center-crops any input image to a 64x64 lossless WebP for physical Tuneshine hardware."""
    with Image.open(io.BytesIO(raw_image_bytes)) as img:
        if img.mode != "RGBA":
            converted = img.convert("RGBA")
        else:
            converted = img
        try:
            with ImageOps.fit(converted, (64, 64), method=Image.Resampling.LANCZOS) as resized:
                out = io.BytesIO()
                resized.save(out, format="WEBP", lossless=True)
                return out.getvalue()
        finally:
            if converted is not img:
                converted.close()


class HubClient:
    def __init__(self, hub_url: str, mode: str = "hub"):
        self.hub_url = hub_url.rstrip("/")
        self.mode = mode.lower()  # "hub" or "direct"
        self.client = httpx.AsyncClient(timeout=10.0)
        self.last_sent_hash: Optional[str] = None
        self.is_currently_playing = False
        self.last_error: Optional[str] = None
        self._stop_pending = False
        # Target left behind while it was still showing a track, as (url, params)
        self._previous_target: Optional[Tuple[str, Optional[Dict[str, str]]]] = None

    def update_url(self, hub_url: str, mode: Optional[str] = None):
        old_target = (self.hub_url, self._hub_params)
        self.hub_url = hub_url.rstrip("/")
        if mode:
            self.mode = mode.lower()
        self.last_sent_hash = None
        if self.is_currently_playing and old_target != (self.hub_url, self._hub_params):
            self._previous_target = old_target
            self.is_currently_playing = False
            self._stop_pending = False
        logger.info(f"Target URL updated to: {self.hub_url} (mode: {self.mode})")

    async def close(self):
        await self.client.aclose()

    @property
    def _hub_params(self) -> Optional[Dict[str, str]]:
        """Identifies this client to Tuneshine Hub so it gets its own playback slot; the device gets no parameters."""
        return {"source": HUB_SOURCE} if self.mode == "hub" else None

    async def _clear_previous_target(self):
        """Clears a target the user switched away from. Tried once and always before the new target gets anything,
        since both can lead to the same display."""
        if self._previous_target is None:
            return
        (url, params), self._previous_target = self._previous_target, None
        try:
            resp = await self.client.delete(f"{url}/image", params=params, timeout=5.0)
            if not 200 <= resp.status_code < 300:
                logger.warning(f"Previous target ({url}) responded to DELETE with {resp.status_code}")
        except (httpx.RequestError, httpx.InvalidURL) as e:
            logger.warning(f"Could not clear the previous target ({url}): {e}")

    @staticmethod
    def _compute_hash(image_bytes: bytes, metadata: Dict[str, Any]) -> str:
        meta_str = json.dumps(metadata, sort_keys=True)
        h = hashlib.sha256()
        h.update(meta_str.encode("utf-8"))
        h.update(image_bytes)
        return h.hexdigest()

    async def send_playing(
        self,
        image_bytes: bytes,
        title: str,
        artist: str,
        album: str,
        service_name: str = "Spotify",
        item_id: Optional[str] = None,
    ) -> bool:
        """Pushes playing track art and metadata to Tuneshine Hub or physical device."""
        if not image_bytes:
            logger.warning("Attempted to send playing state without image bytes")
            return False

        await self._clear_previous_target()
        target = (self.hub_url, self._hub_params)

        metadata = {
            "trackName": title,
            "artistName": artist or "Unknown Artist",
            "albumName": album or "Unknown Album",
            "serviceName": service_name,
            "itemId": item_id or f"{artist}-{title}",
            "heartbeat": bool(self.mode == "hub"),
        }

        payload_hash = self._compute_hash(image_bytes, metadata)
        if payload_hash == self.last_sent_hash and self.is_currently_playing:
            # Identical payload already sent
            return True

        try:
            if self.mode == "direct":
                # Convert locally to 64x64 lossless WebP for physical Tuneshine hardware
                webp_bytes = convert_to_tuneshine_webp(image_bytes)
                files = {
                    "image": ("cover.webp", webp_bytes, "image/webp"),
                    # Hold artwork during the device's scheduled sleep instead of lighting the display
                    "metadata": (None, json.dumps({**metadata, "showDuringSleep": False}), "application/json"),
                }
            else:
                # Hub mode: offload conversion to Hub Docker container
                files = {"image": ("cover.png", image_bytes, "image/png")}
                data = {"metadata": json.dumps(metadata)}

            url = f"{self.hub_url}/image"
            if self.mode == "direct":
                resp = await self.client.post(url, files=files)
            else:
                resp = await self.client.post(url, files=files, data=data, params=self._hub_params)

            if 200 <= resp.status_code < 300:
                if target != (self.hub_url, self._hub_params):
                    # The settings changed while this was on its way to the old target
                    self._previous_target = target
                    return False
                self.last_sent_hash = payload_hash
                self.is_currently_playing = True
                self._stop_pending = False
                self.last_error = None
                target_label = "Tuneshine" if self.mode == "direct" else "Hub"
                logger.info(f"Successfully pushed to {target_label}: '{title}' by '{artist}' ({len(image_bytes)} bytes)")
                return True
            else:
                self.last_error = f"HTTP {resp.status_code}: {resp.text}"
                logger.warning(f"Target responded with status {resp.status_code}: {resp.text}")
                return False
        except httpx.RequestError as e:
            self.last_error = f"Connection error: {e}"
            logger.warning(f"Failed to push to target ({self.hub_url}): {e}")
            return False

    async def send_stopped(self) -> bool:
        """Notifies Tuneshine Hub that playback has stopped/paused."""
        await self._clear_previous_target()
        if not self.is_currently_playing:
            return True

        # No heartbeats until this goes through, so the hub's own timeout can clear the display meanwhile. The hash is
        # dropped first because a request that fails or is cancelled may still have reached the target.
        self._stop_pending = True
        self.last_sent_hash = None
        try:
            resp = await self.client.delete(f"{self.hub_url}/image", params=self._hub_params)
            if 200 <= resp.status_code < 300:
                self.is_currently_playing = False
                self._stop_pending = False
                self.last_error = None
                logger.info("Successfully sent STOP to Hub")
                return True
            else:
                self.last_error = f"HTTP {resp.status_code}: {resp.text}"
                logger.warning(f"Hub responded to DELETE with {resp.status_code}: {resp.text}")
                return False
        except httpx.RequestError as e:
            self.last_error = f"Connection error: {e}"
            logger.warning(f"Failed to send DELETE to Hub ({self.hub_url}): {e}")
            return False

    async def send_heartbeat(self) -> bool:
        """Sends a lightweight heartbeat ping to the Hub to refresh the watchdog timer."""
        if self.mode != "hub" or not self.is_currently_playing or self._stop_pending:
            return True

        try:
            resp = await self.client.post(f"{self.hub_url}/heartbeat", params=self._hub_params, timeout=5.0)
            if resp.status_code == 200:
                if resp.json().get("status") == "ignored":
                    logger.info("Hub has no active session for this client; will resend current track")
                    self.is_currently_playing = False
                    self.last_sent_hash = None
                    return False
                logger.debug("Successfully sent heartbeat to Hub")
                return True
            else:
                logger.warning(f"Hub responded to heartbeat with {resp.status_code}: {resp.text}")
                return False
        except (httpx.RequestError, ValueError) as e:
            logger.debug(f"Failed to send heartbeat to Hub ({self.hub_url}): {e}")
            return False

    def send_stopped_sync(self) -> bool:
        """Synchronously notifies Tuneshine Hub/device that playback has stopped (used on shutdown/exit)."""
        if not self.is_currently_playing:
            return True

        try:
            with httpx.Client(timeout=2.0) as client:
                resp = client.delete(f"{self.hub_url}/image", params=self._hub_params)
                if 200 <= resp.status_code < 300:
                    self.is_currently_playing = False
                    self.last_sent_hash = None
                    self.last_error = None
                    logger.info("Successfully sent synchronous STOP on exit")
                    return True
                else:
                    logger.warning(f"Target responded to sync DELETE with {resp.status_code}")
                    return False
        except Exception as e:
            logger.debug(f"Failed to send synchronous DELETE ({self.hub_url}): {e}")
            return False

    async def check_health(self) -> Dict[str, Any]:
        """Queries the Hub's /health or /state endpoint."""
        try:
            resp = await self.client.get(f"{self.hub_url}/health")
            if resp.status_code == 200:
                return {"online": True, "data": resp.json()}
            return {"online": False, "error": f"HTTP {resp.status_code}"}
        except Exception as e:
            return {"online": False, "error": str(e)}
