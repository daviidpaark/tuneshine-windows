import asyncio
import atexit
import ctypes
from ctypes import wintypes
import logging
import os
import sys
import threading
import time
from typing import Optional

import webview

from config import Config
from hub_client import HubClient
from media_listener import MediaListener, TrackInfo
from tray import TrayApp
from ui_webview import WebviewDashboard

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("tuneshine-windows")

# Windows Console Control Handler types & constants
PHANDLER_ROUTINE = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
CTRL_C_EVENT = 0
CTRL_BREAK_EVENT = 1
CTRL_CLOSE_EVENT = 2
CTRL_LOGOFF_EVENT = 5
CTRL_SHUTDOWN_EVENT = 6

PUSH_RETRY_SECONDS = 15.0


class TuneshineWindowsApp:
    def __init__(self):
        self.config = Config()
        self.hub_client = HubClient(self.config.hub_url, mode=self.config.mode)
        self.listener = MediaListener(
            on_update=self.on_media_update,
            config=self.config,
            on_detected_apps_changed=self.on_detected_apps_changed,
        )

        self.dashboard = WebviewDashboard(
            config=self.config,
            hub_client=self.hub_client,
            on_config_changed=self.on_config_changed,
        )

        self.tray = TrayApp(
            config=self.config,
            on_open_dashboard=self.show_dashboard,
            on_toggle_enabled=self.on_toggle_enabled,
            on_exit=self.stop,
        )

        self._running = False
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._clear_timer_task: Optional[asyncio.Task] = None
        self._retry_handle: Optional[asyncio.TimerHandle] = None
        self._ctrl_handler_ref = None

        self._register_win32_shutdown_handler()
        atexit.register(self._on_exit_cleanup)

    def _register_win32_shutdown_handler(self):
        def _console_ctrl_handler(ctrl_type):
            if ctrl_type in (CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT, CTRL_C_EVENT, CTRL_BREAK_EVENT):
                logger.info(f"Windows system event ({ctrl_type}) detected; performing emergency cleanup")
                self._on_exit_cleanup()
                return True
            return False

        try:
            self._ctrl_handler_ref = PHANDLER_ROUTINE(_console_ctrl_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(self._ctrl_handler_ref, True)
        except Exception as e:
            logger.debug(f"Could not register Win32 console control handler: {e}")

    def _on_exit_cleanup(self):
        try:
            self.hub_client.send_stopped_sync()
        except Exception as e:
            logger.debug(f"Error during exit cleanup: {e}")

    def show_dashboard(self):
        self.dashboard.show()

    def on_detected_apps_changed(self):
        self.dashboard.update_detected_apps()

    def on_config_changed(self):
        self.listener.invalidate_state()
        self.tray.update_state(
            is_playing=self.hub_client.is_currently_playing,
            is_paused=False,
            track_summary=self.listener.current_track.summary,
        )
        if self._loop and self._loop.is_running():
            if not self.config.enabled:
                self._loop.call_soon_threadsafe(self._schedule_stop, 0.0)
            asyncio.run_coroutine_threadsafe(self.listener.check_current_media(trigger="config_changed"), self._loop)

    def on_toggle_enabled(self, enabled: bool):
        self.config.enabled = enabled
        self.on_config_changed()

    def _cancel_retry(self):
        if self._retry_handle is not None:
            self._retry_handle.cancel()
            self._retry_handle = None

    def _schedule_stop(self, delay: float):
        """Clears the display after `delay`, trying again until the target confirms or playback resumes."""
        self._cancel_retry()
        if self._clear_timer_task and not self._clear_timer_task.done():
            self._clear_timer_task.cancel()

        async def stop():
            await asyncio.sleep(delay)
            while not await self.hub_client.send_stopped():
                await asyncio.sleep(PUSH_RETRY_SECONDS)

        self._clear_timer_task = asyncio.create_task(stop())

    async def on_media_update(self, track: TrackInfo):
        """Called whenever Windows media session changes."""
        self.dashboard.update_media(track)

        if not self.config.enabled:
            return

        if track.is_playing and track.thumbnail_bytes:
            if self._clear_timer_task and not self._clear_timer_task.done():
                self._clear_timer_task.cancel()

            service_label = self.config.service_name or "Spotify"

            success = await self.hub_client.send_playing(
                image_bytes=track.thumbnail_bytes,
                title=track.title,
                artist=track.artist,
                album=track.album,
                service_name=service_label,
                item_id=f"{track.artist}-{track.title}",
            )
            self._cancel_retry()
            if not self.config.enabled:
                # Sync was turned off while this was being sent
                self._schedule_stop(0.0)
                return
            if not success and self._loop:
                # The listener only reports changes, so have it report this track again once the target may be back
                self._retry_handle = self._loop.call_later(PUSH_RETRY_SECONDS, self.listener.invalidate_state)

            self.tray.update_state(
                is_playing=True,
                is_paused=False,
                track_summary=track.summary,
                hub_error=self.hub_client.last_error if not success else None,
            )
        else:
            self._schedule_stop(self.config.clear_delay)
            is_paused = bool(track.title)

            self.tray.update_state(
                is_playing=False,
                is_paused=is_paused,
                track_summary=track.summary,
                hub_error=None,
            )

    def _run_async_worker(self):
        """Background thread executing the asyncio event loop."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        async def _heartbeat_worker():
            while self._running:
                await asyncio.sleep(30.0)
                if (
                    self._running
                    and self.config.enabled
                    and self.config.mode == "hub"
                    and self.hub_client.is_currently_playing
                ):
                    await self.hub_client.send_heartbeat()
                    if not self.hub_client.is_currently_playing:
                        self.listener.invalidate_state()
                        await self.listener.check_current_media(trigger="heartbeat_ignored")

        async def _main():
            await self.listener.start()
            heartbeat_task = asyncio.create_task(_heartbeat_worker())
            while self._running:
                await asyncio.sleep(1.0)
            heartbeat_task.cancel()
            await self.hub_client.close()

        try:
            self._loop.run_until_complete(_main())
        except Exception as e:
            logger.error(f"Error in async worker: {e}")
        finally:
            self._loop.close()

    def start(self, start_hidden: Optional[bool] = None):
        logger.info("Starting Tuneshine Windows Desktop Companion...")
        self._running = True

        # Determine if window should start hidden (minimized to tray)
        if start_hidden is None:
            if any(arg in sys.argv for arg in ("--show", "--dashboard")):
                start_hidden = False
            elif any(arg in sys.argv for arg in ("--tray", "--minimized", "--hidden")):
                start_hidden = True
            else:
                start_hidden = self.config.start_in_tray

        logger.info(f"Start in tray mode: {start_hidden}")

        # Start WinRT & networking background loop
        self._async_thread = threading.Thread(target=self._run_async_worker, daemon=True)
        self._async_thread.start()

        # Start system tray in background thread
        self._tray_thread = threading.Thread(target=self.tray.run, daemon=True)
        self._tray_thread.start()

        # Create WebView window
        self.dashboard.create_window(hidden=start_hidden)

        # Run WebView GUI loop on main thread
        webview.start(debug=False)

    def stop(self):
        logger.info("Stopping Tuneshine Windows Desktop Companion...")
        self._running = False
        self._cancel_retry()
        self.listener.stop()
        self._on_exit_cleanup()
        if self.dashboard.window:
            self.dashboard.window.destroy()
        os._exit(0)


def main():
    app = TuneshineWindowsApp()
    try:
        app.start()
    except KeyboardInterrupt:
        app.stop()


if __name__ == "__main__":
    main()
