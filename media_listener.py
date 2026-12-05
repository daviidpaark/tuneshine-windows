import asyncio
import logging
import threading
from dataclasses import dataclass
from typing import Optional, Callable, Awaitable, List
import winrt.windows.media.control as wmc
import winrt.windows.storage.streams as wss

try:
    import winrt.windows.foundation.collections  # Required for IVectorView enumeration
except ImportError:
    pass

from config import Config

logger = logging.getLogger("tuneshine-windows.listener")

# WinRT Playback Status
STATUS_PLAYING = wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING


@dataclass
class TrackInfo:
    is_playing: bool
    title: str = ""
    artist: str = ""
    album: str = ""
    app_id: str = ""
    app_name: str = ""
    thumbnail_bytes: Optional[bytes] = None
    is_blocked: bool = False

    @property
    def summary(self) -> str:
        name = self.app_name or self.app_id
        if self.is_blocked:
            return f"Blocked: {name}" if name else "Blocked by filter"
        if not self.is_playing:
            if self.artist and self.title:
                return f"[Paused] {self.title} - {self.artist}"
            if self.title:
                return f"[Paused] {self.title}"
            return "Idle / Paused"
        if self.artist and self.title:
            return f"{self.title} - {self.artist}"
        return self.title or "Playing"


class MediaListener:
    def __init__(
        self,
        on_update: Callable[[TrackInfo], Awaitable[None]],
        config: Optional[Config] = None,
        on_detected_apps_changed: Optional[Callable[[], None]] = None,
    ):
        self.on_update = on_update
        self.config = config
        self.on_detected_apps_changed = on_detected_apps_changed
        self.manager: Optional[wmc.GlobalSystemMediaTransportControlsSessionManager] = None
        self.current_session: Optional[wmc.GlobalSystemMediaTransportControlsSession] = None
        self._manager_tokens: List[tuple] = []
        self._attached_sessions: dict = {}  # session -> (props_token, playback_token)
        self._running = False
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_state_key: Optional[str] = None
        self.current_track: TrackInfo = TrackInfo(is_playing=False)
        self._check_lock: Optional[asyncio.Lock] = None
        self._pending_check_task: Optional[asyncio.Task] = None
        self._sync_task: Optional[asyncio.Task] = None
        self._next_trigger: Optional[str] = None
        self._rerun_needed: bool = False
        # App ids whose media-properties changed since the last check ("*" when the sender is unknown);
        # players such as Spotify update the title before the artwork
        self._props_dirty_apps: set = set()
        self._props_dirty_lock = threading.Lock()  # WinRT events arrive on another thread

    async def _init_manager(self):
        try:
            self._cleanup_manager_events()
            self.manager = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
            tok1 = self.manager.add_current_session_changed(self._on_current_session_changed)
            self._manager_tokens.append(("current_session", tok1))
            try:
                tok2 = self.manager.add_sessions_changed(self._on_sessions_changed)
                self._manager_tokens.append(("sessions", tok2))
            except Exception:
                pass
            logger.info("WinRT Media Session Manager initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize WinRT Session Manager: {e}")

    def _cleanup_manager_events(self):
        if self.manager:
            for kind, tok in self._manager_tokens:
                try:
                    if kind == "current_session":
                        self.manager.remove_current_session_changed(tok)
                    elif kind == "sessions":
                        self.manager.remove_sessions_changed(tok)
                except Exception:
                    pass
        self._manager_tokens.clear()

    def _cleanup_session_events(self, session, tokens):
        props_tok, play_tok = tokens
        if props_tok is not None:
            try:
                session.remove_media_properties_changed(props_tok)
            except Exception:
                pass
        if play_tok is not None:
            try:
                session.remove_playback_info_changed(play_tok)
            except Exception:
                pass

    def _cleanup_all_session_events(self):
        for s, tokens in list(self._attached_sessions.items()):
            self._cleanup_session_events(s, tokens)
        self._attached_sessions.clear()

    async def start(self):
        """Initializes WinRT session manager and begins listening."""
        self._running = True
        self._loop = asyncio.get_running_loop()
        self._check_lock = asyncio.Lock()
        await self._init_manager()

        # Start the background sync loop (handles active polling & event fallbacks); the task is kept so it is not collected
        self._sync_task = asyncio.create_task(self._sync_loop())

    def stop(self):
        self._running = False
        if self._sync_task and not self._sync_task.done():
            self._sync_task.cancel()
        if self._pending_check_task and not self._pending_check_task.done():
            self._pending_check_task.cancel()
        self._cleanup_all_session_events()
        self._cleanup_manager_events()
        self.current_session = None
        self.manager = None

    def invalidate_state(self):
        """Forces the next check_current_media call to re-evaluate and emit state."""
        self._last_state_key = None

    def _is_allowed(self, app_id: str) -> bool:
        if not self.config:
            return True
        return self.config.is_app_allowed(app_id)

    def _register_app_if_new(self, app_id: str):
        if not app_id or not self.config:
            return
        if self.config.is_app_ignored(app_id):
            return
        is_new = self.config.register_detected_app(app_id)
        if is_new and self.on_detected_apps_changed:
            try:
                self.on_detected_apps_changed()
            except Exception as e:
                logger.debug(f"Error in on_detected_apps_changed: {e}")

    def _scan_all_sessions(self) -> List[wmc.GlobalSystemMediaTransportControlsSession]:
        """Discovers all active media sessions and registers their app IDs dynamically."""
        sessions = []
        if not self.manager:
            return sessions
        try:
            raw_sessions = self.manager.get_sessions()
            if raw_sessions:
                for s in raw_sessions:
                    try:
                        app_id = s.source_app_user_model_id or ""
                        if app_id and not (self.config and self.config.is_app_ignored(app_id)):
                            # Only register if session is active (playing or paused)
                            try:
                                pb = s.get_playback_info()
                                st = pb.playback_status if pb else None
                                if st in (STATUS_PLAYING, wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PAUSED):
                                    self._register_app_if_new(app_id)
                            except Exception:
                                pass
                        self._attach_session_events(s)
                        sessions.append(s)
                    except Exception as e:
                        logger.debug(f"Error inspecting individual session: {e}")

            # Prune listeners from sessions no longer active on Windows
            current_active = set(sessions)
            for s in list(self._attached_sessions.keys()):
                if s not in current_active:
                    tokens = self._attached_sessions.pop(s)
                    self._cleanup_session_events(s, tokens)

        except Exception as e:
            logger.debug(f"Could not enumerate all sessions: {e}")
            # If session enumeration failed due to COM disconnect, trigger re-request
            err_str = str(e).lower()
            if "disconnected" in err_str or "closed" in err_str or "0x80010108" in err_str:
                self._cleanup_all_session_events()
                self._cleanup_manager_events()
                self.manager = None
        return sessions

    def _schedule_check(self, trigger: str):
        """Coalesces and debounces media state checks to avoid queue flooding."""
        if not self._running or not self._loop or self._loop.is_closed():
            return

        def _enqueue():
            self._next_trigger = trigger
            if self._pending_check_task and not self._pending_check_task.done():
                return

            async def _debounced_worker():
                try:
                    await asyncio.sleep(0.05)  # 50ms coalesce window
                    if self._running:
                        await self.check_current_media(trigger=self._next_trigger or "event")
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    logger.debug(f"Error in debounced check worker: {e}")

            self._pending_check_task = asyncio.create_task(_debounced_worker())

        try:
            self._loop.call_soon_threadsafe(_enqueue)
        except RuntimeError:
            pass

    def _on_sessions_changed(self, sender, args):
        """WinRT event handler for session list changed."""
        self._schedule_check("sessions_changed")

    def _on_current_session_changed(self, sender, args):
        """WinRT event handler for active media session change."""
        self._schedule_check("session_changed")

    def _on_media_properties_changed(self, sender, args):
        """WinRT event handler for title/artist/album/art changes."""
        try:
            app_id = sender.source_app_user_model_id if sender is not None else ""
        except Exception:
            app_id = ""
        with self._props_dirty_lock:
            self._props_dirty_apps.add(app_id or "*")
        self._schedule_check("props_changed")

    def _on_playback_info_changed(self, sender, args):
        """WinRT event handler for play/pause/stop changes."""
        self._schedule_check("playback_changed")

    def _attach_session_events(self, session: wmc.GlobalSystemMediaTransportControlsSession):
        if not session or session in self._attached_sessions:
            return
        props_tok = None
        play_tok = None
        try:
            props_tok = session.add_media_properties_changed(self._on_media_properties_changed)
        except Exception as e:
            logger.debug(f"Could not attach media_properties_changed listener: {e}")
        try:
            play_tok = session.add_playback_info_changed(self._on_playback_info_changed)
        except Exception as e:
            logger.debug(f"Could not attach playback_info_changed listener: {e}")

        self._attached_sessions[session] = (props_tok, play_tok)

    async def _read_thumbnail(self, thumbnail_ref) -> Optional[bytes]:
        """Reads the IRandomAccessStreamReference into bytes safely."""
        if not thumbnail_ref:
            return None
        stream = None
        reader = None
        try:
            stream = await thumbnail_ref.open_read_async()
            if not stream or stream.size == 0:
                return None
            reader = wss.DataReader(stream)
            await reader.load_async(stream.size)
            buf = bytearray(stream.size)
            reader.read_bytes(buf)
            return bytes(buf)
        except Exception as e:
            logger.debug(f"Error reading thumbnail stream: {e}")
            return None
        finally:
            if reader is not None:
                try:
                    reader.close()
                except Exception:
                    pass
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    async def check_current_media(self, trigger: str = "poll"):
        """Inspects media sessions with filter awareness and multi-tier priority selection."""
        if not self._running:
            return

        if self._check_lock is None:
            self._check_lock = asyncio.Lock()

        # If already executing or waiting on lock, signal rerun needed and return immediately
        if self._check_lock.locked():
            self._rerun_needed = True
            return

        async with self._check_lock:
            self._rerun_needed = False
            await self._check_current_media_unlocked(trigger=trigger)
            if self._rerun_needed and self._running:
                self._rerun_needed = False
                await self._check_current_media_unlocked(trigger="rerun")

    async def _check_current_media_unlocked(self, trigger: str = "poll"):
        if not self.manager:
            await self._init_manager()
            if not self.manager:
                return

        try:
            # 1. Discover all active sessions on Windows
            all_sessions = self._scan_all_sessions()
            
            try:
                current_session = self.manager.get_current_session()
            except Exception:
                current_session = None

            all_app_ids = set()
            for s in all_sessions:
                try:
                    aid = s.source_app_user_model_id or ""
                    if aid:
                        all_app_ids.add(aid)
                except Exception:
                    pass

            curr_id = ""
            if current_session:
                try:
                    curr_id = current_session.source_app_user_model_id or ""
                    if curr_id and not (self.config and self.config.is_app_ignored(curr_id)):
                        self._register_app_if_new(curr_id)
                    if not curr_id or curr_id not in all_app_ids:
                        self._attach_session_events(current_session)
                except Exception:
                    pass

            # Build candidate list, adding current_session only if get_sessions() omitted its app
            candidate_sessions = list(all_sessions)
            if current_session and (not curr_id or curr_id not in all_app_ids):
                candidate_sessions.insert(0, current_session)

            # Score each candidate session
            # Higher score = higher priority
            best_allowed_session = None
            best_allowed_score = -1

            best_blocked_session = None
            best_blocked_score = -1

            for s in candidate_sessions:
                try:
                    app_id = s.source_app_user_model_id or ""
                    if not app_id:
                        continue
                    if self.config and self.config.is_app_ignored(app_id):
                        continue
                    is_allowed = self._is_allowed(app_id)
                    pb = s.get_playback_info()
                    status = pb.playback_status if pb else None

                    # Playback status mappings
                    is_playing = bool(status == STATUS_PLAYING)
                    is_paused = bool(status == wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PAUSED)
                    is_stopped = bool(status == wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.STOPPED)
                    is_closed = bool(status == wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.CLOSED)

                    if is_closed:
                        continue

                    # Prioritization scoring
                    score = 0
                    if is_allowed:
                        if is_playing:
                            score = 100
                        elif is_paused:
                            score = 50
                        elif not is_stopped:
                            score = 30
                        else:
                            score = 10

                        # OS active session gets preference bonus
                        if s == current_session or (curr_id and app_id == curr_id):
                            score += 5

                        if score > best_allowed_score:
                            best_allowed_score = score
                            best_allowed_session = s
                    else:
                        if is_playing:
                            score = 20
                            if s == current_session or (curr_id and app_id == curr_id):
                                score += 5
                            if score > best_blocked_score:
                                best_blocked_score = score
                                best_blocked_session = s
                except Exception as e:
                    logger.debug(f"Error evaluating candidate session: {e}")

            # 2. Select chosen session based on priority:
            # - If an allowed session exists (playing or paused), use it
            # - If only blocked playing sessions exist, display blocked status
            # - Otherwise, idle

            chosen_session = best_allowed_session

            if chosen_session:
                self.current_session = chosen_session
                try:
                    pb = chosen_session.get_playback_info()
                    is_playing = bool(pb and pb.playback_status == STATUS_PLAYING)
                except Exception:
                    is_playing = False

                app_id = chosen_session.source_app_user_model_id or "Unknown"
                title = ""
                artist = ""
                album = ""
                thumbnail_ref = None

                try:
                    props = await chosen_session.try_get_media_properties_async()
                    if props:
                        title = props.title or ""
                        artist = props.artist or ""
                        album = props.album_title or ""
                        thumbnail_ref = props.thumbnail
                except Exception as e:
                    logger.debug(f"Error retrieving media properties: {e}")

                state_key = f"{'playing' if is_playing else 'paused'}:{app_id}:{artist}:{title}:{album}"
                # Only the chosen session's own properties event forces a re-read; clearing the whole
                # set keeps it bounded, and a later switch to another app changes state_key anyway
                with self._props_dirty_lock:
                    dirty_apps = self._props_dirty_apps
                    self._props_dirty_apps = set()
                props_dirty = app_id in dirty_apps or "*" in dirty_apps

                thumbnail_bytes = None
                if thumbnail_ref:
                    # Fetch thumbnail if track changed, previous thumbnail was missing, or the player
                    # reported new properties (artwork can arrive after the title for the same track)
                    if state_key != self._last_state_key or self.current_track.thumbnail_bytes is None or props_dirty:
                        thumbnail_bytes = await self._read_thumbnail(thumbnail_ref)
                        if thumbnail_bytes is None and state_key == self._last_state_key:
                            thumbnail_bytes = self.current_track.thumbnail_bytes
                    else:
                        thumbnail_bytes = self.current_track.thumbnail_bytes

                from config import get_friendly_app_name
                app_name = get_friendly_app_name(app_id)

                track = TrackInfo(
                    is_playing=is_playing,
                    is_blocked=False,
                    title=title,
                    artist=artist,
                    album=album,
                    app_id=app_id,
                    app_name=app_name,
                    thumbnail_bytes=thumbnail_bytes,
                )

                # Send update if state changed OR if the thumbnail arrived or changed asynchronously
                needs_update = (
                    state_key != self._last_state_key
                    or (is_playing and thumbnail_bytes is not None and thumbnail_bytes != self.current_track.thumbnail_bytes)
                )

                if needs_update:
                    self._last_state_key = state_key
                    self.current_track = track
                    await self.on_update(track)
                return

            # If no allowed session, check if there is an active blocked session playing
            if best_blocked_session:
                self.current_session = best_blocked_session
                curr_app = best_blocked_session.source_app_user_model_id or "Unknown"
                from config import get_friendly_app_name
                app_name = get_friendly_app_name(curr_app)

                title = "Blocked Playback"
                artist = ""
                album = ""
                try:
                    props = await best_blocked_session.try_get_media_properties_async()
                    if props:
                        title = props.title or "Blocked Playback"
                        artist = props.artist or ""
                        album = props.album_title or ""
                except Exception:
                    pass

                blocked_track = TrackInfo(
                    is_playing=False,
                    is_blocked=True,
                    title=title,
                    artist=artist,
                    album=album,
                    app_id=curr_app,
                    app_name=app_name,
                    thumbnail_bytes=None,
                )
                state_key = f"blocked:{curr_app}:{artist}:{title}:{album}"
                if state_key != self._last_state_key:
                    self._last_state_key = state_key
                    self.current_track = blocked_track
                    await self.on_update(blocked_track)
                return

            # No sessions active -> IDLE
            self.current_session = None
            idle_track = TrackInfo(is_playing=False, is_blocked=False)
            state_key = "idle"
            if state_key != self._last_state_key:
                self._last_state_key = state_key
                self.current_track = idle_track
                await self.on_update(idle_track)

        except Exception as e:
            logger.debug(f"Exception checking media ({trigger}): {e}")
            err_str = str(e).lower()
            if "disconnected" in err_str or "closed" in err_str or "0x80010108" in err_str:
                logger.info("WinRT session manager connection dropped, will re-request on next cycle")
                self._cleanup_all_session_events()
                self._cleanup_manager_events()
                self.manager = None

    async def _sync_loop(self):
        """Adaptive periodic sync loop to ensure display stays in sync."""
        while self._running:
            try:
                await self.check_current_media(trigger="loop")
            except Exception as e:
                logger.error(f"Error in sync loop: {e}")

            # Sleep 1.5s when playing, 3.0s when idle
            delay = 1.5 if self.current_track.is_playing else 3.0
            await asyncio.sleep(delay)
